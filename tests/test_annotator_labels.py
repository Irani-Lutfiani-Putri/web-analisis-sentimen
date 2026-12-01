"""Annotator-only labelling: labels come only from human annotators.

Each test names one behaviour of the contract: the ratio split uses
annotator rows for both pools, preprocessing no longer waits for labels,
and an annotator CSV with an unknown label keeps judged rows instead of
turning the whole file into working material.
"""
import io
import os

import pytest

from app import create_app
from app.extensions import db
from app.models import Comment, Dataset, Prediction, User
from app.services.dataset_service import parse_csv
from app.services.preprocessing_service import PREPROCESSING_VERSION, process_dataset
from app.services.training_service import (
    CLASSES, TrainingError, create_split, dataset_eligibility,
    run_evaluation, run_tfidf, run_training,
)

SUFFIXES = ('satu', 'dua', 'tiga', 'empat', 'lima', 'enam', 'tujuh', 'delapan')


def _row(dataset_id, number, label, *, text):
    return Comment(
        dataset_id=dataset_id,
        row_number=number,
        comment_text=text,
        cleaned_text=text.lower(),
        preprocessing_version=PREPROCESSING_VERSION,
        manual_label=label,
        sentiment_label=label,
        label_source='manual',
        review_status='resolved',
    )


@pytest.fixture
def corpus(monkeypatch, tmp_path):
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
            owner = User(full_name='Anotator', email='annotator-split@test.local')
            owner.set_password('secure-password-123')
            db.session.add(owner)
            db.session.flush()

            annotated = Dataset(
                user_id=owner.id, original_filename='anotator.csv',
                stored_filename='annotator.csv', file_path='private',
                row_count=24, comment_column='isi', status='processed',
            )
            db.session.add(annotated)
            db.session.flush()
            number = 2
            for label in CLASSES:
                for suffix in SUFFIXES:
                    db.session.add(_row(annotated.id, number, label,
                                        text=f'{label.lower()} tambang berita {suffix}'))
                    number += 1

            unlabeled = Dataset(
                user_id=owner.id, original_filename='mentah.csv',
                stored_filename='mentah.csv', file_path='private',
                row_count=12, comment_column='isi', status='validated',
            )
            db.session.add(unlabeled)
            db.session.flush()
            for number in range(2, 14):
                db.session.add(Comment(dataset_id=unlabeled.id, row_number=number,
                                       comment_text=f'komentar mentah {number}'))
            db.session.commit()
            yield app, owner.id, annotated.id, unlabeled.id
        finally:
            db.session.remove()
            db.drop_all()


def test_default_sources_are_annotator_only():
    from app.services.training_service import DEFAULT_TEST_SOURCE, DEFAULT_TRAIN_SOURCE
    assert DEFAULT_TEST_SOURCE == 'manual'
    assert DEFAULT_TRAIN_SOURCE == 'manual'


def test_ratio_split_uses_annotator_rows_for_both_pools(corpus):
    _, _, annotated, _ = corpus
    run = create_split(annotated, 1, '70:30')
    assert run.split_config['train_source'] == 'manual'
    assert run.split_config['test_source'] == 'manual'
    assert run.split_config['evaluation_kind'] == 'anotator'
    assert run.split_indices['internal'] == []
    ids = set(run.split_indices['train']) | set(run.split_indices['holdout'])
    rows = db.session.execute(db.select(Comment).filter(Comment.id.in_(ids))).scalars().all()
    assert rows and all(row.manual_label in CLASSES for row in rows)
    assert not (set(run.split_indices['train']) & set(run.split_indices['holdout']))


def test_dataset_without_annotator_labels_has_no_split(corpus):
    _, _, _, unlabeled = corpus
    info = dataset_eligibility(unlabeled)
    assert info['ready'] is False
    assert 'anotator' in info['message']
    with pytest.raises(TrainingError):
        create_split(unlabeled, 1, '80:20')


def test_evaluation_compares_against_annotator_labels(corpus):
    app, _, annotated, _ = corpus
    run = create_split(annotated, 1, '70:30')
    run_tfidf(run, app.config['MODEL_FOLDER'])
    run_training(run, app.config['MODEL_FOLDER'])
    run_evaluation(run, app.config['MODEL_FOLDER'])
    predictions = db.session.execute(
        db.select(Prediction).filter_by(model_run_id=run.id, source='evaluation')
    ).scalars().all()
    assert predictions
    rows = {int(c.id): c for c in db.session.execute(
        db.select(Comment).filter(Comment.id.in_([p.comment_id for p in predictions]))
    ).scalars()}
    for prediction in predictions:
        assert prediction.actual_label == rows[int(prediction.comment_id)].manual_label


def test_preprocessing_does_not_wait_for_labels(corpus):
    _, _, _, unlabeled = corpus
    assert process_dataset(unlabeled) == 12
    rows = db.session.execute(
        db.select(Comment).filter_by(dataset_id=unlabeled)
    ).scalars().all()
    assert all(row.cleaned_text is not None for row in rows)
    assert all(row.manual_label is None for row in rows)


def test_unknown_label_drops_only_that_row():
    content = 'isi,label\nbagus sekali,Positif\nsalah ketik,Positf\nnetral saja,\n'
    rows, summary = parse_csv(io.BytesIO(content.encode('utf-8')), 'isi', 'label')
    assert [row[2] for row in rows] == ['Positif', None]
    assert summary['rejected'] == 1
