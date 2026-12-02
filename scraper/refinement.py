"""Convert one shopping turn into active requirements."""
import re

from scraper.search_intent import product_type
from scraper.product_attributes import ATTRIBUTE_PATTERNS, NON_PRICE_UNITS

BRANDS = "acer|apple|asus|bose|canon|cuisinart|dell|dyson|epson|hp|lenovo|lg|nike|ninja|philips|samsung|sony|thinkpad"
RETAILERS = {"best buy": "bestbuy.com", "walmart": "walmart.com", "amazon": "amazon.com", "target": "target.com"}
CONDITIONS = {
    "refurbished": r"refurb(?:ished)?|renewed|reconditioned",
    "restored": r"restored",
    "used": r"pre[- ]?owned|second[- ]?hand|used",
    "open box": r"open[- ]?box",
    "new": r"brand[- ]new|new",
}
CONDITION_WORDS = "|".join(CONDITIONS.values())
AMOUNT = rf"\$?\s*\d[\d,]*(?:\.\d{{1,2}})?(?![\d.,])(?:\s*(?:usd|dollars?)\b)?(?!\s*[- ]?\s*(?:{NON_PRICE_UNITS})\b)"
LOW = r"(?:over|above|more than|greater than|at least|minimum(?: of)?|min)"
HIGH = r"(?:under|below|less than|cheaper than|at most|up to|maximum(?: of)?|max|no more than|not more than)"
QUALIFIER = r"(?:at least|at most|up to|under|over|below|above|exactly|minimum(?: of)?|maximum(?: of)?)"
FIELDS = {
    **ATTRIBUTE_PATTERNS,
    "budget range": rf"\bbetween\s+{AMOUNT}\s+(?:and|to)\s+{AMOUNT}",
    "minimum price": rf"\b{LOW}\s+{AMOUNT}",
    "maximum price": rf"\b{HIGH}\s+{AMOUNT}|\bbudget\s*(?:is|to|of|:|=)?\s*{AMOUNT}",
    "RAM": rf"\b(?:{QUALIFIER}\s+)?\d+(?:\.\d+)?\s*(?:gb|gib|gigabytes?)\s*(?:of\s+)?(?:(?:unified|system|shared)\s+)?(?:ram|memory)\b|\b(?:ram|memory)\s*(?:of|:|=)?\s*(?:{QUALIFIER}\s+)?\d+(?:\.\d+)?\s*(?:gb|gib|gigabytes?)\b",
    "storage": rf"\b(?:{QUALIFIER}\s+)?\d+(?:\.\d+)?\s*(?:gb|tb)\s+(?:of\s+)?(?:storage|ssd|hdd)\b|\b(?:storage|ssd|hdd)\s*(?:of|:|=)?\s*(?:{QUALIFIER}\s+)?\d+(?:\.\d+)?\s*(?:gb|tb)\b",
    "screen size": rf'\b(?:{QUALIFIER}\s+)?\d+(?:\.\d+)?\s*[- ]?\s*(?:inches?\b|["″])',
    "refresh rate": rf"\b(?:{QUALIFIER}\s+)?\d+(?:\.\d+)?\s*hz\b",
    "condition": rf"\bonly\s+(?:{CONDITION_WORDS})\b|\b(?:{CONDITION_WORDS})\s+only\b|^(?:{CONDITION_WORDS})(?=\s+(?:macbooks?|iphones?|laptops?|phones?|headphones?)\b)",
    "retailer": rf"\b(?:only\s+(?:from\s+|at\s+)?|from\s+|at\s+)(?:{'|'.join(RETAILERS)})\b|\b(?:{'|'.join(RETAILERS)})\s+only\b",
    "ranking": r"\b(?:cheap(?:est)?|inexpensive|affordable|budget-friendly|low[- ]cost|low[- ]priced|lowest price|price low to high)\b",
    "model": r"\bM[1-9]\d?(?:\s+(?:pro|max|ultra))?\b",
}
REMOVE_FIELDS = {
    "budget": ("minimum price", "maximum price", "budget range"),
    "price": ("minimum price", "maximum price", "budget range"),
    "price limit": ("minimum price", "maximum price", "budget range"),
    **{name.casefold(): (name,) for name in (*FIELDS, "brand", "details")},
}
RESET = r"^(?:(?:please|explicitly)\s+)?(?:start\s+(?:a\s+)?new search|new search|search instead|search for .+ instead)(?:\s+(?:for|with)\s+|[: ]+)?"
REPLACE = r"^(?:(?:actually|instead|now)[ ,]+|make it\s+|(?:change|set|update|replace|switch)\s+(?:the |my )?(?:brand|model|condition|retailer|ram|memory|storage|budget|price limit|price)\s+(?:to|with|at)\s+)"


def condition_value(text):
    for value, pattern in CONDITIONS.items():
        if re.search(rf"\b(?:{pattern})\b", text, re.I):
            return value
    return None


def listing_condition(product):
    structured = str(product.get("condition") or "").casefold().strip()
    structured = re.sub(r"^.*[/#]", "", structured)
    schema_conditions = {"newcondition": "new", "refurbishedcondition": "refurbished", "usedcondition": "used"}
    if structured in schema_conditions:
        return schema_conditions[structured]
    if structured in CONDITIONS:
        return structured
    for value, pattern in CONDITIONS.items():
        if re.fullmatch(pattern, structured, re.I):
            return value
    title = str(product.get("title") or "")
    for value, pattern in CONDITIONS.items():
        if value == "new":
            pattern = r"brand[- ]new|factory sealed"
        if re.search(rf"\b(?:{pattern})\b", title, re.I):
            return value
    if re.search(r"(?:\(\s*new\s*\)|\[\s*new\s*\]|[-–]\s*new)\s*$", title, re.I):
        return "new"
    description = str(product.get("description") or "")
    label = re.search(r"(?:^|[\n;])\s*(?:item )?condition\s*:\s*([^\n;.]+)", description, re.I)
    return condition_value(label[1]) if label else None


