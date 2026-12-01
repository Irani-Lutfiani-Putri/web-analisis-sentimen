"""E2E smoke: upload unlabeled -> training download -> label -> upload -> train -> classify."""
import csv, io, sys
sys.path.insert(0, '.')

from app import create_app
from app.extensions import db
from app.models import Dataset, ModelRun

app = create_app()
app.config['WTF_CSRF_ENABLED'] = False

with app.app_context():
    from flask_login import login_user
    from app.models import User
    admin = db.session.execute(db.select(User).filter_by(email='admin@example.com')).scalar_one_or_none()
    if admin is None:
        admin = db.session.execute(db.select(User).limit(1)).scalar_one()
    print('admin:', admin.email)

client = app.test_client()

# login
r = client.post('/login', data={'email': admin.email, 'password': 'admin123'}, follow_redirects=True)
assert r.status_code == 200, r.status_code

# 1. upload unlabeled dataset
rows = [
    ['comment', 'label'],
    ['mantap sekali hasil tambangnya', ''],
    ['biasa saja sih', ''],
    ['jelek banget pelayanannya', ''],
    ['sangat mendukung perkembangan ini', ''],
    ['kurang begitu tertarik', ''],
    ['parah kerusakan lingkungannya', ''],
    ['hebat perusahaan ini maju', ''],
    ['netral saja pendapat saya', ''],
    ['buruk sekali manajemennya', ''],
    ['luar biasa pencapaiannya', ''],
    ['tidak jelas kabarnya', ''],
    ['keren banget inovasinya', ''],
]
def to_csv_bytes(rows_):
    out_ = io.StringIO()
    csv.writer(out_, lineterminator='\n').writerows(rows_)
    return out_.getvalue().encode('utf-8')

buf = to_csv_bytes(rows)
r = client.post('/upload', data={'file': (io.BytesIO(buf), 'e2e_unlabeled.csv'), 'comment_column': 'comment'}, follow_redirects=True)
print('upload unlabeled:', r.status_code)
with app.app_context():
    ds = db.session.execute(db.select(Dataset).order_by(Dataset.id.desc())).scalars().first()
    print('dataset:', ds.id, ds.original_filename, ds.dataset_type)
    ds_id = ds.id

# 2. training page auto-preprocess + download
r = client.get(f'/training?dataset_id={ds_id}')
print('training page:', r.status_code)
r = client.get(f'/training/download?dataset_id={ds_id}')
print('download csv:', r.status_code, r.mimetype)
assert r.status_code == 200
content = r.data.decode('utf-8-sig')
print('csv head:', content.splitlines()[0], '|', content.splitlines()[1][:80])

# 3. label manually
reader = list(csv.reader(io.StringIO(content)))
header, data = reader[0], reader[1:]
labels = ['Positif', 'Negatif', 'Netral'] * 5
out = [['comment', 'label']] + [[row[1], labels[i]] for i, row in enumerate(data)]
buf2 = to_csv_bytes(out)
# 4. upload labelled -> train
r = client.post('/training/upload-labels', data={
    'file': (io.BytesIO(buf2), 'e2e_labelled.csv'),
    'comment_column': 'comment',
    'label_column': 'label',
    'split_ratio': '80:20',
}, follow_redirects=True)
print('upload labelled -> train:', r.status_code)
if r.status_code != 200:
    import re
    text = r.get_data(as_text=True)
    m = re.search(r'id="file-error"[^>]*>(.*?)</p>', text, re.S)
    print('file-error:', ' '.join(m.group(1).split()) if m else 'not found')

with app.app_context():
    run = db.session.execute(db.select(ModelRun).order_by(ModelRun.id.desc())).scalars().first()
    print('model run:', run.id, run.status)
    new_run_id = run.id

# 5. classification page with model selection
r = client.get('/classification')
print('classification page:', r.status_code)
r = client.post('/classification/predict', data={'model_id': new_run_id, 'comment': 'sangat bagus hasilnya'}, follow_redirects=True)
print('single predict:', r.status_code)

# batch
buf3 = to_csv_bytes([['comment'], ['bagus sekali'], ['jelek banget'], ['biasa saja']])
r = client.post('/classification/batch', data={'model_id': new_run_id, 'file': (io.BytesIO(to_csv_bytes([['comment'], ['bagus sekali'], ['jelek banget'], ['biasa saja']])), 'batch.csv'), 'comment_column': 'comment'}, follow_redirects=True)
print('batch predict:', r.status_code)
print('ALL OK')
