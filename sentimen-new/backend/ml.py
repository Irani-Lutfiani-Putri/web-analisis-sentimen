import html
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from math import ceil

from Sastrawi.Stemmer.StemmerFactory import StemmerFactory
from Sastrawi.StopWordRemover.StopWordRemoverFactory import StopWordRemoverFactory
from sklearn import __version__ as sklearn_version
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.svm import LinearSVC

from .inputs import InputError, LABELS

VERSION = 'id-v1'
SEED = 42
TEST_SIZE = .2
NEGATIONS = {'tidak', 'belum', 'jangan', 'bukan', 'tak', 'tanpa', 'kurang'}
STOP = set(StopWordRemoverFactory().get_stop_words()) - NEGATIONS
SLANG = {'gak': 'tidak', 'ga': 'tidak', 'nggak': 'tidak', 'enggak': 'tidak',
         'tdk': 'tidak', 'blm': 'belum', 'bkn': 'bukan', 'yg': 'yang',
         'dgn': 'dengan', 'utk': 'untuk', 'bgt': 'banget', 'sbg': 'sebagai'}
ENGLISH = {'the', 'this', 'that', 'and', 'was', 'you', 'they', 'are', 'with', 'have', 'should'}


@lru_cache(maxsize=1)
def stemmer():
    return StemmerFactory().create_stemmer()


@lru_cache(maxsize=50000)
def stem(word):
    return word if word in NEGATIONS else stemmer().stem(word)


def preprocess(text):
    text = unicodedata.normalize('NFKC', html.unescape(text))
    text = re.sub(r'<[^>]+>|(?:https?://|www\.)\S+|@\w+', ' ', text, flags=re.I)
    tokens = re.findall(r'[^\W\d_]+', text.casefold())
    tokens = [SLANG.get(t, t) for t in tokens]
    # A review hint, not a language classifier or a sentiment label.
    review = len(tokens) < 4 or bool(ENGLISH.intersection(tokens))
    return ' '.join(stem(t) for t in tokens if t not in STOP), review


def distribution(labels):
    counts = Counter(labels)
    return {label: counts[label] for label in LABELS}


def train(rows):
    labels = [row.label for row in rows]
    counts = distribution(labels)
    if min(counts.values()) < 2 or ceil(TEST_SIZE * len(rows)) < len(LABELS):
        raise InputError('Tambahkan label anotator: perlu sedikitnya dua sampel setiap kelas dan 11 sampel total setelah deduplikasi.')
    train_rows, test_rows = train_test_split(rows, test_size=TEST_SIZE, random_state=SEED, stratify=labels)
    if any(len({r.label for r in split}) != len(LABELS) for split in (train_rows, test_rows)):
        raise InputError('Split 80:20 tidak mencakup ketiga kelas. Tambahkan sampel untuk kelas yang kurang terwakili.')
    model = Pipeline([('tfidf', TfidfVectorizer(ngram_range=(1, 2), max_features=50000,
                                               token_pattern=r'(?u)\b\w+\b')),
                      ('svm', LinearSVC(C=1.0, random_state=SEED))])
    model.fit([row.cleaned for row in train_rows], [row.label for row in train_rows])
    predicted = model.predict([row.cleaned for row in test_rows]).tolist()
    actual = [row.label for row in test_rows]
    report = classification_report(actual, predicted, labels=LABELS, output_dict=True, zero_division=0)
    metrics = {'accuracy': accuracy_score(actual, predicted),
               'precision_macro': report['macro avg']['precision'],
               'recall_macro': report['macro avg']['recall'], 'f1_macro': report['macro avg']['f1-score'],
               'confusion_matrix': confusion_matrix(actual, predicted, labels=LABELS).tolist(),
               'labels': LABELS, 'report': report}
    vectorizer = model.named_steps['tfidf']
    terms = vectorizer.get_feature_names_out()
    tfidf = []
    for row, weights in zip(train_rows[:3], vectorizer.transform([r.cleaned for r in train_rows[:3]])):
        for index, weight in sorted(zip(weights.indices, weights.data), key=lambda item: -item[1])[:8]:
            tfidf.append({'comment_id': row.id, 'term': str(terms[index]), 'weight': float(weight)})
    result = {'distribution': distribution(predicted), 'metrics': metrics, 'tfidf': tfidf,
              'preprocessing_version': VERSION, 'label_source': 'manual', 'seed': SEED,
              'test_size': TEST_SIZE, 'class_counts': counts,
              'train_counts': distribution(r.label for r in train_rows),
              'test_counts': distribution(actual), 'sklearn_version': sklearn_version,
              'parameters': {'tfidf': {**vectorizer.get_params(), 'dtype': vectorizer.dtype.__name__},
                             'svm': model.named_steps['svm'].get_params()}}
    return model, result, list(zip(test_rows, actual, predicted))
