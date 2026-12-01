# Analisis Sentimen YouTube — PT Freeport Indonesia

Prototipe Django + Flask, tanpa pelabelan lexicon. Lihat [PLAN.md](PLAN.md) untuk acuan metodologi dan cakupan.

## Instalasi dan jalankan

Dari root repositori:

```sh
cd sentimen-new
uv venv --python 3.12
uv pip sync requirements.txt
.venv/bin/python run_local.py
```

Jika tidak memakai `uv`, buat `.venv` dengan Python 3.12 dan instal `requirements.txt` via pip. Buka http://127.0.0.1:8000 dan daftar akun. Launcher menginisialisasi database dan menjalankan Django, Flask (`127.0.0.1:5056`), serta worker. Tekan Ctrl+C untuk menghentikan. Data dan rahasia lokal disimpan di `var/`; jangan bagikan folder itu. Launcher hanya untuk pengembangan lokal.

Untuk impor komentar, aktifkan **YouTube Data API v3** di Google Cloud dan isi `YOUTUBE_API_KEY` pada salinan `.env.example` bernama `.env` di folder ini. Batasi API key ke layanan tersebut, lalu restart aplikasi. Upload CSV tidak membutuhkan API key.

## Credential login lokal

Login di http://127.0.0.1:8000/login/.

| Peran | Username | Password | Isi |
|---|---|---|---|
| Admin | `admin` | `Admin-6JPyy9dmkpMz4Id0NNexRuKi` | staff + superuser; dashboard aplikasi dan `/admin/` Django |
| Pengguna | `demo` | `Demo-MJku6mgyuwQs7hmx1wY` | akun biasa untuk mencoba alur dataset → hasil |

Akun di atas dibuat langsung di database lokal `var/django.sqlite3` saat aplikasi disiapkan. Keduanya hanya berlaku pada mesin ini; seeder di bawah tidak menerima sandi dari baris perintah dan sengaja menolak membuat akun admin. Jika sandi `admin` terlupa, buat ulang secara lokal dengan `ADMIN_SEED_PASSWORD='SandiBaru-Kuat!2026' .venv/bin/python frontend/manage.py shell -c 'import os; from django.contrib.auth import get_user_model; U=get_user_model(); u, _ = U.objects.get_or_create(username="admin"); u.is_staff = u.is_superuser = True; u.set_password(os.environ["ADMIN_SEED_PASSWORD"]); u.save()'`. Ganti sandi ini sebelum aplikasi dipakai di luar komputer sendiri.

### Akun demo lokal

Dari folder `sentimen-new/`, setelah aplikasi pertama kali dijalankan atau setelah `.venv/bin/python frontend/manage.py migrate`, jalankan:

```sh
.venv/bin/python frontend/manage.py seed_account
```

Nama pengguna bawaan adalah `demo`; gunakan `--username nama_lain` untuk memilih nama lain. Ketik dan konfirmasi kata sandi di terminal (tidak ditampilkan). Login di http://127.0.0.1:8000/login/. Seeder hanya untuk mode pengembangan, tidak memberi hak admin, dan tidak menimpa akun yang sudah ada. Jika launcher memakai `DATA_DIR` khusus, gunakan nilai yang sama saat menjalankan seeder.

## Alur

1. Upload CSV UTF-8 dengan kolom `text` dan, bila tersedia, `label` (`positif`, `negatif`, `netral`), atau impor komentar utama dari video publik YouTube.
2. Tinjau bahasa dan relevansi, jalankan preprocessing, dan cek hasil sebelum/sesudah. Label latih/tes berasal dari manusia; keluarkan komentar yang tidak relevan atau bukan bahasa Indonesia.
3. Latih dan evaluasi model dari dataset berlabel (stratified 80:20, fitur TF-IDF dipelajari hanya dari data latih). Dataset baru tanpa label dapat diprediksi dengan model hasil pelatihan; tidak ditampilkan akurasi untuk data tersebut.
4. Buka hasil untuk melihat jumlah dan persentase sentimen, prediksi per komentar, serta metrik jika tersedia.

Hasil baseline adalah evaluasi pada holdout dari korpus yang sama, bukan bukti generalisasi ke semua video. Catat sumber dataset, jumlah sampel per kelas, dan keterbatasan ketika mengutip hasil untuk skripsi.
