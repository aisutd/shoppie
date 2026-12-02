"""Local-only product search API backed by Ollama and the Supabase products table."""

import json
import logging
import math
import os
import re
import threading
import time
import unicodedata
from contextvars import ContextVar
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import requests

from normalizer.embeddings import embed_query, semantic_scores
from web_static import serve_frontend
from scraper.recommendation import explain_pick
from scraper.product_attributes import (
    NON_PRICE_UNITS, matches_attributes, numeric_rules, requirements as attribute_requirements,
)
from scraper.categories import GROUPS, category_navigation, category_path
from scraper.config import ConfigurationError, load_database_config
from scraper.live_search import CollectedProduct, collect_live_products, infer_category, product_category
from scraper.refinement import (
    RETAILERS, condition_value, listing_condition, refine_search, search_text, start_search, validate_state,
)
from scraper.bestbuy_search import DiscoveryError, discover_bestbuy_products
from scraper.scraper import offer_identity
from scraper.walmart_search import WalmartDiscoveryError, discover_walmart_products
from scraper.search_intent import apply_requirements, listing_type, parse_requirements, product_type, value_matches


HOST = os.getenv("SHOPPIE_HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8001"))
logger = logging.getLogger(__name__)
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434/api/chat")
MODEL = "qwen2.5-coder:1.5b"
MAX_BODY_BYTES = 8_192
CATALOG_CACHE_SECONDS = 300
CATALOG_PAGE_SIZE = 500
MODEL_LOOKUP_LIMIT = 60
FUZZY_TOKEN_THRESHOLD = 0.72
SEMANTIC_WEIGHT = 0.35
_ml_usage = ContextVar("shoppie_ml_usage", default=None)
# These manufacturer names in typed product searches are explicit identity evidence.
SEARCH_BRANDS = {"acer", "apple", "asus", "bose", "dell", "hp", "lenovo", "lg", "samsung", "sony"}
SEARCH_STOP_WORDS = {
    "a", "an", "and", "at", "best", "find", "for", "get", "give",
    "good", "in", "least", "looking", "me", "my", "need", "of", "on", "please",
    "recommend", "search", "show", "suggest", "the", "to", "want", "with",
}
HOMEPAGE_SEARCHES = (
    "laptop",
    "monitor",
    "cell phone",
    "headphones",
    "gaming controller",
)
HOMEPAGE_CATEGORIES = {
    "laptop": "laptops",
    "monitor": "monitors",
    "cell phone": "phones",
    "headphones": "headphones",
    "gaming controller": "gaming",
}
PRICE_AMOUNT = r"\$?\s*((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?)\s*(?:dollars?|usd)?"
_catalog_cache = {"expires_at": 0, "products": []}
_catalog_lock = threading.Lock()
_verified_cache = {}
_verified_lock = threading.Lock()


def interpret_query(query):
    if os.getenv("SHOPPIE_ENABLE_OLLAMA", "1") == "0":
        raise ValueError("Optional Ollama expansion is disabled.")
    response = requests.post(
        OLLAMA_URL,
        json={
            "model": MODEL,
            "stream": False,
            "format": "json",
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Turn a shopping search into useful product database search terms. "
                        'Return JSON only as {"terms":["term", ...]}. Include the key product '
                        "type and up to four specific synonyms or attributes. Do not answer the user."
                    ),
                },
                {"role": "user", "content": query},
            ],
            "options": {"temperature": 0},
        },
        timeout=90,
    )
    response.raise_for_status()
    message = response.json().get("message", {}).get("content", "")
    parsed = json.loads(message)
    terms = parsed.get("terms", [])
    if not isinstance(terms, list):
        raise ValueError("The local model returned an invalid search response.")

    safe_terms = []
    for term in terms:
        if not isinstance(term, str):
            continue
        term = re.sub(r"[^a-zA-Z0-9 -]", " ", term).strip()[:60]
        if term and term.casefold() not in {item.casefold() for item in safe_terms}:
            safe_terms.append(term)
        if len(safe_terms) == 5:
            break
    if not safe_terms:
        raise ValueError("The local model did not return any search terms.")
    if _ml_usage.get() is not None:
        _ml_usage.get()["ollama_used"] = True
    return safe_terms


def load_catalog(database):
    """Load a pageable snapshot of the product catalog, cached for five minutes."""
    now = time.monotonic()
    if _catalog_cache["expires_at"] > now:
        return _catalog_cache["products"]

    with _catalog_lock:
        now = time.monotonic()
        if _catalog_cache["expires_at"] > now:
            return _catalog_cache["products"]

        products = []
        offset = 0
        while True:
            result = requests.get(
                f"{database.url}/rest/v1/products",
                headers={
                    "apikey": database.secret_key,
                    "Authorization": f"Bearer {database.secret_key}",
                },
                params={
                    "select": "id,title,description,image_url,price,currency,product_url,source,category,scraped_at",
                    "order": "id.asc",
                    "limit": str(CATALOG_PAGE_SIZE),
                    "offset": str(offset),
                },
                timeout=20,
            )
            result.raise_for_status()
            page = result.json()
            products.extend(page)
            # Supabase can return a smaller page than requested.
            if not page:
                break
            offset += len(page)

        _catalog_cache["products"] = products
        _catalog_cache["expires_at"] = time.monotonic() + CATALOG_CACHE_SECONDS
        return products


def correct_legacy_categories(products):
    """Correct documented category mismatches without updating stored rows."""
    rows = []
    for product in products:
        stored = product.get("category")
        category = product_category(product.get("title"), stored)
        rows.append(product if category == stored else {**product, "category": category})
    return rows


def discover_category(product):
    return product.get("category") or "other"


def product_family(product):
    title = str(product.get("title") or "").casefold()
    for pattern in (
        r"\bmacbook\b", r"\biphone\b", r"\bipad\b", r"\bgalaxy\s+[a-z]", r"\b(?:thinkpad|ideapad|xps|inspiron|latitude|pavilion|vivobook|zenbook|chromebook)\b",
    ):
        match = re.search(pattern, title)
        if match:
            return match[0]
    words = [
        word for word in normalize_tokens(title)
        if word.isalpha() and word not in {"refurbished", "restored", "renewed", "used", "pre", "owned", "new", "open", "box"}
    ]
    return " ".join(words[:3]) or title


def offer_mix(product):
    brand = next((word for word in normalize_tokens(product.get("title")) if word in SEARCH_BRANDS), None)
    try:
        price = Decimal(str(product.get("price")))
    except InvalidOperation:
        return brand, None
    if not price.is_finite():
        return brand, None
    return brand, sum(price >= threshold for threshold in (50, 200, 600))


def diverse_products(ordered, limit, vary_offers=False):
    """Preserve the supplied order within categories and cycle across categories."""
    groups = defaultdict(deque)
    for row in ordered:
        groups[discover_category(row)].append(row)
    selected = []
    family_counts = defaultdict(int)
    brands = defaultdict(int)
    price_bands = defaultdict(int)
    while groups and len(selected) < limit:
        for group, rows in list(groups.items()):
            while rows and family_counts[product_family(rows[0])] >= 2:
                rows.popleft()
            if rows:
                index = 0
                if vary_offers:
                    choices = []
                    for index, row in enumerate(rows):
                        if index == 8:
                            break
                        if family_counts[product_family(row)] < 2:
                            brand, price_band = offer_mix(row)
                            choices.append((brands[brand], price_bands[price_band], index))
                    index = min(choices)[2]
                product = rows[index]
                del rows[index]
                family_counts[product_family(product)] += 1
                selected.append(product)
                if vary_offers:
                    brand, price_band = offer_mix(product)
                    brands[brand] += 1
                    price_bands[price_band] += 1
            if not rows:
                del groups[group]
            if len(selected) == limit:
                break
    return selected


