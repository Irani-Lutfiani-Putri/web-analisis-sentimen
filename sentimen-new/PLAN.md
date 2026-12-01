# Rencana Implementasi — Analisis Sentimen YouTube PT Freeport Indonesia

## Ruang lingkup

Acuan: *Laporan Progress Skripsi Irani_2318023.pdf*, Bab I §1.4 (hlm. 3–4) dan Bab III §§3.1, 3.2.6–3.2.9 (hlm. 21–22, 38–40), serta rancangan antarmuka (hlm. 48–49). Prototipe menganalisis komentar teks berbahasa Indonesia yang relevan dengan aktivitas pertambangan PT Freeport Indonesia, dalam tiga kelas: Positif, Negatif, Netral. Komentar di luar topik atau bukan bahasa Indonesia dikeluarkan, bukan dianggap Netral. Hasil menggambarkan komentar yang dianalisis, bukan opini seluruh masyarakat.

**Tanpa lexicon:** label latih dan uji berasal dari anotator manusia. Kamus normalisasi bahasa gaul boleh digunakan untuk menyamakan bentuk kata (misalnya `gak` → `tidak`), bukan untuk memberikan label sentimen. Tidak ada word embedding.

## Arsitektur dan instalasi lokal

- `sentimen-new/frontend/`: Django templates, forms, CSS responsif, dan Chart.js. Django menangani register, login, logout, session, CSRF, dan validasi form. Browser hanya mengakses Django.
- `sentimen-new/backend/`: Flask REST API internal, integrasi YouTube Data API v3, validasi CSV, preprocessing Sastrawi, TF-IDF dan `LinearSVC` dari scikit-learn. Gunakan SQLAlchemy dan Alembic untuk tabel analisis. Django memanggil API dari server; panggilan diautentikasi dengan kredensial internal, dan ID pemilik diturunkan dari sesi Django, bukan dari input browser. Flask membatasi setiap operasi ke pemilik dataset/model.
- Gunakan dua database lokal terpisah (SQLite untuk prototipe) supaya Django mengelola data akun/sesi dan Flask mengelola dataset, komentar, status pekerjaan, run, dan prediksi. Artefak pipeline disimpan privat dan hanya dibuat oleh backend.
- Semua berkas baru berada di `sentimen-new/`; aplikasi lama dan databasenya tidak diubah. Siapkan virtualenv, dependensi terkunci, `.env.example` tanpa rahasia dan `README.md`. Migrasikan kedua database, jalankan Flask di `127.0.0.1:5056`, worker lokal untuk pekerjaan analisis, serta Django di `127.0.0.1:8000`. Simpan `YOUTUBE_API_KEY` hanya di Flask. Jalur upload CSV tetap bekerja tanpa kunci YouTube.

## Tahapan pengerjaan

| Tahap | Pekerjaan dan hasil |
|---|---|
| 1. Setup dan akun | Buat kedua aplikasi, kontrak API internal dan skema database. Implementasikan register, login/logout, dashboard dan isolasi data antar akun. |
| 2. Dataset | Sediakan upload CSV UTF-8 dengan pemetaan kolom komentar (`text`) dan label (`label`, opsional untuk prediksi). Validasi format, ukuran, teks kosong, label tidak dikenal, dan tampilkan jumlah baris layak/ditolak. Pada halaman yang sama, sediakan **Ambil dari YouTube**: masukkan URL atau ID video publik, validasi ID, ambil komentar utama via `commentThreads.list` dengan pagination dan batas jumlah, simpan ID video/komentar serta waktu pengambilan. Balasan di luar cakupan MVP. Tangani komentar dinonaktifkan dan kuota habis; patuhi ketentuan penyimpanan data YouTube. |
| 3. Preprocessing | Tinjau bahasa dan relevansi sebelum data dipakai; tandai komentar pendek/campuran yang meragukan untuk pemeriksaan manual. Pertahankan teks asli. Jalankan cleaning → case folding → tokenizing → normalisasi → stopword removal (pertahankan negasi seperti `tidak` dan `belum`) → stemming Sastrawi. Tampilkan contoh sebelum/sesudah dan jumlah data kosong/duplikat yang dikeluarkan. Sediakan template ekspor untuk anotasi dan impor kembali CSV berlabel. |
| 4. TF-IDF dan SVM | Pilih dataset berlabel anotator. Validasi jumlah sampel tiga kelas dan singkirkan duplikat sebelum split. Gunakan baseline stratified 80:20 dengan seed tetap sebagai keputusan implementasi. Setelah split, lakukan `fit` TF-IDF hanya pada data latih; gunakan `transform` pada data uji. Tampilkan contoh bobot TF-IDF. Latih `LinearSVC`, simpan pipeline dan catat versi preprocessing, parameter, seed, dan jumlah sampel per kelas. Dataset YouTube/CSV tanpa label hanya diprediksi dengan pipeline milik pengguna yang sudah terlatih. |
| 5. Hasil dan riwayat | Tampilkan tabel komentar dan prediksi, grafik batang jumlah dan persentase tiap sentimen, serta riwayat run. Pada mode evaluasi, tampilkan label aktual, prediksi, confusion matrix **3×3**, accuracy, precision/recall/F1 per kelas dan macro, serta jumlah sampel per kelas. Pada mode prediksi tanpa label, tampilkan distribusi saja, bukan akurasi. |
| 6. Verifikasi | Uji alur browser dari register sampai hasil, termasuk pada layar ponsel. Uji pemisahan data dua akun, CSV rusak/label tidak valid, data terlalu sedikit, pagination dan kegagalan API, deduplikasi, negasi, serta bahwa kosakata TF-IDF tidak belajar dari data uji. Lakukan satu pengujian API nyata dengan kunci yang sah dan satu run dataset anotator nyata bila tersedia; dokumentasikan jumlah baris dan keterbatasannya. |

## Ukuran selesai

- Aplikasi bisa dijalankan dari `sentimen-new/` mengikuti README tanpa bergantung pada aplikasi lama.
- Pengguna dapat mengikuti alur **Upload/Ambil Komentar → Preprocessing → TF-IDF → Klasifikasi SVM → Hasil**. Untuk pekerjaan berat, halaman menampilkan status dan pesan gagal yang dapat ditindaklanjuti.
- Training/evaluasi tidak dapat dijalankan tanpa data berlabel yang cukup; komentar tanpa label tidak diberi metrik evaluasi.
- Sebelum melaporkan hasil skripsi, revisi bagian pelabelan menjadi anotasi manusia, pindahkan penjelasan split sebelum fit TF-IDF, dokumentasikan konfigurasi TF-IDF aktual (default scikit-learn tidak identik dengan rumus ilustrasi laporan), dan ganti contoh confusion matrix biner dengan tiga kelas.
