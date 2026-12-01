"""Separate annotator dataset: train from one CSV, evaluate on a different one."""
import os

import pytest

from app import create_app
from app.extensions import db
from app.models import Comment, Dataset, Prediction, User
from app.services.preprocessing_service import PREPROCESSING_VERSION
from app.services.training_service import (
    TrainingError, create_split, run_evaluation, run_tfidf, run_training,
)

CLASSES = ('Negatif', 'Netral', 'Positif')


def _comment(dataset_id, number, label, text, *, manual):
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
def split_corpus(monkeypatch, tmp_path):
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
            owner = User(full_name='Peneliti', email='sep@test.local')
            owner.set_password('secure-password-123')
            db.session.add(owner)
            db.session.flush()

            train = Dataset(
                user_id=owner.id, original_filename='latih.csv',
                stored_filename='sep-latih.csv', file_path='private',
                row_count=24, comment_column='isi', dataset_type='train',
                status='processed',
            )
            db.session.add(train)
            db.session.flush()
            number = 2
            for label in CLASSES:
                for suffix in ('satu', 'dua', 'tiga', 'empat'):
                    db.session.add(_comment(train.id, number, label,
                                            f'latih {label.lower()} {suffix}', manual=True))
                    number += 1

            # Annotator dataset: different wording so it is genuinely out-of-sample.
            test = Dataset(
                user_id=owner.id, original_filename='anotator.csv',
                stored_filename='sep-anotator.csv', file_path='private',
                row_count=9, comment_column='komentar', label_column='label',
                dataset_type='test', status='processed',
            )
            db.session.add(test)
            db.session.flush()
            number = 2
            for label in CLASSES:
                for suffix in ('satu', 'dua', 'tiga'):
                    db.session.add(_comment(test.id, number, label,
                                            f'anotator {label.lower()} {suffix}', manual=True))
                    number += 1

            db.session.commit()
            yield app, owner.id, train.id, test.id
        finally:
            db.session.remove()
            db.drop_all()


def test_separate_dataset_globals_train_and_test(split_corpus):
    _, owner_id, train_id, test_id = split_corpus
    run = create_split(train_id, owner_id, '80:20', test_source='manual',
                       test_dataset_id=test_id)
    assert run.dataset_id == train_id
    assert run.test_dataset_id == test_id
    # Every usable training row is used: the ratio does not shrink the train pool.
    assert run.train_size == 12
    assert run.test_size == 9
    assert run.split_config['evaluation_kind'] == 'anotator'
    assert run.split_config['holdout_source'] == 'separate_dataset'

    rows = {
        int(c.id): c
        for c in db.session.execute(
            db.select(Comment).filter(
                Comment.id.in_(run.split_indices['train'] + run.split_indices['holdout'])
            )
        ).scalars()
    }
    assert all(rows[int(i)].dataset_id == train_id for i in run.split_indices['train'])
    assert all(rows[int(i)].dataset_id == test_id for i in run.split_indices['holdout'])


def test_separate_dataset_drops_shared_text_instead_of_failing(split_corpus):
    """Overlapping rows are removed and reported, so the run still completes."""
    _, owner_id, train_id, test_id = split_corpus
    baseline = create_split(train_id, owner_id, '80:20', test_source='manual',
                            test_dataset_id=test_id)
    baseline_test = baseline.test_size

    leaked = db.session.execute(
        db.select(Comment).filter_by(dataset_id=train_id).limit(1)
    ).scalars().one()
    db.session.add(_comment(test_id, 99, 'Positif', leaked.comment_text, manual=True))
    db.session.commit()

    run = create_split(train_id, owner_id, '80:20', test_source='manual',
                       test_dataset_id=test_id)
    assert run.test_size == baseline_test
    assert run.split_config['dropped_count'] == 1
    dropped = run.split_config['dropped_rows']
    assert dropped[0]['row_number'] == 99
    assert 'data latih' in run.split_config['warning']
    kept_ids = set(run.split_indices['holdout'])
    assert leaked.comment_text.strip().casefold() not in {
        row.cleaned_text.strip().casefold()
        for row in db.session.execute(
            db.select(Comment).filter(Comment.id.in_(kept_ids))
        ).scalars()
    }


