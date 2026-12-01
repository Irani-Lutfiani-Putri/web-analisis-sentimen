"""Label-source selection: which labels train the model and which ones test it."""
import os

import pytest

from app import create_app
from app.extensions import db
from app.models import Comment, Dataset, Prediction, User
from app.services.preprocessing_service import PREPROCESSING_VERSION
from app.services.training_service import (
    DEFAULT_TEST_SOURCE, TrainingError, create_split, dataset_eligibility,
    run_evaluation, run_tfidf, run_training,
)

CLASSES = ('Negatif', 'Netral', 'Positif')
SUFFIXES = ('satu', 'dua', 'tiga', 'empat', 'lima', 'enam', 'tujuh', 'delapan')


def _row(dataset_id, number, label, *, text, manual=False, cleaned=None):
    """One comment row; ``manual`` marks it as an annotator label."""
    return Comment(
        dataset_id=dataset_id,
        row_number=number,
        comment_text=text,
        cleaned_text=cleaned or text.lower(),
        preprocessing_version=PREPROCESSING_VERSION,
        manual_label=label if manual else None,
        sentiment_label=label,
        label_source='manual' if manual else 'lexicon',
        review_status='resolved' if manual else 'accepted',
    )


@pytest.fixture
def corpus(monkeypatch, tmp_path):
    """Two datasets: lexicon-only, and one with annotator labels layered on top."""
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
            owner = User(full_name='Anotator', email='sources@test.local')
            owner.set_password('secure-password-123')
            db.session.add(owner)
            db.session.flush()

            lexicon_only = Dataset(
                user_id=owner.id, original_filename='lexicon.csv',
                stored_filename='sources-lexicon.csv', file_path='private',
                row_count=24, comment_column='isi', status='processed',
            )
            db.session.add(lexicon_only)
            db.session.flush()

            number = 2
            for label in CLASSES:
                for suffix in SUFFIXES:
                    db.session.add(_row(
                        lexicon_only.id, number, label,
                        text=f'{label.lower()} tambang berita {suffix}',
                    ))
                    number += 1

            mixed = Dataset(
                user_id=owner.id, original_filename='mixed.csv',
                stored_filename='sources-mixed.csv', file_path='private',
                row_count=9, comment_column='isi', status='processed',
            )
            db.session.add(mixed)
            db.session.flush()

            number = 2
            for label in CLASSES:
                for suffix in ('satu', 'dua', 'tiga'):
                    db.session.add(_row(mixed.id, number, label,
                                        text=f'anotator {label.lower()} {suffix}', manual=True))
                    number += 1
                for suffix in ('satu', 'dua', 'tiga'):
                    db.session.add(_row(mixed.id, number, label,
                                        text=f'leksikon {label.lower()} {suffix}'))
                    number += 1
            db.session.commit()
            yield app, owner.id, lexicon_only.id, mixed.id
        finally:
            db.session.remove()
            db.drop_all()


def test_default_test_source_is_annotator():
    assert DEFAULT_TEST_SOURCE == 'manual'


def test_manual_test_without_annotation_is_refused(corpus):
    """The old silent fallback to lexicon rows is gone: training stops instead."""
    _, _, lexicon_only, _ = corpus
    with pytest.raises(TrainingError) as excinfo:
        create_split(lexicon_only, 1, '80:20', test_source='manual', train_source='lexicon')
    message = str(excinfo.value)
    assert 'Belum ada label anotator' in message
    # The message must offer the explicit internal-consistency escape hatch.
    assert 'Lexicon InSet' in message


def test_lexicon_test_is_marked_internal(corpus):
    """Choosing lexicon test labels is allowed but recorded as a consistency check."""
    _, _, lexicon_only, _ = corpus
    run = create_split(lexicon_only, 1, '80:20', test_source='lexicon', train_source='lexicon')
    assert run.split_config['evaluation_kind'] == 'internal'
    assert run.split_config['test_source'] == 'lexicon'
    assert run.split_config['train_source'] == 'lexicon'
    assert run.test_size == run.split_config['internal_rows']