def deal_collections(products, bestbuy_products=None, walmart_products=None):
    """Build homepage groups from the catalog and verified retailer offers."""
    products = correct_legacy_categories(products)
    priced_products = []
    for product in products:
        try:
            price = Decimal(str(product["price"]))
        except (KeyError, InvalidOperation, TypeError, ValueError):
            continue
        if price.is_finite() and price > 0:
            priced_products.append((price, product))

    def observed_timestamp(product):
        observed_at = product.get("scraped_at")
        if not isinstance(observed_at, str):
            return float("-inf")
        try:
            parsed = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
        except ValueError:
            return float("-inf")

    newest = sorted(products, key=lambda product: (
        -observed_timestamp(product), str(product.get("title") or "").casefold(), product.get("product_url", "")
    ))
    latest_by_category = {discover_category(row): index for index, row in reversed(list(enumerate(newest)))}
    priced_products.sort(key=lambda item: (
        latest_by_category[discover_category(item[1])], item[0],
        str(item[1].get("title") or "").casefold(), item[1].get("product_url", ""),
    ))
    lowest_prices = diverse_products([product for _, product in priced_products], 6)

    def picks(source, offers):
        stored = [product for product in newest if product.get("source") == source]
        return diverse_products(offers if offers is not None else stored, 20, vary_offers=True)

    bestbuy_picks = picks("bestbuy.com", bestbuy_products)
    walmart_picks = picks("walmart.com", walmart_products)
    return [
        {"id": "all-time-lows", "products": lowest_prices},
        {"id": "deep-discounts", "products": verified_discounts([*bestbuy_picks, *walmart_picks])},
        {"id": "new-releases", "products": diverse_products(newest, 6)},
        {"id": "bestbuy-picks", "products": bestbuy_picks},
        {"id": "walmart-picks", "products": walmart_picks},
    ]


def verified_discounts(products):
    """Rank listings that have explicit, valid current and regular prices."""
    discounted_products = []
    for product in products:
        try:
            current_price = Decimal(str(product["price"]))
            regular_price = Decimal(str(product["regular_price"]))
        except (KeyError, InvalidOperation, TypeError, ValueError):
            continue
        if (
            current_price.is_finite()
            and regular_price.is_finite()
            and regular_price > current_price > 0
        ):
            discounted_products.append(
                {
                    **product,
                    "savings_percent": round(
                        float((regular_price - current_price) / regular_price * 100),
                        1,
                    ),
                }
            )
    discounted_products.sort(
        key=lambda product: (
            -product["savings_percent"],
            product["title"].casefold(),
        )
    )
    return discounted_products[:12]


def discover_homepage_products():
    """Collect a bounded spread of current products from both retailers."""
    searches = []
    for query in HOMEPAGE_SEARCHES:
        searches.append(("bestbuy.com", query))
        searches.append(("walmart.com", query))

    errors = []

    def discover(search):
        source, query = search
        try:
            if source == "bestbuy.com":
                products = discover_bestbuy_products(query, limit=4)
            else:
                products = discover_walmart_products(query, limit=4)
            return source, query, products, None
        except (DiscoveryError, WalmartDiscoveryError) as error:
            logger.warning(
                "%s homepage discovery for %s failed (%s)",
                source,
                query,
                error.code,
            )
            return source, query, [], str(error)

    by_retailer = {"bestbuy.com": [], "walmart.com": []}
    seen_urls = set()
    with ThreadPoolExecutor(max_workers=6) as pool:
        for source, query, products, error in pool.map(discover, searches):
            if error:
                errors.append(f"{source} ({query}): {error}")
            for product in products:
                url = product["product_url"]
                if url in seen_urls:
                    continue
                seen_urls.add(url)
                category = infer_category(product["title"])
                product["category"] = category
                by_retailer[source].append(product)

    return by_retailer["bestbuy.com"], by_retailer["walmart.com"], errors


def validate_retailer_products(products):
    """Validate live homepage records while retaining verified compare prices."""
    validated = []
    for product in products:
        record = CollectedProduct.model_validate(product).model_dump(mode="json")
        try:
            regular_price = Decimal(str(product.get("regular_price")))
            current_price = Decimal(str(record["price"]))
        except (InvalidOperation, TypeError, ValueError):
            regular_price = None
            current_price = None
        if (
            regular_price is not None
            and regular_price.is_finite()
            and current_price is not None
            and regular_price > current_price
        ):
            record["regular_price"] = format(regular_price, ".2f")
        record['price_freshness'] = 'live'
        validated.append(record)
    return validated


def normalize_tokens(value):
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    tokens = re.findall(r"[a-z0-9]+", "".join(char for char in text if not unicodedata.combining(char)))
    unit_aliases = {
        "gigabyte": "gb", "gigabytes": "gb", "gib": "gb",
        "megabyte": "mb", "megabytes": "mb", "mib": "mb",
        "terabyte": "tb", "terabytes": "tb", "tib": "tb",
        "ram": "memory",
        "legos": "lego",
    }
    normalized = []
    for token in tokens:
        measurement = re.fullmatch(r"(\d+)(gb|gib|mb|mib|tb|tib)", token)
        if measurement:
            normalized.extend((measurement.group(1), unit_aliases.get(measurement.group(2), measurement.group(2))))
            continue
        token = unit_aliases.get(token, token)
        if token not in SEARCH_STOP_WORDS and len(token) > 1:
            normalized.append(token)
    return normalized


@lru_cache(maxsize=20_000)
def token_similarity(left, right):
    if left == right:
        return 1.0
    if min(len(left), len(right)) < 3:
        return 0.0
    return SequenceMatcher(None, left, right, autojunk=False).ratio()


def fuzzy_match(query, product):
    """Return a fuzzy score and a concise explanation tied to current query text."""
    query_tokens = list(dict.fromkeys(normalize_tokens(query)))
    if not query_tokens:
        return 0.0, ""

    fields = (
        ("title", product.get("title"), 1.0),
        ("category", product.get("category"), 0.85),
        ("description", product.get("description"), 0.6),
    )
    tokenized_fields = [(name, normalize_tokens(value), weight) for name, value, weight in fields]
    evidence = []
    score = 0.0

    for query_token in query_tokens:
        best = (0.0, "", "")
        for field_name, field_tokens, weight in tokenized_fields:
            for candidate in field_tokens:
                similarity = token_similarity(query_token, candidate)
                weighted = similarity * weight
                if similarity >= FUZZY_TOKEN_THRESHOLD and weighted > best[0]:
                    best = (weighted, field_name, candidate)
        score += best[0]
        if best[1]:
            evidence.append((query_token, best[2], best[1], best[0]))

    score /= len(query_tokens)
    query_phrase = " ".join(query_tokens)
    normalized_title = " ".join(normalize_tokens(product.get("title")))
    if query_phrase and query_phrase in normalized_title:
        score = min(1.0, score + 0.15)

    evidence.sort(key=lambda item: item[3], reverse=True)
    explanations = []
    for query_token, matched_token, field_name, _ in evidence:
        if query_token == matched_token:
            explanation = f'“{query_token}” in the {field_name}'
        else:
            explanation = f'“{query_token}” matching “{matched_token}” in the {field_name}'
        if explanation not in explanations:
            explanations.append(explanation)
        if len(explanations) == 2:
            break
    reason = "Matched " + " and ".join(explanations) + "." if explanations else ""
    return score, reason


