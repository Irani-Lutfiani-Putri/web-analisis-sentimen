"""Split, TF-IDF, SVM training, and evaluation as separate persisted stages."""
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
from scipy import sparse
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import (
    accuracy_score, classification_report, confusion_matrix,
    precision_recall_fscore_support,
)
from sklearn.model_selection import train_test_split
from sklearn.svm import SVC, LinearSVC

from app.extensions import db
from app.models import Comment, Dataset, ModelRun, Prediction
from app.services.preprocessing_service import PREPROCESSING_VERSION, process_dataset

CLASSES = ['Negatif', 'Netral', 'Positif']
RATIOS = {'70:30': 0.30, '80:20': 0.20, '90:10': 0.10}
RANDOM_STATE = 42

DEFAULT_SVM_MODEL = 'linear_svc'
SVM_MODELS = {
    'linear_svc': {
        'label': 'SVM Linear (LinearSVC, C=1.0)',
        'description': 'Hyperplane linear one-vs-rest (f(x) = w^T x + b).',
        'estimator': 'LinearSVC',
        'kernel': 'linear',
        'C': 1.0,
        'class_weight': 'balanced',
        'multi_class': 'ovr',
    },
    'svc_linear': {
        'label': 'SVC Kernel Linear (C=1.0)',
        'description': 'SVM one-vs-one dengan kernel linear dan support vector.',
        'estimator': 'SVC',
        'kernel': 'linear',
        'C': 1.0,
        'class_weight': 'balanced',
        'multi_class': 'ovo',
    },
    'svc_rbf': {
        'label': 'SVC Kernel RBF (C=1.0, gamma=scale)',
        'description': 'Kernel Radial Basis Function untuk pola non-linear.',
        'estimator': 'SVC',
        'kernel': 'rbf',
        'C': 1.0,
        'gamma': 'scale',
        'class_weight': 'balanced',
        'multi_class': 'ovo',
    },
    'svc_poly': {
        'label': 'SVC Kernel Polynomial (degree=3, C=1.0)',
        'description': 'Kernel polinomial derajat 3.',
        'estimator': 'SVC',
        'kernel': 'poly',
        'degree': 3,
        'C': 1.0,
        'gamma': 'scale',
        'class_weight': 'balanced',
        'multi_class': 'ovo',
    },
    'svc_sigmoid': {
        'label': 'SVC Kernel Sigmoid (C=1.0)',
        'description': 'Kernel sigmoid.',
        'estimator': 'SVC',
        'kernel': 'sigmoid',
        'C': 1.0,
        'gamma': 'scale',
        'class_weight': 'balanced',
        'multi_class': 'ovo',
    },
}

# Labels come from human annotators only (``manual_label``).
TEST_SOURCES = {'manual': 'Anotasi Manual'}
TRAIN_SOURCES = {'manual': 'Anotasi Manual'}
DEFAULT_TEST_SOURCE = 'manual'
DEFAULT_TRAIN_SOURCE = 'manual'


class TrainingError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc)


def train_model(texts, labels, *, manual_indices=None, random_state=42):
    """Legacy one-shot helper kept for prediction unit tests."""
    if len(texts) != len(labels) or not texts or set(labels) != set(CLASSES):
        raise TrainingError('Data training harus memiliki tiga kelas valid')
    if manual_indices is None:
        raise TrainingError('Data uji berlabel manual independen wajib disediakan')
    manual_indices = set(manual_indices)
    if any(not isinstance(i, int) or i < 0 or i >= len(texts) for i in manual_indices):
        raise TrainingError('Indeks label manual tidak valid')
    manual_labels = Counter(labels[i] for i in manual_indices)
    if any(manual_labels[c] < 1 for c in CLASSES):
        raise TrainingError('Data uji manual belum mencakup tiga kelas')
    test_ids = sorted(manual_indices)
    train_ids = [i for i in range(len(texts)) if i not in manual_indices]
    if not train_ids or set(labels[i] for i in train_ids) != set(CLASSES):
        raise TrainingError('Data training belum mencakup tiga kelas setelah holdout manual')
    train_texts = [texts[i] for i in train_ids]
    test_texts = [texts[i] for i in test_ids]
    if {text.strip().casefold() for text in train_texts} & {text.strip().casefold() for text in test_texts}:
        raise TrainingError('Teks duplikat antara data training dan data uji manual')
    if len({text.strip().casefold() for text in test_texts}) != len(test_texts):
        raise TrainingError('Teks duplikat dalam data uji manual')
    if len({text.strip().casefold() for text in train_texts}) != len(train_texts):
        raise TrainingError('Teks duplikat dalam data training')

    y_train = [labels[i] for i in train_ids]
    y_test = [labels[i] for i in test_ids]
    try:
        vectorizer = TfidfVectorizer()
        x_train = vectorizer.fit_transform(train_texts)
        x_test = vectorizer.transform(test_texts)
        model = SVC(kernel='linear', C=1.0)
        model.fit(x_train, y_train)
        predicted = model.predict(x_test)
    except ValueError as exc:
        raise TrainingError('Teks atau kelas tidak cukup untuk pelatihan SVM') from exc
    matrix = confusion_matrix(y_test, predicted, labels=CLASSES)
    precision, recall, f1, _ = precision_recall_fscore_support(
        y_test, predicted, labels=CLASSES, average='macro', zero_division=0,
    )
    return {
        'model': model, 'vectorizer': vectorizer, 'matrix': matrix,
        'class_order': CLASSES, 'train_size': len(train_ids), 'test_size': len(test_ids),
        'accuracy': accuracy_score(y_test, predicted), 'precision_macro': precision,
        'recall_macro': recall, 'f1_macro': f1,
        'report': classification_report(
            y_test, predicted, labels=CLASSES, output_dict=True, zero_division=0,
        ),
        'test_ids': test_ids, 'train_ids': train_ids, 'random_state': random_state,
    }


def _dataset(dataset_id, owner_id):
    dataset = db.session.get(Dataset, dataset_id)
    if not dataset or dataset.user_id != owner_id:
        raise TrainingError('Dataset tidak ditemukan')
    if dataset.status != 'processed':
        raise TrainingError('Dataset belum selesai preprocessing')
    return dataset


def _is_manual(comment):
    """True when the row carries a label written by a human annotator."""
    return (
        comment.manual_label in CLASSES
        and comment.sentiment_label == comment.manual_label
    )


