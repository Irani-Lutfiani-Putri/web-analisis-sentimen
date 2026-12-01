import requests
from django.conf import settings


class APIError(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


def call(user, method, path, *, csv=False, **kwargs):
    try:
        response = requests.request(
            method, f"{settings.FLASK_API_URL.rstrip('/')}/api/{path}",
            headers={"X-Internal-Token": settings.INTERNAL_TOKEN, "X-Owner-ID": str(user.pk)},
            timeout=(3, 60), allow_redirects=False, **kwargs,
        )
    except requests.RequestException as exc:
        raise APIError("Layanan analisis tidak dapat dihubungi. Coba lagi nanti.", 503) from exc
    if csv and 200 <= response.status_code < 300:
        return response.content
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if 200 <= response.status_code < 300 and isinstance(payload, dict):
        return payload
    if 400 <= response.status_code < 500:
        error = payload.get("error") if isinstance(payload, dict) else None
        raise APIError(error or "Permintaan tidak dapat diproses.", response.status_code)
    raise APIError("Layanan analisis tidak memberikan respons yang dapat digunakan.")
