from unittest.mock import Mock

import pytest

import local_search_api as api


@pytest.mark.parametrize('count', [0, 1, 2])
@pytest.mark.parametrize('query', ['laptop', 'cheapest laptop'])
def test_each_query_is_encoded_and_each_result_is_scored(monkeypatch, count, query):
    monkeypatch.setenv('SHOPPIE_ENABLE_SBERT', '1')
    monkeypatch.setenv('SHOPPIE_REQUIRE_SBERT', '1')
    encode = Mock(return_value=[1.0, 0.0])
    scores = Mock(return_value=[0.2, 0.9][:count])
    monkeypatch.setattr(api, 'embed_query', encode)
    monkeypatch.setattr(api, 'semantic_scores', scores)
    rows = [{'title': 'Laptop', 'price': 500 + i * 100, 'product_url': f'https://example.com/{i}'} for i in range(count)]
    monkeypatch.setattr(api, '_search_response', lambda *a: {'products': rows, 'collection': {}})
    result = api.search_response(query)
    encode.assert_called_once_with(query)
    assert result['collection']['ml']['query_encoded'] is True
    assert result['collection']['ml']['sbert_used'] is bool(count)
    if count:
        assert all('semantic_score' in p and 'relevance_score' in p for p in result['products'])
        assert scores.call_args.kwargs['query_embedding'] == [1.0, 0.0]
        assert result['recommendation']['product_url'] == result['products'][0]['product_url']
        if 'cheapest' in query:
            assert result['products'][0]['price'] == 500
    else:
        scores.assert_not_called()


def test_required_encoding_failure_stops_before_collection(monkeypatch):
    monkeypatch.setenv('SHOPPIE_ENABLE_SBERT', '1')
    monkeypatch.setenv('SHOPPIE_REQUIRE_SBERT', '1')
    monkeypatch.setattr(api, 'embed_query', Mock(side_effect=RuntimeError('missing model')))
    collect = Mock()
    monkeypatch.setattr(api, '_search_response', collect)
    with pytest.raises(api.MLUnavailableError, match='encoding failed'):
        api.search_response('laptop')
    collect.assert_not_called()
    assert api._ml_usage.get() is None


def test_required_scoring_failure_does_not_claim_ml(monkeypatch):
    monkeypatch.setenv('SHOPPIE_ENABLE_SBERT', '1')
    monkeypatch.setenv('SHOPPIE_REQUIRE_SBERT', '1')
    monkeypatch.setattr(api, 'semantic_scores', Mock(side_effect=RuntimeError('failed')))
    rows = [{'title': 'Laptop', 'price': 500, 'product_url': 'https://example.com/1'}]
    monkeypatch.setattr(api, '_search_response', lambda *a: {'products': rows, 'collection': {}})
    with pytest.raises(api.MLUnavailableError, match='scoring failed'):
        api.search_response('laptop')
    assert api._ml_usage.get() is None


def test_retailer_search_also_encodes_query(monkeypatch):
    monkeypatch.setenv('SHOPPIE_ENABLE_SBERT', '1')
    monkeypatch.setenv('SHOPPIE_REQUIRE_SBERT', '1')
    encode = Mock(return_value=[1.0, 0.0])
    monkeypatch.setattr(api, 'embed_query', encode)
    monkeypatch.setattr(api, '_retailer_products_response', lambda *a: {'products': [], 'collection': {}})
    response = api.retailer_products_response('monitor', 'walmart.com', None)
    encode.assert_called_once_with('monitor')
    assert response['collection']['ml']['query_encoded']


def test_cached_query_vector_is_reused_for_batch_scoring(monkeypatch):
    from normalizer import embeddings
    encoder = Mock()
    encoder.encode.return_value = [[1.0, 0.0], [0.0, 1.0]]
    monkeypatch.setattr(embeddings, '_model', lambda: encoder)
    scores = embeddings.semantic_scores('query', [{'title':'A'}, {'title':'B'}], query_embedding=[1.0, 0.0])
    assert scores == [1.0, 0.0]
    assert encoder.encode.call_args.args[0] == ['A', 'B']