def _eligible_comments(dataset_id):
    """Deduplicate the annotator pool used for a stratified ratio split.

    Only rows with a current-preprocessing text and an annotator label
    (``manual_label``) are training material. Duplicate texts are collapsed; a
    duplicate whose labels disagree is dropped entirely because there is no
    ground truth to choose between them.
    """
    rows = db.session.execute(
        db.select(Comment).filter_by(dataset_id=dataset_id).order_by(Comment.id)
    ).scalars().all()
    candidates = [
        comment for comment in rows
        if comment.cleaned_text and comment.cleaned_text.strip()
        and comment.manual_label in CLASSES
    ]
    raw = [comment for comment in candidates if comment.preprocessing_version == PREPROCESSING_VERSION]
    stale = len(candidates) - len(raw)

    by_text = {}
    duplicates = 0
    conflicts = set()
    for comment in raw:
        key = comment.cleaned_text.strip().casefold()
        if key in by_text:
            duplicates += 1
            if by_text[key].manual_label != comment.manual_label:
                conflicts.add(key)
            continue
        by_text[key] = comment

    unique = [comment for key, comment in by_text.items() if key not in conflicts]
    counts = Counter(comment.manual_label for comment in unique)
    distribution = {label: int(counts.get(label, 0)) for label in CLASSES}
    missing = [label for label in CLASSES if distribution[label] == 0]
    active_classes = [label for label in CLASSES if distribution[label] >= 2]
    low_classes = [label for label in CLASSES if distribution[label] == 1]
    if len(active_classes) < 2:
        if stale:
            message = 'Sebagian komentar belum memakai versi preprocessing terbaru. Jalankan preprocessing ulang.'
        else:
            message = ('Data anotator memerlukan minimal dua kelas dengan masing-masing '
                       'minimal 2 komentar unik. Beri label manual di halaman Review dan Label.')
    elif low_classes:
        message = 'Kelas anotator ' + ', '.join(low_classes) + ' hanya memiliki 1 komentar unik. Minimal 2 komentar per kelas.'
    else:
        message = ''
    warning = ''
    if not message and missing:
        warning = (
            'Kelas ' + ', '.join(missing)
            + ' belum memiliki label anotator. Model akan dilatih dengan kelas: '
            + ', '.join(active_classes) + '.'
        )
    return unique, {
        'raw': len(raw),
        'unique': len(unique),
        'duplicates': duplicates,
        'conflicts': len(conflicts),
        'counts': distribution,
        'missing': missing,
        'active_classes': active_classes,
        'ready': not message,
        'message': message,
        'warning': warning,
        'stale': stale,
        'manual_total': len(raw),
    }


def dataset_eligibility(dataset_id):
    _, info = _eligible_comments(dataset_id)
    return info


def _distribution(comments):
    counts = Counter(comment.sentiment_label for comment in comments)
    return {label: int(counts.get(label, 0)) for label in CLASSES}


def _annotator_labels(comment):
    """Label written by a human."""
    return comment.manual_label if comment.manual_label in CLASSES else None


def _create_prediction_split(dataset_id, owner_id, ratio, fraction, test_dataset_id):
    """Skenario B: train on the annotator dataset, then predict unlabeled comments.

    Every usable annotator row trains the model (no corpus in the annotator set is
    held out), and the target dataset's rows with no label become the prediction
    corpus. Because those rows carry no ground truth, this run reports a prediction
    distribution only — ``evaluation_kind='prediction_only'`` and no accuracy.
    """
    test_dataset = db.session.get(Dataset, test_dataset_id)
    if not test_dataset or test_dataset.user_id != owner_id:
        raise TrainingError('Dataset target prediksi tidak ditemukan')
    if test_dataset.status != 'processed':
        raise TrainingError('Dataset target prediksi belum selesai preprocessing')

    train_rows = db.session.execute(
        db.select(Comment).filter_by(dataset_id=dataset_id).order_by(Comment.id)
    ).scalars().all()
    annotated = [
        comment for comment in train_rows
        if comment.cleaned_text and comment.cleaned_text.strip()
        and _annotator_labels(comment) is not None
        and comment.preprocessing_version == PREPROCESSING_VERSION
    ]
    if not annotated:
        raise TrainingError(
            'Dataset latih belum memiliki komentar berlabel anotator yang sudah '
            'dipreprocessing. Unggah CSV anotator sebagai dataset latih.'
        )

    by_text = {}
    duplicates = 0
    conflicts = set()
    for comment in annotated:
        key = comment.cleaned_text.strip().casefold()
        if key in by_text:
            duplicates += 1
            if _annotator_labels(by_text[key]) != _annotator_labels(comment):
                conflicts.add(key)
            continue
        by_text[key] = comment
    unique = [comment for key, comment in by_text.items() if key not in conflicts]

    counts = Counter(_annotator_labels(comment) for comment in unique)
    distribution = {label: int(counts.get(label, 0)) for label in CLASSES}
    active_classes = [label for label in CLASSES if distribution[label] >= 2]
    if len(active_classes) < 2:
        raise TrainingError(
            'Label anotator memerlukan minimal dua kelas dengan masing-masing minimal '
            '2 komentar unik untuk melatih model.'
        )
    missing = [label for label in CLASSES if distribution[label] == 0]

    target_rows = db.session.execute(
        db.select(Comment).filter_by(dataset_id=test_dataset_id).order_by(Comment.id)
    ).scalars().all()
    train_texts = {c.cleaned_text.strip().casefold() for c in unique}
    targets = [
        comment for comment in target_rows
        if comment.cleaned_text and comment.cleaned_text.strip()
        and comment.preprocessing_version == PREPROCESSING_VERSION
        and comment.cleaned_text.strip().casefold() not in train_texts
    ]
    if not targets:
        raise TrainingError(
            'Tidak ada komentar target yang bisa diprediksi. Dataset target harus '
            'sudah dipreprocessing dan berisi komentar berbeda dari data latih.'
        )

    warnings = []
    if missing:
        warnings.append('Kelas ' + ', '.join(missing) + ' tidak ada pada data latih anotator.')
    if len(active_classes) < len(CLASSES):
        warnings.append(
            'Model hanya dilatih dengan kelas: ' + ', '.join(active_classes)
            + '. Prediksi tidak akan memuat kelas lain.'
        )
    warnings.append(
        'Hasil ini berupa sebaran prediksi, bukan akurasi: komentar target tidak '
        'memiliki label pembanding.'
    )

    run = ModelRun(
        user_id=owner_id,
        dataset_id=dataset_id,
        test_dataset_id=test_dataset.id,
        experiment_name='SVM linear',
        split_ratio=ratio,
        random_state=RANDOM_STATE,
        split_config={
            'ratio': ratio,
            'test_size': fraction,
            'random_state': RANDOM_STATE,
            'stratified': False,
            'classes': active_classes,
            'missing_classes': missing,
            'preprocessing_version': PREPROCESSING_VERSION,
            'raw_rows': len(annotated),
            'unique_rows': len(unique),
            'duplicates': duplicates,
            'conflicts': len(conflicts),
            'train_source': 'manual',
            'test_source': 'unlabeled',
            'evaluation_kind': 'prediction_only',
            'holdout_source': 'unlabeled_target',
            'test_dataset_id': int(test_dataset.id),
            'test_dataset_name': test_dataset.original_filename,
            'holdout_rows': 0,
            'holdout_distribution': {label: 0 for label in CLASSES},
            'holdout_missing_classes': list(CLASSES),
            'target_rows': len(targets),
            'internal_rows': 0,
            'internal_distribution': {label: 0 for label in CLASSES},
            'warning': ' '.join(warnings),
        },
        split_indices={
            'train': [int(comment.id) for comment in unique],
            'internal': [],
            'holdout': [],
            'target': [int(comment.id) for comment in targets],
        },
        train_size=len(unique),
        test_size=len(targets),
        train_distribution=distribution,
        test_distribution={label: 0 for label in CLASSES},
        vectorizer_config={'type': 'TfidfVectorizer'},
        svm_config={'kernel': 'linear', 'C': 1.0},
        split_at=_now(),
        status='split',
    )
    db.session.add(run)
    db.session.commit()
    return run


