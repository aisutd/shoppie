from decimal import Decimal

import pytest

from scraper.recommendation import explain_pick


def monitor(url, title, price, score):
    return {'product_url':url, 'title':title, 'price':price, 'relevance_score':score}


def test_factual_specs_budget_and_tradeoff_not_a_model_rationalization():
    rows = [monitor('a','Gawfolk 24-Inch Monitor 75Hz','75.99',.647),
            monitor('b','LG 24-Inch Monitor 144Hz','75.00',.578)]
    result = explain_pick('24 inch monitors under $200', rows, {'maximum':Decimal('200')})
    assert 'Closest match' in result['reason']
    assert '24-inch display' in result['reason']
    assert '75Hz' in result['reason']
    assert '$124.01 below' in result['reason']
    assert '144Hz at $75.00' in result['tradeoff']
    assert 'lowest' not in result['reason'].lower()
    assert 'MiniLM' not in result['reason']


def test_cheap_pick_can_explain_actual_price_advantage():
    rows = [monitor('a','24-inch monitor',50,.2), monitor('b','24-inch monitor',75,.8)]
    result = explain_pick('cheap monitors', rows)
    assert result['reason'].startswith('Lowest listed price')
    assert 'Closest match' not in result['reason']


def test_no_invented_specs_or_comparison_for_only_listing():
    result = explain_pick('laptop',[monitor('a','Laptop',700,.5)])
    assert result['reason'] == 'The only eligible listing we found.'
    assert result['tradeoff'] is None


def test_empty_search_has_no_recommendation():
    assert explain_pick('monitor',[]) is None


def test_laptop_specs_are_read_from_the_selected_title():
    rows=[monitor('a','Laptop 16GB Memory 1TB SSD',700,.9)]
    result=explain_pick('laptop',rows)
    assert '16 GB RAM' in result['reason'] and '1 TB SSD' in result['reason']


def test_other_condition_is_not_promoted_as_equivalent_upgrade():
    rows=[monitor('a','New 24-inch monitor 75Hz',70,.9),
          {**monitor('b','Used 24-inch monitor 240Hz',50,.8), 'condition':'used'}]
    assert explain_pick('monitor',rows)['tradeoff'] is None


@pytest.mark.parametrize('query,title,expected', [
    ('LEGO flowers', 'LEGO Botanical Flowers Building Set 1,234 Pieces', ['1,234 pieces']),
    ('building sets', 'Space Building Set 500-Piece', ['500 pieces']),
    ('ceramic mugs', 'Ceramic Coffee Mug 12 fl oz Set of 4', ['12 fl oz capacity', 'ceramic construction', 'pack of 4']),
    ('travel mug', 'Stainless Steel Travel Mug 350ml', ['350 ml capacity', 'stainless steel construction']),
    ('phones', 'Smartphone 8GB RAM 256GB Storage', ['8 GB RAM', '256 GB storage']),
    ('iPhone', 'Apple iPhone 128GB', ['128 GB configuration']),
    ('laptop', 'Laptop 16GB Memory 1TB SSD', ['16 GB RAM', '1 TB SSD']),
    ('tablet', 'Tablet 128GB Storage', ['128 GB storage']),
    ('books', 'Cookbook Paperback Set of 3', ['pack of 3']),
])
def test_facts_and_budget_work_across_categories(query, title, expected):
    rows = [monitor('a', title, '40', .8), monitor('b', title, '50', .7)]
    result = explain_pick(query, rows, {'maximum': Decimal('100')})
    for fact in expected:
        assert fact in result['reason']
    assert '$60.00 below your budget' in result['reason']
    assert 'Lowest listed price' in result['reason']
    assert 'MiniLM' not in result['reason']
    if 'monitor' not in query:
        assert 'refresh rate' not in result['reason']