def _parse_turn(text, follow_up=False):
    fields = {}
    for name, pattern in FIELDS.items():
        if name == "model" and not (follow_up or re.search(r"\b(?:macbook|mac mini|mac studio|ipad)\b", text, re.I)):
            continue
        matches = list(re.finditer(pattern, text, re.I))
        if matches:
            values = [match[0].strip() for match in matches]
            if name == "maximum price":
                values = [re.sub(r"^budget\s*(?:is|to|of|:|=)?\s*", "up to ", value, flags=re.I) for value in values]
                values = [re.sub(r"^(?:no|not) more than ", "up to ", value, flags=re.I) for value in values]
            if name in {"minimum price", "maximum price"}:
                values = [re.sub(r"^(minimum|maximum) of ", r"\1 ", value, flags=re.I) for value in values]
            if name == "condition":
                values = [f"{condition_value(value)} only" for value in values]
            fields[name] = values
            text = re.sub(pattern, " ", text, flags=re.I)
    brand = re.match(rf"^\s*({BRANDS})\b", text, re.I)
    if brand:
        fields["brand"] = [brand[1]]
        text = text[brand.end():]
    text = " ".join(text.split()).strip(" ,;.")
    if fields:
        text = re.sub(r"\s+(?:and|with|for|that has|please)\s*$", "", text, flags=re.I)
    if follow_up and re.fullmatch(rf"(?:{CONDITION_WORDS})", text, re.I):
        fields["condition"] = [f"{text} only"]
        text = ""
    if follow_up and text.casefold() in RETAILERS:
        fields["retailer"] = [f"only {text}"]
        text = ""
    return text, fields


def start_search(query):
    product, requirements = _parse_turn(query)
    return {"product": product, "category": product_type(product), "requirements": requirements}


def refine_search(state, detail):
    detail = detail.strip()
    if re.match(r"^search for .+ instead[.!]?$", detail, re.I):
        return start_search(re.sub(r"^search for | instead[.!]?$", "", detail, flags=re.I)), False
    reset = re.match(RESET, detail, re.I)
    if reset and detail[reset.end():].strip():
        return start_search(detail[reset.end():]), False

    requirements = dict(state["requirements"])
    removal = re.fullmatch(r"(?:remove|clear|drop|forget|reset|no|any)\s+(?:(?:the|my|any)\s+)?(.+?)[.!]?", detail, re.I)
    if removal and removal[1].casefold() in REMOVE_FIELDS:
        for field in REMOVE_FIELDS[removal[1].casefold()]:
            requirements.pop(field, None)
        return {**state, "requirements": requirements}, False

    additive = re.match(r"^(?:also|add|additionally|and)\b\s*", detail, re.I)
    phrase = detail[additive.end():] if additive else re.sub(REPLACE, "", detail, flags=re.I)
    if re.match(r"^(?:change|set|update|replace)\s+(?:the |my )?(?:budget|price limit|price)\s+(?:to|at|with)\s+", detail, re.I):
        if re.fullmatch(AMOUNT, phrase, re.I):
            phrase = "up to " + phrase
    text, updates = _parse_turn(phrase, follow_up=True)
    if text.casefold() in {"and", "with", "please", "and also", "but", "only", "instead"}:
        text = ""
    if text:
        updates["details"] = [text]
    if not additive and "budget range" in updates:
        requirements.pop("minimum price", None)
        requirements.pop("maximum price", None)
    if not additive and "budget range" in requirements and updates.keys() & {"minimum price", "maximum price"}:
        bounds = requirements.pop("budget range")[0]
        match = re.fullmatch(rf"between\s+({AMOUNT})\s+(?:and|to)\s+({AMOUNT})", bounds, re.I)
        if match:
            amounts = sorted(match.groups(), key=lambda amount: float(re.sub(r"[^\d.]", "", amount)))
            requirements.update({"minimum price": ["at least " + amounts[0]], "maximum price": ["up to " + amounts[1]]})
    for field, values in updates.items():
        requirements[field] = list(dict.fromkeys([*requirements.get(field, []), *values])) if additive else values
    return {**state, "requirements": requirements}, bool(updates) and (
        set(updates) <= {"minimum price", "maximum price"} or
        all(field not in state["requirements"] or additive for field in updates)
    )


def search_text(state):
    return "; ".join(filter(None, [state["product"], *(value for values in state["requirements"].values() for value in values)]))


def validate_state(state):
    if not isinstance(state, dict) or not isinstance(state.get("product"), str):
        raise ValueError("Search state is invalid. Start a new search.")
    requirements = state.get("requirements")
    if not isinstance(requirements, dict):
        raise ValueError("Search requirements are invalid. Start a new search.")
    valid = {}
    for name, values in requirements.items():
        if name not in {*FIELDS, "brand", "details"} or not isinstance(values, list) or not values:
            raise ValueError("Search requirements are invalid. Start a new search.")
        pattern = FIELDS.get(name, BRANDS if name == "brand" else r".+")
        if not all(isinstance(value, str) and len(value) <= 300 and re.fullmatch(pattern, value, re.I) for value in values):
            raise ValueError("Search requirements are invalid. Start a new search.")
        valid[name] = values
    result = {"product": state["product"], "category": product_type(state["product"]), "requirements": valid}
    if len(search_text(result)) > 1200 or ";" in state["product"]:
        raise ValueError("Search requirements are too long or invalid. Start a new search.")
    return result
