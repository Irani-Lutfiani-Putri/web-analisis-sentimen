"""Public (no-login) evaluation summary and model testing page."""
from flask import Blueprint, current_app, render_template, request
from flask_login import current_user
from app.extensions import db, limiter
from app.models import ModelRun
from app.services.prediction_service import PredictionError, predict_single
from app.services.results_service import build_results_context
from app.services.training_service import TrainingError, load_run

bp = Blueprint('public', __name__)


def _public_completed_run():
    """Newest completed evaluation regardless of owner, for the public page.

    The skripsi demo has a single researcher account, so the newest completed
    run is the one meant for public display; owner identity is never exposed.
    """
    return db.session.execute(
        db.select(ModelRun).filter(
            ModelRun.status == 'completed',
            ModelRun.evaluated_at.is_not(None),
        ).order_by(ModelRun.id.desc())
    ).scalars().first()


def _public_trained_run():
    """Newest trained/completed run available for public single-text testing."""
    return db.session.execute(
        db.select(ModelRun).filter(
            ModelRun.status.in_(('trained', 'completed')),
        ).order_by(ModelRun.id.desc())
    ).scalars().first()


@bp.get('/publik')
def index():
    # An authenticated visitor keeps the app chrome; the public page renders
    # inside their logged-in layout instead of the public header.
    template = 'public/index.html'
    run = _public_completed_run()
    context = build_results_context(None, None, 1)
    context['run'] = run
    if not run:
        context = {
            'run': None,
            'display_classes': [],
            'matrix': [],
            'report_rows': [],
            'prediction_distribution': {},
            'overall_distribution': {},
            'preprocessing_version': None,
            'current_version': None,
            'version_stale': False,
            'test_count': 0,
            'selected_dataset': None,
            'run_classes': [],
            'missing_result_classes': [],
        }
    return render_template(template, **context)


@bp.post('/publik/testing')
@limiter.limit("30 per minute")
def testing_single():
    text = request.form.get('comment', '')
    run = _public_trained_run()
    result = {'label': None, 'text': text, 'error': None}
    if not run:
        result['error'] = 'Belum ada model terlatih untuk diuji.'
    else:
        try:
            model, vectorizer = load_run(run, current_app.config['MODEL_FOLDER'])
            result['label'] = predict_single(text, model, vectorizer)
        except (PredictionError, TrainingError) as exc:
            result['error'] = str(exc)
    run_eval = _public_completed_run()
    context = build_results_context(None, None, 1)
    context['run'] = run_eval
    context['public_result'] = result
    if not run_eval:
        context.update({
            'run': None,
            'display_classes': [],
            'matrix': [],
            'report_rows': [],
            'prediction_distribution': {},
            'overall_distribution': {},
            'preprocessing_version': None,
            'current_version': None,
            'version_stale': False,
            'test_count': 0,
            'selected_dataset': None,
            'run_classes': [],
            'missing_result_classes': [],
        })
    return render_template('public/index.html', **context)
