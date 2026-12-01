"""Queries shared by the Dashboard and its dataset upload modal."""
from app.extensions import db
from app.models import Dataset, ModelRun


def dashboard_context(user_id):
    datasets_query = db.select(Dataset).filter_by(user_id=user_id)
    dataset = db.session.execute(
        datasets_query.order_by(Dataset.id.desc())
    ).scalars().first()
    run = None
    if dataset:
        run = db.session.execute(
            db.select(ModelRun)
            .filter_by(dataset_id=dataset.id, user_id=user_id)
            .order_by(ModelRun.id.desc())
        ).scalars().first()
        if run is None:
            run = db.session.execute(
                db.select(ModelRun)
                .filter_by(user_id=user_id)
                .order_by(ModelRun.id.desc())
            ).scalars().first()
    return {
        "dataset": dataset,
        "run": run,
        "model": model_summary(run),
    }


def model_summary(run):
    if run is None:
        return None
    return {
        "status": run.status,
        "ready": run.status in ("trained", "completed"),
        "evaluated": run.accuracy is not None,
        "split_ratio": run.split_ratio,
        "kernel": (run.svm_config or {}).get("kernel", "linear"),
        "c": (run.svm_config or {}).get("C", 1.0),
        "train_size": run.train_size,
        "test_size": run.test_size,
        "classes": (run.split_config or {}).get("classes", []),
        "missing_classes": (run.split_config or {}).get("missing_classes", []),
        "vocabulary": run.tfidf_vocabulary_size,
        "accuracy": run.accuracy,
        "precision_macro": run.precision_macro,
        "recall_macro": run.recall_macro,
        "f1_macro": run.f1_macro,
        "trained_at": run.trained_at or run.created_at,
    }
