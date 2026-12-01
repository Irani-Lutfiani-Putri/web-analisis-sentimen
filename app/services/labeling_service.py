"""Manual (annotator) labels: the only label source in this application.

``update_manual_label`` applies a label
chosen by a human annotator, writing ``manual_label`` and mirroring it to
``sentiment_label`` so downstream stages read a single active label column.
"""
from datetime import datetime, timezone

from app.extensions import db
from app.models import LabelHistory

VALID_LABELS = ('Positif', 'Negatif', 'Netral')


def update_manual_label(comment, label, user_id, note=None):
    if label not in VALID_LABELS:
        raise ValueError("Label manual tidak valid")
    db.session.add(LabelHistory(comment_id=comment.id, changed_by=user_id,
                                previous_label=comment.manual_label, new_label=label, note=note))
    comment.manual_label = comment.sentiment_label = label
    comment.label_source = 'manual'
    comment.labeled_by = user_id
    comment.labeled_at = datetime.now(timezone.utc)
    comment.label_note = note
    comment.review_status = 'resolved'
    db.session.commit()
