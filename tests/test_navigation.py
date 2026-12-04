import os

import pytest

from app import create_app
from app.extensions import db
from app.models import Dataset, User


@pytest.fixture
def client(monkeypatch):
    if not os.environ.get("TEST_DATABASE_URL"):
        pytest.skip("TEST_DATABASE_URL MySQL terpisah belum tersedia")
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    app = create_app()
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    with app.app_context():
        db.create_all()
    yield app.test_client()
    with app.app_context():
        db.session.remove()
        db.drop_all()


def register_and_login(client, email="nav@test.local"):
    """No login/register pages: the owner account is created directly."""
    from app.models import User
    from tests.helpers import login_as, user_id_for
    with client.application.app_context():
        user = db.session.execute(db.select(User).filter_by(email=email)).scalars().first()
        if not user:
            user = User()
            user.full_name = "Peneliti"
            user.email = email
            user.set_password("rahasia-kuat-123")
            db.session.add(user)
            db.session.commit()
    return login_as(client, user_id_for(client.application, email))


def test_sidebar_has_no_role_or_labels_menu(client):
    register_and_login(client)
    html = client.get("/dashboard").data.decode()
    assert "Kelola Dataset" not in html
    assert "Super Admin" not in html
    assert ">Admin<" not in html
    assert ">User<" not in html
    assert ">Review dan Label<" not in html


def test_login_and_register_routes_are_gone(client):
    # Owner asked to remove the login and registration pages entirely.
    assert client.get("/login").status_code == 404
    assert client.get("/register").status_code == 404
    assert client.post("/register", data={}).status_code == 404
    # Root now opens the dashboard directly, with no sign-in step.
    home = client.get("/")
    assert home.status_code == 302
    assert home.headers["Location"].endswith("/dashboard")


def test_classification_guidance_points_to_labels(client):
    register_and_login(client)
    with client.application.app_context():
        user = db.session.execute(db.select(User).filter_by(email="nav@test.local")).scalar_one()
        db.session.add(Dataset(
            user_id=user.id,
            original_filename="guidance.csv",
            stored_filename="guidance-private.csv",
            file_path="private",
            row_count=1,
            comment_column="isi",
            status="processed",
        ))
        db.session.commit()
        db.session.remove()
    response = client.get("/classification")
    assert response.status_code == 200
    html = response.data.decode()
    # Classification now only predicts with a trained model; training moved to
    # the Training Model page, so the empty state points there.
    assert "Belum ada model" in html
    assert "Training Model" in html
    assert 'href="/training"' in html
