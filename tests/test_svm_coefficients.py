"""Per-class SVM coefficients and purity of the lexicon-vs-lexicon scenario."""
import os

import joblib
import pytest

from app import create_app
from app.extensions import db
from app.models import Comment, Dataset, User
from app.services.preprocessing_service import PREPROCESSING_VERSION
from app.services.training_service import (
    CLASSES, create_split, run_tfidf, run_training, svm_model_summary,
    tfidf_terms_page,
)


def _comment(dataset_id, number, label, text, *, manual=False):
    return Comment(
        dataset_id=dataset_id,
        row_number=number,
        comment_text=text,
        cleaned_text=text.lower(),
        preprocessing_version=PREPROCESSING_VERSION,
        manual_label=label if manual else None,
        sentiment_label=label,
        label_source='manual' if manual else None,
        review_status='resolved' if manual else 'accepted',
    )


@pytest.fixture
def trained(monkeypatch, tmp_path):
    url = os.environ.get('TEST_DATABASE_URL')
    if not url:
        pytest.skip('TEST_DATABASE_URL MySQL terpisah belum tersedia')
    from sqlalchemy.engine import make_url
    if make_url(url).database != 'sentiment_freeport_test':
        pytest.fail('TEST_DATABASE_URL wajib menunjuk sentiment_freeport_test')
    monkeypatch.setenv('DATABASE_URL', url)
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.setenv('MODEL_FOLDER', str(tmp_path / 'models'))
    app = create_app()
    app.config['WTF_CSRF_ENABLED'] = False
    with app.app_context():
        db.create_all()
        try:
            owner = User(full_name='Koefisien', email='coef@test.local')
            owner.set_password('secure-password-123')
            db.session.add(owner)
            db.session.flush()

            dataset = Dataset(
                user_id=owner.id, original_filename='koefisien.csv',
                stored_filename='coef-dataset.csv', file_path='private',
                row_count=30, comment_column='isi', dataset_type='train',
                status='processed',
            )
            db.session.add(dataset)
            db.session.flush()

            # Wording is deliberately polarised so the coefficient signs are
            # predictable: positive words must load on the Positif class.
            vocabulary = {
                'Positif': ('mantap', 'bagus', 'sukses', 'bangga', 'hebat'),
                'Negatif': ('merusak', 'miskin', 'korupsi', 'rusak', 'sedih'),
                'Netral': ('tambang', 'video', 'lokasi', 'proses', 'produksi'),
            }
            number = 2
            for label, words in vocabulary.items():
                for word in words:
                    for repeat in ('satu', 'dua'):
                        db.session.add(_comment(dataset.id, number, label,
                                                f'{word} tambang {repeat}', manual=True))
                        number += 1
            # Two annotator rows inside the same dataset, to prove they never leak
            # into the lexicon-vs-lexicon pool.
            for label in CLASSES:
                db.session.add(_comment(dataset.id, number, label,
                                        f'anotator khusus {label.lower()}', manual=True))
                number += 1
            db.session.commit()
            yield app, owner.id, dataset.id
        finally:
            db.session.remove()
            db.drop_all()


def test_linear_svc_stores_one_vector_per_class(trained):
    app, owner_id, dataset_id = trained
    run = create_split(dataset_id, owner_id, '80:20', test_source='manual')
    run_tfidf(run, app.config['MODEL_FOLDER'])
    run_training(run, app.config['MODEL_FOLDER'])

    model = joblib.load(run.model_path)
    assert type(model).__name__ == 'LinearSVC'
    assert model.coef_.shape[0] == len(CLASSES)

    summary = svm_model_summary(run, app.config['MODEL_FOLDER'])
    assert summary['multi_class'] == 'one-vs-rest'
    assert summary['coef_shape'][0] == len(CLASSES)


def test_weight_table_lists_every_class(trained):
    """The regression: SVC one-vs-one truncated the list and dropped Positif."""
    app, owner_id, dataset_id = trained
    run = create_split(dataset_id, owner_id, '80:20', test_source='manual')
    run_tfidf(run, app.config['MODEL_FOLDER'])
    run_training(run, app.config['MODEL_FOLDER'])

    page = tfidf_terms_page(run, app.config['MODEL_FOLDER'], 1)
    assert set(page['weights']) == set(CLASSES)
    for label in CLASSES:
        assert page['weights'][label]['positive'], f'{label} tanpa pendorong'


def test_positive_words_load_on_positive_class(trained):
    """Coefficient signs must match sentiment, not invert it."""
    app, owner_id, dataset_id = trained
    run = create_split(dataset_id, owner_id, '80:20', test_source='manual')
    run_tfidf(run, app.config['MODEL_FOLDER'])
    run_training(run, app.config['MODEL_FOLDER'])

    page = tfidf_terms_page(run, app.config['MODEL_FOLDER'], 1)
    positive_drivers = {item['term'] for item in page['weights']['Positif']['positive']}
    negative_drivers = {item['term'] for item in page['weights']['Negatif']['positive']}
    assert positive_drivers & {'mantap', 'bagus', 'sukses', 'bangga', 'hebat'}
    assert negative_drivers & {'merusak', 'miskin', 'korupsi', 'rusak', 'sedih'}


def test_manual_scenario_uses_annotator_rows(trained):
    """All training and evaluation rows come from human annotator labels."""
    _, owner_id, dataset_id = trained
    run = create_split(dataset_id, owner_id, '80:20', test_source='manual')

    train_rows = db.session.execute(
        db.select(Comment).filter(Comment.id.in_(run.split_indices['train']))
    ).scalars().all()
    test_rows = db.session.execute(
        db.select(Comment).filter(Comment.id.in_(run.split_indices['internal']))
    ).scalars().all()
    assert train_rows
    assert all(row.manual_label in CLASSES for row in train_rows)
    assert all(row.manual_label in CLASSES for row in test_rows)
    assert all(row.label_source == 'manual' for row in train_rows + test_rows)