def test_manual_test_uses_annotator_rows_only(corpus):
    _, _, _, mixed = corpus
    run = create_split(mixed, 1, '70:30', test_source='manual', train_source='lexicon')
    assert run.split_config['evaluation_kind'] == 'anotator'
    assert run.split_config['test_source'] == 'manual'
    assert run.test_size == 9
    rows = {
        int(c.id): c
        for c in db.session.execute(
            db.select(Comment).filter(Comment.id.in_(run.split_indices['holdout']))
        ).scalars()
    }
    assert all(row.label_source == 'manual' for row in rows.values())
    train_rows = db.session.execute(
        db.select(Comment).filter(Comment.id.in_(run.split_indices['train']))
    ).scalars().all()
    assert all(row.label_source != 'manual' for row in train_rows)


def test_manual_train_and_test_splits_annotator_pool(corpus):
    """Scenario C: annotator rows feed both pools, split by ratio."""
    _, _, _, mixed = corpus
    run = create_split(mixed, 1, '70:30', test_source='manual', train_source='manual')
    assert run.split_config['train_source'] == 'manual'
    assert run.split_config['test_source'] == 'manual'
    assert run.split_config['evaluation_kind'] == 'anotator'
    ids = set(run.split_indices['train']) | set(run.split_indices['holdout'])
    rows = db.session.execute(
        db.select(Comment).filter(Comment.id.in_(ids))
    ).scalars().all()
    assert all(row.label_source == 'manual' for row in rows)
    assert len(run.split_indices['internal']) == 0


def test_manual_train_with_lexicon_test_is_refused(corpus):
    _, _, _, mixed = corpus
    with pytest.raises(TrainingError) as excinfo:
        create_split(mixed, 1, '80:20', test_source='lexicon', train_source='manual')
    assert 'anotator' in str(excinfo.value)


def test_manual_train_without_annotation_is_refused(corpus):
    _, _, lexicon_only, _ = corpus
    with pytest.raises(TrainingError) as excinfo:
        create_split(lexicon_only, 1, '80:20', test_source='manual', train_source='manual')
    assert 'Belum ada komentar berlabel anotator' in str(excinfo.value)


def test_invalid_source_is_refused(corpus):
    _, _, lexicon_only, _ = corpus
    with pytest.raises(TrainingError):
        dataset_eligibility(lexicon_only, 'bogus')


def test_evaluation_ground_truth_follows_test_source(corpus):
    """Evaluation compares against manual_label only when the test source is manual."""
    app, _, _, mixed = corpus
    run = create_split(mixed, 1, '70:30', test_source='manual', train_source='lexicon')
    run_tfidf(run, app.config['MODEL_FOLDER'])
    run_training(run, app.config['MODEL_FOLDER'])
    run_evaluation(run, app.config['MODEL_FOLDER'])

    predictions = db.session.execute(
        db.select(Prediction).filter_by(model_run_id=run.id, source='evaluation')
    ).scalars().all()
    assert predictions
    rows = {
        int(c.id): c
        for c in db.session.execute(
            db.select(Comment).filter(
                Comment.id.in_([p.comment_id for p in predictions])
            )
        ).scalars()
    }
    for prediction in predictions:
        assert prediction.actual_label == rows[int(prediction.comment_id)].manual_label


def test_eligibility_reports_holdout_classes_for_manual_source(corpus):
    _, _, _, mixed = corpus
    info = dataset_eligibility(mixed, 'manual')
    assert info['manual_total'] == 9
    assert info['holdout_missing'] == []
    # The lexicon scenario has no annotator holdout, so it must not warn about one.
    lexicon_info = dataset_eligibility(mixed, 'lexicon')
    assert lexicon_info['holdout'] == []
