import json
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse


@override_settings(FLASK_API_URL="http://127.0.0.1:5056", INTERNAL_TOKEN="test-token")
@patch("ui.api.requests.request")
class WorkflowTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("anotator", password="Sebuah-kata!!12")
        self.client.force_login(self.user)

    def respond(self, request, payload, status=200):
        request.return_value = Mock(status_code=status, json=Mock(return_value=payload))

    def test_dataset_list_uses_session_owner(self, api):
        self.respond(api, {"datasets": [{"id": 4, "name": "Komentar Freeport", "source": "csv", "status": "ready"}]})
        response = self.client.get(reverse("datasets"), HTTP_X_OWNER_ID="77")
        self.assertContains(response, "Komentar Freeport")
        self.assertEqual(api.call_args.args, ("GET", "http://127.0.0.1:5056/api/datasets"))
        self.assertEqual(api.call_args.kwargs["headers"], {"X-Owner-ID": str(self.user.pk), "X-Internal-Token": "test-token"})

    def test_csv_upload(self, api):
        self.respond(api, {"id": 4}, 201)
        response = self.client.post(reverse("datasets"), {"source": "csv", "name": "Kumpulan", "text_column": "text",
            "label_column": "label", "file": SimpleUploadedFile("data.csv", b"text,label\nBagus,positif\n")})
        self.assertRedirects(response, reverse("dataset", args=[4]), fetch_redirect_response=False)
        self.assertEqual(api.call_args.kwargs["data"]["label_column"], "label")
        self.assertEqual(api.call_args.kwargs["files"]["file"][0], "data.csv")

    def test_youtube_import(self, api):
        self.respond(api, {"id": 4}, 201)
        self.client.post(reverse("datasets"), {"source": "youtube", "video": "abcdefghijk", "limit": "25", "name": "Video"})
        self.assertEqual(api.call_args.kwargs["json"], {"video": "abcdefghijk", "limit": 25, "name": "Video"})

    def test_job_redirect_and_status(self, api):
        self.respond(api, {"job_id": 9}, 202)
        response = self.client.post(reverse("dataset_action", args=[4, "preprocess"]))
        self.assertRedirects(response, reverse("job", args=[9])+"?dataset=4", fetch_redirect_response=False)
        self.respond(api, {"id": 9, "status": "failed", "error": "Data kurang", "run_id": None})
        self.assertContains(self.client.get(reverse("job", args=[9])), "Data kurang")

    def test_review_and_prediction(self, api):
        self.respond(api, {})
        self.client.post(reverse("dataset_action", args=[4, "review"]), {"include": ["2"], "exclude": ["3"]})
        self.assertEqual(api.call_args.kwargs["json"], {"include": [2], "exclude": [3]})
        self.respond(api, {"id": 8}, 202)
        self.client.post(reverse("dataset_action", args=[4, "predict"]), {"model_id": "6"})
        self.assertEqual(api.call_args.kwargs["json"], {"model_id": 6})

    def test_annotation_download(self, api):
        api.return_value = Mock(status_code=200, content=b"id,text,label\n")
        response = self.client.get(reverse("annotations", args=[4]))
        self.assertEqual(response.content, b"id,text,label\n")
        self.assertIn("attachment", response["Content-Disposition"])

    def test_run_without_metrics(self, api):
        self.respond(api, {"id": 3, "dataset_name": "Video", "kind": "prediction", "metrics": None,
            "distribution": {"positif": 0, "negatif": 0, "netral": 5}, "predictions": [{"text": "Komentar", "predicted": "netral"}]})
        response = self.client.get(reverse("run", args=[3]))
        self.assertContains(response, "Distribusi sentimen")
        self.assertNotContains(response, "Matriks kebingungan")

    def test_run_with_metrics(self, api):
        metrics = dict(accuracy=0.5, precision_macro=0.4, recall_macro=0.3, f1_macro=0.2,
                       confusion_matrix=[[1,2,3],[4,5,6],[7,8,9]], report={"positif": {"precision": .5, "recall": .4, "f1-score": .3, "support": 1}})
        self.respond(api, dict(id=3, dataset_name="CSV", kind="evaluation", metrics=metrics, distribution={}, predictions=[]))
        self.assertContains(self.client.get(reverse("run", args=[3])), "Matriks kebingungan")

    def test_dataset_detail_and_errors(self, api):
        api.side_effect = [
            Mock(status_code=200, json=Mock(return_value={"id": 4, "name": "Dataset", "comments": [{"id": 1, "text": "mentah", "cleaned": "bersih"}]})),
            Mock(status_code=200, json=Mock(return_value={"runs": []})),
        ]
        response = self.client.get(reverse("dataset", args=[4]))
        api.side_effect = None
        self.assertContains(response, "mentah")
        self.assertContains(response, "bersih")
        self.respond(api, {"error": "Tidak ditemukan"}, 404)
        self.assertContains(self.client.get(reverse("dataset", args=[4])), "Tidak ditemukan", status_code=404)

    def test_anonymous_redirects_without_backend(self, api):
        response = Client().get(reverse("dataset", args=[4]))
        self.assertEqual(response.status_code, 302)
        api.assert_not_called()

    def test_logout_requires_post(self, api):
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)
        self.assertRedirects(self.client.post(reverse("logout")), reverse("login"))

    def test_registration(self, api):
        client = Client()
        response = client.post(reverse("register"), {"username": "rani", "password1": "Awan-Biru!2026", "password2": "Awan-Biru!2026"})
        self.assertRedirects(response, reverse("dashboard"), fetch_redirect_response=False)
        self.assertTrue(get_user_model().objects.get(username="rani").check_password("Awan-Biru!2026"))

    def test_register_rejects_duplicate_username(self, api):
        self.respond(api, {"datasets": [], "runs": []})
        response = Client().post(reverse("register"), {"username": "anotator", "password1": "Awan-Biru!2026", "password2": "Awan-Biru!2026"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "sudah ada")
        self.assertEqual(get_user_model().objects.filter(username="anotator").count(), 1)

    def test_login_shows_welcome_on_dashboard(self, api):
        self.respond(api, {"datasets": [], "runs": []})
        client = Client()
        response = client.post(reverse("login"), {"username": "anotator", "password": "Sebuah-kata!!12"}, follow=True)
        self.assertRedirects(response, reverse("dashboard"), fetch_redirect_response=False)
        self.assertContains(response, "Selamat datang, anotator")
        self.assertContains(response, "Empat langkah analisis")
        self.assertContains(response, "Belum ada dataset")

    def test_login_rejects_external_next(self, api):
        self.respond(api, {"datasets": [], "runs": []})
        response = Client().post(reverse("login"), {"username": "anotator", "password": "Sebuah-kata!!12",
                                                   "next": "https://evil.example/"})
        self.assertEqual(response["Location"], reverse("dashboard"))

    def test_dashboard_password_change_keeps_session(self, api):
        self.respond(api, {"datasets": [], "runs": []})
        response = self.client.post(reverse("dashboard"), {"old_password": "Sebuah-kata!!12",
                                                           "new_password1": "Kata-Baru!2026", "new_password2": "Kata-Baru!2026"},
                                    follow=True)
        self.assertContains(response, "Kata sandi berhasil diperbarui")
        self.assertContains(response, "Selamat datang, anotator")
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Kata-Baru!2026"))
