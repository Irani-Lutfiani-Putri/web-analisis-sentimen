"""Conservative lexicon annotation; uncertainty requires human review."""
import hashlib
import re
import csv
from pathlib import Path

from sqlalchemy import update

INSET_VERSION = "InSet@9cb9d2971c575d64f4f0ed13c35048095f072a5b"

# SHA-256 of the two InSet files at the commit above; recorded in
# docs/lexicon_source.md. A mismatch means the dictionary is not the one the
# experiments were documented against.
EXPECTED_SHA256 = {
    "positive.tsv": "4d0dc2a6b2fe88a438fe5a61663f45c5cf60ebaeb019d4ca4d31c3315121c2ae",
    "negative.tsv": "b8d4b231077967d07ae07014b9dcea255301c2b17a2452c215e3d810a4ba3be4",
}


class LexiconError(ValueError):
    """Raised when the dictionary is missing, unreadable or not the pinned file."""


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_inset(folder):
    """Return a list of problems; empty list means the folder is usable."""
    root = Path(folder)
    if not root.is_dir():
        return [f"Folder kamus tidak ditemukan: {root}"]
    problems = []
    for name, expected in EXPECTED_SHA256.items():
        path = root / name
        if not path.is_file():
            problems.append(f"Berkas {name} tidak ada di {root}")
            continue
        actual = _sha256(path)
        if actual != expected:
            problems.append(f"SHA-256 {name} tidak cocok (dapat {actual[:12]}…)")
    return problems


_INSET_CACHE = {}


def load_inset(folder):
    """Load private InSet TSV files; conflicting words are reported separately.

    Words listed with the same weight in both dictionaries are unambiguous;
    the ones whose weights differ are returned as ``collisions`` so callers can
    decide (see ``_agreeing_weight``).
    """
    problems = verify_inset(folder)
    if problems:
        raise LexiconError("; ".join(problems))
    positive = {}
    negative = {}
    for name, target in (("positive.tsv", positive), ("negative.tsv", negative)):
        with (Path(folder) / name).open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream, delimiter="\t"):
                target[row["word"].strip().lower()] = int(row["weight"])
    collisions = {word for word in set(positive) & set(negative)
                   if positive[word] != negative[word]}
    both = {word: (positive[word], negative[word]) for word in set(positive) & set(negative)}
    _INSET_CACHE.update(both=both, collisions=collisions)
    return {**{word: score for word, score in positive.items() if word not in collisions},
            **{word: score for word, score in negative.items() if word not in collisions}}, collisions


def _agreeing_weight(word):
    """Signed weight of a word that sits in both InSet dictionaries.

    ``+w / -v`` is positive text and ``-w / +v`` negative, so the net of the
    two entries is the agreed polarity. An exact tie returns ``None``.
    """
    pair = _INSET_CACHE.get("both", {}).get(word)
    if not pair:
        return None
    net = pair[0] - pair[1]
    return net or None


NEGATIONS = {"tidak", "bukan", "belum", "tak", "jangan", "ga", "gak", "nggak"}

# A zero InSet score is only treated as Netral when the comment still carries
# meaningful content. Very short or symbol/number-only comments ("mantul",
# "111111", "AMEN 🙏🙏🙏") are kept for manual review instead of being
# pseudo-labelled, see STRICT.md §C5.

# Tokens shorter than this, or without a vowel, are treated as noise (random
# typing, URLs leftovers, spam codes). They do not count as content.
_REAL_WORD_RE = re.compile(r"^[a-z]{3,}$")
_VOWELS = set("aeiou")
NEUTRAL_MIN_REAL_WORD_RATIO = 0.5
_MAX_REPEAT_RE = re.compile(r"(.)\1{3,}")


def _content_tokens(text):
    """Tokens that survive cleaning, number removal and Indonesian stopwords."""
    from app.services.preprocessing_service import _clean_text, _stopwords
    cleaned = _clean_text(text)
    if not cleaned:
        return []
    stopwords = _stopwords()
    return [token for token in cleaned.lower().split() if token not in stopwords]


# A Netral label asserts the absence of sentiment, so it needs a real sentence
# rather than random typing. Two-word comments ("tambang berjalan") stay
# uncertain. Polarity labels do not use this minimum: they already require the
# score to beat its strongest word.
MIN_DOCUMENT_FREQUENCY = 3
NEUTRAL_MIN_DOCUMENT_FREQUENCY = MIN_DOCUMENT_FREQUENCY

# Outside the research scope (see docs/lexicon_source.md): political comments
# do not measure Freeport sentiment, so they are routed to manual review.
OUT_OF_SCOPE_WORDS = {
    "presiden", "pilpres", "pemilu", "capres", "partai", "politisi",
    "prabowo", "jokowi", "anies", "ganjar", "megawati", "sby", "gusdur",
    "pilkada", "dpr", "pemerintahan",
}
_OUT_OF_SCOPE_MIN_HITS = 2


def _document_frequency(text):
    """Number of distinct, real content words that support a label."""
    tokens = _content_tokens(text)
    real = {token for token in tokens
            if _REAL_WORD_RE.match(token) and _VOWELS & set(token)
            and not _MAX_REPEAT_RE.search(token)}
    return len(real)


