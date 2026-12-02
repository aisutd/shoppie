"""Concise, factual context for a ranked pick; not an LLM rationalization.

Similarity explains textual fit only. Price/spec observations describe the
selected offer and alternatives, not causal explanations of embedding weights.
"""
import math
import re
from decimal import Decimal, InvalidOperation

from scraper.refinement import listing_condition
from scraper.search_intent import listing_type, spec_values, product_type
from scraper.product_attributes import values as attribute_values


def price(product):
    if isinstance(product.get('price'), bool):
        return None
    try:
        value = Decimal(str(product.get('price')))
        return value if value.is_finite() and value > 0 else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def single_spec(product, name):
    values = spec_values(product, name)
    return next(iter(values)) if len(values) == 1 else None


def _unique(pattern, text):
    """Only describe an attribute if the title gives one unambiguous value."""
    values = {match.group(1).strip().lower() for match in re.finditer(pattern, text, re.I)}
    return next(iter(values)) if len(values) == 1 else None


def listing_facts(query, product):
    """Use title evidence, not benefits inferred from a brand or an embedding.

    New categories can add a small extractor here without changing ML ranking.
    Missing facts are deliberately omitted; promotional description prose is
    not evidence that an item has a particular specification.
    """
    title = str(product.get('title') or '')
    category = listing_type(product) or product_type(query)
    facts = []
    if category in {'monitors', 'laptops', 'phones', 'tablets', 'televisions'}:
        size = single_spec(product, 'screen_inches')
        hz = single_spec(product, 'refresh_hz')
        if size is not None:
            facts.append(f'a {size.normalize():f}-inch display')
        if hz is not None:
            facts.append(f'a {hz.normalize():f}Hz refresh rate')
    if category in {'laptops', 'phones', 'tablets', 'desktops', 'storage'}:
        ram = _unique(r'\b(\d+)\s*GB\s+(?:unified\s+)?(?:RAM|memory)\b', title)
        storage = _unique(r'\b(\d+(?:\.\d+)?\s*(?:GB|TB)\s+(?:SSD|HDD|storage))\b', title)
        hardware = []
        if ram is not None:
            hardware.append(f'{ram} GB RAM')
        if storage is not None:
            hardware.append(re.sub(r'\s*(GB|TB)\s+', r' \1 ', storage, flags=re.I).upper().replace('STORAGE', 'storage'))
        elif category in {'phones', 'tablets', 'storage'}:
            # A bare "128GB" does not establish RAM versus storage. Describe
            # the labeled configuration rather than inventing that distinction.
            capacity = _unique(r'\b(\d+(?:\.\d+)?\s*(?:GB|TB))\b', title)
            if capacity is not None and ram is None:
                hardware.append('a ' + re.sub(r'\s*(GB|TB)$', r' \1', capacity, flags=re.I).upper() + ' configuration')
        if hardware:
            facts = hardware  # Keep device explanations short and specific.
    if category == 'building_sets':
        pieces = attribute_values(product, 'piece count')
        if len(pieces) == 1 and next(iter(pieces)) > 0:
            facts.append(f'{next(iter(pieces)):,.0f} pieces')
    if category == 'mugs':
        capacity = _unique(r'\b(\d+(?:\.\d+)?\s*[- ]?\s*(?:fl\.?\s*oz|oz|ml|liters?))\b', title)
        if capacity is not None and len(attribute_values(product, 'capacity')) == 1:
            facts.append('a ' + re.sub(r'(?<=\d)\s*[- ]?\s*(?=[a-z])', ' ', capacity) + ' capacity')
        material = attribute_values(product, 'material')
        if len(material) == 1:
            facts.append(next(iter(material)) + ' construction')
    packs = attribute_values(product, 'pack size')
    if len(packs) == 1:
        pack = int(next(iter(packs)))
        if pack > 1:
            facts.append(f'a pack of {pack}')
    return facts[:3]


def explain_pick(query, products, budget=None):
    if not products:
        return None
    chosen = products[0]
    current = price(chosen)
    peers = [p for p in products[1:] if p.get('product_url') != chosen.get('product_url')]
    if not peers:
        lead = 'The only eligible listing we found.'
    else:
        scored = [p for p in products if isinstance(p.get('relevance_score'), (int, float)) and math.isfinite(p['relevance_score'])]
        if scored and chosen in scored and chosen['relevance_score'] >= max(p['relevance_score'] for p in scored):
            lead = 'Closest match to your search among the listings checked.'
        elif listing_condition(chosen) == 'new':
            lead = 'A new-condition offer that meets your search requirements.'
        else:
            lead = 'An eligible match for your search.'
        costs = [price(p) for p in peers if price(p) is not None]
        if current is not None and costs and len(costs) == len(peers) and current <= min(costs):
            lead = 'Lowest listed price among the matches we found.'

    facts = listing_facts(query, chosen)
    hz = single_spec(chosen, 'refresh_hz')
    sentences = [lead]
    if facts:
        sentences.append('Listed with ' + ' and '.join(facts) + '.')
    condition = listing_condition(chosen)
    if condition is not None and not lead.startswith('A new-condition'):
        sentences.append(f'Listed condition: {condition}.')
    maximum = (budget or {}).get('maximum')
    if maximum is not None and current is not None:
        remaining = Decimal(str(maximum)) - current
        if remaining > 0:
            sentences.append(f'At ${current:,.2f}, it is ${remaining:,.2f} below your budget.')

    tradeoff = None
    if product_type(query) == 'monitors' and hz is not None:
        alternatives = [p for p in peers
                        if listing_condition(p) == listing_condition(chosen)
                        and single_spec(p, 'refresh_hz') is not None
                        and single_spec(p, 'refresh_hz') > hz and price(p) is not None]
        if alternatives:
            alternative = min(alternatives, key=price)
            tradeoff = f'For a faster display, another match offers {single_spec(alternative, "refresh_hz").normalize():f}Hz at ${price(alternative):,.2f}.'
    if tradeoff is None and current is not None:
        cheaper = [p for p in peers if listing_condition(p) == condition
                   and price(p) is not None and price(p) < current]
        if cheaper:
            alternative = min(cheaper, key=price)
            tradeoff = (f'Another matching listing costs ${price(alternative):,.2f} '
                        f'(${current - price(alternative):,.2f} less). '
                        'It is an alternative, not necessarily an identical product.')
    return {'product_url': chosen.get('product_url'), 'reason': ' '.join(sentences), 'tradeoff': tradeoff}
