"""Offline non-tech parsing/filtering, refinement, and response provenance."""
from unittest.mock import Mock

import pytest

import local_search_api as api
from scraper.product_attributes import matches_attributes, requirements
from scraper.refinement import start_search, refine_search, validate_state
from scraper.tests.test_conversational_search import listing, submit


@pytest.mark.parametrize('query,field', [
    ('LEGO sets at least 500 pieces under $60', 'piece count'),
    ('LEGO sets below 1,000 pcs under $60', 'piece count'),
    ('mugs at least 16 oz under $60', 'capacity'),
    ('mugs below 500ml under $60', 'capacity'),
    ('mugs at least 4-pack under $60', 'pack size'),
    ('mugs pack of 4 under $60', 'pack size'),
    ('mugs 16 fluid ounces under $60', 'capacity'),
])
def test_quantities_never_become_money(query, field):
    state = start_search(query)
    assert field in state['requirements']
    assert state['requirements']['maximum price'] == ['under $60']
    assert 'minimum price' not in state['requirements']
    assert api.state_checks(state)[0]['maximum'] == 60
    condition, _ = api.parse_price_condition(query)
    assert condition['maximum'] == 60 and 'minimum' not in condition
    api.check_conflicts(state)
    assert validate_state(state) == state


@pytest.mark.parametrize('query,title,description,expected', [
    ('LEGO at least 500 pieces', 'LEGO 600-Piece Building Set', '', True),
    ('LEGO at least 500 pieces', 'LEGO 400 Pieces', '', False),
    ('LEGO below 500 pieces', 'LEGO 500 Pieces', '', False),
    ('LEGO exactly 500 pieces', 'LEGO 500 pcs', '', True),
    ('LEGO at least 500 pieces', 'LEGO Set 10313 Ages 12+', '', False),
    ('LEGO at least 500 pieces', 'LEGO 200 or 600 Pieces', '', False),
    ('LEGO at least 500 pieces', 'LEGO 200 Pieces or 600 Pieces', '', False),
    ('LEGO at least 500 pieces', 'LEGO Building Set', 'Suggested item has 600 pieces', False),
    ('LEGO at least 500 pieces', 'LEGO Building Set', 'Piece count: 600', True),
    ('mugs 16 oz', 'Ceramic Mug 16 fl oz', '', True),
    ('mugs 16 oz', 'Ceramic Mug 12oz', '', False),
    ('mugs at least 350ml', 'Mug 12oz', '', True),
    ('mugs exactly 0.5 liters', 'Mug 500ml', '', True),
    ('mugs 16 oz', 'Mug 12oz / 16oz', '', False),
    ('mugs 16 oz', 'Mug', 'Capacity: 16oz', True),
    ('mugs 16 oz', 'Mug', 'Pairs with a 16oz mug', False),
    ('ceramic mugs', 'Ceramic Camp Mug', '', True),
    ('ceramic mugs', 'Glass Mug with ceramic lid', '', False),
    ('ceramic mugs', 'Ceramic-look Mug', '', False),
    ('ceramic mugs', 'Not a Ceramic Mug', '', False),
    ('ceramic mugs', 'Ceramic or Glass Mug', '', False),
    ('ceramic mugs', 'Mug', 'Material: ceramic', True),
    ('stainless steel mugs', 'Stainless Steel Travel Mug', '', True),
    ('mugs pack of 4', 'Ceramic Mug Set of 4', '', True),
    ('mugs at least 4-pack', 'Mugs 6-Pack', '', True),
    ('mugs pack of 4', 'Mugs 6-Pack', '', False),
    ('mugs pack of 4', 'Mugs 4-Pack or Set of 6', '', False),
    ('mugs pack of 4', 'Mug', '', False),
    ('mugs pack of 4', 'Mugs', 'Pack size: 4', True),
])
def test_listing_evidence_is_required(query, title, description, expected):
    row = {'title': title, 'description': description}
    assert matches_attributes(row, requirements(query)) is expected


@pytest.mark.parametrize('primary,turn,field,expected', [
    ('LEGO 500 pieces', 'at least 800 pieces', 'piece count', ['at least 800 pieces']),
    ('mugs 16oz', '12oz', 'capacity', ['12oz']),
    ('ceramic mugs', 'glass', 'material', ['glass']),
    ('mugs 4-pack', 'pack of 6', 'pack size', ['pack of 6']),
])
def test_attributes_can_be_replaced_and_removed(primary, turn, field, expected):
    state, _ = refine_search(start_search(primary), turn)
    assert state['requirements'][field] == expected
    assert validate_state(state) == state
    cleared, _ = refine_search(state, 'remove ' + field)
    assert field not in cleared['requirements']


