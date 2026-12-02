"""Exercise the shopping API with synthetic retailer and catalog records."""
from collections import Counter
from io import BytesIO
import json
from unittest.mock import Mock

import pytest

import local_search_api as api
from scraper import live_search
from scraper.refinement import listing_condition, search_text, start_search


def listing(title, price, item, retailer="bestbuy.com", condition=None, **attributes):
    url = (
        f"https://www.bestbuy.com/product/synthetic/{item}"
        if retailer == "bestbuy.com" else f"https://www.walmart.com/ip/{item}"
    )
    return dict(
        title=title, price=str(price), currency="USD", category=live_search.infer_category(title),
        source=retailer, product_url=url, scraped_at="2026-11-24T12:00:00Z",
        condition=condition, **attributes,
    )


def submit(**body):
    body = json.dumps(body).encode()
    handler = object.__new__(api.SearchHandler)
    handler.path = "/api/search"
    handler.headers = {"Content-Length": str(len(body))}
    handler.rfile = BytesIO(body)
    handler.send_json = Mock()
    handler.do_POST()
    handler.send_json.assert_called_once()
    return handler.send_json.call_args.args


@pytest.fixture
def catalog(monkeypatch):
    rows = [
        listing("Refurbished MacBook Air M1", 149, 1001),
        listing("New MacBook Air - New", 850, 1002),
        listing("MacBook Air", 1050, 1003, "walmart.com"),
        listing("MacBook Air M5", 1320, 1004),
        listing("MacBook Air Charger", 30, 1005),
        listing("Dell Laptop 16GB RAM", 750, 1006),
        listing("Dell Laptop 32GB RAM", 780, 1007),
        listing("Dell Laptop 8GB RAM", 450, 1008),
        listing("HP Laptop 16GB RAM", 830, 1009),
        listing("USB Laptop Backpack", 30, 1010),
        listing("Apple iPhone 15", 700, 1011, condition="https://schema.org/NewCondition"),
        listing("Apple iPhone 15 Refurbished", 190, 1012),
        listing("Apple iPhone 15 Pre-Owned", 149, 1013),
        listing("Apple iPhone 15 Restored", 200, 1014),
        listing("Apple iPhone 15 Open-Box", 250, 1015),
        listing("Apple iPhone 15", 400, 1016),
        listing("Apple iPhone 15 Case", 10, 1017),
        listing("LEGO Building Set", 20, 1018, "walmart.com"),
        listing("Pokémon Trading Cards", 10, 1019, "walmart.com", description="Compatible with laptop"),
        listing("Ceramic Camp Mug", 14, 1020, "walmart.com"),
        listing("Sony Headphones", 100, 1021),
    ]
    collect = Mock(return_value=([], {"saved": 0, "errors": []}))
    monkeypatch.setattr(api, "_verified_cache", {})
    monkeypatch.setattr(api, "load_database_config", object)
    monkeypatch.setattr(api, "load_catalog", lambda _: rows)
    monkeypatch.setattr(api, "collect_live_products", collect)
    monkeypatch.setattr(api, "interpret_query", lambda _: [])
    return rows, collect


@pytest.mark.parametrize("primary,turns,ids", [
    ("MacBook Air", ["under $100", "under $200"], [1001]),
    ("MacBook", ["under $1200", "under $900"], [1001, 1002]),
    ("Laptop", ["Dell", "16GB RAM", "under $800"], [1006, 1007]),
    ("Laptop", ["under $900", "remove budget"], [1001, 1002, 1003, 1004, 1006, 1007, 1008, 1009]),
    ("Laptop", ["over $500", "under $900"], [1002, 1006, 1007, 1009]),
    ("Laptop", ["Dell", "actually HP"], [1009]),
    ("Laptop", ["16GB RAM", "exactly 32GB RAM"], [1007]),
    ("MacBook", ["start a new search for headphones"], [1021]),
    ("MacBook", ["only Best Buy"], [1001, 1002, 1004]),
    ("Laptop", ["under 900", "change budget to $1200"], [1001, 1002, 1003, 1006, 1007, 1008, 1009]),
    ("Laptop under 900", ["also under 800"], [1001, 1006, 1007, 1008]),
    ("MacBook Air M1", ["actually M5"], [1004]),
])
def test_refinement_sequences(catalog, primary, turns, ids):
    _, collect = catalog
    status, result = submit(query=primary)
    assert status == 200
    for turn in turns:
        status, result = submit(search_state=result["search_state"], refinement=turn)
        assert status == 200, result
        if turn == "under $100":
            assert not result["products"]
    assert sorted(int(row["product_url"].split("/")[-1]) for row in result["products"]) == ids
    assert ";" not in collect.call_args.args[0]
    if turns[-1] == "only Best Buy":
        assert collect.call_args.kwargs["sources"] == {"bestbuy.com"}
    if ids:
        assert result["recommendation"]["product_url"] in {row["product_url"] for row in result["products"]}


