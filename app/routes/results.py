"""Read-only result page for completed SVM experiments."""
import io
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import seaborn as sns
from flask import Blueprint, abort, render_template, request, send_file
from flask_login import current_user, login_required

from app.extensions import db
from app.models import ModelRun
from app.services.results_service import build_results_context, DISPLAY_CLASSES

bp = Blueprint('results', __name__)


@bp.get('/results')
@login_required
def index():
    page = max(1, request.args.get('page', type=int) or 1)
    dataset_id = request.args.get('dataset_id', type=int)
    return render_template(
        'results/index.html',
        **build_results_context(dataset_id, current_user.id, page),
    )


@bp.get('/results/confusion/<int:run_id>.png')
@login_required
def confusion_png(run_id):
    """Confusion matrix heatmap PNG (matplotlib/seaborn, gaya Google Colab).

    Rendered per request into a cached file beside the run's artefacts; only
    the owning user can fetch it, mirroring every other result route.
    """
    run = db.session.get(ModelRun, run_id)
    if not run or run.user_id != current_user.id:
        abort(404)
    stored = run.confusion_matrix
    if not stored:
        abort(404)
    run_classes = (run.split_config or {}).get('classes') or DISPLAY_CLASSES
    # Reorder the stored matrix (run class order) into DISPLAY_CLASSES order so
    # the picture matches the on-page table.
    matrix = [[0] * len(DISPLAY_CLASSES) for _ in DISPLAY_CLASSES]
    for i, actual in enumerate(run_classes):
        for j, predicted in enumerate(run_classes):
            if actual in DISPLAY_CLASSES and predicted in DISPLAY_CLASSES:
                matrix[DISPLAY_CLASSES.index(actual)][DISPLAY_CLASSES.index(predicted)] = int(
                    stored[i][j]
                )

    cache = Path(run.model_path or '')
    cache_dir = cache.parent if cache else None
    if cache_dir and cache_dir.is_dir():
        png_path = cache_dir / 'confusion_matrix.png'
    else:
        png_path = None

    if not (png_path and png_path.is_file()):
        import numpy as np
        plt.figure(figsize=(6, 5))
        ax = sns.heatmap(
            np.array(matrix), annot=True, fmt='d', cmap='Blues',
            xticklabels=DISPLAY_CLASSES, yticklabels=DISPLAY_CLASSES,
            cbar_kws={'label': 'Jumlah komentar'},
        )
        ax.set_xlabel('Prediction', fontsize=12)
        ax.set_ylabel('Actual', fontsize=12)
        ax.set_title('Confusion Matrix', fontsize=14, pad=12)
        plt.tight_layout()
        buf = io.BytesIO()
        plt.savefig(buf, format='png', dpi=150)
        plt.close()
        if png_path:
            png_path.write_bytes(buf.getvalue())
        buf.seek(0)
        return send_file(buf, mimetype='image/png', download_name=f'confusion_matrix_{run.id}.png')
    return send_file(png_path, mimetype='image/png', download_name=f'confusion_matrix_{run.id}.png')
