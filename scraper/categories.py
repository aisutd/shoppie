"""Discover's category groups and evidence for correcting stored labels."""
import re

from scraper.search_intent import listing_type


GROUPS = {
    "technology": ("Technology", {
        "laptops": "Laptops", "desktops": "Desktops", "phones": "Phones", "tablets": "Tablets",
        "headphones": "Headphones", "monitors": "Monitors", "storage": "Storage",
        "electronics-accessories": "Accessories", "electronics-other": "Other electronics",
    }),
    "home-living": ("Home & Living", {
        "kitchen-dining": "Kitchen & dining", "bedding": "Bedding", "furniture": "Furniture",
        "household": "Household", "home-garden": "Home & garden",
    }),
    "toys-hobbies": ("Toys & Hobbies", {
        "building-sets": "Building sets", "trading-cards": "Trading cards", "board-games": "Board games",
        "toys-games": "Other toys & hobbies",
    }),
    "gaming": ("Gaming", {
        "consoles": "Consoles", "controllers": "Controllers", "video-games": "Video games",
        "gaming-accessories": "Gaming accessories", "gaming": "Other gaming",
    }),
    "sports-outdoors": ("Sports & Outdoors", {"sports-outdoors": "Sports & outdoors"}),
    "other": ("Other", {"other": "Other"}),
}

TECH_ACCESSORIES = {"laptop-accessories", "phone-accessories", "monitor-accessories", "computer-accessories", "keyboards", "mice"}
TECH_OTHER = {"electronics", "cameras", "speakers", "televisions", "graphics-cards"}


def specific_category(title):
    text = title or ""
    for category, pattern in (
        ("gaming-accessories", r"\b(?:gaming (?:headsets?|cases?|accessories)|controller charging (?:dock|station)|(?:case|shell) for (?:nintendo|playstation|xbox))\b"),
        ("video-games", r"\b(?:video games?|game disc|game download)\b"),
        ("controllers", r"\b(?:game|gaming|xbox|playstation|switch|wireless) controllers?\b"),
        ("building-sets", r"\b(?:lego|building (?:blocks?|sets?|bricks?))\b"),
        ("trading-cards", r"\b(?:trading cards?|pok[eé]mon (?:cards?|tcg|booster))\b"),
        ("board-games", r"\bboard games?\b"),
        ("bedding", r"\b(?:pillows?|duvet|comforters?|pillowcases?|bed sheets?|mattress toppers?)\b"),
        ("furniture", r"\b(?:furniture|sofas?|couches?|bookcases?|dressers?|nightstands?)\b"),
        ("sports-outdoors", r"\b(?:baseball gloves?|golf gloves?|camping tents?|hiking poles?)\b"),
        ("household", r"\b(?:cleaning gloves?|dishwashing gloves?|pest control|mouse traps?)\b"),
        ("clothing", r"\b(?:winter gloves?|knit gloves?|leather gloves?)\b"),
        ("consoles", r"\b(?:game console|console bundle|playstation [45] console|xbox series [sx] console)\b"),
    ):
        if re.search(pattern, text, re.I):
            return category
    detected = listing_type({"title": text})
    if detected in {"mugs", "coffee_makers"}:
        return "kitchen-dining"
    if detected:
        return detected.replace("_", "-")
    return None


def category_path(category):
    if category in TECH_ACCESSORIES:
        return "technology", "electronics-accessories"
    if category in TECH_OTHER:
        return "technology", "electronics-other"
    for group, (_, children) in GROUPS.items():
        if category in children:
            return group, category
    return "other", "other"


def category_navigation(products):
    paths = {category_path(row.get("category")) for row in products}
    return [
        {"id": group, "label": label, "children": [
            {"id": child, "label": name} for child, name in children.items() if (group, child) in paths
        ]}
        for group, (label, children) in GROUPS.items() if any(path[0] == group for path in paths)
    ]
