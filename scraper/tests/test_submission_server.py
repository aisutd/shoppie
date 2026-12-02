from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import local_search_api as api
from web_static import serve_frontend


def handler():
    return SimpleNamespace(send_response=Mock(), send_header=Mock(),
                           end_headers=Mock(), send_json=Mock(), wfile=BytesIO())


@pytest.mark.parametrize('path', ['/', '/discover', '/discover/', '/listings'])
def test_frontend_routes_use_only_built_index(monkeypatch, tmp_path, path):
    (tmp_path / 'index.html').write_text('<h1>Shoppie</h1>')
    monkeypatch.setenv('SHOPPIE_STATIC_DIR', str(tmp_path))
    h = handler()
    serve_frontend(h, path)
    h.send_response.assert_called_once_with(200)
    assert h.wfile.getvalue() == b'<h1>Shoppie</h1>'


@pytest.mark.parametrize('path', ['/../secret.env', '/%2e%2e/secret.env', '/assets/missing.js', '/%00'])
def test_missing_or_outside_files_are_not_served(monkeypatch, tmp_path, path):
    root = tmp_path / 'dist'
    root.mkdir()
    (tmp_path / 'secret.env').write_text('PRIVATE')
    monkeypatch.setenv('SHOPPIE_STATIC_DIR', str(root))
    h = handler()
    serve_frontend(h, path)
    assert h.send_json.call_args.args[0] == 404
    assert h.wfile.getvalue() == b''


def test_symlinks_cannot_escape_static_root(monkeypatch, tmp_path):
    root = tmp_path / 'dist'
    root.mkdir()
    private = tmp_path / 'private'
    private.write_text('PRIVATE')
    (root / 'leak.txt').symlink_to(private)
    monkeypatch.setenv('SHOPPIE_STATIC_DIR', str(root))
    h = handler()
    serve_frontend(h, '/leak.txt')
    assert h.send_json.call_args.args[0] == 404


def test_local_development_does_not_serve_source(monkeypatch):
    monkeypatch.delenv('SHOPPIE_STATIC_DIR', raising=False)
    h = handler()
    serve_frontend(h, '/')
    assert h.send_json.call_args.args[0] == 404


def test_built_assets_have_correct_type(monkeypatch, tmp_path):
    (tmp_path / 'bundle.css').write_text('body {}')
    monkeypatch.setenv('SHOPPIE_STATIC_DIR', str(tmp_path))
    h = handler()
    serve_frontend(h, '/bundle.css')
    h.send_header.assert_any_call('Content-Type', 'text/css')
    assert h.wfile.getvalue() == b'body {}'


def test_health_is_liveness_not_external_service_check(monkeypatch):
    monkeypatch.setattr(api, 'load_database_config', Mock(side_effect=AssertionError('no secrets')))
    h = object.__new__(api.SearchHandler)
    h.path = '/api/health'
    h.send_json = Mock()
    h.do_GET()
    h.send_json.assert_called_once_with(200, {'status': 'ok'})


def test_optional_ollama_can_be_disabled(monkeypatch):
    monkeypatch.setenv('SHOPPIE_ENABLE_OLLAMA', '0')
    request = Mock(side_effect=AssertionError('must not connect to laptop'))
    monkeypatch.setattr(api.requests, 'post', request)
    with pytest.raises(ValueError, match='disabled'):
        api.interpret_query('test')
    request.assert_not_called()
