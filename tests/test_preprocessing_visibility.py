import os
from types import SimpleNamespace

import pytest
from itsdangerous import URLSafeTimedSerializer

from app import create_app
from app.extensions import db
from app.models import Comment, Dataset, User


@pytest.fixture
def dataset(monkeypatch):
    if not os.environ.get("TEST_DATABASE_URL"):
        pytest.skip("TEST_DATABASE_URL MySQL terpisah belum tersedia")
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    app = create_app()
    app.config.update(TESTING=True)
    with app.app_context():
        db.create_all()
        user = User(full_name="Peneliti", email="visibility@test.local")
        user.set_password("secure-password-123")
        db.session.add(user)
        db.session.flush()
        row = Dataset(
            user_id=user.id,
            original_filename="visibility.csv",
            stored_filename="visibility-private.csv",
            file_path="private",
            row_count=5,
            comment_column="isi",
            status="validated",
        )
        db.session.add(row)
        db.session.flush()
        rows = [
            ("tambang bagus", "Positif", "lexicon", "accepted"),
            ("tambang merusak", "Negatif", "lexicon", "accepted"),
            ("tambang biasa", "Netral", "lexicon", "accepted"),
            ("tidak buruk", None, "review", "review"),
            ("entah apa", None, None, None),
        ]
        for index, (text, label, source, review) in enumerate(rows, start=2):
            db.session.add(
                Comment(
                    dataset_id=row.id,
                    row_number=index,
                    comment_text=text,
                    sentiment_label=label,
                    label_source=source,
                    review_status=review,
                    lexicon_score=1 if label else None,
                )
            )
        db.session.commit()
        payload = SimpleNamespace(app=app, id=row.id)
    yield payload
    with app.app_context():
        db.session.remove()
        db.drop_all()


def login(app, email):
    client = app.test_client()
    with client.session_transaction() as session:
        session["csrf_token"] = "visibility-nonce"
    token = URLSafeTimedSerializer(app.secret_key, salt="wtf-csrf-token").dumps("visibility-nonce")
    response = client.post(
        "/login",
        data={"email": email, "password": "secure-password-123", "csrf_token": token},
    )
    assert response.status_code == 302
    return client


def test_preprocessing_shows_stages_without_comment_table(dataset):
    client = login(dataset.app, "visibility@test.local")
    html = client.get(f"/preprocessing?dataset_id={dataset.id}").data.decode()
    assert "Cleaning" in html
    assert "Case Folding" in html
    assert "Tokenizing" in html
    assert "Stopword Removal" in html
    assert "Stemming" in html
    assert "Jalankan Preprocessing" in html
    assert "Download" not in html
    assert "Lanjut ke Klasifikasi" not in html
    assert "tambang bagus" not in html
    assert "tidak buruk" not in html
    assert "entah apa" not in html


def test_preprocessing_comparison_shows_each_stage(dataset):
    with dataset.app.app_context():
        comment = db.session.execute(
            db.select(Comment).filter_by(dataset_id=dataset.id, comment_text="tambang bagus")
        ).scalar_one()
        comment.cleaned_text = "tambang bagus"
        db.session.get(Dataset, dataset.id).status = "processed"
        db.session.commit()
    client = login(dataset.app, "visibility@test.local")
    html = client.get(f"/preprocessing?dataset_id={dataset.id}").data.decode()
    for header in (
        "Komentar asli", "Cleaning", "Case Folding", "Tokenizing",
        "Normalisasi Kata", "Stopword Removal", "Stemming", "Label",
    ):
        assert header in html
    assert "tambang | bagus" in html
    assert "Download" not in html
    assert "Lanjut ke Klasifikasi" in html
    assert f"/classification?dataset_id={dataset.id}" in html


def test_preprocessing_hides_review_and_labeling_links(dataset):
    client = login(dataset.app, "visibility@test.local")
    html = client.get(f"/preprocessing?dataset_id={dataset.id}").data.decode()
    assert "Buka Review dan Label" not in html
    assert "Buka Pelabelan Otomatis" not in html
    assert "Hitung Ulang Label Otomatis" not in html


def test_preprocessing_hides_label_metadata(dataset):
    client = login(dataset.app, "visibility@test.local")
    html = client.get(f"/preprocessing?dataset_id={dataset.id}").data.decode()
    assert "<th>Sumber</th>" not in html
    assert "<th>Skor</th>" not in html
    assert "/preprocessing/labels/manual" not in html


def test_labeling_page_shows_counts_and_rerun(dataset):
    client = login(dataset.app, "visibility@test.local")
    html = client.get(f"/preprocessing/labeling?dataset_id={dataset.id}").data.decode()
    assert "Hitung Ulang Label Otomatis" in html
    assert "Buka Review dan Label (2)" in html
    assert "2 komentar menunggu label manual" in html
    assert "Kembali ke Preprocessing" in html


def test_preprocessing_never_shows_labels_link(dataset):
    client = login(dataset.app, "visibility@test.local")
    html = client.get(f"/preprocessing?dataset_id={dataset.id}").data.decode()
    assert "Buka Review dan Label" not in html


