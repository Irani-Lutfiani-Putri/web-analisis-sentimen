# Bobot Koefisien SVM per Kelas

Hasil ekstraksi bobot koefisien SVM linear **one-vs-rest** (`LinearSVC`) untuk ketiga
kelas sentimen. Model: run 26, dataset 10, vocabulary 849 term, `coef_` berbentuk
(3 × 849) — satu vektor per kelas.

## Pendorong dan Penahan per Kelas

| # | Pendorong Negatif | Bobot | Penahan Negatif | Bobot | Pendorong Netral | Bobot | Penahan Netral | Bobot | Pendorong Positif | Bobot | Penahan Positif | Bobot |
|---:|---|---:|---|---:|---|---:|---|---:|---|---:|---|---:|
| 1 | rakyat | 1.2880 | milik | -0.8385 | bodoh | 1.1247 | mantap | -1.4094 | mantap | 2.0463 | situ | -0.6845 |
| 2 | politik | 1.2258 | afrika | -0.7829 | keren | 1.0835 | kerja | -1.2063 | milik | 1.8675 | emas | -0.6780 |
| 3 | yes | 1.1695 | kyk | -0.7829 | pkerjanya | 0.9333 | sama | -1.1167 | kerja | 1.7464 | kenapa | -0.6113 |
| 4 | tengah | 1.1521 | kelola | -0.7778 | hebat | 0.9294 | rakyat | -1.0586 | sama | 1.6790 | negeri | -0.5865 |
| 5 | hutang | 1.1404 | terus | -0.7538 | mantul | 0.9122 | milik | -1.0086 | bagus | 1.6323 | keren | -0.5468 |
| 6 | sendiri | 1.1330 | propinsi | -0.7226 | propinsi | 0.8577 | keruk | -0.9933 | mama | 1.3600 | rakyatnyaa | -0.5395 |
| 7 | ngeri | 1.1109 | wae | -0.6814 | koruptor | 0.8520 | sukses | -0.9913 | sukses | 1.3078 | melarat | -0.5393 |
| 8 | soeharto | 1.0774 | ngajedog | -0.6814 | mntull | 0.8025 | bagus | -0.9872 | alhamdulillah | 1.2126 | bodoh | -0.5340 |
| 9 | melarat | 1.0533 | dana | -0.6643 | bebas | 0.8025 | mama | -0.9861 | punya | 1.1710 | mantul | -0.5300 |
| 10 | sedih | 1.0428 | gunung | -0.6524 | suangar | 0.7825 | bu | -0.9552 | bu | 1.1503 | miskin | -0.5188 |

## Rekap

| Kelas | Pendorong tertinggi | Bobot | Penahan terkuat | Bobot |
|---|---|---:|---|---:|
| Negatif | rakyat | 1.2880 | milik | -0.8385 |
| Netral | bodoh | 1.1247 | mantap | -1.4094 |
| Positif | mantap | 2.0463 | situ | -0.6845 |

## Interpretasi

Bobot positif mendorong prediksi ke kelas tersebut; bobot negatif menahannya.
Karena one-vs-rest, sebuah term dapat menjadi pendorong satu kelas sekaligus penahan
kelas lain — misalnya **mantap** adalah pendorong terkuat Positif (+2.0463) dan
sekaligus penahan Netral (-1.4094). Pola ini wajar: kata bermuatan positif menjauhkan
komentar dari kelas Netral.

Koefisien kini sejalan dengan makna sentimen:

| Term | Peran | Kelas | Bobot |
|---|---|---|---|
| mantap | Pendorong | Positif | +2.0463 |
| bagus | Pendorong | Positif | +1.6323 |
| sukses | Pendorong | Positif | +1.3078 |
| alhamdulillah | Pendorong | Positif | +1.2126 |
| rakyat | Pendorong | Negatif | +1.2880 |
| politik | Pendorong | Negatif | +1.2258 |
| hutang | Pendorong | Negatif | +1.1404 |
| melarat | Pendorong | Negatif | +1.0533 |

## Catatan Metodologi

Angka di tabel ini adalah **bobot model**, bukan akurasi. Model ini dilatih dari label
lexicon InSet (`test_source='lexicon'`, `evaluation_kind='internal'`), sehingga
akurasi yang menyertainya (0,6092) hanya mengukur konsistensi terhadap lexicon — belum
bisa dilaporkan sebagai hasil penelitian.

Untuk akurasi yang sah: unggah CSV anotator sebagai dataset uji terpisah, lalu jalankan
Klasifikasi dengan sumber label uji *Anotasi Manual* dan dataset anotator terpilih.

## Riwayat Perbaikan

Versi sebelumnya menampilkan **hanya dua kelas** (Positif hilang) dan koefisiennya
terbalik makna ("mantap" menjadi penahan Positif). Penyebabnya: estimator
`SVC(kernel='linear')` memakai strategi **one-vs-one**, sehingga `dual_coef_` hanya
memiliki `n_classes − 1` baris; kode lama memotong daftar kelas agar cocok dengan
jumlah baris itu. Estimator kini diganti ke `LinearSVC` (one-vs-rest) yang menyimpan
`coef_` berbentuk (n_classes × vocabulary).
