# CI/CD Minesentiment

Dokumen ini menjelaskan pipeline, hasil audit 1 Desember 2026, penyebab commit
yang tidak terlihat di production, praktik yang dipakai, dan referensi resmi.

Workflow: `.github/workflows/deploy.yml`

## 1. Alur pipeline

```text
push ke branch apa pun
  -> job Test
     -> checkout
     -> Python 3.12 + cache pip
     -> install requirements
     -> compileall app
     -> unduh lexicon InSet pinned + verifikasi SHA-256
     -> siapkan database test
     -> pytest tests

push ke main
  -> job Test lulus
  -> job Deploy production
     -> environment production
     -> SSH ke VPS sebagai deploy-analisis
     -> sudo deploy-analisis-sentimen <sha>
        -> clone release baru
        -> pip install
        -> flask db upgrade
        -> switch symlink current
        -> stop service
        -> hapus shared/storage/jobs/*.json dan *.tmp
        -> start service
        -> health check /health/db
        -> rollback jika health check gagal
     -> health check publik
```

Pull request hanya menjalankan Test. Deploy hanya berjalan untuk push ke `main`
atau `workflow_dispatch` pada `main`.

## 2. Audit commit yang tidak muncul di production

Audit dilakukan dengan membandingkan commit `main`, daftar workflow run, dan
release di `/var/www/analisis-sentimen.mochhuda.id/releases`.

| Temuan | Dampak | Status |
|---|---|---|
| `paths-ignore: .github/**` membuat commit yang hanya mengubah workflow tidak menjalankan CI/CD. | Perubahan workflow tidak diuji dan tidak pernah deploy. | Diperbaiki: path filter dihapus. |
| `paths-ignore: README.md` tidak konsisten: dokumen lain tetap memicu deploy, README tidak. | Perilaku pipeline sulit diprediksi. | Diperbaiki: path filter dihapus. |
| Commit `3a375a0` dan `3a9e7cb` gagal di pytest karena `sentimen-old/tests` ikut terkoleksi. | Deploy tidak berjalan; fitur di commit itu tidak pernah masuk production. | CI diperbaiki di `25a28f8`, tetapi lihat baris berikut. |
| Perubahan `3a375a0`/`3a9e7cb` hanya menyentuh folder `sentimen-old/`, bukan `app/`. | Bahkan setelah CI lulus, aplikasi runtime tidak berubah. | Bukan bug CI/CD; folder itu bukan kode aplikasi. Jangan menaruh fitur production di `sentimen-old/`. |
| Commit docs `6b4015d` memakai `[skip ci]`. | Workflow sengaja tidak berjalan. | Benar untuk docs; jangan pakai `[skip ci]` untuk kode, migration, workflow, atau UI. |
| Push ke branch fitur tidak deploy sebelum di-merge ke `main`. | Wajar; production hanya menerima commit `main`. | Sekarang semua branch tetap diuji, deploy tetap hanya `main`. |
| Dua push `main` berdekatan dapat membuat run lama menunggu diproses. | Deploy run terakhir memuat semua commit sebelumnya; tidak ada kode yang hilang, hanya ada commit yang tidak punya release terpisah. | Dipantau; release memakai SHA commit terbaru. |

Kesimpulan: masalah utama bukan deploy lupa mengambil kode. Ada commit yang
gagal sebelum deploy, dan ada perubahan yang ditulis di folder `sentimen-old/`
sehingga tidak pernah menjadi bagian aplikasi. CI/CD sekarang menguji semua
branch dan tidak lagi mengabaikan file workflow.

## 3. Praktik yang diterapkan

- **Fail closed:** Deploy hanya berjalan setelah seluruh test lulus.
- **Test setiap push:** Semua branch menjalankan test; pull request ke `main`
  juga. Deploy tetap dibatasi ke `main`.
- **Least privilege:** Workflow hanya punya `contents: read`. Secret deploy
  hanya tersedia di job deploy dan environment `production`.
