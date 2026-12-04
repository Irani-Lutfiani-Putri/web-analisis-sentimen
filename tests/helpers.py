"""Shared test helpers.

Login and registration pages no longer exist (single-user mode), so tests
authenticate by writing the Flask-Login session keys directly instead of
posting to ``/login``.
"""
from itsdangerous import URLSafeTimedSerializer

from app.extensions import db
from app.models import User


def login_as(client, user_id, fresh=True):
    """Attach a Flask-Login session for ``user_id`` to a test client."""
    with client.session_transaction() as session:
        session['_user_id'] = str(user_id)
        session['_fresh'] = fresh
    return client


def user_id_for(app, email):
    """Id of the account with ``email`` inside the current test database."""
    with app.app_context():
        user = db.session.execute(db.select(User).filter_by(email=email)).scalar_one()
        return user.id


def login_email(app, email, csrf_token='test-nonce'):
    """Test client already signed in as ``email`` (plus a usable CSRF token)."""
    client = app.test_client()
    with client.session_transaction() as session:
        session['csrf_token'] = csrf_token
    client = login_as(client, user_id_for(app, email))
    token = URLSafeTimedSerializer(app.secret_key, salt='wtf-csrf-token').dumps(csrf_token)
    return client, token
