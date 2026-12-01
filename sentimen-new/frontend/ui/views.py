from functools import wraps

from django.contrib import messages
from django.contrib.auth import login, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.views import LoginView as AuthLoginView
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .api import APIError, call
from .forms import AnnotationImport, CSVImport, SignInForm, SignUpForm, YouTubeImport

LABELS = ("positif", "negatif", "netral")
STATUS = {"ready": "Siap", "imported": "Diimpor", "preprocessed": "Praproses selesai",
          "pending": "Menunggu", "queued": "Dalam antrean", "running": "Sedang diproses",
          "processing": "Sedang diproses", "completed": "Selesai", "done": "Selesai",
          "succeeded": "Selesai", "success": "Selesai", "failed": "Gagal", "error": "Gagal"}
SUMMARY_LABELS = {"total": "Total", "accepted": "Diterima", "rejected": "Ditolak", "excluded": "Dikecualikan",
                  "empty": "Kosong", "duplicates": "Duplikat", "duplicate": "Duplikat", "labeled": "Berlabel",
                  "cleaned": "Dipraproses", "eligible": "Layak", "included": "Disertakan", "processed": "Diproses"}


def private(view):
    @never_cache
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except APIError as exc:
            return render(request, "ui/error.html", {"error": str(exc)}, status=exc.status)
    return wrapped


def status_label(record):
    return STATUS.get(record.get("status"), record.get("status") or "—")


def run_kind(record):
    return "Prediksi" if record.get("kind") in {"prediction", "predict", "prediction_only"} else "Evaluasi"


def upload(file):
    return {"file": (file.name, file, "text/csv")}


def resource_id(value):
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise APIError("Layanan analisis tidak mengembalikan ID yang valid.") from None
    if value < 1:
        raise APIError("Layanan analisis tidak mengembalikan ID yang valid.")
    return value


def safe_next(url):
    """Hanya tujuan internal, supaya parameter `next` tidak dipakai untuk redirect keluar."""
    return url if url and url.startswith("/") and not url.startswith("//") and "\\" not in url else ""


class LoginView(AuthLoginView):
    template_name = "ui/auth.html"
    authentication_form = SignInForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        messages.success(self.request, f"Selamat datang kembali, {form.get_user().get_username()}.")
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Form bawaan membaca `next` dari request.GET saja; dukung juga POST dan nilai mentah.
        context["next"] = safe_next(self.request.POST.get("next") or self.request.GET.get("next"))
        return context


