"""Exact-offer metadata and Discover catalog coverage, without network writes."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import local_search_api as api
from scraper import tech_scraper, walmart_search


WALMART = "https://www.walmart.com/ip/fixture/777"
BESTBUY = "https://www.bestbuy.com/product/fixture/FIXTURE"
DB = SimpleNamespace(url="https://example.supabase.co", secret_key="sb_secret_fixture")


def walmart_card(url, title="Pre-Owned iPhone 15 Plus"):
    return f'''<div data-item-id="fixture">
      <a href="{url}">View offer</a>
      <span data-automation-id="product-title">{title}</span>
      <span data-testid="unified-global-product-price-a11y-text">Price $374.00</span>
    </div>'''


def test_walmart_metadata_belongs_to_exact_offer():
    base = WALMART + "?conditionGroupCode=2"
    rows = [
        {"usItemId": "777", "canonicalUrl": base + "&sellerId=one&athbdg=L1800",
         "description": "<p>Unlocked, with 128GB of storage.</p>", "sellerName": "Example seller",
         "catalogProductType": "Cell Phones"},
        {"usItemId": "777", "canonicalUrl": base + "&sellerId=two", "description": "Different seller."},
    ]
    markup = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(rows) + '</script>'
    markup += walmart_card(base + "&sellerId=one&from=%2Fsearch")
    markup += walmart_card(base + "&sellerId=two")
    markup += walmart_card(base + "&sellerId=one&athbdg=OTHER")
    products = walmart_search.parse_search_products(markup)
    assert [product["description"] for product in products] == [
        "Unlocked, with 128GB of storage.", "Different seller."
    ]
    assert products[0]["seller_name"] == "Example seller"
    assert products[0]["category"] == "phones"


def test_walmart_detail_lookup_is_bounded_cached_and_rejects_changed_offer(monkeypatch):
    monkeypatch.setattr(walmart_search, "_detail_cache", {})
    fetch = Mock(side_effect=lambda url, **kwargs: ("markup", url.replace("sellerId=one", "sellerId=other")))
    monkeypatch.setattr(walmart_search, "fetch_page", fetch)
    extract = Mock(return_value={"description": "Retailer evidence."})
    monkeypatch.setattr(walmart_search, "extract_product", extract)
    rows = [
        {"product_url": WALMART + "?sellerId=one", "category": "other"},
        {"product_url": WALMART + "?sellerId=two", "category": "other"},
        {"product_url": WALMART + "?sellerId=three", "category": "other"},
    ]
    walmart_search.enrich_search_cards(rows, 8)
    assert fetch.call_count == 2
    extract.assert_called_once()
    assert "description" not in rows[0]
    assert rows[1]["description"] == "Retailer evidence."
    assert "description" not in rows[2]
    walmart_search.enrich_search_cards(rows, 8)
    assert fetch.call_count == 3
    assert rows[2]["description"] == "Retailer evidence."


def test_bestbuy_detail_collects_only_published_specs():
    product = {"@type": "Product", "url": BESTBUY, "name": "Example HP laptop",
               "description": "<p>Retailer description.</p>",
               "additionalProperty": [{"@type": "PropertyValue", "name": "RAM", "value": 16, "unitText": "GB"}],
               "offers": {"@type": "Offer", "price": 699, "priceCurrency": "USD"}}
    markup = '<script type="application/ld+json">' + json.dumps(product) + '</script>'
    record = tech_scraper.extract_product(markup, BESTBUY)
    assert record["description"] == "Retailer description.\nRAM: 16 GB"


def test_upsert_and_readback_preserve_existing_description_and_image(monkeypatch):
    previous = {}
    def post(url, **request):
        assert request["params"]["on_conflict"] == "product_url"
        assert set(request["params"]["columns"].split(",")) == set(request["json"])
        previous.update(request["json"])
        return Mock(status_code=204)
    monkeypatch.setattr(tech_scraper.requests, "post", post)
    row = dict(title="Pre-Owned iPhone 15 Plus", product_url=WALMART, source="walmart.com", category="phones",
               currency="USD", price=377, scraped_at="2026-11-24T12:00:00Z")
    tech_scraper.upload_to_supabase({**row, "description": "Verified description", "image_url": "https://example.com/a.png"}, DB)
    tech_scraper.upload_to_supabase({**row, "price": 374, "description": " ", "image_url": None}, DB)
    monkeypatch.setattr(api.requests, "get", Mock(return_value=Mock(json=Mock(return_value=[dict(previous)]))))
    (record,) = api.load_saved_candidates(DB, [row])
    assert record["price"] == 374
    assert record["description"] == "Verified description"
    assert record["image_url"] == "https://example.com/a.png"


def test_offer_aliases_preserve_exact_offer_details_and_distinct_selectors():
    original = {"product_url": WALMART + "?conditionGroupCode=2&sellerId=A",
                "title": "Refurbished MacBook Air", "price": 374}
    alias = {**original, "product_url": original["product_url"] + "&athbdg=L1103&from=%2Fsearch",
             "description": "Details on the verified offer."}
    other_seller = {**original, "product_url": original["product_url"].replace("sellerId=A", "sellerId=B")}
    other_variant = {**original, "product_url": original["product_url"] + "&selectedVariant=blue"}
    other_condition = {**original, "product_url": original["product_url"].replace("conditionGroupCode=2", "conditionGroupCode=1")}
    offers = api.merge_search_records([original], [alias, other_seller, other_variant, other_condition])
    assert len(offers) == 4
    assert offers[0]["product_url"] == original["product_url"]
    assert offers[0]["description"] == alias["description"]


@pytest.mark.parametrize("title,prior,expected", [
    ("HP Googlebook 16GB RAM 512GB SSD", "storage", "laptops"),
    ("LEGO Christmas Tree Building Set", "home-garden", "building-sets"),
    ("Apple iPhone 15 Plus - 128GB", "storage", "phones"),
    ("Memory Foam Bed Pillow", "other", "bedding"),
    ("Cleaning Gloves", "other", "household"),
    ("Mystery item", None, "other"),
])
def test_catalog_corrects_categories_without_mutation(title, prior, expected):
    original = {"title": title, "category": prior}
    assert api.correct_legacy_categories([original])[0]["category"] == expected
    assert original["category"] == prior


def test_discover_filters_full_catalog_before_selection(monkeypatch):
    rows = [
        {"title": f"Example model{chr(97 + index)} widget", "category": f"fixture-category-{index}",
         "product_url": f"https://www.bestbuy.com/product/fixture/TEST{index}", "source": "bestbuy.com", "price": 100}
        for index in range(25)
    ] + [{"title": "Ceramic Mug", "category": "other", "product_url": BESTBUY, "source": "bestbuy.com",
          "description": "Dishwasher safe.", "price": 20, "scraped_at": "2025-01-01T00:00:00Z"}]
    for row in rows[:-1]:
        row["scraped_at"] = "2026-11-24T12:00:00Z"
    monkeypatch.setattr(api, "load_database_config", lambda: DB)
    monkeypatch.setattr(api, "load_catalog", lambda _: rows)
    def get(category):
        handler = object.__new__(api.SearchHandler)
        handler.path = "/api/deals?category=" + category
        handler.send_json = Mock()
        handler.do_GET()
        return handler.send_json.call_args.args
    assert all(row["title"] != "Ceramic Mug" for row in get("all")[1]["collections"][3]["products"])
    status, body = get("kitchen-dining")
    assert status == 200
    assert {row["title"] for group in body["collections"] for row in group["products"]} == {"Ceramic Mug"}
    assert body["collections"][3]["products"][0]["description"] == "Dishwasher safe."
    assert [item["id"] for item in body["categories"]] == ["home-living", "other"]
    assert all(not group["products"] for group in get("trading-cards")[1]["collections"])
    assert get("invalid")[0] == 400
