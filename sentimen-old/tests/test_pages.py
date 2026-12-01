import os
import pytest
from itsdangerous import URLSafeTimedSerializer
from app import create_app
from app.extensions import db


@pytest.fixture
def app_client(monkeypatch):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL MySQL terpisah belum tersedia")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    app = create_app()
    app.config.update(TESTING=True)
    with app.app_context():
        db.create_all()
        yield app.test_client()
        db.session.remove()
        db.drop_all()


def token_for(client):
    with client.session_transaction() as session:
        session["csrf_token"] = "page-test-nonce"
    return URLSafeTimedSerializer(client.application.secret_key, salt="wtf-csrf-token").dumps("page-test-nonce")


def test_shared_field_error_assets_are_loaded(app_client):
    response = app_client.get('/login')
    assert response.status_code == 200
    assert b'/static/js/form-errors.js' in response.data


def test_login_page_has_scoped_visual_hooks_and_register_prompt(app_client):
    response = app_client.get('/login')

    assert response.status_code == 200
    assert b'<body class="login-page">' in response.data
    assert b'class="public-login-link"' in response.data
    assert b'class="auth-card login-card"' in response.data
    assert b'Belum punya akun?' in response.data
    assert b'href="/register"' in response.data


def test_public_pages_render_with_real_links(app_client):
    for path in ("/", "/login", "/register"):
        response = app_client.get(path)
        assert response.status_code == 200
        assert b"Pertambangan PT Freeport Indonesia" in response.data or b"PT Freeport Indonesia" in response.data
    assert b'href="/login"' in app_client.get("/").data


def test_private_pages_redirect_anonymous(app_client):
    for path in ("/dashboard", "/datasets/upload", "/preprocessing", "/labels", "/classification", "/results", "/testing"):
        response = app_client.get(path)
        assert response.status_code == 302
        assert response.location.endswith("/login")


def test_private_pages_render_after_login_and_no_fake_numbers(app_client):
    csrf = token_for(app_client)
    assert app_client.post("/register", data={"full_name":"Peneliti", "email":"pages@example.test", "password":"rahasia-kuat-123", "csrf_token":csrf}).status_code == 302
    assert app_client.post("/login", data={"email":"pages@example.test", "password":"rahasia-kuat-123", "csrf_token":csrf}).status_code == 302
    for path in ("/dashboard", "/datasets/upload", "/preprocessing", "/labels", "/classification", "/results", "/testing"):
        response = app_client.get(path)
        assert response.status_code == 200
        assert b"Logout" in response.data
        assert b'href="/preprocessing"' in response.data
        # /classification tetap ada sebagai route, tapi tidak lagi ada di sidebar.
        assert b'<a href="/classification"' not in response.data
        assert b'href="/testing"' in response.data
        assert b'href="/datasets/upload"' not in response.data
        assert b'href="/lexicon"' not in response.data
    assert b"Belum ada model SVM" in app_client.get("/dashboard").data
    assert app_client.post("/logout", data={"csrf_token":csrf}).status_code == 302
    assert app_client.get("/dashboard").status_code == 302
