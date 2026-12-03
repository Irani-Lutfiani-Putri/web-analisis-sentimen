"""Public (no-login) evaluation summary and single-text testing page."""
import pytest

from app.extensions import db
from app.models import Comment, Dataset, ModelRun, Prediction, User
from app.services.preprocessing_service import PREPROCESSING_VERSION
from app.services.training_service import create_split, run_evaluation, run_tfidf, run_training


@pytest.fixture
def records(monkeypatch, tmp_path):
    url = __import__('os').environ.get('TEST_DATABASE_URL')
    if not url:
        pytest.skip('TEST_DATABASE_URL MySQL terpisah belum tersedia')
    from sqlalchemy.engine import make_url
    if make_url(url).database != 'sentiment_freeport_test':
        pytest.fail('TEST_DATABASE_URL wajib menunjuk sentiment_freeport_test')
    monkeypatch.setenv('DATABASE_URL', url)
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.setenv('MODEL_FOLDER', str(tmp_path / 'models'))
    app = __import__('app', fromlist=['create_app']).create_app()
    with app.app_context():
        db.create_all()
        try:
            owner = User(full_name='Peneliti', email='results@test.local')
            owner.set_password('secure-password-123')
            db.session.add(owner)
            db.session.flush()
            dataset = Dataset(
                user_id=owner.id, original_filename='hasil.csv',
                stored_filename='hasil-private.csv', file_path='private',
                row_count=36, comment_column='isi', status='processed',
            )
            db.session.add(dataset)
            db.session.flush()
            row_number = 2
            for label in ('Negatif', 'Netral', 'Positif'):
                for index in range(12):
                    db.session.add(Comment(
                        dataset_id=dataset.id, row_number=row_number,
                        comment_text=f'{label} tambang {index}',
                        cleaned_text=f'{label.lower()} tambang {index}',
                        preprocessing_version=PREPROCESSING_VERSION,
                        manual_label=label, sentiment_label=label, label_source='manual',
                    ))
                    row_number += 1
            for index in range(11):
                label = ('Negatif', 'Netral', 'Positif')[index % 3]
                db.session.add(Comment(
                    dataset_id=dataset.id, row_number=row_number,
                    comment_text=f'anotator {label} {index}',
                    cleaned_text=f'anotator {label.lower()} {index}',
                    preprocessing_version=PREPROCESSING_VERSION,
                    manual_label=label, sentiment_label=label,
                    label_source='manual', review_status='resolved',
                ))
                row_number += 1
            db.session.commit()
            run = create_split(dataset.id, owner.id, '70:30')
            run_tfidf(run, app.config['MODEL_FOLDER'])
            run_training(run, app.config['MODEL_FOLDER'])
            run_evaluation(run, app.config['MODEL_FOLDER'])
            run_id = run.id
            dataset_id = dataset.id
            owner_id = owner.id
            db.session.remove()
            yield app, owner_id, dataset_id, run_id
        finally:
            db.session.remove()
            db.drop_all()


def test_public_page_requires_no_login(records):
    app, owner_id, dataset_id, run_id = records
    client = app.test_client()
    response = client.get('/publik')
    assert response.status_code == 200
    html = response.data.decode()
    assert 'Hasil Evaluasi' in html
    assert 'Ringkasan Kinerja Model' in html
    assert 'Confusion matrix: baris aktual, kolom prediksi' in html


def test_public_page_hides_private_details(records):
    app, owner_id, dataset_id, run_id = records
    client = app.test_client()
    html = client.get('/publik').data.decode()
    # Owner/dataset filenames and per-comment rows never leak to the public page.
    assert 'results@test.local' not in html
    assert 'Peneliti' not in html
    assert 'hasil.csv' not in html
    assert 'Tabel Hasil Klasifikasi' not in html
    assert '/logout' not in html
    with app.app_context():
        comment = db.session.execute(
            db.select(db.func.count(Prediction.id)).filter_by(model_run_id=run_id)
        ).scalar()
    assert comment  # sanity: evaluation data exists but stays private


def test_public_page_testing_single(records):
    app, owner_id, dataset_id, run_id = records
    app.config['WTF_CSRF_ENABLED'] = False
    client = app.test_client()
    response = client.post('/publik/testing', data={'comment': 'tambang tambang tambang'})
    assert response.status_code == 200
    html = response.data.decode()
    assert 'Prediksi sentimen:' in html
    with app.app_context():
        # Public testing must not store predictions or touch evaluation rows.
        assert db.session.scalar(
            db.select(db.func.count(Prediction.id)).filter_by(input_text='tambang tambang tambang')
        ) == 0


def test_public_page_empty_state(records):
    app, owner_id, dataset_id, run_id = records
    with app.app_context():
        run = db.session.get(ModelRun, run_id)
        run.status = 'trained'
        run.evaluated_at = None
        db.session.commit()
    app.config['WTF_CSRF_ENABLED'] = False
    client = app.test_client()
    html = client.get('/publik').data.decode()
    assert 'Belum ada hasil evaluasi' in html
    # But trained model is still testable from the public page.
    posted = client.post('/publik/testing', data={'comment': 'tambang tambang tambang'})
    assert posted.status_code == 200
    assert 'Prediksi sentimen:' in posted.data.decode()
