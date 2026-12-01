# Analisis Sentimen Komentar YouTube terhadap Aktivitas Pertambangan PT Freeport Indonesia Menggunakan Algoritma Support Vector Machine

Status: aplikasi berjalan end-to-end di Flask + MySQL. **180 tes lulus, 1 dilewati.**
Pipeline lengkap tersedia: impor CSV → pelabelan lexicon InSet → preprocessing 6 tahap →
split → TF-IDF → training SVM → evaluasi → testing komentar baru.

Dua hal yang perlu dipahami sebelum memakai angka akurasi:

1. **Hanya akurasi terhadap label anotator manusia yang sah dilaporkan.** Model yang
   dilatih dan diuji dari label lexicon InSet ditandai `evaluation_kind='internal'` dan
   UI menampilkan peringatan; angka itu mengukur konsistensi terhadap lexicon, bukan
   sentimen masyarakat.
2. **Dataset latih dan dataset anotator dipisah** (lihat [Skema label](#skema-label-dan-evaluasi)).
   Komentar yang teksnya sama di kedua dataset otomatis dikeluarkan dari data uji dan
   dilaporkan di UI.

## Persyaratan

Python 3.11 (atau versi yang kompatibel dengan `requirements.txt`) dan MySQL 8.
Pengelola paket: `uv`, venv, atau pip.

## Setup lokal

Perintah di bawah memakai venv proyek (`.venv`), bukan Python global. Pada Windows
Laragon, ganti `.venv/bin/python` menjadi `.venv/Scripts/python.exe`.

1. **Siapkan `.env`.** Salin `.env.example` menjadi `.env`, isi `SECRET_KEY` dengan nilai
   acak kuat. Blok `DB_*` dipakai skrip setup untuk membuat database;
   `DATABASE_URL`/`TEST_DATABASE_URL` harus menunjuk database yang sesuai.

2. **Buat venv dan pasang dependensi.**

   ```bash
   uv venv .venv --python 3.11
   uv pip install --python .venv/bin/python -r requirements.txt
   ```

3. **Buat database dan jalankan migration.**

   ```bash
   .venv/bin/python python_instruct/setup_laragon_db.py
   ```

   Skrip membuat `sentiment_freeport` dan `sentiment_freeport_test` (utf8mb4), mencetak
   kedua URL koneksi, lalu menjalankan `flask db upgrade`. Aman dijalankan berulang.
   Bila MySQL memakai sandi, isi `DB_PASS`; skrip tidak pernah mencetak sandi.

4. **Unduh kamus lexicon InSet.** Berkas tidak di-commit karena repo asal tidak
   menyatakan lisensi.

   ```bash
   .venv/bin/python python_instruct/fetch_lexicon.py
   ```

   Skrip mengunduh `positive.tsv` dan `negative.tsv` pada commit
   `9cb9d2971c575d64f4f0ed13c35048095f072a5b` dan memverifikasi SHA-256 terhadap
   `docs/lexicon_source.md`. Pelabelan lexicon menolak jalan bila checksum tidak cocok.
   Lokasi kamus dapat dipindah lewat `LEXICON_FOLDER`.

5. **Buat akun.** Jalankan aplikasi, buka `/register`, isi nama, email, password minimal
   12 karakter. Semua akun setara; tidak ada role.

6. **Jalankan aplikasi.**

   ```bash
   set -a && . ./.env && set +a
   .venv/bin/python run.py      # http://127.0.0.1:5055
   ```

   Cek `GET /health/db`: `200 {"status":"ok"}` bila MySQL terhubung,
   `503 {"status":"unavailable"}` bila tidak. Respons tidak memuat string koneksi.
   Aplikasi menolak start bila `SECRET_KEY` atau `DATABASE_URL` kosong/tidak valid.
   Di lokal HTTP pakai `SESSION_COOKIE_SECURE=false`; pada HTTPS set `true`.

Folder `storage/uploads`, `storage/models`, `storage/lexicon` berada di luar
`app/static` dan diabaikan Git. `TEST_DATABASE_URL` **wajib** menunjuk database tes
terpisah karena fixture tes membuat dan menghapus tabel.

## Alur pemakaian

### 1. Impor CSV

Halaman **Upload Dataset** (`/upload`). Isi nama kolom komentar; kolom label opsional
(`Positif`/`Negatif`/`Netral`). Jenis dataset ditentukan otomatis dari isi berkas:

- **Seluruh baris berlabel** → otomatis menjadi **Data uji anotator** (`test`).
- **Sebagian baris kosong atau tanpa kolom label** → otomatis menjadi **Data latih** (`train`).

Pelabelan lexicon InSet berjalan **otomatis** di background setelah impor, dengan dialog
progres `selesai/total`. Baris yang sudah memiliki label manual dari CSV tetap dipertahankan;
seluruh baris yang kosong diisi otomatis oleh lexicon (`Positif`, `Negatif`, atau `Netral`
tanpa status `review`, termasuk pembalikan polaritas untuk negasi dan pengecualian kata
pengisi domain di `SCORED_FILLERS`).

### 2. Preprocessing

Enam tahap berurutan: cleaning, case folding, tokenizing, normalization (kamus TSV),
stopword removal, stemming (Sastrawi). Halaman Preprocessing menampilkan tabel
perbandingan per tahap untuk tiap komentar.

`PREPROCESSING_VERSION` mengaudit basis hasil. Mengubah aturan atau isi
`app/data/normalization_id.tsv` membuat baris lama dianggap basi; baris tersebut tidak
dipakai training sampai preprocessing dijalankan ulang.

### 3. Klasifikasi

Empat tahap tersimpan berurutan di halaman **Klasifikasi**:

```
Split → TF-IDF → Training SVM → Evaluasi
```

Card **Pengaturan Training** langsung menampilkan **Rasio Pembagian Data** (`70:30`,
`80:20`, `90:10`) dan tombol **Split Data**. Secara default, model dilatih dari baris
berlabel **Lexicon InSet** dan dievaluasi terhadap baris berlabel **Anotasi Manual**
(`manual_label`) pada dataset tersebut. Baris lexicon yang `cleaned_text`-nya sama
dengan baris uji anotator otomatis dikeluarkan dari pool data latih agar tidak terjadi
kebocoran data.

### 4. Hasil dan Testing

- **Hasil Klasifikasi** (`/results`): ringkasan run, metrik, confusion matrix, prediksi
  per komentar, dan bobot koefisien per kelas.
- **Testing**: prediksi komentar baru secara tunggal atau batch CSV. Jalur ini memakai
  preprocessing dan vectorizer yang **sama** dengan training, dan **tidak** memakai lexicon.

## Skema label dan evaluasi

### Kolom label pada `comments`

| Kolom | Isi |
|---|---|
| `sentiment_label` | label aktif |
| `manual_label` | label anotator manusia |
| `lexicon_label` | label InSet |
| `label_source` | `manual` / `lexicon` / `review` |
| `review_status` | `review` = tidak dilabeli otomatis |

Label lexicon dan label anotator **tidak hidup bersamaan** pada satu baris:
`update_manual_label()` menulis `manual_label` dan menimpa `sentiment_label`.

### Perilaku bila ada data anotator

| Kondisi | Perilaku |
|---|---|
| Tidak ada data anotator | Split dengan uji *Anotasi Manual* **ditolak**. Uji *Lexicon InSet* boleh, ditandai `evaluation_kind='internal'` + banner peringatan. |
| Ada data anotator **dalam dataset yang sama** | Baris ber-`manual_label` di-holdout dari training dan menjadi data uji. |
| Ada **dataset anotator terpisah** | Seluruh baris dataset latih dipakai training; seluruh baris anotator menjadi uji. Tidak ada rasio split di antara keduanya. |
| Dataset anotator punya teks yang sama dengan data latih | Baris itu **dikeluarkan otomatis**, dicatat di `split_config.dropped_rows`, dan dilaporkan lewat panel di UI. |
| Seluruh isi dataset anotator tumpang tindih | Penolakan dengan pesan agar memakai CSV anotator berisi komentar baru. |
| Label manual belum dipreprocessing | Penolakan: jalankan Preprocessing pada dataset anotator lebih dulu. |

### Membuat dataset uji anotator

1. Siapkan CSV dengan kolom komentar dan kolom label (`Positif`/`Negatif`/`Netral`).
2. Upload dengan jenis **Data uji anotator**. Kolom label **wajib** diisi.
3. Jalankan **Preprocessing** pada dataset tersebut (tidak perlu lexicon — baris berlabel
   manual melewati gerbang lexicon).
4. Di halaman Klasifikasi, pilih dataset itu di **Dataset Anotator (CSV terpisah)**.

Dataset uji sebaiknya berisi komentar yang **belum ada** di data latih. Sistem akan
mengeluarkan baris yang tumpang tindih, tetapi makin banyak yang dikeluarkan makin kecil
dan makin lemah cakupan evaluasinya.

## Model SVM

Estimator: **`LinearSVC`** (one-vs-rest), `C=1.0`, `class_weight='balanced'`,
`max_iter=5000`, `random_state=42`.

Pemilihan ini penting untuk tabel bobot koefisien. `SVC(kernel='linear')` memakai
strategi **one-vs-one** sehingga menyimpan `dual_coef_` berbentuk `(n_classes−1, n_SV)` —
hanya 2 baris untuk 3 kelas, yang membuat satu kelas hilang dari tabel dan membalik makna
koefisien. `LinearSVC` menyimpan `coef_` berbentuk `(n_classes, vocabulary)` sehingga satu
vektor bobot tersedia per kelas.

### Metrik

Accuracy, precision, recall, dan F1 macro, dihitung dari `classification_report` dan
`confusion_matrix` scikit-learn. Ground truth evaluasi mengikuti `test_source`:

- `manual` → `comment.manual_label`
- `lexicon` → `comment.sentiment_label` (ditandai konsistensi internal)

## Halaman Review dan Label

`/labels` (tidak ada di sidebar, dibuka dari Preprocessing): filter, koreksi label satu
per satu atau massal, dan penandaan data uji independen. Setiap perubahan tercatat di
`label_history`.

Filter: Semua, Perlu label, Sudah dilabelkan, Positif, Negatif, Netral, Label manual,
Label otomatis.

## Menu yang dihapus

Dua halaman sebelumnya dihapus agar alur sesuai laporan skripsi dan tidak ada jalur ganda:

| Halaman | Alasan dihapus |
|---|---|
| **Training SVM** (`/training`) | Hanya pintasan satu-klik dari empat tahap yang sudah ada di Klasifikasi. Bukti proses per tahap lebih kuat untuk laporan. |
| **Model** (`/models`) | Impor/hapus paket model `.zip`. Tidak dipakai alur penelitian dan isolasi per akun membuatnya tidak bisa dibagikan. |

Melatih model sekarang **hanya** lewat halaman Klasifikasi. Dashboard menautkan ke sana.

Dihapus: `routes/training.py`, `templates/training/`, `templates/uploads/models.html`,
`services/model_service.py`, route `/models/*`, dan `tests/test_training_page.py`.

## Migration

| Revisi | Isi |
|---|---|
| `ff1d85f3da51` | Skema relasional awal |
| `7a0bc825f371` | Holdout independen |
| `20261121_drop_user_role` | Hapus role akun |
| `20261124_preprocess_version` | Versi preprocessing |
| `20261126_classification_stages` | Tahap klasifikasi tersimpan |
| `20261126_results_predictions` | `comment_id` dan `source` pada predictions |
| `20261130_separate_test_dataset` | `model_runs.test_dataset_id` |

```bash
set -a && . ./.env && set +a
FLASK_APP=run.py .venv/bin/python -m flask db upgrade
```

## Tes

```bash
set -a && . ./.env && set +a          # wajib: TEST_DATABASE_URL
.venv/bin/python -m pytest -q tests
```

Tanpa `.env`, `TEST_DATABASE_URL` tidak ada dan sebagian besar tes **dilewati** — jumlah
`skipped` yang besar berarti tes tidak benar-benar berjalan.

Tes integrasi memakai `TEST_DATABASE_URL` yang **hanya** menunjuk database tes; fixture
membuat dan menghapus tabel. Jangan arahkan ke database penelitian.

## CI/CD

Setiap push menjalankan test. Push ke `main` yang lulus test dideploy otomatis
oleh `.github/workflows/deploy.yml`; deploy memakai rilis atomik, health check,
rollback, dan membersihkan registry job lama. Audit pipeline, praktik yang
dipakai, troubleshooting, dan referensi resmi ada di
[`docs/CI-CD.md`](docs/CI-CD.md).

| Berkas | Cakupan |
|---|---|
| `test_auth.py`, `test_pages.py`, `test_navigation.py` | Autentikasi, CSRF, navigasi |
| `test_upload.py`, `test_uploads_pages.py`, `test_dataset_service.py` | Impor CSV |
| `test_lexicon*.py`, `test_auto_lexicon.py`, `test_neutral_lexicon.py` | Pelabelan InSet |
| `test_preprocessing*.py` | Enam tahap preprocessing |
| `test_classification_stages.py`, `test_training_eligibility.py`, `test_training_service.py` | Split, TF-IDF, training, evaluasi |
| `test_label_sources.py` | Pemilihan sumber label latih/uji |
| `test_separate_test_dataset.py` | Dataset latih dan anotator terpisah |
| `test_svm_coefficients.py` | Bobot per kelas dan kemurnian skenario lexicon |

Tes browser publik opsional memerlukan Playwright:

```bash
BROWSER_BASE_URL=http://127.0.0.1:5055 uv run --no-project --python 3.11 \
  --with-requirements requirements.txt --with playwright \
  python -m pytest tests/test_browser_smoke.py -q
```

## Struktur

```
routes/   (HTTP)  →  services/ (logika)  →  models/ (SQLAlchemy)
                          ↓
              templates/ + static/css
```

Otorisasi lewat `owned_dataset(id)`, yang mengembalikan **404** (bukan 403) agar
keberadaan resource milik akun lain tidak bocor.

## Catatan untuk laporan skripsi

- Angka akurasi sah dilaporkan hanya bila label uji berasal dari **anotator manusia** pada
  komentar yang tidak dipakai melatih.
- Sebutkan jumlah baris yang dikeluarkan karena duplikat (`split_config.dropped_count`)
  beserta alasannya, agar angka dapat dipertanggungjawabkan.
- Dokumentasikan juga distribusi kelas data uji; kelas dengan sedikit anggota membuat
  precision/recall per kelas tidak stabil.
- Bobot koefisien per kelas di `docs/TABEL-BOBOT-SVM.md` adalah bobot model, bukan
  akurasi.

## Dokumen lain

| Berkas | Isi |
|---|---|
| `AGENT.md` | Urutan eksekusi agent |
| `STRICT.md` | Aturan wajib (§C5 pelabelan, §E4–E6 data uji) |
| `AI_AGENT_BSD_TSD_Flask_MySQL.md` | BSD/TSD |
| `docs/lexicon_source.md` | Sumber dan checksum kamus InSet |
| `docs/TABEL-BOBOT-SVM.md` | Bobot koefisien per kelas |
| `docs/ANALISIS-CODEBASE.md` | Audit codebase |
