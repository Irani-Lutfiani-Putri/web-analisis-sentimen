"""Single-user mode: the app opens directly on the researcher's account.

There is no login or registration any more (removed by the owner's request).
Every request without a session is logged in as one fixed account so the
existing per-owner scoping in routes/services keeps working unchanged.
"""
import os

from flask import request
from flask_login import current_user, login_user

from app.extensions import db
from app.models import Dataset, User


def _pick_default_user():
    """Account with the most datasets (the researcher), lowest id on a tie.

    ``DEFAULT_USER_EMAIL`` overrides the pick when set.
    """
    preferred = (os.environ.get('DEFAULT_USER_EMAIL') or '').strip().lower()
    if preferred:
        user = db.session.execute(
            db.select(User).filter(db.func.lower(User.email) == preferred)
        ).scalars().first()
        if user:
            return user
    ranked = db.session.execute(
        db.select(User)
        .outerjoin(Dataset, Dataset.user_id == User.id)
        .group_by(User.id)
        .order_by(db.func.count(Dataset.id).desc(), User.id.asc())
        .limit(1)
    ).scalars().first()
    if ranked:
        return ranked
    user = User(full_name='Peneliti', email='peneliti@sentimen.local')
    user.set_password(os.urandom(24).hex())
    db.session.add(user)
    db.session.commit()
    return user


def init_single_user(app):
    @app.before_request
    def _auto_login_single_user():  # noqa: ANN202 - Flask hook
        if request.endpoint == 'static' or current_user.is_authenticated:
            return None
        try:
            user = _pick_default_user()
        except Exception:  # table missing during migration / first boot
            db.session.rollback()
            return None
        if user:
            login_user(user, remember=False)
        return None