def test_impossible_budget_stops_before_discovery(catalog):
    _, collect = catalog
    status, result = submit(query="Laptop over $1200")
    assert status == 200
    collect.reset_mock()
    status, result = submit(search_state=result["search_state"], refinement="under $900")
    assert status == 400 and "no possible price" in result["error"]
    collect.assert_not_called()


@pytest.mark.parametrize("query,ids", [
    ("MacBook", [1001, 1002, 1003, 1004]),
    ("MacBook charger", [1005]),
    ("iPhone", [1011, 1012, 1013, 1014, 1015, 1016]),
    ("iPhone case", [1017]),
    ("case for iPhone", [1017]),
    ("laptop backpack", [1010]),
    ("LEGO", [1018]),
    ("Pokemon cards", [1019]),
    ("ceramic mugs", [1020]),
    ("headphones", [1021]),
])
def test_search_identity(catalog, query, ids):
    status, result = submit(query=query)
    assert status == 200
    assert sorted(int(row["product_url"].split("/")[-1]) for row in result["products"]) == ids


def test_condition_priority_and_hard_filters(catalog):
    status, result = submit(query="iPhone")
    assert status == 200
    assert [p["condition"] for p in result["products"][:2]] == ["new", None]
    assert {p["condition"] for p in result["products"]} == {"new", None, "used", "open box", "restored", "refurbished"}
    assert result["recommendation"]["product_url"] == result["products"][0]["product_url"]
    initial = result["search_state"]
    for turn, expected in [
        ("new only", "new"), ("only refurbished", "refurbished"), ("open-box only", "open box"),
        ("pre-owned only", "used"), ("restored only", "restored"),
    ]:
        status, fixed = submit(search_state=initial, refinement=turn)
        assert status == 200 and [p["condition"] for p in fixed["products"]] == [expected]
    status, cheapest = submit(query="cheapest iPhone")
    assert status == 200 and cheapest["products"][0]["condition"] == "used"
    assert listing_condition({"title": "New generation iPhone"}) is None
    assert listing_condition({"title": "iPhone", "description": "Compatible with refurbished phones"}) is None


def test_sbert_and_ollama_stay_inside_hard_constraints(catalog, monkeypatch):
    rows, _ = catalog
    monkeypatch.setenv("SHOPPIE_ENABLE_SBERT", "1")
    scores = Mock(return_value=[0.1, 0.9])
    monkeypatch.setattr(api, "semantic_scores", scores)
    status, result = submit(query="Dell laptop 16GB RAM under 800")
    assert status == 200 and len(result["products"]) == 2
    assert {row["title"] for row in scores.call_args.args[1]} == {
        "Dell Laptop 16GB RAM", "Dell Laptop 32GB RAM"
    }
    assert result["recommendation"]["product_url"] == result["products"][0]["product_url"]

    # Force the fallback after the shared eligibility check.
    original_match = api.fuzzy_match
    monkeypatch.setattr(api, "fuzzy_match", lambda query, row: (
        (0, "") if query == "laptop" else original_match(query, row)
    ))
    monkeypatch.setattr(api, "interpret_query", lambda _: ["Dell Laptop", "Apple iPhone", "HP laptop"])
    status, result = submit(query="Dell laptop 16GB RAM under 800")
    assert status == 200 and {row["title"] for row in result["products"]} == {
        "Dell Laptop 16GB RAM", "Dell Laptop 32GB RAM"
    }


def test_sbert_failure_keeps_keyword_and_condition_order(catalog, monkeypatch):
    monkeypatch.setenv("SHOPPIE_ENABLE_SBERT", "1")
    monkeypatch.setattr(api, "semantic_scores", Mock(side_effect=RuntimeError("offline")))
    status, result = submit(query="iPhone")
    assert status == 200 and result["products"][0]["condition"] == "new"


