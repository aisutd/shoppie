from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import local_search_api as api
from playwright import sync_api
from scraper.scraper import BrowserSession


def test_models_report_successful_use_per_request(monkeypatch):
    monkeypatch.setenv('SHOPPIE_ENABLE_SBERT', '1')
    monkeypatch.setenv('SHOPPIE_ENABLE_OLLAMA', '1')
    monkeypatch.setattr(api, 'semantic_scores', lambda *a, **kw: [0.2, 0.9])
    monkeypatch.setattr(api.requests, 'post', lambda *a, **kw: SimpleNamespace(
        raise_for_status=lambda: None,
        json=lambda: {'message': {'content': '{"terms":["notebook"]}'}}))

    def search(*args):
        api.rerank_keyword_matches('laptop', [(0.5, {'title':'A'}), (0.5, {'title':'B'})])
        assert api.interpret_query('campus computer') == ['notebook']
        return {'collection': {}}

    monkeypatch.setattr(api, '_search_response', search)
    usage = api.search_response('laptop')['collection']['ml']
    assert usage == {'sbert_enabled':True, 'sbert_used':True, 'query_encoded':True, 'ollama_enabled':True, 'ollama_used':True}
    assert api._ml_usage.get() is None
    monkeypatch.setattr(api, '_search_response', lambda *a: {'collection':{}})
    usage = api.search_response('second search')['collection']['ml']
    assert not usage['sbert_used'] and not usage['ollama_used']


def test_disabled_ollama_never_makes_a_request(monkeypatch):
    monkeypatch.setenv('SHOPPIE_ENABLE_OLLAMA', '0')
    request = MagicMock(side_effect=AssertionError('must not connect'))
    monkeypatch.setattr(api.requests, 'post', request)
    with pytest.raises(ValueError, match='disabled'):
        api.interpret_query('computer')
    request.assert_not_called()


def test_failed_search_clears_request_context(monkeypatch):
    def fail(*a):
        raise RuntimeError('simulated failure')
    monkeypatch.setattr(api, '_search_response', fail)
    with pytest.raises(RuntimeError):
        api.search_response('laptop')
    assert api._ml_usage.get() is None


@pytest.mark.parametrize('channel', ['chrome', 'chromium'])
def test_browser_channel_is_configurable(monkeypatch, channel):
    manager = MagicMock()
    launcher = manager.__enter__.return_value
    monkeypatch.setattr(sync_api, 'sync_playwright', lambda: manager)
    if channel == 'chrome':
        monkeypatch.delenv('SHOPPIE_BROWSER_CHANNEL', raising=False)
    else:
        monkeypatch.setenv('SHOPPIE_BROWSER_CHANNEL', channel)
    with BrowserSession() as session:
        session.page()
    launcher.chromium.launch.assert_called_once_with(channel=channel, headless=True)