def filter_by_category(query, products, category_source=None):
    """When a query names a catalog category, keep results from that category."""
    requested_type = product_type(query)
    if requested_type:
        # Intent is independent of which categories happen to be in the catalog.
        return [product for product in products if listing_type(product) == requested_type]
    query_tokens = list(dict.fromkeys(normalize_tokens(query)))
    category_tokens = {
        token
        for product in (category_source or products)
        for token in normalize_tokens(product.get("category"))
    }
    category_intent = {
        query_token
        for query_token in query_tokens
        if any(token_similarity(query_token, category_token) >= 0.72 for category_token in category_tokens)
    }
    if not category_intent:
        return products

    matching_products = [
        product
        for product in products
        if any(
            token_similarity(query_token, category_token) >= 0.72
            for query_token in category_intent
            for category_token in normalize_tokens(product.get("category"))
        )
    ]
    return matching_products


def is_non_price_unit_after(match, query):
    remainder = query[match.end():].lstrip()
    units = rf"(?i)[- ]?\s*(?:{NON_PRICE_UNITS})\b"
    return bool(re.match(units, remainder))


MEMORY_SIZE = r"(?P<amount>\d+(?:\.\d+)?)\s*(?:gibibytes?|gib|gigabytes?|gb)"
MEMORY_QUALIFIER = (
    r"(?P<qualifier>exactly|at\s+least|minimum(?:\s+of)?|min|at\s+most|up\s+to|"
    r"maximum|max|under|below|less\s+than|over|above|more\s+than|greater\s+than)?"
)


def parse_memory_condition(query):
    patterns = (
        re.compile(
            rf"\b{MEMORY_QUALIFIER}\s*{MEMORY_SIZE}\s+(?:of\s+)?"
            rf"(?:(?:unified|system|shared)\s+)?(?:memory|ram)\b",
            re.IGNORECASE,
        ),
        re.compile(
            rf"\b(?:memory|ram)\s*(?:of|at|:)?\s*{MEMORY_QUALIFIER}\s*{MEMORY_SIZE}\b",
            re.IGNORECASE,
        ),
    )
    for pattern in patterns:
        match = pattern.search(query)
        if not match:
            continue
        qualifier = (match.group("qualifier") or "").casefold()
        amount = Decimal(match.group("amount"))
        if qualifier == "exactly":
            condition = {"minimum": amount, "maximum": amount}
        elif any(word in qualifier for word in ("under", "below", "less than")):
            condition = {"maximum": amount, "maximum_exclusive": True}
        elif any(word in qualifier for word in ("at most", "up to", "maximum", "max")):
            condition = {"maximum": amount, "maximum_exclusive": False}
        elif any(word in qualifier for word in ("over", "above", "more than", "greater than")):
            condition = {"minimum": amount, "minimum_exclusive": True}
        else:
            condition = {"minimum": amount, "minimum_exclusive": False}
        remaining_query = query[:match.start()] + " " + query[match.end():]
        return condition, remaining_query
    return None, query


def parse_cheap_preference(query):
    pattern = re.compile(
        r"\b(?:cheap(?:est)?|inexpensive|affordable|budget(?:-friendly)?|low[- ]cost|low[- ]priced|lowest price|price low to high)\b",
        re.IGNORECASE,
    )
    return bool(pattern.search(query)), pattern.sub(" ", query)


def extract_memory_gb(product):
    patterns = (
        re.compile(
            r"\b(\d+(?:\.\d+)?)\s*(?:gibibytes?|gib|gigabytes?|gb)\s+"
            r"(?:(?:of|unified|system|shared)\s+)?(?:memory|ram)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:memory|ram)\s*(?:of|at|:)?\s*(\d+(?:\.\d+)?)\s*"
            r"(?:gibibytes?|gib|gigabytes?|gb)\b",
            re.IGNORECASE,
        ),
    )
    # The selected listing title takes priority over a generic description
    # mentioning other configurations (e.g. 'available in 8, 16 and 24 GB').
    for field in ("title", "description"):
        text = str(product.get(field) or "")
        amounts = set()
        for pattern_index, pattern in enumerate(patterns):
            for match in pattern.finditer(text):
                # '24GB RAM 512GB SSD' must not turn RAM+512GB into a
                # second memory claim; RAM already belongs to the preceding 24GB.
                if pattern_index == 1 and re.search(r"\d\s*(?:gb|gib)\s*$", text[:match.start()], re.I):
                    continue
                amounts.add(Decimal(match.group(1)))
        if amounts:
            return next(iter(amounts)) if len(amounts) == 1 else None
    return None


def apply_identity_requirements(query, products):
    """Explicit Apple chip/family requirements cannot be overridden by fuzzy/AI matches.

    Use the selected listing title as evidence, not generic descriptions listing
    compatibility with other devices. Missing evidence remains a non-match.
    """
    chip_pattern = r"\bm[1-9]\d?(?:\s+(?:pro|max|ultra))?\b"
    requested_chips = {" ".join(m.group().lower().split()) for m in re.finditer(chip_pattern, query, re.I)}
    family = re.search(r"\bmacbook\s+(air|pro)\b", query, re.I)
    filtered = []
    for product in apply_requirements(query, products):
        if not matches_attributes(product, attribute_requirements(query)):
            continue
        title = str(product.get("title") or "")
        title_chips = {" ".join(m.group().lower().split()) for m in re.finditer(chip_pattern, title, re.I)}
        if requested_chips and not requested_chips.issubset(title_chips):
            continue
        if family and not re.search(r"\bmacbook\s+" + family.group(1) + r"\b", title, re.I):
            continue
        filtered.append(product)
    return filtered


def apply_memory_condition(products, condition):
    if not condition:
        return products
    filtered = []
    minimum = condition.get("minimum")
    maximum = condition.get("maximum")
    for product in products:
        capacity = extract_memory_gb(product)
        if capacity is None:
            continue
        if minimum is not None and (
            capacity <= minimum if condition.get("minimum_exclusive") else capacity < minimum
        ):
            continue
        if maximum is not None and (
            capacity >= maximum if condition.get("maximum_exclusive") else capacity > maximum
        ):
            continue
        result = dict(product)
        previous_reason = result.get("match_reason", "")
        if minimum is not None and maximum is not None:
            requirement = f"between {minimum:g} and {maximum:g} GB of memory"
        elif minimum is not None:
            requirement = f"at least {minimum:g} GB of memory"
        else:
            requirement = f"at most {maximum:g} GB of memory"
        reason = f"Has {capacity:g} GB of memory, meeting your {requirement} requirement."
        result["match_reason"] = " ".join(part for part in (previous_reason, reason) if part)
        filtered.append(result)
    return filtered


def select_cheap_products(products):
    """Keep the lowest-priced 30% of the already-matched product set."""
    if not products:
        return []
    ordered = sorted(products, key=lambda product: float(product["price"]))
    if len(ordered) == 1:
        selected = ordered
        reason = "Only matching product found; no relative price comparison is available."
    else:
        count = max(1, math.floor(len(ordered) * 0.49))
        selected = ordered[:count]
        reason = f"Among {len(ordered)} matching products, this is one of the lowest-priced {count}."
    for product in selected:
        result_reason = product.get("match_reason", "")
        product["match_reason"] = " ".join(part for part in (result_reason, reason) if part)
    return selected