def test_separate_dataset_fails_when_everything_overlaps(split_corpus):
    _, owner_id, train_id, test_id = split_corpus
    # Replace the annotator set with copies of training rows only.
    for row in db.session.execute(
        db.select(Comment).filter_by(dataset_id=test_id)
    ).scalars():
        db.session.delete(row)
    db.session.commit()
    train_rows = db.session.execute(
        db.select(Comment).filter_by(dataset_id=train_id).limit(3)
    ).scalars().all()
    for index, source in enumerate(train_rows, start=2):
        db.session.add(_comment(test_id, index, source.sentiment_label,
                                source.comment_text, manual=True))
    db.session.commit()

    with pytest.raises(TrainingError) as excinfo:
        create_split(train_id, owner_id, '80:20', test_source='manual',
                     test_dataset_id=test_id)
    assert 'tidak ada data uji independen' in str(excinfo.value)


def test_separate_dataset_requires_manual_labels(split_corpus):
    _, owner_id, train_id, _ = split_corpus
    empty = Dataset(
        user_id=owner_id, original_filename='kosong.csv',
        stored_filename='sep-kosong.csv', file_path='private',
        row_count=3, comment_column='isi', dataset_type='test', status='processed',
    )
    db.session.add(empty)
    db.session.flush()
    for index, label in enumerate(CLASSES, start=2):
        db.session.add(_comment(empty.id, index, label,
                                f'kosong {label.lower()} tanpa label', manual=False))
    db.session.commit()
    with pytest.raises(TrainingError) as excinfo:
        create_split(train_id, owner_id, '80:20', test_source='manual',
                     test_dataset_id=empty.id)
    assert 'label manual' in str(excinfo.value)


def test_manual_train_source_with_separate_dataset_predicts_target(split_corpus):
    """Manual training + an unlabeled target dataset is scenario B: predict, no accuracy."""
    _, owner_id, train_id, test_id = split_corpus
    unlabeled = Dataset(
        user_id=owner_id, original_filename='target.csv',
        stored_filename='sep-target.csv', file_path='private',
        row_count=3, comment_column='isi', dataset_type='train', status='processed',
    )
    db.session.add(unlabeled)
    db.session.flush()
    for index, label in enumerate(CLASSES, start=2):
        db.session.add(_comment(unlabeled.id, index, label,
                                f'target {label.lower()} tanpa label', manual=False))
    db.session.commit()

    # An unannotated dataset cannot be used as the training dataset in scenario B.
    with pytest.raises(TrainingError) as excinfo:
        create_split(unlabeled.id, owner_id, '80:20', test_source='manual',
                     train_source='manual', test_dataset_id=train_id)
    assert 'berlabel anotator' in str(excinfo.value)

    # Annotator data as the training dataset is accepted and yields predictions.
    run = create_split(test_id, owner_id, '80:20', test_source='manual',
                       train_source='manual', test_dataset_id=unlabeled.id)
    assert run.split_config['evaluation_kind'] == 'prediction_only'
    assert run.split_config['test_source'] == 'unlabeled'
    assert run.test_dataset_id == unlabeled.id
    assert run.split_indices['target']
    assert run.split_indices['holdout'] == []


def test_separate_dataset_evaluation_uses_annotator_labels(split_corpus):
    app, owner_id, train_id, test_id = split_corpus
    run = create_split(train_id, owner_id, '80:20', test_source='manual',
                       test_dataset_id=test_id)
    run_tfidf(run, app.config['MODEL_FOLDER'])
    run_training(run, app.config['MODEL_FOLDER'])
    run_evaluation(run, app.config['MODEL_FOLDER'])

    predictions = db.session.execute(
        db.select(Prediction).filter_by(model_run_id=run.id, source='evaluation')
    ).scalars().all()
    assert len(predictions) == 9
    rows = {
        int(c.id): c
        for c in db.session.execute(
            db.select(Comment).filter(
                Comment.id.in_([p.comment_id for p in predictions])
            )
        ).scalars()
    }
    for prediction in predictions:
        comment = rows[int(prediction.comment_id)]
        assert comment.dataset_id == test_id
        assert prediction.actual_label == comment.manual_label