def _create_manual_split(dataset_id, owner_id, ratio, fraction):
    """Skenario C: train and test both come from annotator labels only.

    The annotator rows are split stratified by the chosen ratio.
    """
    rows = db.session.execute(
        db.select(Comment).filter_by(dataset_id=dataset_id).order_by(Comment.id)
    ).scalars().all()
    annotated = [
        comment for comment in rows
        if comment.cleaned_text and comment.cleaned_text.strip()
        and _annotator_labels(comment) is not None
        and comment.preprocessing_version == PREPROCESSING_VERSION
    ]
    if not annotated:
        raise TrainingError(
            'Belum ada komentar berlabel anotator yang sudah dipreprocessing. '
            'Beri label manual di halaman Review dan Label, lalu jalankan preprocessing ulang.'
        )

    # Collapse duplicate texts inside the annotator pool; conflicting labels are dropped.
    by_text = {}
    duplicates = 0
    conflicts = set()
    for comment in annotated:
        key = comment.cleaned_text.strip().casefold()
        if key in by_text:
            duplicates += 1
            if _annotator_labels(by_text[key]) != _annotator_labels(comment):
                conflicts.add(key)
            continue
        by_text[key] = comment
    unique = [comment for key, comment in by_text.items() if key not in conflicts]

    counts = Counter(_annotator_labels(comment) for comment in unique)
    distribution = {label: int(counts.get(label, 0)) for label in CLASSES}
    active_classes = [label for label in CLASSES if distribution[label] >= 2]
    low_classes = [label for label in CLASSES if distribution[label] == 1]
    if len(active_classes) < 2:
        raise TrainingError(
            'Label anotator memerlukan minimal dua kelas dengan masing-masing minimal '
            '2 komentar unik untuk dijadikan data latih dan data uji.'
        )
    if low_classes:
        raise TrainingError(
            'Kelas anotator ' + ', '.join(low_classes)
            + ' hanya memiliki 1 komentar unik. Minimal 2 komentar per kelas.'
        )
    missing = [label for label in CLASSES if distribution[label] == 0]

    labels = [_annotator_labels(comment) for comment in unique]
    try:
        train_positions, test_positions = train_test_split(
            list(range(len(unique))),
            test_size=fraction,
            random_state=RANDOM_STATE,
            stratify=labels,
        )
    except ValueError as exc:
        raise TrainingError(
            'Data anotator belum memenuhi syarat stratified split untuk rasio ' + ratio
            + '. Tambah label manual per kelas atau pilih rasio lain.'
        ) from exc

    train_comments = [unique[index] for index in train_positions]
    test_comments = [unique[index] for index in test_positions]
    train_distribution = Counter(_annotator_labels(c) for c in train_comments)
    test_distribution = Counter(_annotator_labels(c) for c in test_comments)
    for label in active_classes:
        if train_distribution.get(label, 0) == 0 or test_distribution.get(label, 0) == 0:
            raise TrainingError(
                'Split anotator belum menghasilkan kelas aktif pada data latih dan data uji. '
                'Pilih rasio lain atau tambah label manual.'
            )

    run = ModelRun(
        user_id=owner_id,
        dataset_id=dataset_id,
        experiment_name='SVM linear',
        split_ratio=ratio,
        random_state=RANDOM_STATE,
        split_config={
            'ratio': ratio,
            'test_size': fraction,
            'random_state': RANDOM_STATE,
            'stratified': True,
            'classes': active_classes,
            'missing_classes': missing,
            'preprocessing_version': PREPROCESSING_VERSION,
            'raw_rows': len(annotated),
            'unique_rows': len(unique),
            'duplicates': duplicates,
            'conflicts': len(conflicts),
            'train_source': 'manual',
            'test_source': 'manual',
            'evaluation_kind': 'anotator',
            'holdout_source': 'ratio_anotator',
            'holdout_rows': len(test_comments),
            'holdout_distribution': {label: int(test_distribution.get(label, 0)) for label in CLASSES},
            'holdout_missing_classes': missing,
            'internal_rows': 0,
            'internal_distribution': {label: 0 for label in CLASSES},
        },
        split_indices={
            'train': [int(comment.id) for comment in train_comments],
            'internal': [],
            'holdout': [int(comment.id) for comment in test_comments],
        },
        train_size=len(train_comments),
        test_size=len(test_comments),
        train_distribution={label: int(train_distribution.get(label, 0)) for label in CLASSES},
        test_distribution={label: int(test_distribution.get(label, 0)) for label in CLASSES},
        vectorizer_config={'type': 'TfidfVectorizer'},
        svm_config={'kernel': 'linear', 'C': 1.0},
        split_at=_now(),
        status='split',
    )
    db.session.add(run)
    db.session.commit()
    return run


def _annotator_rows(rows, dataset_id):
    """Rows usable as independent test data: human labels on current preprocessing."""
    return [
        comment for comment in rows
        if comment.dataset_id == dataset_id
        and comment.cleaned_text and comment.cleaned_text.strip()
        and _annotator_labels(comment) is not None
        and comment.preprocessing_version == PREPROCESSING_VERSION
    ]


def _load_test_dataset(test_dataset_id, owner_id, train_comments):
    """Independent annotator dataset used as the evaluation set.

    The CSV anotator is meant to hold comments different from the training CSV.
    Rows whose text also appears in the training pool are removed instead of
    failing the whole run: they are not out-of-sample, so counting them would
    inflate accuracy. The removed rows are returned so the UI can report them and
    the figure stays honest. Training stops only when nothing usable remains.
    """
    test_dataset = db.session.get(Dataset, test_dataset_id)
    if not test_dataset or test_dataset.user_id != owner_id:
        raise TrainingError('Dataset anotator tidak ditemukan')
    if test_dataset.status != 'processed':
        raise TrainingError('Dataset anotator belum selesai preprocessing')
    rows = db.session.execute(
        db.select(Comment).filter_by(dataset_id=test_dataset_id).order_by(Comment.id)
    ).scalars().all()
    annotated = _annotator_rows(rows, test_dataset_id)
    if not annotated:
        raise TrainingError(
            'Dataset anotator belum memiliki label manual yang sudah dipreprocessing. '
            'Isi kolom label saat import, lalu jalankan preprocessing pada dataset anotator.'
        )
    train_texts = {c.cleaned_text.strip().casefold() for c in train_comments}
    kept, dropped = [], []
    seen = set()
    for comment in annotated:
        key = comment.cleaned_text.strip().casefold()
        if key in train_texts:
            dropped.append(comment)
            continue
        if key in seen:
            # Duplicate inside the annotator set carries no extra information.
            dropped.append(comment)
            continue
        seen.add(key)
        kept.append(comment)
    if not kept:
        raise TrainingError(
            'Seluruh komentar pada dataset anotator juga muncul di dataset latih, '
            'sehingga tidak ada data uji independen yang tersisa. '
            'Gunakan CSV anotator berisi komentar yang belum ada di data latih.'
        )
    return test_dataset, kept, dropped