def parse_price_condition(query):
    condition = {}
    spans = []

    def add(bound, amount, exclusive=False):
        previous = condition.get(bound)
        stricter = previous is None or (amount < previous if bound == "maximum" else amount > previous)
        if stricter:
            condition[bound] = amount
            condition[f"{bound}_exclusive"] = exclusive
        elif amount == previous:
            condition[f"{bound}_exclusive"] = condition.get(f"{bound}_exclusive", False) or exclusive

    for match in re.finditer(
        rf"\bbetween\s+{PRICE_AMOUNT}\s+(?:and|to)\s+{PRICE_AMOUNT}", query, re.I,
    ):
        if is_non_price_unit_after(match, query):
            continue
        low, high = sorted(Decimal(value.replace(",", "")) for value in match.groups())
        add("minimum", low)
        add("maximum", high)
        spans.append(match.span())

    operators = (
        ("maximum", r"\b(?:under|below|less\s+than|cheaper\s+than)\s+", True),
        ("maximum", r"\b(?:at\s+most|up\s+to|maximum|max)\s+", False),
        ("minimum", r"\b(?:over|above|more\s+than|greater\s+than)\s+", True),
        ("minimum", r"\b(?:at\s+least|minimum|min)\s+", False),
    )
    for bound, operator, exclusive in operators:
        for match in re.finditer(operator + PRICE_AMOUNT, query, re.I):
            if is_non_price_unit_after(match, query) or any(start <= match.start() < end for start, end in spans):
                continue
            add(bound, Decimal(match.group(1).replace(",", "")), exclusive)
            spans.append(match.span())
    for start, end in sorted(spans, reverse=True):
        query = query[:start] + " " + query[end:]
    return condition or None, query


def apply_price_condition(products, condition):
    if not condition:
        return products
    filtered = []
    for product in products:
        try:
            price = Decimal(str(product.get("price", "")))
        except InvalidOperation:
            continue
        if not price.is_finite() or price <= 0:
            continue
        minimum = condition.get("minimum")
        maximum = condition.get("maximum")
        if minimum is not None and (
            price <= minimum if condition.get("minimum_exclusive") else price < minimum
        ):
            continue
        if maximum is not None and (
            price >= maximum if condition.get("maximum_exclusive") else price > maximum
        ):
            continue
        if minimum is not None and maximum is not None:
            reason = f"Priced at ${price:,.2f}, within your ${minimum:,.2f}–${maximum:,.2f} range."
        elif maximum is not None:
            qualifier = "below" if condition.get("maximum_exclusive") else "at or below"
            reason = f"Priced at ${price:,.2f}, {qualifier} your ${maximum:,.2f} limit."
        else:
            qualifier = "above" if condition.get("minimum_exclusive") else "at or above"
            reason = f"Priced at ${price:,.2f}, {qualifier} your ${minimum:,.2f} minimum."
        result = dict(product)
        previous_reason = result.get("match_reason", "")
        result["match_reason"] = " ".join(part for part in (previous_reason, reason) if part)
        filtered.append(result)
    return filtered


class MLUnavailableError(RuntimeError):
    """Required demo model failed; do not claim keyword-only output is ML."""


def rerank_keyword_matches(query, ranked):
    """Blend keyword and semantic relevance for eligible listings."""
    if not ranked or os.getenv("SHOPPIE_ENABLE_SBERT") != "1":
        return ranked

    try:
        vector = (_ml_usage.get() or {}).get("_query_vector")
        options = {"query_embedding": vector} if vector is not None else {}
        scores = semantic_scores(query, [product for _, product in ranked], **options)
        if len(scores) != len(ranked) or not all(math.isfinite(score) for score in scores):
            raise ValueError("Unexpected semantic scores")
        blended = [
            (1 - SEMANTIC_WEIGHT) * keyword
            + SEMANTIC_WEIGHT * min(1.0, max(0.0, semantic))
            for (keyword, _), semantic in zip(ranked, scores, strict=True)
        ]
    except Exception as error:
        if os.getenv("SHOPPIE_REQUIRE_SBERT") == "1":
            raise MLUnavailableError("MiniLM scoring failed. Check the cached model before retrying.") from error
        logger.warning("SBERT unavailable (%s); using keyword ranking.", type(error).__name__)
        return ranked

    order = sorted(range(len(ranked)), key=blended.__getitem__, reverse=True)
    if _ml_usage.get() is not None:
        _ml_usage.get()["sbert_used"] = True
    return [(ranked[index][0], {**ranked[index][1], "_sbert_ranked": True,
             "semantic_score": float(scores[index]), "keyword_score": ranked[index][0],
             "relevance_score": blended[index]}) for index in order]


def condition_priority(product):
    return {"new": 0, None: 1}.get(listing_condition(product), 2)


def retailer_scope(state):
    return {
        source for phrase in state["requirements"].get("retailer", [])
        for label, source in RETAILERS.items() if re.search(rf"\b{label}\b", phrase, re.I)
    }


def impossible_bounds(bounds):
    lower, upper = bounds.get("minimum"), bounds.get("maximum")
    return lower is not None and upper is not None and (
        lower > upper or lower == upper and (bounds.get("minimum_exclusive") or bounds.get("maximum_exclusive"))
    )


def state_checks(state):
    fields = state["requirements"]
    price, _ = parse_price_condition(" ".join(
        value for name in ("minimum price", "maximum price", "budget range") for value in fields.get(name, [])
    ))
    memory = [parse_memory_condition(value)[0] for value in fields.get("RAM", [])]
    return price or {}, [value for value in memory if value]


def check_conflicts(state):
    fields = state["requirements"]
    price, memory = state_checks(state)
    if impossible_bounds(price):
        raise ValueError("The minimum and maximum prices leave no possible price. Change or remove one limit.")
    if len(retailer_scope(state)) > 1:
        raise ValueError("The retailer restrictions conflict. Choose one retailer or remove the restriction.")
    if len({condition_value(text) for text in fields.get("condition", [])}) > 1:
        raise ValueError("The requested conditions conflict. Choose one condition or remove the restriction.")
    if len({value.casefold() for value in fields.get("brand", [])}) > 1:
        raise ValueError("The brand requirements conflict. Choose one brand or replace the previous brand.")
    for lower in memory:
        for upper in memory:
            if impossible_bounds({**lower, **{key: value for key, value in upper.items() if key.startswith("maximum")}}):
                raise ValueError("The memory requirements conflict. Change or remove one RAM requirement.")
    if len({value.casefold() for value in fields.get('material', [])}) > 1:
        raise ValueError('The material requirements conflict. Change or remove one material requirement.')
    for field in ("screen size", "refresh rate", "storage", "piece count", "capacity", "pack size"):
        rules = (
            numeric_rules(fields, field) if field in {'piece count', 'capacity', 'pack size'} else
            [(storage_amount(rule), storage_comparison(rule)) for rule in fields.get(field, [])]
            if field == "storage" else
            [(amount, operator) for _, amount, operator in parse_requirements(" ".join(fields.get(field, [])))["specs"]]
        )
        if field in {'piece count', 'capacity', 'pack size'} and any(
                amount <= 0 or field != 'capacity' and amount != amount.to_integral_value()
                for amount, _ in rules):
            raise ValueError(f'The {field} must be a positive ' + ('quantity.' if field == 'capacity' else 'whole number.'))
        minimums = [amount for amount, operator in rules if
                    operator == "exactly" or operator in {"at least", "over", "above"} or operator.startswith("minimum")]
        maximums = [amount for amount, operator in rules if operator in {"exactly", "at most", "up to", "under", "below"}]
        if minimums and maximums:
            low, high = max(minimums), min(maximums)
            if low > high or low == high and any(not value_matches(low, amount, operator) for amount, operator in rules):
                raise ValueError(f"The {field} requirements conflict. Change or remove one requirement.")


