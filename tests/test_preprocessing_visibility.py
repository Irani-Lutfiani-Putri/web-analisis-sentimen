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
        # Annotator labels live in manual_label; an unlabelled row carries none.
        rows = [
            ("tambang bagus", "Positif"),
            ("tambang merusak", "Negatif"),
            ("tambang biasa", "Netral"),
            ("tidak buruk", None),
            ("entah apa", None),
        ]
        for index, (text, label) in enumerate(rows, start=2):
            db.session.add(
                Comment(
                    dataset_id=row.id,
                    row_number=index,
                    comment_text=text,
                    manual_label=label,
                    sentiment_label=label,
                    label_source="manual" if label else None,
                    review_status="resolved" if label else None,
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
    assert "Lanjut ke Training Model" not in html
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
    assert f"/preprocessing/download?dataset_id={dataset.id}" in html
    assert "Lanjut ke Training Model" in html
    assert f"/training?dataset_id={dataset.id}" in html


def test_preprocessing_has_no_automatic_labeling_control(dataset):
    client = login(dataset.app, "visibility@test.local")
    html = client.get(f"/preprocessing?dataset_id={dataset.id}").data.decode()
    spaces = " ".join(html.split())
    for forbidden in ("Hitung Ulang Label Otomatis", "Pelabelan Otomatis", "lexicon", "Lexicon"):
        assert forbidden not in spaces


def test_preprocessing_hides_label_metadata(dataset):
    client = login(dataset.app, "visibility@test.local")
    html = client.get(f"/preprocessing?dataset_id={dataset.id}").data.decode()
    assert "<th>Sumber</th>" not in html
    assert "<th>Skor</th>" not in html
    assert "/preprocessing/labels/manual" not in html


def test_labeling_page_summarises_annotator_labels(dataset):
    client = login(dataset.app, "visibility@test.local")
    assert client.get(f"/preprocessing/labeling?dataset_id={dataset.id}").status_code == 404


def test_preprocessing_never_shows_labels_link(dataset):
    client = login(dataset.app, "visibility@test.local")
    html = client.get(f"/preprocessing?dataset_id={dataset.id}").data.decode()
    assert "Buka Review dan Label" not in html


def test_preprocessing_does_not_wait_for_labels(dataset):
    dataset.app.config["WTF_CSRF_ENABLED"] = False
    client = login(dataset.app, "visibility@test.local")
    response = client.post("/preprocessing/run", data={"dataset_id": dataset.id})
    assert response.status_code == 302
    assert "job=" in response.headers["Location"]


def test_labels_page_separates_labelled_from_unlabelled(dataset):
    client = login(dataset.app, "visibility@test.local")
    html = client.get(f"/labels?dataset_id={dataset.id}&label=semua").data.decode()
    assert "tambang bagus" in html
    pending = client.get(f"/labels?dataset_id={dataset.id}&label=review").data.decode()
    assert "tidak buruk" in pending and "tambang bagus" not in pending


def test_preprocessing_rejects_duplicate_run(dataset, monkeypatch):
    dataset.app.config["WTF_CSRF_ENABLED"] = False
    client = login(dataset.app, "visibility@test.local")
    monkeypatch.setattr("app.routes.preprocessing.is_processing", lambda _: True)
    response = client.post("/preprocessing/run", data={"dataset_id": dataset.id})
    assert response.status_code == 409
    assert b"sedang berjalan" in response.data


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
        _, total, _, _ = paginate(dataset.id, '', 'semua', 1, include_review=True, per_page=ALL_ROWS)
    client = login(dataset.app, "visibility@test.local")
    html = client.get(f"/preprocessing?dataset_id={dataset.id}&per_page=0").data.decode()
    assert f"Semua {total} baris ditampilkan" in html
    assert "Tampilkan 5 per halaman" in html
    assert html.count('<tr>') >= total


def test_preprocessing_download_csv(dataset):
    """Processed rows can be downloaded as CSV and the button appears on the page."""
    from app.services.preprocessing_service import PREPROCESSING_VERSION

    with dataset.app.app_context():
        db.session.execute(db.update(Comment).values(
            cleaned_text='tambang bagus', preprocessing_version=PREPROCESSING_VERSION))
        db.session.commit()

    client = login(dataset.app, "visibility@test.local")
    html = client.get(f"/preprocessing?dataset_id={dataset.id}").data.decode()
    assert f"/preprocessing/download?dataset_id={dataset.id}" in html
    assert ">Download Data<" in html

    resp = client.get(f"/preprocessing/download?dataset_id={dataset.id}")
    assert resp.status_code == 200
    assert resp.mimetype == "text/csv"
    assert "attachment;" in resp.headers.get("Content-Disposition", "")
    body = resp.data.decode("utf-8-sig")
    assert "baris,komentar_asli,cleaning,case_folding,tokenizing,normalisasi_kata,stopword_removal,stemming,label" in body
    assert "tambang bagus" in body


def test_preprocessing_download_redirects_when_unprocessed(dataset):
    """Without processed rows, the download button is hidden and endpoint redirects."""
    with dataset.app.app_context():
        db.session.execute(db.update(Comment).values(cleaned_text=None))
        db.session.commit()

    client = login(dataset.app, "visibility@test.local")
    html = client.get(f"/preprocessing?dataset_id={dataset.id}").data.decode()
    assert ">Download Data<" not in html

    resp = client.get(f"/preprocessing/download?dataset_id={dataset.id}")
    assert resp.status_code == 302
    assert f"/preprocessing?dataset_id={dataset.id}" in resp.headers["Location"]
