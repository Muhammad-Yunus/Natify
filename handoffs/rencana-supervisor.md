# Rencana supervisor (review otomatis adaCODE)
Status: BERJALAN · Sumber: review REVISE (opencode) · Diperbarui: 2026-12-25 18:52
<!-- adacode:rencana-supervisor — ditulis ulang tiap review; catatan Anda sendiri taruh di handoff lain -->

## Tugas terakhir
Permintaan user: batalkan WebView2, pakai Edge/Chrome `--app` lagi dengan warna title bar mengikuti nav bar/theme (warna dibaca saat generate saja).

## Ringkasan review
Fix #3: WebView2 di-revert, kembali ke Edge/Chrome `--app` + theme extension (`native/theme/manifest.json` lewat `--load-extension` untuk `msedge.exe`), tracking proses browser by `--app=<Url>` via WMI. Fix #4 (review putaran 1/2): deteksi warna fallback CSS variable (`--accent/--primary/--brand/--theme`, lalu `--color-*` shade 600/500) + warning eksplisit; `LogLauncher` menulis `native/launcher.log` + balloon berisi detail error; cabang tanpa Edge/Chrome mengaktifkan watcher (`windowFallback`); `ThemeEnabled` jadi `static readonly` (menghilangkan CS0429). Fix #1/#2 (WebView2) DIBATALKAN, teks aslinya utuh (verifikasi skrip: identical to backup).

## Langkah berikutnya — JUNIOR
- [ ] (sedang) Menunggu review putaran berikutnya.

## Langkah berikutnya — SENIOR (verifikasi)
- [ ] (sedang) Review ulang Fix #4: `natify.py` (`collect_css_vars`, `detect_theme_color_with_source`), `templates/Launcher.cs.tmpl` (`LogLauncher`, `launcher.log`, no-browser fallback), CHANGELOG_FIXES.md (Fix #4 entri baru).

## Langkah berikutnya — PENGGUNA (keputusan/akses)
- [ ] (rendah) Commit/push ke origin/main atas permintaan user (lihat Deploy Fix #4).
