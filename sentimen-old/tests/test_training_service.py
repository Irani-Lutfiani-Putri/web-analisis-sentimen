import pytest
from sklearn.feature_extraction.text import TfidfVectorizer
from app.services.training_service import (
    DEFAULT_SVM_MODEL, SVM_MODELS, TrainingError, _build_svm_estimator,
    _pairwise_duels, train_model,
)


def examples():
    texts = ([f"tambang baik manfaat {i}" for i in range(8)] + [f"tambang buruk rusak {i}" for i in range(8)] + [f"tambang biasa netral {i}" for i in range(8)])
    labels = ["Positif"] * 8 + ["Negatif"] * 8 + ["Netral"] * 8
    return texts, labels


def test_train_splits_before_vectorizer_fit_and_produces_three_class_matrix():
    texts, labels = examples()
    result = train_model(texts, labels, manual_indices={0, 8, 16}, random_state=42)
    assert result['matrix'].shape == (3, 3)
    assert result['class_order'] == ['Negatif', 'Netral', 'Positif']
    assert result['train_size'] + result['test_size'] == len(texts)
    assert result['model'].predict(result['vectorizer'].transform(['tambang baik'])).shape == (1,)


def test_training_rejects_duplicate_text_across_holdout():
    texts, labels = examples()
    texts[1] = texts[0]
    with pytest.raises(TrainingError, match='duplikat'):
        train_model(texts, labels, manual_indices={0, 8, 16})


def test_training_rejects_missing_class():
    texts, labels = examples()
    with pytest.raises(TrainingError, match='tiga kelas'):
        train_model(texts[:16], labels[:16])


def test_training_rejects_too_few_manual_holdout_labels():
    with pytest.raises(TrainingError):
        train_model(['baik', 'buruk', 'biasa'], ['Positif', 'Negatif', 'Netral'], manual_indices={0, 1, 2})


@pytest.mark.parametrize('model_key', list(SVM_MODELS.keys()))
def test_predetermined_svm_models_build_fit_and_predict(model_key):
    texts, labels = examples()
    vectorizer = TfidfVectorizer()
    x_train = vectorizer.fit_transform(texts)
    model, config = _build_svm_estimator(model_key)
    model.fit(x_train, labels)
    assert config['model_key'] == model_key
    assert model.predict(vectorizer.transform(['tambang baik'])).shape == (1,)
    if config['kernel'] != 'linear':
        assert _pairwise_duels(model, x_train.shape[1]) is None


def test_unknown_svm_model_raises_training_error():
    with pytest.raises(TrainingError, match='Model SVM tidak dikenal'):
        _build_svm_estimator('unknown_model')


def test_default_svm_model_is_linear_svc():
    model, config = _build_svm_estimator()
    assert config['model_key'] == DEFAULT_SVM_MODEL
    assert config['kernel'] == 'linear'
    assert config['estimator'] == 'LinearSVC'