STORAGE_AMOUNT = r"(\d+(?:\.\d+)?)\s*(gb|tb)"
STORAGE_FIELD = r"(?:storage|ssd|hdd)"


def storage_amount(text):
    match = re.search(rf"\b{STORAGE_AMOUNT}\b", text, re.I)
    if match:
        return Decimal(match[1]) * (1000 if match[2].lower() == "tb" else 1)
    return None


def storage_comparison(rule):
    qualifier = re.search(r"\b(?:at least|at most|up to|under|over|below|above|exactly|minimum(?: of)?|maximum(?: of)?)\b", rule, re.I)
    comparison = qualifier[0].casefold() if qualifier else "exactly"
    return "at most" if comparison.startswith("maximum") else comparison


def matches_storage(product, rules):
    if not rules:
        return True
    title, description = (str(product.get(field) or "") for field in ("title", "description"))
    pattern = rf"\b(?:{STORAGE_AMOUNT}\s+(?:of\s+)?{STORAGE_FIELD}|{STORAGE_FIELD}\s*[:=]\s*{STORAGE_AMOUNT})\b"
    amounts = {storage_amount(match[0]) for text in (title, description) for match in re.finditer(pattern, text, re.I)}
    if len(amounts) != 1:
        return False
    amount = amounts.pop()
    return all(value_matches(amount, storage_amount(rule), storage_comparison(rule)) for rule in rules)


def meets_search_state(state, product, checks=None):
    fields = state["requirements"]
    if not matches_attributes(product, fields):
        return False
    title = str(product.get("title") or "")
    title_tokens = set(normalize_tokens(title))
    if title_tokens & {"iphone", "macbook", "ipad"}:
        title_tokens.add("apple")
    brands = fields.get("brand", [])
    if any(brand.casefold() not in title_tokens for brand in brands):
        return False
    if fields.get("retailer") and product.get("source") not in retailer_scope(state):
        return False
    if any(listing_condition(product) != condition_value(text) for text in fields.get("condition", [])):
        return False
    price, memory = checks if checks is not None else state_checks(state)
    if (not apply_price_condition([product], price) or any(not apply_memory_condition([product], rule) for rule in memory)
            or not matches_storage(product, fields.get("storage", []))):
        return False
    query = state["product"]
    identity = " ".join([query, *fields.get("model", []), *fields.get("screen size", []), *fields.get("refresh rate", [])])
    if not apply_identity_requirements(identity, [product]):
        return False
    anchors = set(normalize_tokens(query)) & {"macbook", "iphone", "lego", "ceramic", "pokemon"}
    if not anchors <= title_tokens:
        return False
    if state["category"] in {"laptop_accessories", "phone_accessories", "monitor_accessories"}:
        accessory_types = (
            {"backpack", "backpacks", "bag", "bags"},
            {"case", "cases", "cover", "covers"},
            {"charger", "chargers"}, {"sleeve", "sleeves"},
            {"stand", "stands", "arm", "arms", "mount", "mounts"},
            {"dock", "docks"}, {"adapter", "adapters"}, {"protector", "protectors"},
        )
        query_tokens = set(normalize_tokens(query))
        if any(group & query_tokens and not group & title_tokens for group in accessory_types):
            return False
    phone_model = re.search(r"\biphone\s+\d{1,2}(?:\s+(?:pro max|pro|plus|mini))?\b", query, re.I)
    if phone_model:
        listed_model = re.search(phone_model.re.pattern, title, re.I)
        if not listed_model or listed_model[0].casefold() != phone_model[0].casefold():
            return False
    if query and not product_type(query):
        tokens = set(normalize_tokens(query))
        matched = sum(any(token_similarity(wanted, actual) >= 0.88 for actual in title_tokens) for wanted in tokens)
        if tokens and matched < min(2, len(tokens)):
            return False
    return True


def search_products(query, catalog=None, allow_model=True, state=None):
    original_query = query
    if state:
        requirements = state["requirements"]
        advisory = " ".join(requirements.get("details", []))
        query = " ".join(filter(None, [state["product"], advisory, *requirements.get("ranking", [])]))
    candidate_scope = catalog is not None
    cheap_preference, query = parse_cheap_preference(query)
    memory_condition, remaining_query = parse_memory_condition(query)
    price_condition, text_query = parse_price_condition(remaining_query)
    database = load_database_config()
    if catalog is None:
        catalog = load_catalog(database)
    if state:
        checks = state_checks(state)
        catalog = [product for product in catalog if meets_search_state(state, product, checks)]
    identity_query = state["product"] if state else original_query
    intent = parse_requirements(identity_query)
    query_tokens = normalize_tokens(text_query)
    if intent["product_type"] and query_tokens and query_tokens[0] in SEARCH_BRANDS:
        # A category-only match cannot satisfy a named manufacturer.
        brand = query_tokens[0]
        catalog = [product for product in catalog if brand in normalize_tokens(product.get("title"))]
    if not catalog:
        return []
    category_catalog = apply_identity_requirements(identity_query, filter_by_category(identity_query if state else text_query, catalog))
    if not category_catalog and (intent["product_type"] or intent["specs"] or re.search(r"\bm[1-9]\d?\b|\bmacbook\s+(?:air|pro)\b", original_query, re.I)):
        # The loaded candidates/catalog contain no evidence for the explicit
        # identity. Asking a model for synonyms cannot establish that identity.
        return []
    matching_memory_products = apply_memory_condition(category_catalog, memory_condition)
    if memory_condition and not matching_memory_products:
        return []
    ranked = []
    for catalog_product in matching_memory_products:
        product = dict(catalog_product)
        cached_reason = product.pop("match_reason", "")
        memory_reason = cached_reason if memory_condition else ""
        if price_condition:
            price_matches = apply_price_condition([product], price_condition)
            if not price_matches:
                continue
            product = price_matches[0]
            price_reason = product.pop("match_reason", "")
        else:
            price_reason = ""
        score, reason = fuzzy_match(text_query, product)
        if score >= 0.18:
            product["condition"] = listing_condition(product)
            product["match_reason"] = " ".join(
                part for part in (reason, memory_reason, price_reason) if part
            )
            ranked.append((score, product))

    ranked.sort(key=lambda item: (-item[0], float(item[1]["price"])))
    if ranked:
        if cheap_preference:
            return select_cheap_products([product for _, product in ranked])
        if candidate_scope and allow_model and _ml_usage.get() is None:
            ranked = rerank_keyword_matches(original_query, ranked)
        ranked.sort(key=lambda item: condition_priority(item[1]))
        return [product for _, product in ranked]

    if (price_condition or memory_condition or cheap_preference or state and state["requirements"]) and not query_tokens:
        products = [dict(product) for product in apply_identity_requirements(original_query, catalog)]
        if not memory_condition:
            for product in products:
                product.pop("match_reason", None)
        products = apply_memory_condition(products, memory_condition)
        products = apply_price_condition(products, price_condition)
        if cheap_preference:
            products = select_cheap_products(products)
        products.sort(key=lambda product: (0 if cheap_preference else condition_priority(product), float(product["price"])))
        return products

    # Keep the local model available as a slower fallback for conceptual searches
    # that have no useful token overlap with the catalog.
    if not allow_model:
        return []
    products = search_with_model_terms(
        text_query or query, database, price_condition, memory_condition, cheap_preference,
        candidate_products=category_catalog if state else catalog if candidate_scope else None,
        original_query=identity_query,
    )
    if not cheap_preference:
        products.sort(key=condition_priority)
    return products