@require_http_methods(["GET", "POST"])
def register(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = SignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(request, "Akun berhasil dibuat. Selamat datang!")
        return redirect("dashboard")
    return render(request, "ui/auth.html", {"form": form, "registering": True})


@private
@require_http_methods(["GET", "POST"])
def dashboard(request):
    if request.method == "POST":
        return change_password(request)
    datasets = call(request.user, "GET", "datasets")["datasets"]
    runs = call(request.user, "GET", "runs")["runs"]
    recent_datasets = [{**row, "status_label": status_label(row)} for row in datasets[:4]]
    recent_runs = [{**row, "kind_label": run_kind(row)} for row in runs[:4]]
    steps = [
        ("Upload atau ambil komentar", "Masukkan CSV berlabel anotator atau tarik komentar publik YouTube.", "datasets"),
        ("Jalankan preprocessing", "Case folding, tokenisasi, normalisasi, stopword, dan stemming Sastrawi.", "datasets"),
        ("Latih TF-IDF dan SVM", "Latih model dari label manusia, lalu evaluasi pada data uji.", "dataset"),
        ("Baca hasil analisis", "Lihat sebaran sentimen, metrik, dan prediksi per komentar.", "runs"),
    ]
    return render(request, "ui/dashboard.html", {
        "dataset_count": len(datasets), "run_count": len(runs), "datasets": recent_datasets,
        "runs": recent_runs,
        "latest_dataset": datasets[0] if datasets else None,
        "latest_run": runs[0] if runs else None,
        "preprocessed": sum(1 for row in datasets if row.get("status") in {"preprocessed", "completed"}),
        "steps": steps,
        "password_form": PasswordChangeForm(request.user),
    })


def change_password(request):
    form = PasswordChangeForm(request.user, request.POST)
    if form.is_valid():
        form.save()
        update_session_auth_hash(request, form.user)
        messages.success(request, "Kata sandi berhasil diperbarui.")
    else:
        messages.error(request, "Kata sandi lama belum sesuai atau kata sandi baru tidak memenuhi syarat.")
    return redirect("dashboard")


@private
@require_http_methods(["GET", "POST"])
def datasets(request):
    source = request.POST.get("source") if request.method == "POST" else None
    if request.method == "POST" and source not in {"csv", "youtube"}:
        raise Http404
    csv_form = CSVImport(request.POST if source == "csv" else None, request.FILES if source == "csv" else None, prefix="csv")
    youtube_form = YouTubeImport(request.POST if source == "youtube" else None, prefix="youtube")
    # Accept the API field names on non-template clients as well.
    if source and "name" in request.POST:
        if source == "csv":
            csv_form = CSVImport(request.POST, request.FILES)
        else:
            youtube_form = YouTubeImport(request.POST)
    form = csv_form if source == "csv" else youtube_form if source == "youtube" else None
    if form is not None and form.is_valid():
        fields = form.cleaned_data.copy()
        try:
            if source == "csv":
                result = call(request.user, "POST", "datasets", files=upload(fields.pop("file")), data=fields)
            else:
                result = call(request.user, "POST", "datasets/youtube", json=fields)
            pk = resource_id(result.get("id"))
        except APIError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Dataset berhasil ditambahkan.")
            return redirect("dataset", dataset_id=pk)
    rows = call(request.user, "GET", "datasets")["datasets"]
    return render(request, "ui/datasets.html", {"csv_form": csv_form, "youtube_form": youtube_form,
                  "datasets": [{**row, "status_label": status_label(row)} for row in rows]})


@private
@require_GET
def dataset(request, dataset_id):
    data = call(request.user, "GET", f"datasets/{dataset_id}")
    models = []
    model_error = None
    try:
        models = [row for row in call(request.user, "GET", "runs")["runs"]
                  if row.get("kind") in {"train", "training", "evaluation", "evaluate"} or row.get("model_id")]
    except APIError as exc:
        model_error = str(exc)
    summary = [(SUMMARY_LABELS.get(key, key.replace("_", " ").capitalize()), value)
               for key, value in (data.get("summary") or {}).items() if not isinstance(value, (dict, list))]
    page = Paginator(data.get("comments") or [], 25).get_page(request.GET.get("page"))
    return render(request, "ui/dataset.html", {"data": data, "dataset_id": dataset_id, "page_obj": page,
                  "summary": summary, "status_label": status_label(data), "models": models,
                  "model_error": model_error, "annotation_form": AnnotationImport()})


@private
@require_POST
def dataset_action(request, dataset_id, action):
    if action not in {"preprocess", "review", "train", "predict"}:
        raise Http404
    back = reverse("dataset", args=[dataset_id])
    page = request.POST.get("page", "")
    if page.isascii() and page.isdigit():
        back += f"?page={page}"
    fields = {}
    try:
        if action == "review":
            fields = {key: [resource_id(value) for value in request.POST.getlist(key)] for key in ("exclude", "include")}
            if not any(fields.values()):
                messages.info(request, "Tidak ada perubahan yang dipilih.")
                return redirect(back)
        if action == "predict":
            if not request.POST.get("model_id", "").isascii() or not request.POST["model_id"].isdigit():
                messages.error(request, "Pilih model terlatih sebelum memulai prediksi.")
                return redirect(back)
            fields["model_id"] = resource_id(request.POST["model_id"])
        result = call(request.user, "POST", f"datasets/{dataset_id}/{action}", json=fields)
        if action != "review":
            job_id = resource_id(result.get("id") or result.get("job_id"))
            return redirect(f"{reverse('job', args=[job_id])}?dataset={dataset_id}")
        messages.success(request, "Perubahan tinjauan disimpan.")
    except APIError as exc:
        messages.error(request, str(exc))
    return redirect(back)


@private
@require_http_methods(["GET", "POST"])
def annotations(request, dataset_id):
    path = f"datasets/{dataset_id}/annotations"
    if request.method == "GET":
        content = call(request.user, "GET", path, csv=True)
        return HttpResponse(content, content_type="text/csv; charset=utf-8", headers={
            "Content-Disposition": f'attachment; filename="anotasi-{dataset_id}.csv"',
            "X-Content-Type-Options": "nosniff",
        })
    form = AnnotationImport(request.POST, request.FILES)
    if form.is_valid():
        try:
            call(request.user, "POST", path, files=upload(form.cleaned_data["file"]))
        except APIError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Label anotator berhasil diimpor.")
    else:
        messages.error(request, " ".join(error for errors in form.errors.values() for error in errors))
    return redirect("dataset", dataset_id=dataset_id)


@private
@require_GET
def job(request, job_id):
    data = call(request.user, "GET", f"jobs/{job_id}")
    active = data.get("status") in {"queued", "pending", "running", "processing", "started"}
    dataset_id = request.GET.get("dataset", "")
    back = reverse("dataset", args=[dataset_id]) if dataset_id.isascii() and dataset_id.isdigit() else reverse("datasets")
    result = reverse("run", args=[resource_id(data["run_id"])]) if data.get("run_id") else None
    return render(request, "ui/job.html", {"job": data, "active": active, "back": back, "result": result,
                  "status_label": status_label(data)})


@private
@require_GET
def runs(request):
    records = call(request.user, "GET", "runs")["runs"]
    return render(request, "ui/runs.html", {"runs": [{**row, "kind_label": run_kind(row)} for row in records]})


@private
@require_GET
def run(request, run_id):
    data = call(request.user, "GET", f"runs/{run_id}")
    counts = data.get("distribution") or {}
    total = sum(counts.get(label, 0) for label in LABELS)
    distribution = [{"label": label, "count": counts.get(label, 0),
                     "pct": 100 * counts.get(label, 0) / total if total else 0} for label in LABELS]
    metrics = data.get("metrics")
    matrix = report = []
    labels = LABELS
    if metrics is not None:
        labels = metrics.get("labels") or data.get("labels") or ("negatif", "netral", "positif")
        matrix = list(zip(labels, metrics.get("confusion_matrix") or []))
        report = [(label, row.get("precision"), row.get("recall"), row.get("f1-score", row.get("f1")), row.get("support"))
                  for label, row in (metrics.get("report") or {}).items() if label in LABELS and isinstance(row, dict)]
    page = Paginator(data.get("predictions") or [], 25).get_page(request.GET.get("page"))
    return render(request, "ui/run.html", {"data": data, "metrics": metrics, "matrix": matrix, "report": report,
                  "labels": labels, "distribution": distribution, "total": total, "page_obj": page})
