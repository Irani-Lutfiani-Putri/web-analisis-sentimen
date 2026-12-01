import io

import pytest

from backend.app import create_app
from backend.worker import work_once


@pytest.fixture
def api(tmp_path):
    app = create_app(data_dir=tmp_path, internal_token='secret')
    store = app.extensions['store']
    store.migrate()
    return app.test_client(), store


def headers(owner='1'):
    return {'X-Internal-Token': 'secret', 'X-Owner-ID': owner}


def upload(client, csv, **fields):
    return client.post('/api/datasets', headers=headers(), data={
        'file': (io.BytesIO(csv), 'input.csv'), 'text_column': 'text', **fields,
    })


def test_auth_upload_and_ownership(api):
    client, _ = api
    assert client.get('/api/datasets').status_code == 401
    assert upload(client, b'text\n\xff').status_code == 400
    assert upload(client, b'text\n"unclosed').status_code == 400
    assert upload(client, b'text,label\nhello,bogus', label_column='label').status_code == 400
    result = upload(client, b'text\ntidak bagus\n')
    assert result.status_code == 201
    path = '/api/datasets/' + str(result.json['id'])
    assert client.get(path, headers=headers('2')).status_code == 404
    assert client.get('/api/datasets', headers=headers('2')).json == {'datasets': []}
    assert client.get(path, headers=headers()).json['comments'][0]['text'] == 'tidak bagus'


def job(client, store, path, payload=None, status='completed'):
    res = client.post(path, headers=headers(), json=payload or {})
    assert res.status_code == 202, res.json
    assert work_once(store)
    job_path = '/api/jobs/' + str(res.json['id'])
    assert client.get(job_path, headers=headers('2')).status_code == 404
    res = client.get(job_path, headers=headers()).json
    assert res['status'] == status, res
    return res


def test_dedupe_negation_and_small_training(api):
    client, store = api
    row = upload(client, b'text\nGak bagus\nTidak bagus\n!!!\n').json
    path = f"/api/datasets/{row['id']}"
    job(client, store, path + '/preprocess')
    data = client.get(path, headers=headers()).json
    assert data['comments'][0]['cleaned'] == 'tidak bagus'
    assert [x['excluded'] for x in data['comments']] == [False, True, True]
    assert job(client, store, path + '/train', status='failed')['error']


def test_review_and_annotation_roundtrip(api):
    client, _ = api
    data = upload(client, b'text\nKomentar satu\nKomentar dua\n').json
    path = f"/api/datasets/{data['id']}"
    first, second = client.get(path, headers=headers()).json['comments']
    assert client.post(path + '/review', headers=headers(), json={'exclude': [second['id']]}).status_code == 200
    annotations = path + '/annotations'
    assert b'Komentar dua' not in client.get(annotations, headers=headers()).data
    csv = f"id,label\n{first['id']},positif\n".encode()
    assert client.post(annotations, headers=headers(), data={'file': (io.BytesIO(csv), 'labels.csv')}).json == {'updated': 1}
    assert client.get(path, headers=headers()).json['comments'][0]['label'] == 'positif'


def test_holdout_vocabulary_and_prediction(api):
    import joblib

    client, store = api
    texts = ['bagus', 'buruk', 'biasa']
    labels = ['positif', 'negatif', 'netral']
    suffixes = ['kucing', 'anjing', 'burung', 'gajah', 'kelinci']
    raw = 'text,label\n' + ''.join(f'{text} {suffix},{label}\n' for text, label in zip(texts, labels)
                                   for suffix in suffixes)
    source = upload(client, raw.encode(), label_column='label').json['id']
    path = f'/api/datasets/{source}'
    job(client, store, path + '/preprocess')
    trained = job(client, store, path + '/train')
    run_id = trained['run_id']
    result = client.get(f'/api/runs/{run_id}', headers=headers()).json
    assert client.get(f'/api/runs/{run_id}', headers=headers('2')).status_code == 404
    assert len(result['metrics']['confusion_matrix']) == 3
    assert all(len(row) == 3 for row in result['metrics']['confusion_matrix'])
    assert len(result['predictions']) == 3
    vocab = joblib.load(store.directory / 'models' / f"{trained['id']}.joblib").named_steps['tfidf'].vocabulary_
    cleaned = {r['text']: r['cleaned'] for r in client.get(path, headers=headers()).json['comments']}
    assert all(cleaned[p['text']] not in vocab for p in result['predictions'])
    target = upload(client, b'text\ntidak bagus\n').json['id']
    path = f'/api/datasets/{target}'
    job(client, store, path + '/preprocess')
    run_id = job(client, store, path + '/predict', {'model_id': run_id})['run_id']
    result = client.get(f'/api/runs/{run_id}', headers=headers()).json
    assert result['metrics'] is None
    assert result['predictions'][0]['actual'] is None
    assert sum(result['distribution'].values()) == 1


def test_youtube_pages_and_quota(api, monkeypatch):
    from backend import inputs

    client, store = api
    monkeypatch.setenv('YOUTUBE_API_KEY', 'mock-key')
    calls = []

    class Response:
        status_code = 200

        def json(self):
            i = len(calls)
            row = {'id': f'comment{i}', 'snippet': {'textOriginal': f'Komentar {i}'}}
            response = {'items': [{'snippet': {'topLevelComment': row}}]}
            if i == 1:
                response['nextPageToken'] = 'page2'
            return response

    def get(url, *, params, **kwargs):
        calls.append(params.copy())
        return Response()

    monkeypatch.setattr(inputs.requests, 'get', get)
    response = client.post('/api/datasets/youtube', headers=headers(), json={
        'video': 'https://youtu.be/abcdefghijk', 'limit': 2, 'name': 'YouTube',
    })
    assert response.status_code == 202
    assert work_once(store)
    result = client.get(f"/api/datasets/{response.json['id']}", headers=headers()).json
    assert result['fetched_at'] and result['video_id'] == 'abcdefghijk'
    assert [row['youtube_id'] for row in result['comments']] == ['comment1', 'comment2']
    assert calls[1]['pageToken'] == 'page2'

    class Quota:
        status_code = 403

        def json(self):
            return {'error': {'errors': [{'reason': 'quotaExceeded'}]}}

    monkeypatch.setattr(inputs.requests, 'get', lambda *args, **kwargs: Quota())
    response = client.post('/api/datasets/youtube', headers=headers(), json={'video': 'abcdefghijk'})
    assert work_once(store)
    failed = client.get(f"/api/jobs/{response.json['job_id']}", headers=headers()).json
    assert failed['status'] == 'failed' and 'Kuota' in failed['error']
