# Sumber lexicon

InSet (Indonesia Sentiment Lexicon), Fajri Koto dan Gemala Y. Rahmaningtyas, 2017, [makalah DOI](https://doi.org/10.1109/ialp.2017.8300625). Berkas diperoleh dari [repositori pengarang](https://github.com/fajri91/InSet) pada commit `9cb9d2971c575d64f4f0ed13c35048095f072a5b`: `positive.tsv` SHA-256 `4d0dc2a6b2fe88a438fe5a61663f45c5cf60ebaeb019d4ca4d31c3315121c2ae`, `negative.tsv` SHA-256 `b8d4b231077967d07ae07014b9dcea255301c2b17a2452c215e3d810a4ba3be4`. Berkas di `storage/lexicon/`, tidak masuk Git. Repo asal tidak menyatakan lisensi di endpoint GitHub; periksa izin redistribusi sebelum membagikan berkas kamus.

Loader mengeluarkan kata yang ada di kedua polaritas dari pemetaan tunggal, lalu
memakai kembali kata yang "condong" (mis. `baik` +3/−1, `rusak` −4/+3) lewat daftar
`COLLISION_LEAN`; kata yang benar-benar seimbang (`kaya` +2/−2) tetap dibuang.

## Aturan pseudo-labeling (Skenario A)

Lexicon dipakai sebagai **pelabel otomatis setelah preprocessing** (nama kolom
`cleaned_text` tetap dipakai untuk training; pencocokan kata berjalan pada teks
komentar asli). Komentar dipecah per klausa (`_sentence_polarity`), jadi negasi
hanya membalik klausanya sendiri.

| Kondisi komentar | Label |
|---|---|
| ≥ 2 kata polaritas searah dalam satu klausa dan total skor melebihi kata terkuatnya | Positif / Negatif |
| Terdapat kontras (`tapi`, `namun`, `padahal`, …) atau polaritas campuran | review manual |
| Hanya satu kata polaritas (walau ditekan `sangat`) | review manual |
| Kata pemicu di dua kamus dengan bobot seimbang (`_agreeing_weight` kosong) | review manual |
| Negasi tanpa klausa lain yang jelas | review manual |
| Skor 0 (tidak ada kata InSet), tanpa negasi/kontras, ≥ `NEUTRAL_MIN_DOCUMENT_FREQUENCY` (3) kata konten wajar | **Netral** |
| Skor 0 tetapi terlalu pendek / teks acak | review manual |

Kelas Positif, Negatif, dan Netral semuanya berupa **pseudo-label**, bukan ground
truth anotator. Pada data skripsi ini aturan tersebut menghasilkan 553 komentar
berlabel dari 2.244 baris: Positif 271, Netral 238, Negatif 42; sisanya review
manual. Beberapa label tetap salah sehingga **wajib direview** di `/labels` sebelum
dipakai untuk klaim performa. Batasan ini sesuai STRICT.md §C5, §E4, §E8: skor nol
tidak boleh dipaksa Netral bila ambigu, dan label lexicon bukan kebenaran anotator.

### Neutral and the rest of the pipeline

- `Netral` was already a valid label everywhere (column enums, filters, holdout,
  dashboard, results). This change only teaches the *lexicon* classifier that
  explicit neutral cue words exist.
- The manual workflow is unchanged: comments that are ambiguous, negated, or
  mixed stay in review and are labelled by hand on `/labels`, and manual labels
  always win over lexicon output.
- The neutral cue list is not a training feature and does not redefine the
  holdout rules; it is one annotator-like signal among several, exactly like the
  InSet positive/negative dictionaries, and it never becomes a training or test
  ground truth on its own.
