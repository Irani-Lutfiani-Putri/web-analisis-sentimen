"""Single-user mode replaced the old login/registration flow.

The owner asked to remove the login and registration pages entirely, so this
file now guards the new contract: no auth routes, one owner account, and the
dashboard opens directly.
"""
import os

import pytest

from app import create_app
from app.extensions import db
from app.models import User


@pytest.fixture
def client(monkeypatch):
    if not os.environ.get("TEST_DATABASE_URL"):
        pytest.skip("TEST_DATABASE_URL MySQL terpisah belum tersedia")
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    monkeypatch.setenv("SECRET_KEY", "test-only-secret")
    app = create_app()
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    with app.app_context():
        db.create_all()
        yield app.test_client()
        db.session.remove()
        db.drop_all()


def test_auth_pages_are_removed(client):
    for path in ("/login", "/register"):
        assert client.get(path).status_code == 404
        assert client.post(path, data={}).status_code == 404
    # Logout also no longer exists: there is no session to end.
    assert client.post("/logout").status_code == 404


def test_root_opens_dashboard_without_login(client):
    response = client.get("/")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/dashboard")
    assert client.get("/dashboard").status_code == 200


def test_single_owner_account_is_created_and_reused(client):
    from app.single_user import _pick_default_user
    with client.application.app_context():
        owner = _pick_default_user()
        assert owner.id
        assert owner.email
        # Re-entrant: the same account is reused, never duplicated.
        assert _pick_default_user().id == owner.id
        assert db.session.scalar(db.select(db.func.count(User.id))) == 1


def test_session_persists_across_requests_without_login(client):
    assert client.get("/dashboard").status_code == 200
    assert client.get("/preprocessing").status_code == 200
