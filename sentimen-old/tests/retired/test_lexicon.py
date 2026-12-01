from app.services.lexicon_service import classify_comment

LEXICON = {"baik": 3, "buruk": -3, "rusak": -4, "manfaat": 3}


def test_clear_polarity():
    # "sangat" and "dan" are stopwords; only "baik" (3) and "manfaat" (3) vote.
    result = classify_comment("tambang itu sangat baik dan manfaatnya besar", {"baik": 3, "manfaatnya": 3})
    assert result["label"] == "Positif"
    assert result["score"] == 6
    assert result["review"] is False


def test_single_polarity_hit_requires_review():
    # One InSet word inside filler is too weak for a final label.
    result = classify_comment("tambang baik", LEXICON)
    assert result["label"] is None
    assert result["review"] is True


def test_single_polarity_hit_among_filler_requires_review():
    result = classify_comment("tambang itu sangat baik", LEXICON)
    assert result["label"] is None
    assert result["review"] is True


def test_polarity_must_exceed_its_strongest_word():
    # Two opposing hits cancel out; net 0 is not a clear sentiment.
    result = classify_comment("tambang itu baik tapi juga buruk", LEXICON)
    assert result["label"] is None
    assert result["review"] is True


def test_zero_score_with_content_is_netral():
    # Skenario A: score 0 without negation/conflict is pseudo-labelled Netral.
    result = classify_comment("tambang berjalan lancar sampai sekarang", LEXICON)
    assert result["label"] == "Netral"
    assert result["score"] == 0
    assert result["review"] is False


def test_zero_score_short_text_stays_review():
    result = classify_comment("mantul", LEXICON)
    assert result["label"] is None
    assert result["review"] is True


def test_negation_requires_review():
    result = classify_comment("tidak rusak", LEXICON)
    assert result["label"] is None
    assert result["review"] is True


def test_conflicting_lexicon_word_requires_review():
    result = classify_comment('baik', {}, conflicting_words={'baik'})
    assert result['label'] is None
    assert result['review'] is True


def test_mixed_polarity_requires_review():
    result = classify_comment("baik tapi buruk", LEXICON)
    assert result["label"] is None
    assert result["review"] is True
