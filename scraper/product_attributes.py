"""Explicit non-tech requirements. Missing/ambiguous listing evidence fails closed."""
import re
from decimal import Decimal

from scraper.search_intent import value_matches

NUMBER = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
QUALIFIER = r'(?:at least|minimum(?: of)?|at most|maximum(?: of)?|up to|under|below|over|above|exactly)'
PIECES = rf'{NUMBER}\s*[- ]?\s*(?:pieces?|pcs)\b'
VOLUME = rf'{NUMBER}\s*[- ]?\s*(?:fl\.?\s*oz|fluid ounces?|ounces?|oz|ml|milliliters?|liters?|litres?|l)\b'
PACK = rf'(?:{NUMBER}\s*[- ]?\s*packs?\b|(?:sets?|packs?)\s+of\s+{NUMBER}\b)'
MATERIAL = r'(?:stainless\s+steel|ceramic|porcelain|stoneware|glass)'
ATTRIBUTE_PATTERNS = {
    'piece count': rf'\b(?:{QUALIFIER}\s+)?{PIECES}',
    'capacity': rf'\b(?:{QUALIFIER}\s+)?{VOLUME}',
    'pack size': rf'\b(?:{QUALIFIER}\s+)?{PACK}',
    'material': rf'\b{MATERIAL}\b',
}
# Shared with price parsing: a unit-bearing quantity is not a dollar amount.
NON_PRICE_UNITS = (r'gb|gib|gigabytes?|mb|mib|megabytes?|tb|tib|terabytes?|kb|kilobytes?|'
                   r'ram|memory|cores?|threads?|ghz|mhz|hz|watts?|w|inches?|inch|cm|mm|'
                   r'kg|lbs?|pounds?|grams?|years?|pieces?|pcs|packs?|fl\.?\s*oz|'
                   r'fluid ounces?|ounces?|oz|ml|milliliters?|liters?|litres?|l')


def requirements(text):
    return {name: [m[0] for m in re.finditer(pattern, text, re.I)]
            for name, pattern in ATTRIBUTE_PATTERNS.items() if re.search(pattern, text, re.I)}


def comparison(rule):
    found = re.search(QUALIFIER, rule, re.I)
    qualifier = found[0].lower() if found else 'exactly'
    return 'at most' if qualifier.startswith('maximum') else qualifier


def amount(rule, field):
    match = re.search(NUMBER, rule)
    if not match:
        return None
    value = Decimal(match[0].replace(',', ''))
    if field == 'capacity':
        unit = rule[match.end():].strip(' -').lower()
        # Compare volume in milliliters; "oz" means US fluid ounces for drinkware.
        if re.fullmatch(r'fl\.?\s*oz|fluid ounces?|ounces?|oz', unit):
            value *= Decimal('29.5735295625')
        elif re.fullmatch(r'liters?|litres?|l', unit):
            value *= 1000
    return value


def numeric_rules(fields, field):
    return [(amount(rule, field), comparison(rule)) for rule in fields.get(field, [])]


def materials(product):
    title = str(product.get('title') or '')
    # A glass lid does not make a ceramic mug a glass mug. Only material
    # preceding the product noun, or an explicit Material label, is evidence.
    subject = re.search(r'\b(?:mugs?|cups?|tumblers?|bottles?|bowls?|plates?)\b', title, re.I)
    found = set()
    if subject:
        for match in re.finditer(MATERIAL, title[:subject.start()], re.I):
            after = title[match.end():subject.start()]
            before = title[max(0, match.start() - 20):match.start()]
            if (not re.search(r'\b(?:lid|handle|look|coating|with|for)\b', after, re.I)
                    and not re.search(r'\b(?:not|non|without)(?:\W+\w+){0,2}\W*$', before, re.I)):
                found.add(' '.join(match[0].lower().split()))
    if found:
        return found
    description = str(product.get('description') or '')
    return {' '.join(m[1].lower().split()) for m in re.finditer(
        rf'(?:^|[\n;])\s*material\s*:\s*({MATERIAL})\s*(?=$|[\n;.])', description, re.I)}


def values(product, field):
    if field == 'material':
        return materials(product)
    pattern = ATTRIBUTE_PATTERNS[field]
    title = str(product.get('title') or '')
    if re.search(rf'\b{NUMBER}\s*(?:or|/)\s*(?:{pattern})', title, re.I):
        return set()
    matches = re.findall(pattern, title, re.I)
    if not matches:
        # Avoid compatible accessories, suggested items, and variant prose.
        labels = {'piece count': r'(?:piece count|number of pieces)',
                  'capacity': r'(?:capacity|volume)', 'pack size': r'(?:pack size|quantity per pack)'}
        description = str(product.get('description') or '')
        for match in re.finditer(rf'(?:^|[\n;])\s*{labels[field]}\s*:\s*([^\n;]+)', description, re.I):
            value = match[1].strip().rstrip('.')
            if field != 'capacity' and re.fullmatch(NUMBER, value):
                value += ' pieces' if field == 'piece count' else '-pack'
            if re.fullmatch(pattern, value, re.I):
                matches.append(value)
    return {amount(value, field) for value in matches}


def matches_attributes(product, fields):
    for field in ATTRIBUTE_PATTERNS:
        rules = fields.get(field, [])
        if not rules:
            continue
        evidence = values(product, field)
        if len(evidence) != 1:
            return False
        actual = next(iter(evidence))
        if field == 'material':
            if any(actual != ' '.join(rule.lower().split()) for rule in rules):
                return False
        elif actual <= 0 or any(not value_matches(actual, requested, operator)
                               for requested, operator in numeric_rules(fields, field)):
            return False
    return True