def test_preprocessing_rejects_duplicate_run(dataset, monkeypatch):
    dataset.app.config["WTF_CSRF_ENABLED"] = False
    client = login(dataset.app, "visibility@test.local")
    monkeypatch.setattr("app.routes.preprocessing.is_processing", lambda _: True)
    response = client.post("/preprocessing/run", data={"dataset_id": dataset.id})
    assert response.status_code == 409
    assert b"sedang berjalan" in response.data


def test_preprocessing_rejects_unlabeled_dataset(dataset):
    dataset.app.config["WTF_CSRF_ENABLED"] = False
    client = login(dataset.app, "visibility@test.local")
    response = client.post("/preprocessing/run", data={"dataset_id": dataset.id})
    assert response.status_code == 409
    assert b"Pelabelan Lexicon" in response.data
    assert b"Tunggu sampai prosesnya selesai" in response.data


def test_preprocessing_reports_label_problem_as_job_message(dataset):
    from app.services.job_service import create_job, delete_job, get_job
    from app.services.preprocessing_service import PreprocessingError, process_dataset

    with dataset.app.app_context():
        db.session.execute(db.update(Comment).values(lexicon_processed_at=None))
        db.session.commit()
        job_id = create_job("preprocessing", dataset.id)
        try:
            with pytest.raises(PreprocessingError, match="belum diberi label Lexicon"):
                process_dataset(dataset.id)
            assert get_job(job_id)["status"] == "queued"
        finally:
            delete_job(job_id)


def test_job_registry_uses_shared_file_for_other_workers(dataset):
    from app.services import job_service

    with dataset.app.app_context():
        job_id = job_service.create_job("preprocessing", dataset.id)
        try:
            path = job_service._path(job_id)
            assert path.is_file()
            assert job_service.get_job(job_id)["dataset_id"] == dataset.id
        finally:
            job_service.delete_job(job_id)


def test_manual_label_rows_do_not_block_preprocessing(dataset):
    """An annotator dataset never runs the lexicon, so it must not be gated on it."""
    from app.routes.preprocessing import _run_waiting_lexicon
    from app.services.preprocessing_service import process_dataset

    dataset.app.config["WTF_CSRF_ENABLED"] = False
    with dataset.app.app_context():
        # Every row carries a human label and none has seen the lexicon.
        db.session.execute(
            db.update(Comment).values(
                lexicon_processed_at=None,
                manual_label="Netral",
                sentiment_label="Netral",
                label_source="manual",
            )
        )
        db.session.commit()
        row = db.session.get(Dataset, dataset.id)
        assert _run_waiting_lexicon(row) is False
        assert process_dataset(dataset.id) > 0

    client = login(dataset.app, "visibility@test.local")
    response = client.post("/preprocessing/run", data={"dataset_id": dataset.id})
    assert response.status_code == 302
    assert b"Pelabelan Lexicon" not in response.data


def test_unlabeled_rows_still_block_preprocessing(dataset):
    """A real training dataset without lexicon labels must keep the guard."""
    from app.routes.preprocessing import _run_waiting_lexicon

    with dataset.app.app_context():
        db.session.execute(db.update(Comment).values(lexicon_processed_at=None, manual_label=None))
        db.session.commit()
        row = db.session.get(Dataset, dataset.id)
        assert _run_waiting_lexicon(row) is True


def test_preprocessing_paginates_visible_rows(dataset):
    """Page size is honoured and the total row count is exposed."""
    from app.services.comment_query import ALL_ROWS, PAGE_SIZE, paginate

    with dataset.app.app_context():
        comments, total, page, total_pages = paginate(dataset.id, '', 'semua', 1)
        assert len(comments) == min(total, PAGE_SIZE)
        assert total == 3          # three rows carry a label in the fixture
        assert page == 1

        everything, total_all, page_all, pages_all = paginate(
            dataset.id, '', 'semua', 1, per_page=ALL_ROWS
        )
        assert len(everything) == total_all == total
        assert page_all == 1 and pages_all == 1


def test_preprocessing_page_shows_total_and_pagination(dataset):
    client = login(dataset.app, "visibility@test.local")
    html = client.get(f"/preprocessing?dataset_id={dataset.id}").data.decode()
    assert "Total baris dataset" in html
    assert "Tampilkan semua" in html
    assert "Halaman 1 dari" in html
    assert "per_page=0" in html


def test_preprocessing_show_all_lists_every_row(dataset):
    """per_page=0 renders every visible row in one table."""
    from app.services.comment_query import ALL_ROWS, paginate
    from app.services.preprocessing_service import PREPROCESSING_VERSION

    with dataset.app.app_context():
        # Rows need cleaned_text to appear in the comparison table.
        db.session.execute(db.update(Comment).values(
            cleaned_text='tambang bagus', preprocessing_version=PREPROCESSING_VERSION))
        db.session.commit()
        _, total, _, _ = paginate(dataset.id, '', 'semua', 1, per_page=ALL_ROWS)
    client = login(dataset.app, "visibility@test.local")
    html = client.get(f"/preprocessing?dataset_id={dataset.id}&per_page=0").data.decode()
    assert f"Semua {total} baris ditampilkan" in html
    assert "Tampilkan 10 per halaman" in html
    assert html.count('<tr>') >= total