- **Action immutable:** `actions/checkout` dan `actions/setup-python` dipin ke
  commit SHA penuh, bukan tag yang bisa berubah.
- **Dependabot:** `.github/dependabot.yml` memantau update GitHub Actions.
- **Concurrency:** Group per workflow dan ref. Run pull request lama dibatalkan
  saat ada push baru; deploy production tidak dibatalkan.
- **Timeout:** Test dan deploy masing-masing dibatasi 20 menit.
- **Database nyata di CI:** MariaDB 10.11 service, database test terpisah, dan
  guard yang menolak database non-test.
- **Dependency lexicon pinned:** File InSet diunduh dari commit tetap dan
  diverifikasi SHA-256.
- **Deploy atomik:** Release baru, migrasi, switch symlink, health check, dan
  rollback.
- **Registry job bersih:** Deploy menghentikan service, menghapus job JSON lama,
  lalu menyalakan service agar status job tidak menunjuk proses yang sudah mati.
- **Environment production:** Deploy memakai environment GitHub dengan URL
  production. Disarankan menambahkan required reviewer/branch rule di setting
  environment.

## 4. Checklist sebelum push

- [ ] Perubahan aplikasi ada di `app/`, `migrations/`, `requirements.txt`, atau
      template/static yang benar. Jangan di `sentimen-old/`.
- [ ] Test lokal: `pytest -q tests` (atau `.venv/Scripts/python.exe -m pytest -q tests`).
- [ ] Tidak memakai `[skip ci]` untuk kode, UI, migration, atau workflow.
- [ ] Commit berada di branch yang akan di-merge ke `main`.
- [ ] Setelah push, cek GitHub Actions: Test harus hijau, Deploy harus hijau.
- [ ] Cek release: `readlink -f /var/www/analisis-sentimen.mochhuda.id/current`
      harus berakhiran SHA commit terbaru.
- [ ] Cek `https://minesentiment.web.id/health/db` = 200.

## 5. Troubleshooting

| Gejala | Penyebab umum | Tindakan |
|---|---|---|
| Tidak ada workflow run | Commit hanya docs + `[skip ci]`, atau push ke branch yang tidak memicu workflow lama | Cek trigger; push ulang tanpa `[skip ci]` atau merge ke `main`. |
| Test gagal | Import error, database, lexicon, dependency | Buka log job Test; jalankan `pytest -q tests` lokal. |
| Test hijau, Deploy skipped | Bukan push `main`/PR, atau environment menunggu approval | Cek kondisi job dan environment `production`. |
| Deploy hijau, UI tidak berubah | Perubahan ada di `sentimen-old/` atau file tidak dipakai runtime | Pindahkan perubahan ke `app/` dan test. |
| Deploy gagal di health check | Service/migration/konfigurasi | Cek `/var/log/deploy-analisis-sentimen.log`; rollback otomatis. |
| Status job 404 | Job lama setelah restart/deploy, atau file registry hilang | Deploy sekarang menghapus job lama; jalankan job baru. |
| Commit terbaru tidak muncul | Lihat release SHA dan log deploy | Bandingkan `readlink current` dengan `git rev-parse origin/main`. |

## 6. Referensi

- GitHub Docs, workflow syntax (trigger, `paths`, `paths-ignore`, `concurrency`):
  https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax-for-github-actions
- GitHub Docs, control workflow concurrency:
  https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency
- GitHub Docs, secure use reference (least privilege, secret, SHA pinning):
  https://docs.github.com/en/actions/reference/security/secure-use
- GitHub Docs, deployment environments:
  https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments
- GitHub Docs, dependency caching:
  https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-caching
- GitHub Docs, events that trigger workflows:
  https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows
- OpenSSF Scorecard (workflow security checks):
  https://github.com/ossf/scorecard
- OpenSSF, CI/CD security guidance:
  https://best.openssf.org/