def _create_separate_split(dataset_id, owner_id, ratio, fraction, test_dataset_id):
    """Train on every usable row of ``dataset_id``; test on the annotator dataset.

    No ratio split happens between the two datasets — they hold different comments,
    so all training rows are used and all annotated rows are evaluated. The ratio is
    still recorded and applied only to keep an internal validation slice for
    reporting, never to shrink the training pool.
    """
    unique, info = _eligible_comments(dataset_id)
    if not info['ready']:
        raise TrainingError(info['message'])

    test_dataset, holdout, dropped = _load_test_dataset(test_dataset_id, owner_id, unique)

    train_distribution = _distribution(unique)
    holdout_distribution = Counter(_annotator_labels(c) for c in holdout)
    holdout_counts = {label: int(holdout_distribution.get(label, 0)) for label in CLASSES}
    holdout_missing = [label for label in CLASSES if holdout_counts[label] == 0]

    train_texts = {c.cleaned_text.strip().casefold() for c in unique}
    holdout_texts = {c.cleaned_text.strip().casefold() for c in holdout}
    if len(holdout_texts) != len(holdout):
        raise TrainingError('Teks duplikat di dalam dataset anotator')

    active_classes = [label for label in CLASSES if train_distribution[label] >= 2]
    overlap_classes = [label for label in active_classes if holdout_counts[label] == 0]
    warnings = []
    if overlap_classes:
        warnings.append(
            'Kelas ' + ', '.join(overlap_classes) + ' tidak ada pada dataset anotator, '
            'sehingga evaluasi hanya mengukur kelas yang tersedia.'
        )
    if dropped:
        warnings.append(
            f'{len(dropped)} baris dataset anotator dikeluarkan karena teksnya juga ada '
            'pada data latih, sehingga tidak sah sebagai data uji.'
        )
    warning = ' '.join(warnings)
    dropped_rows = [
        {
            'row_number': comment.row_number,
            'label': _annotator_labels(comment),
            'text': comment.comment_text[:200],
        }
        for comment in dropped
    ]

    run = ModelRun(
        user_id=owner_id,
        dataset_id=dataset_id,
        test_dataset_id=test_dataset.id,
        experiment_name='SVM linear',
        split_ratio=ratio,
        random_state=RANDOM_STATE,
        split_config={
            'ratio': ratio,
            'test_size': fraction,
            'random_state': RANDOM_STATE,
            'stratified': False,
            'classes': active_classes,
            'missing_classes': info['missing'],
            'preprocessing_version': PREPROCESSING_VERSION,
            'raw_rows': info['raw'],
            'unique_rows': info['unique'],
            'duplicates': info['duplicates'],
            'conflicts': info['conflicts'],
            'train_source': 'manual',
            'test_source': 'manual',
            'evaluation_kind': 'anotator',
            'holdout_source': 'separate_dataset',
            'test_dataset_id': int(test_dataset.id),
            'test_dataset_name': test_dataset.original_filename,
            'holdout_rows': len(holdout),
            'holdout_distribution': holdout_counts,
            'holdout_missing_classes': holdout_missing,
            'dropped_rows': dropped_rows,
            'dropped_count': len(dropped_rows),
            'internal_rows': 0,
            'internal_distribution': {label: 0 for label in CLASSES},
            'warning': warning,
        },
        split_indices={
            'train': [int(comment.id) for comment in unique],
            'internal': [],
            'holdout': [int(comment.id) for comment in holdout],
        },
        train_size=len(unique),
        test_size=len(holdout),
        train_distribution=train_distribution,
        test_distribution=holdout_counts,
        vectorizer_config={'type': 'TfidfVectorizer'},
        svm_config={'kernel': 'linear', 'C': 1.0},
        split_at=_now(),
        status='split',
    )
    db.session.add(run)
    db.session.commit()
    return run


def create_split(dataset_id, owner_id, ratio, test_source=DEFAULT_TEST_SOURCE,
                 train_source=DEFAULT_TRAIN_SOURCE, test_dataset_id=None):
    """Create a persistent split whose label sources are recorded on the run.

    ``test_dataset_id`` names a separate annotator dataset. Rows from that dataset
    become the test set outright (no ratio split), and every training row is used
    for training, because the two CSVs are meant to hold different comments.

    Without ``test_dataset_id`` the annotator rows inside the same dataset are
    split stratified by ``ratio``. Labels always come from the annotator.
    """
    fraction = RATIOS.get(ratio)
    if fraction is None:
        raise TrainingError('Rasio split tidak valid')
    if train_source not in TRAIN_SOURCES or test_source not in TEST_SOURCES:
        raise TrainingError('Sumber label tidak valid; label hanya berasal dari anotator')
    _dataset(dataset_id, owner_id)

    if test_dataset_id:
        target = db.session.get(Dataset, test_dataset_id)
        if target and target.user_id == owner_id and target.dataset_type == 'test':
            return _create_separate_split(dataset_id, owner_id, ratio, fraction,
                                          test_dataset_id)
        return _create_prediction_split(dataset_id, owner_id, ratio, fraction,
                                        test_dataset_id)

    # Scenario C: train and test both come from annotated rows inside this dataset.
    return _create_manual_split(dataset_id, owner_id, ratio, fraction)


def _create_internal_unused(dataset_id, owner_id, ratio, fraction):
    """Legacy internal-consistency split: no longer reachable, labels are annotator-only.

    Kept only so old imports keep resolving; ``create_split`` never calls it.
    """
    unique, info = _eligible_comments(dataset_id)
    if not info['ready']:
        raise TrainingError(info['message'])
    holdout = []

    labels = [comment.manual_label for comment in unique]
    positions = list(range(len(unique)))
    try:
        train_positions, test_positions = train_test_split(
            positions,
            test_size=fraction,
            random_state=RANDOM_STATE,
            stratify=labels,
        )
    except ValueError as exc:
        raise TrainingError('Data belum memenuhi syarat stratified split') from exc

    train_comments = [unique[index] for index in train_positions]
    internal_comments = [unique[index] for index in test_positions]
    train_distribution = _distribution(train_comments)
    internal_distribution = _distribution(internal_comments)
    if any(
        train_distribution[label] == 0 or internal_distribution[label] == 0
        for label in info['active_classes']
    ):
        raise TrainingError('Split belum menghasilkan semua kelas aktif pada data training dan validasi internal')

    holdout_distribution = _distribution(holdout)

    run = ModelRun(
        user_id=owner_id,
        dataset_id=dataset_id,
        experiment_name='SVM linear',
        split_ratio=ratio,
        random_state=RANDOM_STATE,
        split_config={
            'ratio': ratio,
            'test_size': fraction,
            'random_state': RANDOM_STATE,
            'stratified': True,
            'classes': info['active_classes'],
            'missing_classes': info['missing'],
            'preprocessing_version': PREPROCESSING_VERSION,
            'raw_rows': info['raw'],
            'unique_rows': info['unique'],
            'duplicates': info['duplicates'],
            'conflicts': info['conflicts'],
            'train_source': 'manual',
            'test_source': 'manual',
            'evaluation_kind': 'anotator',
            'holdout_source': 'ratio_anotator',
            'holdout_rows': len(holdout),
            'holdout_distribution': holdout_distribution,
            'holdout_missing_classes': info['missing'],
            'internal_rows': len(internal_comments),
            'internal_distribution': internal_distribution,
        },
        split_indices={
            'train': [int(comment.id) for comment in train_comments],
            'internal': [int(comment.id) for comment in internal_comments],
            'holdout': [int(comment.id) for comment in holdout],
        },
        train_size=len(train_comments),
        test_size=len(holdout) or len(internal_comments),
        train_distribution=train_distribution,
        test_distribution=holdout_distribution if holdout else internal_distribution,
        vectorizer_config={'type': 'TfidfVectorizer'},
        svm_config={'kernel': 'linear', 'C': 1.0},
        split_at=_now(),
        status='split',
    )
    db.session.add(run)
    db.session.commit()
    return run


