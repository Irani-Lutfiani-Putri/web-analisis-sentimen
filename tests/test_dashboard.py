import os
import pytest
from app import create_app
from app.extensions import db
from app.models import User, Dataset, Comment, ModelRun


def _app(monkeypatch):
    url = os.environ.get('TEST_DATABASE_URL')
    if not url:
        pytest.skip('TEST_DATABASE_URL MySQL terpisah belum tersedia')
    monkeypatch.setenv('DATABASE_URL', url)
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    app = create_app()
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    return app


def _seed(app, *, with_run):
    with app.app_context():
        db.create_all()
        owner = User(full_name='Peneliti', email='dashboard@test.local')
        owner.set_password('secure-password-123')
        db.session.add(owner); db.session.flush()
        dataset = Dataset(user_id=owner.id, original_filename='pertambangan.csv', stored_filename='dash-private.csv', file_path='private', row_count=1, comment_column='isi', status='processed')
        db.session.add(dataset); db.session.flush()
        for number in range(1, 12):
            db.session.add(Comment(
                dataset_id=dataset.id,
                row_number=number + 1,
                comment_text=f'Komentar pertambangan {number}',
                sentiment_label='Positif' if number % 2 else 'Negatif',
            ))
        if with_run:
            db.session.add(ModelRun(
                user_id=owner.id, dataset_id=dataset.id, experiment_name='svm-80',
                split_ratio='80:20', random_state=42, status='completed',
                split_config={'classes': ['Negatif', 'Positif'], 'missing_classes': ['Netral']},
                svm_config={'kernel': 'linear', 'C': 1.0},
                train_size=88, test_size=22, tfidf_vocabulary_size=310,
                accuracy=0.863636, precision_macro=0.86, recall_macro=0.85, f1_macro=0.855,
            ))
        db.session.commit()


def _client(app):
    # Login page removed (single-user mode): sign in at session level.
    from tests.helpers import login_email
    client, _ = login_email(app, 'dashboard@test.local')
    return client


def test_dashboard_shows_only_model_summary(monkeypatch):
    app = _app(monkeypatch)
    _seed(app, with_run=True)
    try:
        response = _client(app).get('/dashboard')
        assert response.status_code == 200
        html = response.data
        assert b'Status model' in html
        assert b'Selesai dilatih' in html
        assert b'Kelas prediksi' in html
        assert b'Konfigurasi model SVM' in html
        assert b'Metrik evaluasi' in html
        assert b'Accuracy' in html
        assert b'0.8636' in html
        assert b'pertambangan.csv' in html
        # Bagian non-model sudah tidak ditampilkan.
        assert b'Preview 10 komentar' not in html
        assert b'Distribusi sentimen' not in html
        assert b'Total komentar' not in html
        assert b'data-chart-values' not in html
    finally:
        with app.app_context():
            db.session.remove(); db.drop_all()


def test_dashboard_invites_training_without_model(monkeypatch):
    app = _app(monkeypatch)
    _seed(app, with_run=False)
    try:
        response = _client(app).get('/dashboard')
        assert response.status_code == 200
        html = response.data
        assert b'Belum ada model SVM' in html
        assert b'Latih Model SVM' in html
        # Training lives on the Training Model page now.
        assert b'href="/training"' in html
        assert b'href="/models"' not in html
        assert b'Belum ada dataset aktif' not in html
    finally:
        with app.app_context():
            db.session.remove(); db.drop_all()
