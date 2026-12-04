import os
import pytest
from app import create_app
from app.extensions import db
from app.models import User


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


def owner(app_client, email="pages@example.test"):
    """Single-user mode needs one owner row; the app signs in automatically."""
    with app_client.application.app_context():
        user = User()
        user.full_name = "Peneliti"
        user.email = email
        user.set_password("rahasia-kuat-123")
        db.session.add(user)
        db.session.commit()
        return user.id


def test_shared_field_error_assets_are_loaded(app_client):
    owner(app_client)
    response = app_client.get('/dashboard')
    assert response.status_code == 200
    assert b'/static/js/form-errors.js' in response.data


def test_login_and_register_pages_do_not_exist(app_client):
    # Owner asked to remove both pages; the app opens on the dashboard.
    assert app_client.get('/login').status_code == 404
    assert app_client.get('/register').status_code == 404


def test_public_pages_render_with_real_links(app_client):
    owner(app_client)
    home = app_client.get("/")
    assert home.status_code == 302
    assert home.headers["Location"].endswith("/dashboard")
    public = app_client.get("/publik")
    assert public.status_code == 200
    assert b"PT Freeport Indonesia" in public.data
    assert b'href="/publik"' in public.data


def test_private_pages_open_without_login_page(app_client):
    owner(app_client)
    for path in ("/dashboard", "/datasets/upload", "/preprocessing", "/labels", "/classification", "/results", "/testing"):
        assert app_client.get(path).status_code == 200, path


def test_private_pages_render_and_no_fake_numbers(app_client):
    owner(app_client)
    for path in ("/dashboard", "/datasets/upload", "/preprocessing", "/labels", "/classification", "/results", "/testing"):
        response = app_client.get(path)
        assert response.status_code == 200
        assert b"Logout" not in response.data
        assert b'href="/preprocessing"' in response.data
        # /classification tetap ada sebagai route, tapi tidak lagi ada di sidebar.
        assert b'<a href="/classification"' not in response.data
        assert b'href="/testing"' in response.data
        assert b'href="/datasets/upload"' not in response.data
        assert b'href="/lexicon"' not in response.data
    assert b"Belum ada model SVM" in app_client.get("/dashboard").data
