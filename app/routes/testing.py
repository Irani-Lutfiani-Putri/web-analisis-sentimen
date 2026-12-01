"""Authenticated single and CSV batch inference."""
from flask import Blueprint, current_app, render_template, request
from flask_login import current_user, login_required
from app.extensions import db, limiter
from app.models import Dataset, ModelRun, Prediction
from app.services.prediction_service import PredictionError, predict_single, predict_batch
from app.services.training_service import TrainingError, candidate_models, get_model_run, load_run

bp = Blueprint('testing', __name__)


def latest_trained_run():
    return db.session.execute(
        db.select(ModelRun).filter(
            ModelRun.user_id == current_user.id,
            ModelRun.status.in_(('trained', 'completed')),
        ).order_by(ModelRun.id.desc())
    ).scalars().first()


def _run_label(run, datasets):
    dataset = datasets.get(run.dataset_id)
    name = dataset.original_filename if dataset else f'Dataset #{run.dataset_id}'
    state = 'Selesai dievaluasi' if run.status == 'completed' else 'Terlatih'
    return f'Model #{run.id} - {name} ({run.split_ratio}, {state})'


def _context(**extra):
    """Model picker context: every trained run, newest first, one preselected."""
    models = candidate_models(current_user.id)
    datasets = {
        dataset.id: dataset for dataset in db.session.execute(
            db.select(Dataset).filter(Dataset.id.in_([run.dataset_id for run in models]))
        ).scalars().all()
    } if models else {}
    requested = extra.pop('selected_run_id', None) or request.values.get('model_id', type=int)
    selected = next((run for run in models if run.id == requested), None)
    if selected is None and models:
        selected = models[0]
    context = {
        'models': models,
        'model_options': [{'id': run.id, 'text': _run_label(run, datasets)} for run in models],
        'selected_run': selected,
        'selected_run_id': selected.id if selected else None,
    }
    context.update(extra)
    return context


@bp.get('/testing')
@login_required
def index():
    return render_template('testing/index.html', **_context())


@bp.post('/testing/single')
@limiter.limit("60 per minute")
@login_required
def single():
    text = request.form.get('comment', '')
    # No explicit picker choice falls back to the newest trained run, matching
    # the pre-picker behaviour; the GET picker still narrows the selection.
    requested_id = request.form.get('model_id', type=int)
    if requested_id:
        run = get_model_run(requested_id, current_user.id)
    else:
        run = latest_trained_run()
    if not run:
        return render_template('testing/index.html', **_context(
            error='Latih model terlebih dahulu',
        )), 400
    try:
        model, vectorizer = load_run(run, current_app.config['MODEL_FOLDER'])
        label = predict_single(text, model, vectorizer)
    except (PredictionError, TrainingError) as exc:
        return render_template('testing/index.html', **_context(
            selected_run_id=requested_id, field_errors={'comment': str(exc)},
            form_values={'comment': text},
        )), 400
    db.session.add(Prediction(user_id=current_user.id, model_run_id=run.id, input_text=text, predicted_label=label))
    db.session.commit()
    return render_template('testing/index.html', **_context(
        selected_run_id=run.id, single_label=label, single_text=text,
    ))


@bp.post('/testing/batch')
@limiter.limit("10 per minute")
@login_required
def batch():
    file = request.files.get('file')
    comment_column = request.form.get('comment_column', '')
    values = {'comment_column': comment_column}
    requested_id = request.form.get('model_id', type=int)
    try:
        run = get_model_run(requested_id, current_user.id) if requested_id else latest_trained_run()
    except TrainingError as exc:
        return render_template('testing/index.html', **_context(
            selected_run_id=requested_id, error=str(exc), form_values=values,
        )), 400
    if not run:
        return render_template('testing/index.html', **_context(
            error='Latih model terlebih dahulu',
        )), 400
    name = (file.filename or '').lower() if file else ''
    if not file or not name or not name.endswith(('.csv', '.xlsx', '.xls')):
        return render_template('testing/index.html', **_context(
            selected_run_id=requested_id,
            field_errors={'batch_file': 'Pilih berkas CSV atau Excel (.xlsx) valid.'},
            form_values=values,
        )), 400
    try:
        model, vectorizer = load_run(run, current_app.config['MODEL_FOLDER'])
        result = predict_batch(file.stream, comment_column, model, vectorizer, filename=file.filename)
    except PredictionError as exc:
        field = 'comment_column' if exc.field == 'comment_column' else 'batch_file'
        return render_template('testing/index.html', **_context(
            selected_run_id=requested_id, field_errors={field: str(exc)}, form_values=values,
        )), 400
    except TrainingError as exc:
        return render_template('testing/index.html', **_context(
            selected_run_id=requested_id, error=str(exc), form_values=values,
        )), 400
    for row in result['rows']:
        db.session.add(Prediction(user_id=current_user.id, model_run_id=run.id,
                                  input_text=row['text'], predicted_label=row['predicted_label'], row_number=row['row_number']))
    db.session.commit()
    return render_template('testing/index.html', **_context(
        selected_run_id=run.id, batch_result=result,
        batch_rows=result['rows'], batch_total_rows=len(result['rows']),
    ))
