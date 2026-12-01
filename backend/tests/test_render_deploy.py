"""Cloud URL compatibility and the combined site/API deployment surface."""
import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient
from database import normalize_database_url
from scripts.prepare_frontend import prepare


def test_render_postgres_uses_installed_driver():
    for prefix in ('postgres://', 'postgresql://'):
        assert normalize_database_url(prefix+'user:pass@internal/db?sslmode=require') == 'postgresql+psycopg://user:pass@internal/db?sslmode=require'
    assert normalize_database_url('sqlite:///./tooltruth.db') == 'sqlite:///./tooltruth.db'
    assert normalize_database_url('postgresql+psycopg://u:p@host/db') == 'postgresql+psycopg://u:p@host/db'


def test_container_config_uses_same_origin_without_changing_source(tmp_path):
    original = Path(__file__).resolve().parents[2]/'frontend/js/config.js'
    original_text = original.read_text()
    (tmp_path/'js').mkdir()
    (tmp_path/'js/config.js').write_text(original_text)
    prepare(tmp_path)
    generated = (tmp_path/'js/config.js').read_text()
    assert 'window.location.origin' in generated
    assert 'https://tooltruth.duckdns.org' not in generated
    assert 'http://127.0.0.1:8000' in generated
    assert original.read_text() == original_text


def test_render_mount_preserves_api_and_serves_site(monkeypatch):
    monkeypatch.setenv('SERVE_FRONTEND','true')
    file = Path(__file__).resolve().parents[1]/'main.py'
    spec = importlib.util.spec_from_file_location('render_test_app',file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with TestClient(module.app) as client:
        assert client.get('/healthz').json()['status']=='ok'
        assert client.post('/auth/login',json={'username':'missing','password':'missing'}).status_code == 401
        assert client.get('/').status_code == 200
        for path in ('/', '/presentations/archive.html', '/js/archive.js', '/css/style.css'):
            response = client.get(path)
            assert response.status_code == 200
            assert response.headers['cache-control'] == 'no-store, max-age=0'
            assert response.headers['cdn-cache-control'] == 'no-store'
        assert 'report-upload-form' in client.get('/presentations/archive.html').text
        assert client.get('/prototype/').status_code == 200
        assert 'ToolTruthShopifyOrder' in client.get('/js/shopify-order.js').text
        assert client.get('/.env').status_code == 404
        assert client.get('/backend/.env').status_code == 404
