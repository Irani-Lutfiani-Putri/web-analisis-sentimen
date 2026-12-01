import csv
import io
import re
from urllib.parse import parse_qs, urlparse

import requests

LABELS = ['positif', 'negatif', 'netral']
MAX_ROWS = 10000
MAX_BYTES = 5 * 1024 * 1024


class InputError(ValueError):
    pass


def csv_rows(file, columns):
    if file is None:
        raise InputError('Unggah berkas CSV.')
    raw = file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise InputError('Ukuran CSV maksimum 5 MiB.')
    try:
        text = raw.decode('utf-8-sig')
        if '\x00' in text:
            raise InputError('CSV memuat karakter NUL.')
        reader = csv.DictReader(io.StringIO(text, newline=''), strict=True)
        fields = reader.fieldnames or []
        if len(set(fields)) != len(fields) or not set(columns) <= set(fields):
            raise InputError('Kolom CSV tidak sesuai: ' + ', '.join(columns))
        for index, row in enumerate(reader, 1):
            if index > MAX_ROWS:
                raise InputError(f'CSV maksimum {MAX_ROWS} baris data.')
            if None in row or None in row.values():
                raise InputError(f'Jumlah kolom tidak sesuai pada baris data {index}.')
            yield index, row
    except (UnicodeError, csv.Error) as exc:
        raise InputError('Gunakan CSV UTF-8 dengan format yang valid.') from exc


def parse_label(value, index):
    label = value.strip().casefold()
    if label and label not in LABELS:
        raise InputError(f'Label tidak valid pada baris data {index}. Gunakan positif, negatif, atau netral.')
    return label or None


def video_id(value):
    pattern = r'[A-Za-z0-9_-]{11}'
    if isinstance(value, str):
        value = value.strip()
        if re.fullmatch(pattern, value):
            return value
        try:
            url = urlparse(value)
            host = url.hostname
            parts = url.path.strip('/').split('/')
            candidate = ''
            if url.scheme in ('http', 'https'):
                if host == 'youtu.be' and len(parts) == 1:
                    candidate = parts[0]
                elif host in ('youtube.com', 'www.youtube.com', 'm.youtube.com'):
                    if parts == ['watch']:
                        candidate = parse_qs(url.query).get('v', [''])[0]
                    elif len(parts) == 2 and parts[0] in ('shorts', 'live', 'embed'):
                        candidate = parts[1]
            if re.fullmatch(pattern, candidate):
                return candidate
        except ValueError:
            pass
    raise InputError('Masukkan URL atau ID video YouTube yang valid.')


YOUTUBE_ERRORS = {
    'commentsDisabled': 'Komentar dinonaktifkan untuk video ini.',
    'videoNotFound': 'Video tidak ditemukan atau tidak publik.',
    'quotaExceeded': 'Kuota YouTube Data API habis. Coba lagi setelah kuota diperbarui.',
    'dailyLimitExceeded': 'Kuota harian YouTube Data API habis.',
    'keyInvalid': 'Periksa konfigurasi YOUTUBE_API_KEY.',
    'accessNotConfigured': 'Aktifkan YouTube Data API v3 pada proyek Google Cloud.',
}


def fetch_youtube(video, limit, key):
    if not key:
        raise InputError('Atur YOUTUBE_API_KEY sebelum mengambil komentar YouTube.')
    rows, seen, pages = [], set(), set()
    params = {'part': 'snippet', 'videoId': video, 'key': key, 'textFormat': 'plainText'}
    # Bound requests even if the API returns sparse pages.
    for _ in range((limit + 99) // 100 + 20):
        params['maxResults'] = min(100, limit - len(rows))
        try:
            response = requests.get('https://www.googleapis.com/youtube/v3/commentThreads',
                                    params=params, timeout=(5, 20), allow_redirects=False)
            body = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise InputError('YouTube Data API tidak dapat dihubungi. Coba lagi.') from exc
        if response.status_code != 200:
            errors = body.get('error', {}).get('errors') or [{}]
            raise InputError(YOUTUBE_ERRORS.get(errors[0].get('reason'),
                                              'YouTube menolak permintaan. Periksa akses video dan konfigurasi API.'))
        for item in body.get('items', []):
            comment = item['snippet']['topLevelComment']
            text = comment['snippet'].get('textOriginal') or comment['snippet'].get('textDisplay', '')
            if text.strip() and comment['id'] not in seen:
                seen.add(comment['id'])
                rows.append((comment['id'], text))
                if len(rows) >= limit:
                    return rows
        page = body.get('nextPageToken')
        if not page:
            return rows
        if page in pages:
            break
        pages.add(page)
        params['pageToken'] = page
    raise InputError('Pagination YouTube tidak selesai. Coba lagi dengan batas komentar lebih kecil.')
