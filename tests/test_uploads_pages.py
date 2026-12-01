"""Upload Dataset and Load Model sidebar pages."""
import io
import os

import pytest

from app import create_app
from app.extensions import db
from app.models import Dataset, User


def _app(monkeypatch, tmp_path):
    url = os.environ.get('TEST_DATABASE_URL')
    if not url:
        pytest.skip('TEST_DATABASE_URL MySQL terpisah belum tersedia')
    monkeypatch.setenv('DATABASE_URL', url)
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.setenv('MODEL_FOLDER', str(tmp_path / 'models'))
    monkeypatch.setenv('UPLOAD_FOLDER', str(tmp_path / 'uploads'))
    app = create_app()
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    return app


def _seed(app):
    with app.app_context():
        db.create_all()
        user = User(full_name='Peneliti', email='uploads@test.local')
        user.set_password('secure-password-123')
        db.session.add(user)
        db.session.flush()
        dataset = Dataset(user_id=user.id, original_filename='data.csv', stored_filename='up-data.csv',
                          file_path='private', row_count=2, comment_column='komentar', status='validated')
        db.session.add(dataset)
        db.session.commit()
        return user.id, dataset.id


def _client(app):
    client = app.test_client()
    assert client.post('/login', data={'email': 'uploads@test.local',
                                       'password': 'secure-password-123'}).status_code == 302
    return client


def test_sidebar_has_upload_link(monkeypatch, tmp_path):
    app = _app(monkeypatch, tmp_path)
    _seed(app)
    try:
        html = _client(app).get('/dashboard').data
        assert b'href="/upload"' in html
        assert b'>Upload Dataset<' in html
        # Models page was removed; Training Model now owns training.
        assert b'href="/models"' not in html
        assert b'href="/training"' in html
    finally:
        with app.app_context():
            db.session.remove(); db.drop_all()


def test_upload_page_lists_datasets(monkeypatch, tmp_path):
    app = _app(monkeypatch, tmp_path)
    _seed(app)
    try:
        response = _client(app).get('/upload')
        assert response.status_code == 200
        assert b'Upload Dataset' in response.data
        assert b'data.csv' in response.data
    finally:
        with app.app_context():
            db.session.remove(); db.drop_all()


def test_upload_rejects_non_csv(monkeypatch, tmp_path):
    app = _app(monkeypatch, tmp_path)
    _seed(app)
    try:
        data = {'file': (io.BytesIO(b'abc'), 'model.zip'), 'comment_column': 'komentar'}
        response = _client(app).post('/upload', data=data, content_type='multipart/form-data')
        assert response.status_code == 400
        assert b'Pilih berkas CSV valid' in response.data
    finally:
        with app.app_context():
            db.session.remove(); db.drop_all()


def test_upload_imports_csv(monkeypatch, tmp_path):
    app = _app(monkeypatch, tmp_path)
    _seed(app)
    try:
        csv = b'komentar,label\nTambang bagus,Positif\nTambang buruk,Negatif\n'
        data = {'file': (io.BytesIO(csv), 'baru.csv'), 'comment_column': 'komentar',
                'label_column': 'label'}
        response = _client(app).post('/upload', data=data, content_type='multipart/form-data')
        assert response.status_code == 302
        with app.app_context():
            assert db.session.scalar(db.select(db.func.count(Dataset.id))) == 2
    finally:
        with app.app_context():
            db.session.remove(); db.drop_all()


def _upload_csv(client, name, csv_text, comment_col, label_col):
    data = {
        'comment_column': comment_col,
        'label_column': label_col,
        'file': (io.BytesIO(csv_text.encode('utf-8')), name),
    }
    return client.post('/upload', data=data, content_type='multipart/form-data')


def test_upload_without_label_column_is_training_dataset(monkeypatch, tmp_path):
    app = _app(monkeypatch, tmp_path)
    _seed(app)
    try:
        client = _client(app)
        response = _upload_csv(client, 'tanpa_label.csv',
                              'komentar\ntambang bagus sekali\ntambang merusak sungai\n',
                              'komentar', '')
        assert response.status_code == 302
        with app.app_context():
            dataset = db.session.execute(
                db.select(Dataset).filter_by(original_filename='tanpa_label.csv')
            ).scalars().one()
            assert dataset.dataset_type == 'train'
    finally:
        with app.app_context():
            db.session.remove(); db.drop_all()


def test_upload_with_labels_is_annotator_dataset(monkeypatch, tmp_path):
    app = _app(monkeypatch, tmp_path)
    _seed(app)
    try:
        client = _client(app)
        response = _upload_csv(client, 'anotator.csv',
                              'komentar,label\ntambang bagus,Positif\ntambang rusak,Negatif\n',
                              'komentar', 'label')
        assert response.status_code == 302
        with app.app_context():
            dataset = db.session.execute(
                db.select(Dataset).filter_by(original_filename='anotator.csv')
            ).scalars().one()
            assert dataset.dataset_type == 'test'
            assert dataset.label_column == 'label'
    finally:
        with app.app_context():
            db.session.remove(); db.drop_all()


def test_upload_with_empty_label_column_stays_training(monkeypatch, tmp_path):
    """A named but empty label column must not turn a CSV into ground truth."""
    app = _app(monkeypatch, tmp_path)
    _seed(app)
    try:
        client = _client(app)
        response = _upload_csv(client, 'label_kosong.csv',
                              'komentar,label\ntambang bagus,\ntambang rusak,\n',
                              'komentar', 'label')
        assert response.status_code == 302
        with app.app_context():
            dataset = db.session.execute(
                db.select(Dataset).filter_by(original_filename='label_kosong.csv')
            ).scalars().one()
            assert dataset.dataset_type == 'train'
    finally:
        with app.app_context():
            db.session.remove(); db.drop_all()


def test_upload_with_partial_labels_is_training_dataset(monkeypatch, tmp_path):
    """A CSV with some labeled and some empty rows stays a training dataset."""
    app = _app(monkeypatch, tmp_path)
    _seed(app)
    try:
        client = _client(app)
        response = _upload_csv(client, 'campur.csv',
                              'komentar,label\ntambang bagus,Positif\ntambang biasa,\n',
                              'komentar', 'label')
        assert response.status_code == 302
        with app.app_context():
            dataset = db.session.execute(
                db.select(Dataset).filter_by(original_filename='campur.csv')
            ).scalars().one()
            assert dataset.dataset_type == 'train'
    finally:
        with app.app_context():
            db.session.remove(); db.drop_all()


def test_upload_form_has_no_dataset_type_selector(monkeypatch, tmp_path):
    """The type is derived from content, so no manual selector is offered."""
    app = _app(monkeypatch, tmp_path)
    _seed(app)
    try:
        html = _client(app).get('/upload').data
        assert b'name="dataset_type"' not in html
        assert b'<select id="dataset_type"' not in html
        # The type is derived from content server-side; the form only says the
        # label column is optional and unlabelled files stay working material.
        assert b'opsional' in html
    finally:
        with app.app_context():
            db.session.remove(); db.drop_all()
