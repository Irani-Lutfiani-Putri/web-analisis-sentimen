"""Unit tests for pseudo-labeling (Skenario A).

Score 0 (no InSet hit) becomes Netral only when the comment is not ambiguous
and still carries real content.
"""
import pytest

from app.services.lexicon_service import classify_comment


def test_zero_score_with_content_is_netral():
    result = classify_comment("tambang berjalan lancar sampai sekarang", {})
    assert result == {"label": "Netral", "score": 0, "review": False}


def test_zero_score_with_few_words_requires_review():
    # "tambang berjalan" only has two content words, too little to assert Netral.
    assert classify_comment("tambang berjalan", {})["label"] is None


def test_zero_score_with_three_words_is_netral():
    assert classify_comment("tambang puluhan berjalan", {})["label"] == "Netral"


def test_zero_score_is_ignored_when_polarity_hits_exist():
    assert classify_comment("tambang ini sangat baik dan bermanfaat", {"baik": 3, "bermanfaat": 3})["label"] == "Positif"
    assert classify_comment("tambang ini sangat buruk dan rusak", {"buruk": -3, "rusak": -4})["label"] == "Negatif"


def test_political_comment_is_out_of_scope():
    result = classify_comment("2019 gantipresiden prabowo presiden negeri ini baik", {"baik": 3})
    assert result["label"] is None
    assert result["review"] is True


@pytest.mark.parametrize("text", ["mantul", "AMEN", "111111111111", "tidak tambang"])
def test_short_or_noisy_or_negated_text_requires_review(text):
    # Short/noisy comments are not pseudo-labelled Netral (STRICT.md §C5).
    # "tidak tambang" has two tokens but 'tidak' is a negation.
    result = classify_comment(text, {})
    assert result["label"] is None
    assert result["review"] is True


def test_random_typing_requires_review():
    assert classify_comment("Llllllooo9oooooooooooooooooooooooo", {})["review"] is True


def test_polarity_conflict_requires_review():
    result = classify_comment("baik tapi buruk", {"baik": 3, "buruk": -3})
    assert result["label"] is None
    assert result["review"] is True


@pytest.mark.parametrize("word", ["tidak", "belum", "bukan"])
def test_negation_only_text_is_review(word):
    result = classify_comment(word, {})
    assert result["label"] is None
    assert result["review"] is True