def search_with_model_terms(
    query, database, price_condition=None, memory_condition=None, cheap_preference=False,
    candidate_products=None, original_query=None,
):
    terms = interpret_query(query)
    if candidate_products is not None:
        # Keep model-expanded searches inside THIS request's candidate set.
        # Model terms cannot introduce unseen URLs or different catalog records.
        products = []
        for candidate in candidate_products:
            if any(fuzzy_match(term, candidate)[0] >= 0.5 for term in terms):
                product = dict(candidate)
                _, reason = fuzzy_match(query, product)
                product["match_reason"] = reason or f'Suggested as a related result for “{query}”.'
                products.append(product)
        products = apply_identity_requirements(original_query or query, filter_by_category(query, products, candidate_products))
        products = apply_memory_condition(products, memory_condition)
        products = apply_price_condition(products, price_condition)
        if cheap_preference:
            products = select_cheap_products(products)
        return products
    filters = []
    for term in terms:
        pattern = f"*{term}*"
        filters.extend(
            [
                f"title.ilike.{pattern}",
                f"description.ilike.{pattern}",
                f"category.ilike.{pattern}",
            ]
        )
    result = requests.get(
        f"{database.url}/rest/v1/products",
        headers={
            "apikey": database.secret_key,
            "Authorization": f"Bearer {database.secret_key}",
        },
        params={
            "select": "id,title,description,image_url,price,currency,product_url,source,category,scraped_at",
            "or": f"({','.join(filters)})",
            "order": "price.asc",
            "limit": str(MODEL_LOOKUP_LIMIT),
        },
        timeout=20,
    )
    result.raise_for_status()
    products = apply_identity_requirements(
        original_query or query, filter_by_category(query, result.json(), load_catalog(database))
    )
    for product in products:
        _, reason = fuzzy_match(query, product)
        product["match_reason"] = reason or f'Suggested as a related result for “{query}”.'
    products = apply_memory_condition(products, memory_condition)
    products = apply_price_condition(products, price_condition)
    if cheap_preference:
        products = select_cheap_products(products)
    return products


def load_saved_candidates(database, candidates):
    """Read back only URLs successfully saved by this live request."""
    urls = {product["product_url"] for product in candidates}
    if not urls:
        return []
    result = requests.get(
        f"{database.url}/rest/v1/products",
        headers={"apikey": database.secret_key, "Authorization": f"Bearer {database.secret_key}"},
        params={
            "select": "id,title,description,image_url,price,currency,product_url,source,category,scraped_at",
            "product_url": "in.(" + ",".join(json.dumps(url) for url in sorted(urls)) + ")",
        },
        timeout=20,
    )
    result.raise_for_status()
    return [product for product in result.json() if product.get("product_url") in urls]


def merge_search_records(fresh, stored):
    """Prefer confirmed fresh rows and collapse only equivalent listing URLs."""
    products = []
    seen = {}
    for product in [*fresh, *stored]:
        url = product["product_url"]
        try:
            identity = offer_identity(url)
        except ValueError:
            identity = (product.get("source"), url)
        condition = listing_condition(product)
        for index in seen.get(identity, []):
            current = products[index]
            prior_condition = listing_condition(current)
            if current.get("seller_id") and product.get("seller_id") and current["seller_id"] != product["seller_id"]:
                continue
            if condition and prior_condition and prior_condition != condition:
                if url == current["product_url"]:
                    break
                continue
            missing = {field: product[field] for field in ("description", "image_url")
                       if not str(current.get(field) or "").strip() and str(product.get(field) or "").strip()}
            if missing:
                products[index] = {**current, **missing}
            break
        else:
            seen.setdefault(identity, []).append(len(products))
            products.append(product)
    return products


def result_counts(products, fresh):
    fresh_urls = {product["product_url"] for product in fresh}
    live_count = sum(product["product_url"] in fresh_urls for product in products)
    catalog_count = len(products) - live_count
    return {
        "matched": len(products),
        "live_matches": live_count,
        "catalog_matches": catalog_count,
        "result_source": "hybrid" if live_count and catalog_count else "live" if live_count else "catalog",
    }


def price_freshness(products, fresh=(), verified=()):
    """Request provenance, not a guess based on a recent database timestamp.

    Return copies so live/verified flags never leak into the shared catalog.
    scraped_at remains the observation time; no new timestamp is invented.
    """
    live_urls = {row['product_url'] for row in fresh}
    verified_urls = {row['product_url'] for row in verified}
    return [{**row, 'price_freshness': 'live' if row['product_url'] in live_urls else
             'verified' if row['product_url'] in verified_urls else 'stored'} for row in products]


def verified_key(state):
    return json.dumps(state, sort_keys=True)


def reuse_verified(previous, state):
    if previous is None or previous["product"] != state["product"]:
        return []
    ignored = {"minimum price", "maximum price", "budget range"}
    if ({k: v for k, v in state["requirements"].items() if k not in ignored}
            != {k: v for k, v in previous["requirements"].items() if k not in ignored}):
        return []
    old, _ = state_checks(previous)
    new, _ = state_checks(state)
    for key, exclusive, direction in (("minimum", "minimum_exclusive", 1), ("maximum", "maximum_exclusive", -1)):
        if key in old and (key not in new or direction * (new[key] - old[key]) < 0 or
                           new[key] == old[key] and old.get(exclusive) and not new.get(exclusive)):
            return []
    if new == old:
        return []
    with _verified_lock:
        expires, rows = _verified_cache.get(verified_key(previous), (0, []))
    if expires <= time.monotonic():
        return []
    matches = [row for row in rows if meets_search_state(state, row)]
    sources = retailer_scope(state) or {"bestbuy.com", "walmart.com"}
    return matches if all(sum(row["source"] == source for row in matches) >= 2 for source in sources) else []


def _with_search_ml(query, search, state=None):
    """Track successful ML use independently for each request/thread."""
    usage = {
        "sbert_enabled": os.getenv("SHOPPIE_ENABLE_SBERT") == "1",
        "sbert_used": False,
        "query_encoded": False,
        "ollama_enabled": os.getenv("SHOPPIE_ENABLE_OLLAMA", "1") != "0",
        "ollama_used": False,
    }
    token = _ml_usage.set(usage)
    try:
        if os.getenv("SHOPPIE_REQUIRE_SBERT") == "1" and not usage["sbert_enabled"]:
            raise MLUnavailableError("The demo requires MiniLM. Enable SHOPPIE_ENABLE_SBERT.")
        if usage["sbert_enabled"]:
            try:
                vector = embed_query(query)
                if not len(vector) or not all(math.isfinite(float(x)) for x in vector):
                    raise ValueError("Invalid query embedding")
                usage["_query_vector"] = vector
                usage["query_encoded"] = True
            except Exception as error:
                if os.getenv("SHOPPIE_REQUIRE_SBERT") == "1":
                    raise MLUnavailableError("MiniLM query encoding failed. Check the cached model.") from error
                logger.warning("MiniLM query encoding unavailable (%s)", type(error).__name__)
        response = search()
        products = response.get("products", [])
        if products and usage["query_encoded"]:
            ranked = [(fuzzy_match(query, product)[0], product) for product in products]
            ranked = rerank_keyword_matches(query, ranked)
            products = [product for _, product in ranked]
            if parse_cheap_preference(query)[0] or state and state["requirements"].get("ranking"):
                products.sort(key=lambda product: float(product["price"]))
            else:
                products.sort(key=condition_priority)
            for product in products:
                product.pop("_sbert_ranked", None)
            response["products"] = products
        response["collection"]["ml"] = {key: value for key, value in usage.items() if not key.startswith("_")}
        if products:
            budget = state_checks(state)[0] if state else parse_price_condition(query)[0]
            response["recommendation"] = explain_pick(query, products, budget)
        return response
    finally:
        _ml_usage.reset(token)