# Sentence and clause boundaries; comments often pack several attitudes into
# one line ("Limbahnya jadi duit. Tapi rakyat tetap miskin").
_SENTENCE_SPLIT_RE = re.compile(r"[.!?;]+|,|\btapi\b|\bnamun\b|\bsedangkan\b")

# A contrast ("... baik tapi juga buruk") means the comment mixes attitudes, so
# the polarity cannot be decided by score alone.
_CONTRAST_RE = re.compile(r"\b(?:tapi|tetapi|namun|sedangkan|meskipun|walaupun|padahal)\b")


def _sentences(text):
    """Lowercase clauses used to score one attitude at a time."""
    from app.services.preprocessing_service import _clean_text
    parts = _SENTENCE_SPLIT_RE.split(_clean_text(text).lower())
    return [part.strip() for part in parts if part and part.strip()]


def _is_out_of_scope(raw_tokens):
    return sum(1 for token in raw_tokens if token in OUT_OF_SCOPE_WORDS) >= _OUT_OF_SCOPE_MIN_HITS


# Function words that InSet happens to score ("apa" -1, "sangat" +2, "punya"
# +2, "biasa" +2, "habis" +, "banyak" +) but that state no attitude. They are
# skipped so filler cannot decide a label on its own.
SCORED_FILLERS = {
    "apa", "atas", "sama", "juga", "punya", "milik", "biasa", "sekali",
    "mungkin", "mau", "biar", "jadi", "dunia", "sangat", "lebih", "besar",
    "banyak", "habis", "semua", "sendiri", "cuma", "hanya", "gara", "tau",
    "tinggal", "buat", "ambil", "kerja", "berita", "kaya", "hasil", "alam",
    "siapa", "allah", "aku", "jual", "cadangan", "indo", "menikmati",
}


# Words in both dictionaries whose weight is nearly balanced ("baik" +3/-1,
# "rusak" +3/-4) are not dropped. This minimal lean keeps the InSet polarity
# direction for those strong, domain-relevant words, while a true tie
# ("kaya" +2/-2) still stays out. One lean word can never outvote itself.
COLLISION_LEAN = {
    "baik": 2, "bagus": 2, "indah": 2, "senang": 2, "mulia": 2, "terang": 2,
    "rusak": -2, "takut": -2, "khawatir": -2, "buruk": -2,
}


def _is_evidence(token):
    """True for tokens that can carry attitude (not noise, digits or fragments)."""
    return bool(_REAL_WORD_RE.match(token))


def _effective_weights(weights, conflicting_words):
    """Add words that InSet lists in both dictionaries when their lean is clear."""
    extra = {}
    for word in conflicting_words:
        if word in COLLISION_LEAN:
            extra[word] = COLLISION_LEAN[word]
            continue
        net = _agreeing_weight(word)
        if net:
            extra[word] = net
    return {**weights, **extra}


def _sentence_polarity(sentences, weights, skip_fillers=False):
    """Return the polarity the lexicon supports, or None when it is unclear.

    Each sentence votes on its own so a negation only flips its own clause
    ("tidak bagus, tapi hasilnya bagus" holds both attitudes).
    """
    votes = set()
    for sentence in sentences:
        raw_tokens = re.findall(r"\b[\w]+\b", sentence)
        # Negations are read on raw text so they are never lost to stopwords.
        if any(token in NEGATIONS for token in raw_tokens):
            continue
        # InSet scores negations too ("tidak" -5, "dilarang" -5); they are the
        # flip signal handled above, not evidence of polarity.
        content = _content_tokens(sentence)
        hits = [weights[token] for token in content
                if token not in NEGATIONS and token in weights
                and (not skip_fillers or token not in SCORED_FILLERS)]
        if not hits:
            continue
        # Mixed polarity inside one clause ("baik tapi buruk") is not safe.
        if any(hit > 0 for hit in hits) and any(hit < 0 for hit in hits):
            continue
        total = sum(hits)
        # One word is too weak to decide a label on its own, even when it is
        # emphasised ("tambang itu sangat baik").
        if len(hits) < 2:
            continue
        # The net score must beat its strongest word, or one term decides the
        # label ("kadang kurang jelas" pairs + and - hits of equal size).
        if abs(total) <= max(abs(hit) for hit in hits):
            continue
        votes.add("Positif" if total > 0 else "Negatif")
    if len(votes) == 1:
        return votes.pop()
    return None


