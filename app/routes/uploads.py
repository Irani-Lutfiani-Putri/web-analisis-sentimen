"""Sidebar pages to import a dataset CSV and to load a pre-trained model."""
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from flask import Blueprint, current_app, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from werkzeug.utils import secure_filename

from app.extensions import db, limiter
from app.models import Comment, Dataset
from app.services import job_service
from app.services.dataset_service import DatasetError, parse_csv
from app.services.lexicon_service import INSET_VERSION, LexiconError, annotate_dataset, load_inset

bp = Blueprint('uploads', __name__)


@bp.get('/upload')
@login_required
def upload_page():
    datasets = db.session.execute(
        db.select(Dataset).filter_by(user_id=current_user.id).order_by(Dataset.id.desc())
    ).scalars().all()
    return render_template('uploads/upload.html', datasets=datasets)


@bp.post('/upload')
@limiter.limit("10 per minute")
@login_required
def upload_submit():
    datasets = db.session.execute(
        db.select(Dataset).filter_by(user_id=current_user.id).order_by(Dataset.id.desc())
    ).scalars().all()
    values = {'comment_column': request.form.get('comment_column', ''),
              'label_column': request.form.get('label_column', '')}
    file = request.files.get('file')
    if not file or not file.filename or not file.filename.lower().endswith('.csv'):
        return render_template('uploads/upload.html', datasets=datasets, form_values=values,
                               field_errors={'file': 'Pilih berkas CSV valid.'}), 400
    original = secure_filename(file.filename)
    if not original:
        return render_template('uploads/upload.html', datasets=datasets, form_values=values,
                               field_errors={'file': 'Nama berkas tidak valid.'}), 400
    try:
        rows, summary = parse_csv(file.stream, request.form.get('comment_column', ''),
                                  request.form.get('label_column') or None)
    except DatasetError as exc:
        field = {'comment_column': 'comment_column', 'label_column': 'label_column'}.get(exc.field, 'file')
        return render_template('uploads/upload.html', datasets=datasets, form_values=values,
                               field_errors={field: str(exc)}), 400
    folder = Path(current_app.config['UPLOAD_FOLDER']).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    stored = f'{uuid4().hex}.csv'
    path = folder / stored
    file.stream.seek(0)
    path.write_bytes(file.stream.read())
    # The dataset type is derived, not asked, and from the actual content: only when
    # every row carries a valid label is it annotator ground truth ('test'). A CSV
    # with any empty label stays training material ('train') so lexicon fills the gaps.
    labelled_rows = sum(1 for _number, _text, label in rows if label)
    is_annotator = bool(rows) and labelled_rows == len(rows)
    dataset = Dataset(user_id=current_user.id, original_filename=original, stored_filename=stored,
                      file_path=str(path), row_count=summary['accepted'],
                      comment_column=request.form['comment_column'],
                      label_column=request.form.get('label_column') or None,
                      dataset_type='test' if is_annotator else 'train',
                      status='validated')
    db.session.add(dataset)
    db.session.flush()
    for number, text, label in rows:
        db.session.add(Comment(
            dataset_id=dataset.id, row_number=number, comment_text=text,
            manual_label=label, sentiment_label=label,
            label_source='manual' if label else None,
            labeled_by=current_user.id if label else None,
            labeled_at=datetime.now(timezone.utc) if label else None))
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        path.unlink(missing_ok=True)
        current_app.logger.exception('Dataset import failed')
        return render_template('uploads/upload.html', datasets=datasets, form_values=values,
                               error='Import gagal; periksa database'), 500
    lexicon_folder = Path(current_app.config['LEXICON_FOLDER']).resolve()
    job_id = None
    if all((lexicon_folder / name).is_file() for name in ('positive.tsv', 'negative.tsv')):
        job_id = job_service.create_job('lexicon', dataset.id)

        def work():
            weights, collisions = load_inset(lexicon_folder)
            return annotate_dataset(dataset.id, weights, INSET_VERSION, collisions,
                                    progress=job_service.progress_callback(job_id))
        try:
            job_service.run_in_background(current_app._get_current_object(), job_id, work)
        except (OSError, ValueError, KeyError, LexiconError):
            current_app.logger.exception('Auto lexicon could not start')
            job_id = None
    return redirect(url_for('preprocessing.index', dataset_id=dataset.id, job=job_id))