def test_retailer_discovery_scope(monkeypatch):
    bestbuy, walmart = Mock(return_value=[]), Mock(return_value=[])
    monkeypatch.setattr(live_search, "discover_bestbuy_urls", bestbuy)
    monkeypatch.setattr(live_search, "discover_walmart_products", walmart)
    live_search.collect_live_products("laptop", object())
    bestbuy.assert_called_once()
    walmart.assert_called_once()
    bestbuy.reset_mock()
    walmart.reset_mock()
    live_search.collect_live_products("laptop", object(), sources={"bestbuy.com"})
    bestbuy.assert_called_once()
    walmart.assert_not_called()


def test_reuse_only_recent_verified_candidates_and_discover_on_broader_turn(catalog, monkeypatch):
    _, collect = catalog
    fresh = [
        listing("MacBook Air", price, number, source)
        for number, source, price in [(3001, "bestbuy.com", 150), (3002, "bestbuy.com", 160),
                                      (3003, "walmart.com", 170), (3004, "walmart.com", 180)]
    ]
    unseen = listing("MacBook Air M2", 220, 3005)
    collect.side_effect = [
        (fresh, {"saved": 4, "errors": []}),
        ([unseen], {"saved": 1, "errors": []}),
    ]
    # The DB readback intentionally omits condition like the current schema.
    monkeypatch.setattr(api, "load_saved_candidates", lambda _, rows: [
        {k: v for k, v in row.items() if k != "condition"} for row in rows
    ])
    _, initial = submit(query="MacBook Air")
    _, narrowed = submit(search_state=initial["search_state"], refinement="under 200")
    fresh_urls = {row['product_url'] for row in fresh}
    assert all(row['price_freshness'] == ('live' if row['product_url'] in fresh_urls else 'stored')
               for row in initial['products'])
    assert all(row['price_freshness'] == ('verified' if row['product_url'] in fresh_urls else 'stored')
               for row in narrowed['products'])
    assert collect.call_count == 1
    assert narrowed["collection"]["verified_matches"] == 4
    assert narrowed["collection"]["live_matches"] == 0
    _, broadened = submit(search_state=narrowed["search_state"], refinement="under 250")
    assert collect.call_count == 2
    assert broadened["collection"]["live_matches"] == 1
    assert unseen["product_url"] in {row["product_url"] for row in broadened["products"]}


def test_condition_survives_save_readback_without_schema_change(catalog, monkeypatch):
    _, collect = catalog
    fresh = listing("MacBook Air", 1300, 3006, condition="https://schema.org/NewCondition")
    collect.return_value = ([fresh], {"saved": 1, "errors": []})
    monkeypatch.setattr(api, "load_saved_candidates", lambda _, rows: [
        {k: v for k, v in row.items() if k != "condition"} for row in rows
    ])
    status, result = submit(query="MacBook Air new only")
    assert status == 200 and result["products"][0]["condition"] == "new"
    assert result["collection"]["live_matches"] == 1


def test_discover_diversity_and_factual_prices(catalog):
    rows, _ = catalog
    macbooks = [listing(f"MacBook Air M{index}", 100 + index, 4000 + index) for index in range(1, 15)]
    products = rows + macbooks
    sections = {group["id"]: group["products"] for group in api.deal_collections(products)}
    for section in ("all-time-lows", "new-releases", "bestbuy-picks", "walmart-picks"):
        selected = sections[section]
        assert len({api.discover_category(row) for row in selected}) > 1
        assert max(Counter(api.product_family(row) for row in selected).values()) <= 2
        assert all(row["scraped_at"] == "2026-11-24T12:00:00Z" for row in selected)
    budget_laptop = next(row for row in sections["all-time-lows"] if api.discover_category(row) == "laptops")
    assert budget_laptop["price"] == "101"
    assert not sections["deep-discounts"]


def test_retailer_picks_vary_brands_and_price_bands_within_a_category():
    rows = [
        listing("Dell Inspiron Laptop", 850, 5001),
        listing("Dell Latitude Laptop", 750, 5002),
        listing("HP Pavilion Laptop", 250, 5003),
        listing("Lenovo ThinkPad Laptop", 150, 5004),
    ]
    picks = api.diverse_products(rows, 3, vary_offers=True)
    assert [row["title"].split()[0] for row in picks] == ["Dell", "HP", "Lenovo"]


def test_legacy_session_can_be_refined_into_canonical_state(catalog):
    status, result = submit(previous_query="MacBook Air; under 100", refinement="under 200")
    assert status == 200
    assert search_text(result["search_state"]) == "MacBook Air; under 200"