def classify_comment(text, weights, conflicting_words=()):
    """Pseudo-label a comment from the InSet lexicon.

    No positive/negative hit means score 0. That is labelled ``Netral``
    (Skenario A) only when the text has no negation/conflict and the content-word
    count reaches ``NEUTRAL_MIN_DOCUMENT_FREQUENCY``. A polarity label is only
    assigned when at least two words agree and the net score outweighs its
    strongest single word; contrasts and mixed comments stay uncertain and go to
    manual review (STRICT.md §C5).
    """
    raw_tokens = re.findall(r"\b[\w]+\b", text.lower())
    if _is_out_of_scope(raw_tokens):
        return {"label": None, "score": 0, "review": True}
    weights = _effective_weights(weights, conflicting_words)
    # Only content tokens may vote: "aja", "tetep", "care" and English words that
    # sit in InSet would otherwise turn a neutral/negative comment positive.
    score = sum(weights[token] for token in _content_tokens(text)
                if token in weights and token not in NEGATIONS and _is_evidence(token))
    # A word that is a true tie between the two dictionaries has no agreed
    # polarity, so the comment cannot be pseudo-labelled either way.
    if any(token in conflicting_words and _agreeing_weight(token) is None
           for token in raw_tokens):
        return {"label": None, "score": score, "review": True}
    # A contrast joins two attitudes in one sentence; the score cannot settle it.
    if _CONTRAST_RE.search(text.lower()):
        return {"label": None, "score": score, "review": True}

    sentences = _sentences(text)
    polarity = _sentence_polarity(sentences, weights)
    if polarity:
        return {"label": polarity, "score": score, "review": False}
    # The same vote without filler words: a long comment whose only "signal" is
    # "banyak"/"habis" must not be reported as Netral either.
    if _sentence_polarity(sentences, weights, skip_fillers=True):
        return {"label": None, "score": score, "review": True}
    # One clear polarity word inside filler ("tambang itu sangat baik") is a real
    # signal the lexicon cannot turn into a label on its own.
    if any(weights[token] and token not in SCORED_FILLERS
           for sentence in sentences for token in _content_tokens(sentence)
           if token in weights and token not in NEGATIONS and _is_evidence(token)):
        return {"label": None, "score": score, "review": True}
    # A Netral claim needs a real sentence: short text or any negation stays for
    # manual review, as does a comment whose sentences disagree.
    if any(token in NEGATIONS for token in raw_tokens):
        return {"label": None, "score": score, "review": True}
    if _document_frequency(text) < NEUTRAL_MIN_DOCUMENT_FREQUENCY:
        return {"label": None, "score": score, "review": True}
    return {"label": "Netral", "score": score, "review": False}


def _forced_score(text, weights, conflicting_words=()):
    """Compute lexicon score excluding domain fillers and flipping negated hits."""
    eff = _effective_weights(weights, conflicting_words)
    raw = re.findall(r"\b[a-z]+\b", text.lower())
    score = 0
    neg_window = 0
    for token in raw:
        if token in NEGATIONS:
            neg_window = 2
            continue
        if token in eff and token not in SCORED_FILLERS and _is_evidence(token):
            weight = eff[token]
            if neg_window > 0:
                weight = -weight
                neg_window -= 1
            score += weight
        elif neg_window > 0:
            neg_window -= 1
    return score


def annotate_dataset(dataset_id, weights, version, conflicting_words=(),
                     progress=None, chunk_size=100):
    from datetime import datetime, timezone
    from app.extensions import db
    from app.models import Comment
    if not version:
        raise ValueError("Versi lexicon wajib dicatat")
    comments = db.session.execute(db.select(Comment).filter_by(dataset_id=dataset_id)).scalars().all()
    total = len(comments)
    if progress:
        progress(0, total)
    processed = reviewed = 0
    for index, comment in enumerate(comments, start=1):
        if comment.manual_label:
            if progress and (index % chunk_size == 0 or index == total):
                progress(index, total)
            continue
        result = classify_comment(comment.comment_text, weights, conflicting_words)
        if result["label"]:
            score = result["score"]
            label = result["label"]
        else:
            score = _forced_score(comment.comment_text, weights, conflicting_words)
            label = "Positif" if score > 0 else ("Negatif" if score < 0 else "Netral")
        outcome = db.session.execute(
            update(Comment)
            .where(Comment.id == comment.id, Comment.manual_label.is_(None))
            .values(
                lexicon_label=label,
                lexicon_score=score,
                lexicon_version=version,
                lexicon_processed_at=datetime.now(timezone.utc),
                review_status="accepted",
                sentiment_label=label,
                label_source="lexicon",
            )
            .execution_options(synchronize_session=False)
        )
        if outcome.rowcount:
            processed += 1
        if progress and (index % chunk_size == 0 or index == total):
            db.session.commit()
            progress(index, total)
    db.session.commit()
    if progress:
        progress(total, total)
    return {"processed": processed, "review": reviewed}


def update_manual_label(comment, label, user_id, note=None):
    from datetime import datetime, timezone
    from app.extensions import db
    from app.models import LabelHistory
    if label not in {"Positif", "Negatif", "Netral"}:
        raise ValueError("Label manual tidak valid")
    db.session.add(LabelHistory(comment_id=comment.id, changed_by=user_id,
                                previous_label=comment.manual_label, new_label=label, note=note))
    comment.manual_label = comment.sentiment_label = label
    comment.label_source = "manual"
    comment.labeled_by = user_id
    comment.labeled_at = datetime.now(timezone.utc)
    comment.label_note = note
    comment.review_status = "resolved"
    db.session.commit()