def active_run(dataset_id, owner_id):
    return db.session.execute(
        db.select(ModelRun).filter(
            ModelRun.dataset_id == dataset_id,
            ModelRun.user_id == owner_id,
            ModelRun.split_at.is_not(None),
        ).order_by(ModelRun.id.desc())
    ).scalars().first()


def _run_folder(run, storage):
    folder = Path(storage).resolve() / str(run.id)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _load_split_comments(run):
    """Return the training rows and the annotator-labelled test rows of the split.

    The test rows are the holdout carved from annotator labels, so evaluation
    measures the model against human labels, never against its own training labels.
    """
    indices = run.split_indices or {}
    train_ids = [int(value) for value in indices.get('train', [])]
    test_ids = [int(value) for value in indices.get('holdout', [])]
    if not train_ids:
        raise TrainingError('Split Data belum tersedia')
    if not test_ids:
        raise TrainingError('Data uji anotator belum tersedia pada split ini')
    if set(train_ids) & set(test_ids):
        raise TrainingError('Data training dan testing tidak boleh beririsan')

    wanted = train_ids + test_ids
    rows = db.session.execute(
        db.select(Comment).filter(Comment.id.in_(wanted))
    ).scalars().all()
    by_id = {int(comment.id): comment for comment in rows}
    if len(by_id) != len(set(wanted)):
        raise TrainingError('Sebagian komentar pada split tidak ditemukan')

    def valid(comment):
        allowed = {run.dataset_id}
        if run.test_dataset_id:
            allowed.add(run.test_dataset_id)
        return (
            comment.dataset_id in allowed
            and comment.cleaned_text and comment.cleaned_text.strip()
            and comment.manual_label in CLASSES
            and comment.preprocessing_version == PREPROCESSING_VERSION
        )

    train_comments = [by_id[comment_id] for comment_id in train_ids]
    test_comments = [by_id[comment_id] for comment_id in test_ids]
    if not all(valid(comment) for comment in train_comments + test_comments):
        raise TrainingError('Data split tidak lagi memenuhi syarat preprocessing dan label final')
    if {c.cleaned_text.strip().casefold() for c in train_comments} & {
        c.cleaned_text.strip().casefold() for c in test_comments
    }:
        raise TrainingError('Teks yang sama muncul pada data training dan testing')
    return train_comments, test_comments