def search_response(query, state=None, previous=None):
    return _with_search_ml(query, lambda: _search_response(query, state, previous), state)


def _search_response(query, state=None, previous=None):
    """Collect fresh retailer candidates, save them, then apply existing ranking."""
    if state is not None:
        check_conflicts(state)
    database = load_database_config()
    fields = state["requirements"] if state else {}
    discovery_input = query if state is None else " ".join(filter(None, [
        *fields.get("brand", []), state["product"], *fields.get("details", []),
        *fields.get("model", []), *fields.get("RAM", []), *fields.get("storage", []),
        *fields.get("screen size", []), *fields.get("refresh rate", []),
        *fields.get('piece count', []), *fields.get('capacity', []),
        *fields.get('pack size', []), *fields.get('material', []),
        *(condition_value(value) for value in fields.get("condition", [])),
    ]))
    _, discovery_query = parse_cheap_preference(discovery_input)
    _, discovery_query = parse_price_condition(discovery_query)
    discovery_query = re.sub(
        r"\b(\d+(?:\.\d+)?)\s*(gb|tb)\s*(?:of\s+)?(?:ram|memory)\b",
        r"\1\2", discovery_query, flags=re.I,
    )
    discovery_query = " ".join(
        word for word in discovery_query.split() if word.casefold() not in SEARCH_STOP_WORDS
    ).replace(";", " ").strip() or (query if state is None else state["product"])
    checks = state_checks(state) if state else None
    def matches_requirements(record):
        if state is not None:
            return meets_search_state(state, record, checks)
        products = apply_identity_requirements(query, [record])
        memory, remaining = parse_memory_condition(query)
        price, _ = parse_price_condition(remaining)
        return bool(apply_price_condition(apply_memory_condition(products, memory), price))

    reused = reuse_verified(previous, state) if previous and state else []
    if reused:
        candidates = []
        collection = {"saved": 0, "errors": [], "message": "Reused recently verified retailer listings for this narrower price range."}
    elif discovery_query:
        scope = retailer_scope(state) if state else set()
        if scope and scope.isdisjoint({"bestbuy.com", "walmart.com"}):
            candidates = []
            collection = {"saved": 0, "errors": [], "message": "This retailer is available through stored listings."}
        else:
            options = {"sources": scope} if scope else {}
            candidates, collection = collect_live_products(discovery_query, database, match_record=matches_requirements, **options)
    else:
        candidates = []
        collection = {"saved": 0, "errors": [], "message": "Showing matching stored listings."}
    if collection["saved"]:
        # Another search should not use the five-minute pre-collection snapshot.
        with _catalog_lock:
            _catalog_cache["expires_at"] = 0
    fresh = load_saved_candidates(database, candidates)
    collected_by_url = {row["product_url"]: row for row in candidates}
    fresh = [
        {**row, **{field: collected_by_url[row["product_url"]][field]
                   for field in ("seller_name", "seller_id") if collected_by_url[row["product_url"]].get(field)},
         "condition": listing_condition(collected_by_url[row["product_url"]])}
        for row in fresh if row["product_url"] in collected_by_url
    ]
    if state and fresh and not collection["errors"]:
        with _verified_lock:
            if len(_verified_cache) >= 16:
                _verified_cache.pop(next(iter(_verified_cache)))
            _verified_cache[verified_key(state)] = (time.monotonic() + 90, fresh)
    try:
        stored = load_catalog(database)
    except requests.RequestException:
        if not fresh and not reused:
            raise
        stored = []
        collection["errors"].append("The stored catalog could not be loaded. Only verified live listings were searched.")
    records = merge_search_records([*fresh, *reused], stored)
    options = {"state": state} if state else {}
    try:
        products = search_products(query, catalog=records, **options)
    except (requests.RequestException, ValueError):
        products = search_products(query, catalog=records, allow_model=False, **options)
        collection["errors"].append("Optional AI query expansion was unavailable; only direct matches are shown.")
    collection.update(result_counts(products, fresh))
    if reused:
        reused_urls = {row["product_url"] for row in reused}
        collection["verified_matches"] = sum(row["product_url"] in reused_urls for row in products)
        if collection["verified_matches"]:
            collection["catalog_matches"] -= collection["verified_matches"]
            collection["result_source"] = "verified"
    products = price_freshness(correct_legacy_categories(products), fresh, reused)
    for product in products:
        product["condition"] = listing_condition(product)
    intent = parse_requirements(query)
    collection["requirements"] = {
        "product_type": intent["product_type"],
        "specifications": [
            {"name": name, "value": str(value), "comparison": comparison}
            for name, value, comparison in intent["specs"]
        ],
    }
    if not products and (intent["product_type"] or intent["specs"]):
        collection["message"] = collection.get("message", "") + (
            " No listings could be verified against your product type and requested specifications; unrelated products were excluded."
        )
    recommendation = None
    if products:
        chosen = products[0]
        used_sbert = chosen.get("_sbert_ranked", False)
        cheapest, _ = parse_cheap_preference(query)
        if cheapest:
            reason = "Lowest listed price among the matching products."
        elif chosen["condition"] == "new":
            reason = "The retailer lists this offer as new."
        elif chosen["condition"]:
            reason = f"Top eligible match. The listed condition is {chosen['condition']}."
        elif used_sbert:
            reason = (
                "Top keyword and semantic match among eligible listings in this condition group."
            )
        elif len(products) == 1:
            reason = "This was the only listing returned for your search."
        else:
            reason = chosen.get("match_reason") or "This offer matches your search."
        if fields:
            matched = [item for name in ("brand", "model", "RAM", "storage", "screen size", "refresh rate", "minimum price", "maximum price", "budget range", "retailer", "condition") for item in fields.get(name, [])]
            if matched:
                reason += " Meets your requirements: " + ", ".join(matched) + "."
        recommendation = {"product_url": chosen["product_url"], "reason": reason}
        if all(condition_priority(product) == 2 for product in products):
            collection["message"] = collection.get("message", "") + " Only previously owned, open-box, or reconditioned listings matched."
    for product in products:
        product.pop("_sbert_ranked", None)
    response = {"products": products, "collection": collection, "recommendation": recommendation}
    if state is not None:
        response.update(search_state=state, query=search_text(state))
    return response


def retailer_products_response(query, source, discover):
    return _with_search_ml(query, lambda: _retailer_products_response(query, source, discover))