@pytest.mark.parametrize('query,title,forbidden', [
    ('LEGO', 'LEGO Set for Ages 12+ Model 10313', ['10313 pieces', '12 pieces']),
    ('mug', 'Mug with glass lid 12oz', ['glass construction', 'display']),
    ('mug', 'Ceramic-look Mug 12oz', ['ceramic construction']),
    ('mug', 'Not Ceramic Mug 12oz', ['ceramic construction']),
    ('mug', 'Ceramic Mug 12oz or 16oz', ['capacity']),
    ('mug', 'Ceramic Mug 4-pack Set of 6', ['pack of']),
    ('phone', 'Smartphone 8GB RAM', ['storage', 'configuration']),
    ('phone', 'Smartphone 128GB or 256GB', ['configuration']),
    ('LEGO', 'LEGO Building Set 200 Pieces or 500 Pieces', ['Listed with']),
])
def test_ambiguous_or_unrelated_values_are_not_explained_as_facts(query, title, forbidden):
    result = explain_pick(query, [monitor('a', title, '40', .8)])
    for text in forbidden:
        assert text not in result['reason']


@pytest.mark.parametrize('query,title', [
    ('mugs', 'Ceramic Mug'), ('LEGO', 'LEGO Building Set'),
    ('phones', 'Smartphone'), ('laptops', 'Laptop'), ('shoes', 'Sneakers'),
])
def test_lower_price_alternative_is_available_for_any_category(query, title):
    result = explain_pick(query, [monitor('a', title, 50, .9), monitor('b', title, 30, .7)])
    assert 'Closest match' in result['reason']
    assert '$30.00 ($20.00 less)' in result['tradeoff']
    assert 'not necessarily an identical product' in result['tradeoff']


def test_unknown_product_still_has_honest_price_condition_and_budget_reason():
    rows = [{**monitor('a', 'Handmade decorative bowl', 25, .8), 'condition': 'used'},
            {**monitor('b', 'Handmade decorative bowl', 35, .7), 'condition': 'used'}]
    result = explain_pick('decorative bowl', rows, {'maximum': Decimal('40')})
    assert 'Lowest listed price' in result['reason']
    assert 'Listed condition: used' in result['reason']
    assert '$15.00 below' in result['reason']
    assert 'Listed with' not in result['reason']


def test_incomplete_prices_do_not_support_lowest_price_claim():
    rows = [monitor('a', 'Mug', 25, .9), monitor('b', 'Mug', None, .7)]
    result = explain_pick('mugs', rows)
    assert 'Lowest listed price' not in result['reason']


def test_single_unknown_item_does_not_inherit_attributes_from_query():
    result = explain_pick('ceramic mug 12oz', [monitor('a', 'Mug', 25, .9)])
    assert result['reason'] == 'The only eligible listing we found.'
    assert result['tradeoff'] is None


@pytest.mark.parametrize('query,title,expected', [
    ('LEGO flowers', 'LEGO Flowers Building Set 500 Pieces', '500 pieces'),
    ('ceramic mug', 'Ceramic Mug 12oz', '12 oz capacity'),
    ('phone', 'Phone 128GB Storage', '128 GB storage'),
    ('laptop', 'Laptop 16GB RAM 512GB SSD', '16 GB RAM'),
])
def test_api_applies_same_ml_and_explanation_flow_to_each_category(monkeypatch, query, title, expected):
    from unittest.mock import Mock
    import local_search_api as api

    monkeypatch.setenv('SHOPPIE_ENABLE_SBERT', '1')
    monkeypatch.setenv('SHOPPIE_REQUIRE_SBERT', '1')
    encode = Mock(return_value=[1., 0.])
    scores = Mock(return_value=[.85])
    monkeypatch.setattr(api, 'embed_query', encode)
    monkeypatch.setattr(api, 'semantic_scores', scores)
    monkeypatch.setattr(api, '_search_response', lambda *args: {
        'products': [monitor('a', title, 25, .8)], 'collection': {},
    })
    result = api.search_response(query)
    encode.assert_called_once_with(query)
    scores.assert_called_once()
    assert result['collection']['ml']['sbert_used'] is True
    assert 'relevance_score' in result['products'][0]
    assert expected in result['recommendation']['reason']
    assert result['recommendation']['product_url'] == 'a'