def _paginate(items, page, page_size):
    total_pages = max(1, -(-len(items) // page_size))
    page = min(max(page or 1, 1), total_pages)
    start = (page - 1) * page_size
    return items[start:start + page_size], page, total_pages, len(items)


def _number(value):
    if value is None:
        return None
    return f'{float(value):.4f}'


def _svm_class_weights(model, feature_count):
    """Return one linear weight vector per class, shape (n_classes, n_features).

    ``SVC(kernel='linear')`` solves one-vs-one by default, so ``dual_coef_`` has
    ``n_classes - 1`` rows and multiplying it by ``support_vectors_`` yields
    pairwise decision boundaries — not per-class weights. Deriving per-class
    weights from it silently drops a class and mislabels the rest.

    Instead, the sign of the one-vs-one votes is converted into an explicit
    one-vs-rest view: each class score is its win count across the pairwise
    duels, and each term's weight is the average margin it contributes to the
    duels that class wins or loses. The result is signed per class, so a term can
    push toward one class and against another.
    """
    classes = [str(label) for label in getattr(model, 'classes_', [])]
    coefficients = getattr(model, 'coef_', None)
    if coefficients is not None:
        array = coefficients.toarray() if sparse.issparse(coefficients) else np.asarray(coefficients, dtype=float)
        if array.ndim == 2 and array.shape[1] == feature_count:
            return array if array.shape[0] == len(classes) else None
    return None


def _pairwise_duels(model, feature_count):
    """Per-class term weights rebuilt from the one-vs-one decision function.

    Returns ``{class: np.ndarray(feature_count)}`` or ``None`` when the model
    is non-linear or its shape cannot be mapped back to features.
    """
    if getattr(model, 'kernel', None) != 'linear':
        return None
    classes = [str(label) for label in getattr(model, 'classes_', [])]
    dual = getattr(model, 'dual_coef_', None)
    support = getattr(model, 'support_vectors_', None)
    if dual is None or support is None or not classes:
        return None
    if getattr(support, 'shape', (0, 0))[1] != feature_count:
        return None
    dual_array = dual.toarray() if sparse.issparse(dual) else np.asarray(dual, dtype=float)
    support_array = support.toarray() if sparse.issparse(support) else np.asarray(support, dtype=float)
    rows = dual_array @ support_array
    if rows.ndim != 2 or rows.shape[1] != feature_count:
        return None

    # SVC stores one row per pair (a, b) with classes_[a] before classes_[b],
    # walking i < j. Rebuild the win direction for each class from those rows.
    per_class = {label: np.zeros(feature_count, dtype=float) for label in classes}
    votes = {label: 0 for label in classes}
    index = 0
    for first in range(len(classes)):
        for second in range(first + 1, len(classes)):
            if index >= rows.shape[0]:
                break
            boundary = rows[index]
            # +boundary leans to the earlier class, -boundary to the later one.
            per_class[classes[first]] += boundary
            per_class[classes[second]] -= boundary
            votes[classes[first]] += 1
            votes[classes[second]] += 1
            index += 1
    for label, count in votes.items():
        if count:
            per_class[label] /= count
    return per_class


def _weight_terms(row, features):
    """Top positive and negative terms of one class weight vector."""
    top = np.argsort(row)[::-1][:10]
    bottom = np.argsort(row)[:10]
    return {
        'positive': [{'term': str(features[i]), 'value': _number(row[i])} for i in top],
        'negative': [
            {'term': str(features[i]), 'value': _number(row[i])}
            for i in bottom if row[i] < 0
        ],
    }


def tfidf_terms_page(run, storage, page, page_size=10):
    """Return the TF-IDF vocabulary with IDF weights and top terms per class."""
    vectorizer_path = Path(run.vectorizer_path or '')
    if not run.tfidf_at or not vectorizer_path.is_file():
        return None
    vectorizer = joblib.load(vectorizer_path)
    features = vectorizer.get_feature_names_out()
    idf = np.asarray(vectorizer.idf_, dtype=float)

    model_path = Path(run.model_path or '')
    weights = {}
    if run.trained_at and model_path.is_file():
        model = joblib.load(model_path)
        coefficients = _svm_class_weights(model, len(features))
        if coefficients is not None:
            classes = [str(label) for label in model.classes_]
            for index, label in enumerate(classes):
                if index >= coefficients.shape[0]:
                    break
                row = coefficients[index]
                weights[label] = _weight_terms(row, features)
        else:
            # One-vs-one SVC stores no per-class coef_; rebuild the duels instead
            # of truncating the class list, which silently dropped the last class.
            duels = _pairwise_duels(model, len(features))
            for label, row in (duels or {}).items():
                weights[label] = _weight_terms(row, features)

    ordered = np.argsort(idf)[::-1]
    items = [
        {
            'index': int(position) + 1,
            'term': str(features[term_index]),
            'idf': _number(idf[term_index]),
        }
        for position, term_index in enumerate(ordered)
    ]
    rows, current, total_pages, total = _paginate(items, page, page_size)
    return {
        'rows': rows,
        'page': current,
        'total_pages': total_pages,
        'total': total,
        'page_size': page_size,
        'weights': weights or {},
        'classes': CLASSES,
    }


def _matrix_row_summary(matrix, features, comment, index, vocab_size):
    """Ringkas satu baris matriks TF-IDF menjadi term berskor tertinggi."""
    row = matrix.getrow(index) if hasattr(matrix, 'getrow') else matrix[index]
    row = row.tocsr()
    nnz = row.nnz
    order = np.argsort(row.data)[::-1][:5] if nnz else []
    terms = [
        {'term': str(features[row.indices[i]]), 'value': _number(row.data[i])}
        for i in order
    ]
    return {
        'row_number': comment.row_number,
        'label': comment.sentiment_label,
        'text': comment.comment_text,
        'cleaned': comment.cleaned_text,
        'nonzero': int(nnz),
        'vocabulary': vocab_size,
        'terms': terms,
    }


def tfidf_matrix_page(run, storage, page, stage='train', page_size=10):
    """Tampilkan matriks TF-IDF per komentar (training atau testing)."""
    folder = Path(storage).resolve() / str(run.id)
    matrix_path = folder / ('train_matrix.npz' if stage == 'train' else 'test_matrix.npz')
    vectorizer_path = Path(run.vectorizer_path or '')
    if not run.tfidf_at or not matrix_path.is_file() or not vectorizer_path.is_file():
        return None
    with np.load(matrix_path) as loaded:
        matrix = sparse.csr_matrix((loaded['data'], loaded['indices'], loaded['indptr']), shape=loaded['shape'])
    features = joblib.load(vectorizer_path).get_feature_names_out()

    split_indices = run.split_indices or {}
    if stage == 'train':
        indices = split_indices.get('train', [])
    else:
        indices = split_indices.get('holdout') or split_indices.get('test') or []
    comment_ids = [int(value) for value in indices]
    comments = db.session.execute(
        db.select(Comment).filter(Comment.id.in_(comment_ids))
    ).scalars().all() if comment_ids else []
    by_id = {int(comment.id): comment for comment in comments}
    ordered = [by_id[comment_id] for comment_id in comment_ids if comment_id in by_id]
    if len(ordered) != matrix.shape[0]:
        return None

    total = matrix.shape[0]
    total_pages = max(1, -(-total // page_size))
    page = min(max(page or 1, 1), total_pages)
    start = (page - 1) * page_size
    rows = [
        _matrix_row_summary(matrix, features, ordered[start + offset], start + offset, matrix.shape[1])
        for offset in range(min(page_size, total - start))
    ]
    return {
        'stage': stage,
        'rows': rows,
        'page': page,
        'total_pages': total_pages,
        'total': total,
        'shape': [int(matrix.shape[0]), int(matrix.shape[1])],
        'density': _number(matrix.nnz / max(matrix.shape[0] * matrix.shape[1], 1)),
    }


def svm_model_summary(run, storage):
    """Ringkasan model terlatih: parameter, jumlah fitur, dan support vector bila ada.

    ``LinearSVC`` (one-vs-rest) tidak menyimpan ``support_``/``dual_coef_``; ia
    menyimpan ``coef_`` berbentuk (n_classes, vocab). ``SVC`` menyimpan keduanya
    tetapi memakai strategi one-vs-one.
    """
    model_path = Path(run.model_path or '')
    if not run.trained_at or not model_path.is_file():
        return None
    model = joblib.load(model_path)
    support = getattr(model, 'support_', None)
    dual = getattr(model, 'dual_coef_', None)
    per_class = {str(label): 0 for label in getattr(model, 'classes_', CLASSES)}
    support_per_class = getattr(model, 'n_support_', None)
    if support_per_class is not None:
        for label, count in zip(model.classes_, support_per_class):
            per_class[str(label)] = int(count)
    support_vectors = getattr(model, 'support_vectors_', None)
    dual_array = None
    if dual is not None:
        dual_array = dual.toarray() if sparse.issparse(dual) else np.asarray(dual)
    coef = getattr(model, 'coef_', None)
    coef_shape = None
    if coef is not None:
        coef_array = coef.toarray() if sparse.issparse(coef) else np.asarray(coef)
        coef_shape = [int(value) for value in coef_array.shape]
    feature_count = None
    if support_vectors is not None and hasattr(support_vectors, 'shape'):
        feature_count = int(support_vectors.shape[1])
    elif coef_shape:
        feature_count = int(coef_shape[1])
    return {
        'algorithm': type(model).__name__,
        'multi_class': 'one-vs-rest' if isinstance(model, LinearSVC) else 'one-vs-one',
        'classes': [str(label) for label in getattr(model, 'classes_', CLASSES)],
        'support_total': int(len(support)) if support is not None else 0,
        'support_per_class': per_class,
        'dual_shape': [int(value) for value in dual_array.shape] if dual_array is not None else None,
        'coef_shape': coef_shape,
        'support_vector_features': feature_count,
        'params': {
            'kernel': getattr(model, 'kernel', 'linear' if isinstance(model, LinearSVC) else '-'),
            'C': getattr(model, 'C', '-'),
            'class_weight': getattr(model, 'class_weight', '-'),
            'gamma': getattr(model, 'gamma', '-'),
        },
    }


def evaluation_rows_page(run, page, page_size=10):
    """Per-comment actual vs predicted rows for the evaluation stage."""
    if not run.evaluated_at:
        return None
    query = db.select(Prediction).filter_by(model_run_id=run.id, source='evaluation')
    total = db.session.scalar(db.select(db.func.count()).select_from(query.subquery()))
    total_pages = max(1, -(-int(total) // page_size))
    page = min(max(page or 1, 1), total_pages)
    predictions = db.session.execute(
        query.order_by(Prediction.row_number.asc(), Prediction.id.asc())
        .offset((page - 1) * page_size).limit(page_size)
    ).scalars().all()
    start = (page - 1) * page_size
    rows = [
        {
            'number': start + offset,
            'row_number': prediction.row_number,
            'text': prediction.input_text,
            'actual': prediction.actual_label,
            'predicted': prediction.predicted_label,
            'correct': prediction.actual_label == prediction.predicted_label,
        }
        for offset, prediction in enumerate(predictions, start=1)
    ]
    return {
        'rows': rows,
        'page': page,
        'total_pages': total_pages,
        'total': int(total),
        'page_size': page_size,
    }


def _is_prediction_run(run):
    """True for scenario B: the 'test' pool is unlabeled and only gets predicted."""
    return (run.split_config or {}).get('evaluation_kind') == 'prediction_only'


def _load_training_comments(run):
    """Training rows for a prediction-only run, read straight from split_indices."""
    ids = [int(value) for value in (run.split_indices or {}).get('train', [])]
    if not ids:
        raise TrainingError('Split Data belum tersedia')
    rows = db.session.execute(
        db.select(Comment).filter(Comment.id.in_(ids))
    ).scalars().all()
    by_id = {int(comment.id): comment for comment in rows}
    if len(by_id) != len(set(ids)):
        raise TrainingError('Sebagian komentar pada split tidak ditemukan')
    comments = [by_id[comment_id] for comment_id in ids]
    if not all(
        comment.cleaned_text and comment.cleaned_text.strip()
        and _annotator_labels(comment) is not None
        and comment.preprocessing_version == PREPROCESSING_VERSION
        for comment in comments
    ):
        raise TrainingError('Data latih tidak lagi memenuhi syarat label dan preprocessing')
    return comments


def _load_target_comments(run):
    """Rows to predict for a prediction-only run (they carry no ground truth)."""
    ids = [int(value) for value in (run.split_indices or {}).get('target', [])]
    if not ids:
        raise TrainingError('Tidak ada komentar target untuk diprediksi')
    rows = db.session.execute(
        db.select(Comment).filter(Comment.id.in_(ids))
    ).scalars().all()
    by_id = {int(comment.id): comment for comment in rows}
    if len(by_id) != len(set(ids)):
        raise TrainingError('Sebagian komentar target tidak ditemukan')
    return [by_id[comment_id] for comment_id in ids]


def run_tfidf(run, storage):
    """Fit TF-IDF on training rows only, then transform the test rows."""
    if not run.split_at:
        raise TrainingError('Split Data belum dijalankan')
    if run.tfidf_at:
        raise TrainingError('TF-IDF sudah dijalankan untuk pipeline ini')
    prediction_only = _is_prediction_run(run)
    if prediction_only:
        train_comments = _load_training_comments(run)
        test_comments = _load_target_comments(run)
    else:
        train_comments, test_comments = _load_split_comments(run)
    try:
        vectorizer = TfidfVectorizer()
        x_train = vectorizer.fit_transform(
            [comment.cleaned_text for comment in train_comments]
        )
        x_test = vectorizer.transform(
            [comment.cleaned_text for comment in test_comments]
        )
    except ValueError as exc:
        raise TrainingError('Teks training belum cukup untuk membentuk vocabulary TF-IDF') from exc

    folder = _run_folder(run, storage)
    vectorizer_path = folder / 'vectorizer.joblib'
    joblib.dump(vectorizer, vectorizer_path)
    sparse.save_npz(folder / 'train_matrix.npz', x_train)
    sparse.save_npz(folder / 'test_matrix.npz', x_test)
    (folder / 'train_labels.json').write_text(
        json.dumps([_annotator_labels(c) or c.sentiment_label for c in train_comments]),
        encoding='utf-8',
    )
    (folder / 'test_labels.json').write_text(
        json.dumps([_annotator_labels(c) for c in test_comments]),
        encoding='utf-8',
    )

    run.vectorizer_path = str(vectorizer_path)
    run.tfidf_vocabulary_size = len(vectorizer.vocabulary_)
    run.tfidf_train_shape = [int(value) for value in x_train.shape]
    run.tfidf_test_shape = [int(value) for value in x_test.shape]
    run.tfidf_at = _now()
    run.status = 'tfidf'
    db.session.commit()
    return run


def _build_svm_estimator(model_key=None):
    """Build a predetermined SVM estimator and its metadata config."""
    key = model_key or DEFAULT_SVM_MODEL
    spec = SVM_MODELS.get(key)
    if not spec:
        raise TrainingError(f'Model SVM tidak dikenal: {key}')
    if spec['estimator'] == 'LinearSVC':
        model = LinearSVC(
            C=spec['C'],
            class_weight=spec['class_weight'],
            max_iter=5000,
            random_state=RANDOM_STATE,
        )
    else:
        kwargs = {
            'kernel': spec['kernel'],
            'C': spec['C'],
            'class_weight': spec['class_weight'],
            'random_state': RANDOM_STATE,
        }
        if 'gamma' in spec:
            kwargs['gamma'] = spec['gamma']
        if 'degree' in spec:
            kwargs['degree'] = spec['degree']
        model = SVC(**kwargs)
    config = {'model_key': key, **{k: v for k, v in spec.items() if k != 'description'}}
    return model, config


def run_training(run, storage, model_key=None):
    """Fit SVM with the saved training matrix; no test data is touched."""
    if not run.tfidf_at:
        raise TrainingError('TF-IDF belum dijalankan')
    if run.trained_at:
        raise TrainingError('Training sudah dijalankan untuk pipeline ini')
    model, svm_config = _build_svm_estimator(model_key)
    folder = _run_folder(run, storage)
    x_train = sparse.load_npz(folder / 'train_matrix.npz')
    y_train = json.loads((folder / 'train_labels.json').read_text(encoding='utf-8'))
    try:
        model.fit(x_train, y_train)
    except ValueError as exc:
        raise TrainingError('Matriks training tidak cukup untuk melatih SVM') from exc
    model_path = folder / 'model.joblib'
    joblib.dump(model, model_path)
    run.model_path = str(model_path)
    run.experiment_name = svm_config['label']
    run.svm_config = svm_config
    run.trained_at = _now()
    run.status = 'trained'
    db.session.commit()
    return run


def _store_predictions_only(run, model, predicted):
    """Store predictions for unlabeled targets. No accuracy: there is no truth.

    ``accuracy`` and the macro metrics stay NULL so the UI cannot show a number that
    was never measured; only the prediction distribution is filled in.
    """
    targets = _load_target_comments(run)
    if len(targets) != len(predicted):
        raise TrainingError('Jumlah prediksi tidak cocok dengan komentar target')
    classes = (run.split_config or {}).get('classes', list(model.classes_))
    distribution = {label: int((predicted == label).sum()) for label in classes}
    db.session.execute(
        db.delete(Prediction).filter_by(model_run_id=run.id, source='prediction')
    )
    for comment, label in zip(targets, predicted):
        db.session.add(Prediction(
            user_id=run.user_id,
            model_run_id=run.id,
            comment_id=comment.id,
            source='prediction',
            input_text=comment.comment_text,
            actual_label=None,
            predicted_label=str(label),
            row_number=comment.row_number,
        ))
    run.accuracy = None
    run.precision_macro = None
    run.recall_macro = None
    run.f1_macro = None
    run.classification_report = None
    run.confusion_matrix = None
    run.prediction_distribution = distribution
    run.test_count = len(predicted)
    run.evaluated_at = _now()
    run.status = 'completed'
    db.session.commit()
    return run


def run_evaluation(run, storage):
    """Evaluate only on the saved test matrix and actual test labels."""
    if not run.trained_at:
        raise TrainingError('Training SVM belum dijalankan')
    if run.evaluated_at:
        raise TrainingError('Evaluasi sudah dijalankan untuk pipeline ini')
    folder = _run_folder(run, storage)
    x_test = sparse.load_npz(folder / 'test_matrix.npz')
    y_test = json.loads((folder / 'test_labels.json').read_text(encoding='utf-8'))
    if not Path(run.model_path or '').is_file():
        raise TrainingError('Model tersimpan tidak ditemukan')
    model = joblib.load(run.model_path)
    predicted = model.predict(x_test)

    if _is_prediction_run(run):
        return _store_predictions_only(run, model, predicted)

    _, test_comments = _load_split_comments(run)
    if len(test_comments) != len(y_test) or len(predicted) != len(y_test):
        raise TrainingError('Jumlah prediksi tidak cocok dengan data testing tersimpan')
    actual = [_annotator_labels(comment) for comment in test_comments]
    if any(label is None for label in actual):
        raise TrainingError('Sebagian data uji tidak memiliki label anotator')
    classes = run.split_config.get('classes', CLASSES) if run.split_config else CLASSES
    matrix = confusion_matrix(actual, predicted, labels=classes)
    precision, recall, f1, _ = precision_recall_fscore_support(
        actual, predicted, labels=classes, average='macro', zero_division=0,
    )
    report = classification_report(
        actual, predicted, labels=classes, output_dict=True, zero_division=0,
    )
    prediction_distribution = {
        label: int((predicted == label).sum()) for label in classes
    }
    db.session.execute(
        db.delete(Prediction).filter_by(model_run_id=run.id, source='evaluation')
    )
    for comment, label, truth in zip(test_comments, predicted, actual):
        db.session.add(Prediction(
            user_id=run.user_id,
            model_run_id=run.id,
            comment_id=comment.id,
            source='evaluation',
            input_text=comment.comment_text,
            actual_label=truth,
            predicted_label=str(label),
            row_number=comment.row_number,
        ))
    run.accuracy = float(accuracy_score(actual, predicted))
    run.precision_macro = float(precision)
    run.recall_macro = float(recall)
    run.f1_macro = float(f1)
    run.classification_report = report
    run.confusion_matrix = matrix.tolist()
    run.prediction_distribution = prediction_distribution
    run.test_count = len(y_test)
    run.evaluated_at = _now()
    run.status = 'completed'
    db.session.commit()
    return run


def load_run(run, storage):
    """Load a trained model and its matching vectorizer from an owned experiment.

    The guard expects ``<MODEL_FOLDER>/<run_id>/{model,vectorizer}.joblib``.
    Paths recorded by another checkout (e.g. the app was moved from
    ``sentimen-old/`` to a standalone copy) still point at valid files, so a
    mismatch falls back to verifying the recorded pair is self-consistent —
    same run folder for both artefacts, named correctly, and present on disk —
    instead of failing every legacy run with "Pasangan artefak tidak cocok".
    Only a genuinely corrupted record (files of different runs mixed together,
    or missing files) still errors.
    """
    if run.status not in ('trained', 'completed') or not run.model_path or not run.vectorizer_path:
        raise TrainingError('Model belum tersedia')
    root = Path(storage).resolve() / str(run.id)
    model_path, vectorizer_path = Path(run.model_path).resolve(), Path(run.vectorizer_path).resolve()
    if (model_path != root / 'model.joblib'
            or vectorizer_path != root / 'vectorizer.joblib'):
        recorded_dir = model_path.parent
        pair_valid = (
            vectorizer_path.parent == recorded_dir
            and model_path.name == 'model.joblib'
            and vectorizer_path.name == 'vectorizer.joblib'
            and model_path.is_file()
            and vectorizer_path.is_file()
        )
        if not pair_valid:
            raise TrainingError('Pasangan artefak tidak cocok dengan eksperimen')
    if not model_path.is_file() or not vectorizer_path.is_file():
        raise TrainingError('Berkas model atau vectorizer tidak tersedia')
    return joblib.load(model_path), joblib.load(vectorizer_path)


def train_pipeline(dataset_id, owner_id, ratio, storage, test_source=DEFAULT_TEST_SOURCE,
                   train_source=DEFAULT_TRAIN_SOURCE, test_dataset_id=None):
    """Run split, TF-IDF, SVM training and evaluation for a prepared dataset in one step."""
    run = create_split(dataset_id, owner_id, ratio, test_source=test_source,
                       train_source=train_source, test_dataset_id=test_dataset_id)
    run_tfidf(run, storage)
    run_training(run, storage)
    run_evaluation(run, storage)
    return run


def preprocessing_export_rows(dataset_id, owner_id):
    """Rows of a dataset ready to download as CSV for manual labelling.

    Returns rows in dataset order: ``(row_number, original text, cleaned text,
    current annotator label or None)``. Only the original and label columns are
    meant to be edited by the annotator; the cleaned text is an aid.
    """
    _dataset(dataset_id, owner_id)
    comments = db.session.execute(
        db.select(Comment).filter_by(dataset_id=dataset_id).order_by(Comment.row_number)
    ).scalars().all()
    return [
        (comment.row_number, comment.comment_text, comment.cleaned_text or '',
         comment.manual_label if comment.manual_label in CLASSES else '')
        for comment in comments
    ]


def candidate_models(owner_id):
    """Trained or completed model runs that can be reused for prediction."""
    return db.session.execute(
        db.select(ModelRun)
        .filter(ModelRun.user_id == owner_id, ModelRun.status.in_(('trained', 'completed')))
        .order_by(ModelRun.id.desc())
    ).scalars().all()


def get_model_run(run_id, owner_id):
    """Load an owned, trained model run or raise a user-facing error."""
    run = db.session.get(ModelRun, run_id) if run_id else None
    if not run or run.user_id != owner_id:
        raise TrainingError('Model tidak ditemukan')
    if run.status not in ('trained', 'completed'):
        raise TrainingError('Model belum selesai dilatih')
    return run


def prepare_dataset(dataset_id, owner_id):
    """Ensure a dataset has its text preprocessed before it takes part in a stage.

    Used by the Training Model page so the whole flow can start from a freshly
    uploaded CSV without visiting the Preprocessing page first.
    """
    dataset = db.session.get(Dataset, dataset_id) if dataset_id else None
    if not dataset or dataset.user_id != owner_id:
        raise TrainingError('Dataset tidak ditemukan')
    pending = db.session.scalar(
        db.select(db.func.count(Comment.id)).filter(
            Comment.dataset_id == dataset.id,
            db.or_(Comment.cleaned_text.is_(None),
                   Comment.preprocessing_version != PREPROCESSING_VERSION),
        )
    )
    if dataset.status != 'processed' or pending:
        process_dataset(dataset.id)
    return db.session.get(Dataset, dataset.id)