def _retailer_products_response(query, source, discover):
    """Search bounded live results and all stored matches from this retailer."""
    live_error = None
    try:
        records = discover(query, limit=6)
    except (DiscoveryError, WalmartDiscoveryError, requests.RequestException) as error:
        records = []
        live_error = error
    fresh = validate_retailer_products([
        {**record, "category": product_category(record["title"], record.get("category"))}
        for record in records if record.get("source") == source
    ])
    catalog_error = False
    try:
        stored = [row for row in load_catalog(load_database_config()) if row.get("source") == source]
    except (ConfigurationError, requests.RequestException):
        if not fresh:
            raise
        stored = []
        catalog_error = True
    products = search_products(query, catalog=merge_search_records(fresh, stored), allow_model=False, state=start_search(query))
    if live_error and not products:
        raise live_error
    collection = result_counts(products, fresh)
    if live_error:
        collection["message"] = "Live retailer discovery was unavailable. Showing matching stored listings."
    if catalog_error:
        collection["message"] = "The stored catalog could not be loaded. Only verified live listings were searched."
    products = price_freshness(correct_legacy_categories(products), fresh)
    live_urls = {row["product_url"] for row in fresh}
    discounts = verified_discounts(row for row in products if row["product_url"] in live_urls)
    return {"products": products, "collection": collection, "discounts": discounts}


def walmart_products_response(query):
    return retailer_products_response(query, "walmart.com", discover_walmart_products)


def bestbuy_products_response(query):
    return retailer_products_response(query, "bestbuy.com", discover_bestbuy_products)


class SearchHandler(BaseHTTPRequestHandler):
    def send_json(self, status, payload):
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def do_POST(self):
        if self.path not in {
            "/api/search",
            "/api/bestbuy-search",
            "/api/walmart-search",
        }:
            self.send_json(404, {"error": "Not found."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_BODY_BYTES:
                self.send_json(400, {"error": "Search query is empty or too long."})
                return
            payload = json.loads(self.rfile.read(length))
            if self.path == "/api/search" and isinstance(payload, dict) and "refinement" in payload:
                try:
                    detail = payload["refinement"]
                    if not isinstance(detail, str) or not detail.strip() or len(detail) > 300:
                        raise ValueError("Enter a refinement under 300 characters.")
                    prior = payload.get("search_state")
                    if prior is None and isinstance(payload.get("previous_query"), str) and len(payload["previous_query"]) <= 300:
                        base, *history = payload["previous_query"].split(";")
                        prior = start_search(base)
                        for previous_detail in history:
                            prior, _ = refine_search(prior, "also " + previous_detail.strip())
                    prior = validate_state(prior)
                    state, narrowing = refine_search(prior, detail)
                    state = validate_state(state)
                    check_conflicts(state)
                except ValueError as error:
                    self.send_json(400, {"error": str(error)})
                    return
                self.send_json(200, search_response(search_text(state), state, prior if narrowing else None))
                return
            query = payload.get("query", "") if isinstance(payload, dict) else ""
            if not isinstance(query, str) or not query.strip() or len(query) > 300:
                self.send_json(400, {"error": "Enter a search query under 300 characters."})
                return
            if self.path == "/api/bestbuy-search":
                self.send_json(200, bestbuy_products_response(query.strip()))
            elif self.path == "/api/walmart-search":
                self.send_json(200, walmart_products_response(query.strip()))
            else:
                if ";" in query:
                    self.send_json(200, search_response(query.strip()))
                    return
                state = start_search(query.strip())
                try:
                    check_conflicts(state)
                except ValueError as error:
                    self.send_json(400, {"error": str(error)})
                    return
                self.send_json(200, search_response(search_text(state), state))
        except MLUnavailableError as error:
            self.send_json(503, {"error": str(error)})
        except ConfigurationError as error:
            self.send_json(503, {"error": str(error)})
        except requests.ConnectionError as error:
            if "11434" in str(error):
                message = "Ollama is not running locally. Start Ollama and try again."
            else:
                message = "Could not connect to Ollama or Supabase. Check that both are available."
            self.send_json(503, {"error": message})
        except requests.Timeout:
            self.send_json(504, {"error": "Search timed out. Try again in a moment."})
        except requests.HTTPError as error:
            response_url = error.response.url if error.response is not None else ""
            if "11434" in response_url:
                message = f"Ollama could not load {MODEL}. Run `ollama pull {MODEL}` and try again."
                status = 503
            elif error.response is not None and error.response.status_code >= 500:
                message = "The local model or Supabase returned an error. Check the local services."
                status = 502
            else:
                message = "Supabase rejected the search request. Check its table access and credentials."
                status = 502
            self.send_json(status, {"error": message})
        except (DiscoveryError, WalmartDiscoveryError) as error:
            self.send_json(502, {"error": str(error)})
        except (json.JSONDecodeError, ValueError):
            self.send_json(502, {"error": "The local model returned an invalid response. Try again."})
        except Exception:
            self.send_json(500, {"error": "Local search failed. Check the API terminal for details."})

    def do_GET(self):
        target = urlsplit(self.path)
        if target.path == "/api/health":
            # Liveness only: no retailer calls, database queries or credentials.
            self.send_json(200, {"status": "ok"})
            return
        if not target.path.startswith("/api/"):
            serve_frontend(self, target.path)
            return
        if target.path != "/api/deals":
            self.send_json(404, {"error": "Not found."})
            return
        category, = parse_qs(target.query).get("category", ["all"])[:1]
        if category not in {"all", *GROUPS, *(child for _, children in GROUPS.values() for child in children)}:
            self.send_json(400, {"error": "Choose a Discover category from the list."})
            return
        try:
            database = load_database_config()
            catalog = correct_legacy_categories(merge_search_records([], load_catalog(database)))
            eligible = catalog if category == "all" else [
                row for row in catalog if category in category_path(row["category"])
            ]
            self.send_json(
                200,
                {
                    "collections": deal_collections(eligible),
                    "categories": category_navigation(catalog),
                    "discovery_errors": [],
                },
            )
        except ConfigurationError as error:
            self.send_json(503, {"error": str(error)})
        except requests.ConnectionError:
            self.send_json(503, {"error": "Could not connect to Supabase. Check its availability."})
        except requests.Timeout:
            self.send_json(504, {"error": "Loading homepage products timed out. Try again in a moment."})
        except requests.HTTPError:
            self.send_json(502, {"error": "Supabase rejected the homepage product request. Check its table access and credentials."})
        except requests.RequestException:
            self.send_json(502, {"error": "The homepage product request failed. Check the local API and Supabase connection."})

    def log_message(self, format, *args):
        print(f"[local-search] {format % args}")


if __name__ == "__main__":
    if os.getenv("SHOPPIE_REQUIRE_SBERT") == "1":
        try:
            if os.getenv("SHOPPIE_ENABLE_SBERT") != "1":
                raise ValueError("MiniLM disabled")
            embed_query("MiniLM startup verification")
        except Exception:
            raise SystemExit("Required MiniLM model failed startup verification. Check cached weights and dependencies.") from None
    try:
        load_database_config()
    except ConfigurationError as error:
        raise SystemExit(str(error)) from None
    if os.getenv("SHOPPIE_STATIC_DIR") and not os.path.isfile(os.path.join(os.environ["SHOPPIE_STATIC_DIR"], "index.html")):
        raise SystemExit("Built frontend missing. Build the image/frontend before starting the demo.")
    try:
        server = ThreadingHTTPServer((HOST, PORT), SearchHandler)
    except OSError as error:
        raise SystemExit(f"Cannot bind Shoppie to {HOST}:{PORT}: {error.strerror}. Stop the existing server or select another port.") from None
    with server:
        print(f"Shoppie listening at http://{HOST}:{PORT}")
        print("SBERT ranking: " + ("enabled (cached model)" if os.getenv("SHOPPIE_ENABLE_SBERT") == "1" else "disabled"))
        print(f"Optional Ollama: {MODEL}" if os.getenv("SHOPPIE_ENABLE_OLLAMA", "1") != "0" else "Optional Ollama: disabled")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nShoppie stopped.")
