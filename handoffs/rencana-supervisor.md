# Rencana supervisor (review otomatis adaCODE)
Status: BERJALAN · Sumber: review APPROVED (opencode) · Diperbarui: 2026-12-27 12:20
<!-- adacode:rencana-supervisor — ditulis ulang tiap review; catatan Anda sendiri taruh di handoff lain -->

## Tugas terakhir
Ikon taskbar app natify menumpuk satu icon — sudah diperbaiki (Fix #6, profile basename unik per app, terverifikasi di ModbusStudio).

## Status Fix #6 (2026-12-27)
- [x] `templates/Launcher.cs.tmpl`: `profileDir = %LOCALAPPDATA%\<Exe>\<Exe>-profile` (basename unik; AUMID taskbar ikut berubah).
- [x] `natify.py`: plan/note + help `--accent` diperbarui; `README.md` tree + fitur profile diperbarui; `templates/README.md.tmpl` diperbarui.
- [x] Verifikasi: uji Edge basename sama -> AUMID sama; basename beda -> AUMID beda; ModbusStudio regenerate+build -> `ModbusStudle.Default` vs ZYNQ `browserprole.Default`, 2 tombol taskbar terpisah.
- [x] Entri Fix #6 ditulis di CHANGELOG_FIXES.md (Deploy: BELUM).

## Ringkasan review
Fix #5 (dominant saturated color in src as last-resort theme-color fallback) is implemented correctly and the project notes are broadly accurate. `collect_source_colors()` (natify.py:107-127) scans `index.html` + `src/**/*.{ts,tsx,js,jsx,css,html}`, keeps only saturated mid-value `#RRGGBB` (sat >= 0.35, 0.2 <= V <= 0.95), counts occurrences and sorts deterministically by frequency then color, so whites/blacks/greys and pure black/white are excluded. `detect_theme_color_with_source()` (natify.py:130-158) keeps the existing order (meta → CSS theme variable → `--color-*` 600/500 → new source fall

## Langkah berikutnya — JUNIOR
- [ ] (sedang) Perbarui teks bantuan `--accent` di natify.py:530 agar menyebut fallback warna dominan jenuh di `src`.
- [ ] (rendah) Ganti karakter `?` pada entri Fix #5 di CHANGELOG_FIXES.md dan header handoffs/rencana-supervisor.md dengan `—`/`→`/`·` (UTF-8 tanpa BOM).

## Langkah berikutnya — SENIOR (verifikasi)
- [ ] (sedang) Verifikasi ulang `detect_theme_color_with_source` pada MyFPGA-Studio, DuoS_Vision_Studio, dan natify-nocolor serta regenerate + build ulang untuk memastikan klaim di baris Verifikasi Fix #5.

## Langkah berikutnya — PENGGUNA (keputusan/akses)
- [ ] (tinggi) Putuskan apakah Fix #5 (natify.py, README.md, templates/README.md.tmpl, CHANGELOG_FIXES.md, handoffs/rencana-supervisor.md) masuk ke commit/push origin/main, karena kelimanya masih tampil sebagai modified di `git status`.