@pytest.mark.parametrize('primary,turn', [
    ('LEGO at least 500 pieces', 'also under 400 pieces'),
    ('mugs 16oz', 'also 12oz'),
    ('mugs pack of 4', 'also pack of 6'),
    ('ceramic mugs', 'also glass'),
])
def test_conflicting_attributes_are_explicit_errors(primary, turn):
    state, _ = refine_search(start_search(primary), turn)
    with pytest.raises(ValueError, match='conflict'):
        api.check_conflicts(state)


@pytest.mark.parametrize('query', ['LEGO 0 pieces', 'mugs 0oz', 'mugs 1.5-pack'])
def test_invalid_quantities_are_rejected(query):
    with pytest.raises(ValueError, match='positive'):
        api.check_conflicts(start_search(query))


def test_api_collects_only_eligible_nontech_listings_and_keeps_ml(monkeypatch):
    rows = [listing('LEGO Flowers Building Set 600 Pieces', 50, 1, 'walmart.com'),
            listing('LEGO Flowers Building Set 300 Pieces', 25, 2, 'walmart.com'),
            listing('LEGO Flowers Building Set 900 Pieces', 90, 3, 'walmart.com'),
            listing('LEGO Flowers Building Set', 30, 4, 'walmart.com')]
    monkeypatch.setattr(api, 'load_database_config', object)
    monkeypatch.setattr(api, 'load_catalog', lambda _: rows)
    monkeypatch.setattr(api, 'load_saved_candidates', lambda _, candidates: candidates)
    collect = Mock(side_effect=lambda query, db, match_record, **kwargs: (
        [row for row in rows if match_record(row)], {'saved': 1, 'errors': []}))
    monkeypatch.setattr(api, 'collect_live_products', collect)
    monkeypatch.setenv('SHOPPIE_ENABLE_SBERT', '1')
    monkeypatch.setenv('SHOPPIE_REQUIRE_SBERT', '1')
    score = Mock(side_effect=lambda query, products, **kwargs: [.9] * len(products))
    monkeypatch.setattr(api, 'semantic_scores', score)
    status, result = submit(query='LEGO flowers at least 500 pieces under $60')
    assert status == 200
    assert [row['product_url'] for row in result['products']] == [rows[0]['product_url']]
    assert '500 pieces' in collect.call_args.args[0]
    assert result['collection']['ml']['sbert_used']
    assert result['products'][0]['price_freshness'] == 'live'
    assert '600 pieces' in result['recommendation']['reason']
    score.assert_called_once()


def test_freshness_is_request_evidence_not_timestamp_or_cached_flag():
    rows = [listing('Mug', 10, i, 'walmart.com') for i in range(1, 4)]
    rows[2]['price_freshness'] = 'live'  # Stale metadata must not carry forward.
    result = api.price_freshness(rows, fresh=rows[:1], verified=rows[1:2])
    assert [row['price_freshness'] for row in result] == ['live', 'verified', 'stored']
    assert result[0]['scraped_at'] == rows[0]['scraped_at']
    assert 'price_freshness' not in rows[0]  # Never modify shared cached rows.


def test_mug_filters_apply_together_before_scoring(monkeypatch):
    rows = [listing('Ceramic Mug 16oz Set of 4', 30, 1, 'walmart.com'),
            listing('Ceramic Mug 12oz Set of 4', 20, 2, 'walmart.com'),
            listing('Glass Mug 16oz Set of 4', 20, 3, 'walmart.com'),
            listing('Ceramic Mug 16oz Set of 6', 30, 4, 'walmart.com'),
            listing('Ceramic Mug 16oz Set of 4', 50, 5, 'walmart.com')]
    monkeypatch.setattr(api, 'load_database_config', object)
    monkeypatch.setattr(api, 'load_catalog', lambda _: rows)
    monkeypatch.setattr(api, 'collect_live_products', lambda *a, **kw: ([], {'saved': 0, 'errors': []}))
    status, result = submit(query='16oz ceramic mugs set of 4 under $40')
    assert status == 200
    assert [row['product_url'] for row in result['products']] == [rows[0]['product_url']]
    assert result['products'][0]['price_freshness'] == 'stored'


def test_conflicting_nontech_filters_stop_before_live_collection(monkeypatch):
    collect = Mock()
    monkeypatch.setattr(api, 'collect_live_products', collect)
    status, result = submit(query='LEGO at least 500 pieces under 400 pieces under $60')
    assert status == 400 and 'piece count' in result['error']
    collect.assert_not_called()
