# Skill: Baca Link X (Twitter) — tanpa login / API key

Konteks: x.com memblokir pengambilan langsung (402/403, dinding login). Jangan scrape x.com mentah. Gunakan endpoint embed publik. Ditemukan dari riset GitHub/Reddit/dev.to 25 Nov 2026 dan SUDAH DITES LANGSUNG dari mesin ini — ketiga jalur mengembalikan teks asli postingan.

## Cara pakai (jalur utama)
```bash
python3 ~/workspace/custom-skills/baca-link-x/x_read.py "<url x.com/twitter.com atau ID angka>"
```

## Baca THREAD utuh (fitur dibangun sendiri 25 Nov 2026, menggantikan konektor x_thread pihak ketiga yang gagal lolos pemeriksaan keamanan)
```bash
python3 ~/workspace/custom-skills/baca-link-x/x_thread.py "<url salah satu postingan dalam thread>"
```
Cara kerja: ambil postingan via syndication → telusuri ke atas mengikuti in_reply_to sampai akar → telusuri ke bawah dengan mengambil HTML halaman publik postingan terakhir (terbuka tanpa login, ~600 KB, memuat kandidat ID), verifikasi tiap kandidat via syndication, rangkai hanya balasan-diri penulis yang parent-nya cocok. DITES 25 Nov 2026: thread legendaris @naval "How to Get Rich" berhasil dirangkai utuh 41 postingan berurutan benar. Waktu proses ~1-2 menit untuk thread panjang (banyak panggilan syndication) — jalankan dengan yield_ms besar. Batas rantai 100 postingan.
Script mengekstrak user + ID dari URL, lalu mencoba tangga fallback:
1. **api.fxtwitter.com/{user}/status/{id}** — JSON lengkap: teks verbatim (termasuk postingan panjang), penulis, tanggal, like/RT/balasan, media (URL foto/video), tweet kutipan. Bila postingan hanya berisi link Artikel X (`x.com/i/article/...`), FxTwitter juga membuka isi artikel di `tweet.article.content.blocks`; `x_read.py` sudah mengekstrak blok teks artikel itu (dites 25 Nov 2026 pada artikel @satyaXBT “steal this skill”).
2. **api.vxtwitter.com/{user}/status/{id}** — cadangan, bentuk JSON berbeda.
3. **cdn.syndication.twimg.com/tweet-result?id={id}&token=x** — endpoint embed resmi X; token tidak divalidasi server (nilai apa pun jalan). Mengembalikan tombstone bila postingan dihapus/privat.

## Batasan (jujur ke user bila kena)
- Hanya postingan **publik**. Akun privat, postingan terhapus, dan konten dibatasi usia tidak bisa dibaca jalur mana pun tanpa login.
- `x_read.py` membaca **satu postingan**; untuk thread utuh pakai `x_thread.py` (lihat di atas). Konektor komunitas `x_thread` (github.com/nyanshiba/muse-tan) TIDAK dipasang — gagal lolos pemeriksaan keamanan runtime 25 Nov 2026 dan user memilih fitur thread dibangun sendiri.
- Timeline profil tidak tersedia tanpa login (endpoint timeline-profile syndication sudah mati untuk anonim). Alternatif rapuh: RSS Nitter (nitter.net/{handle}/rss) — sering 502, perlakukan sebagai bonus saja.
- Media: yang didapat URL foto/video-nya; video bisa diunduh dari URL itu bila user minta.

## Sumber metode
- Skill GitHub: KevinGutowski/Skills `x-post-reader`; min9813/agent-forage `x-content-get`; IvandoNascimento/skills `read-link` (semua memakai fx/vx embed API).
- Riset syndication: anishthite/didweship scout report (tweet-result masih hidup tanpa auth, token tidak divalidasi — Terence Eden, Apr 2025).
- Artikel dev.to tentang x_thread untuk Muse (2026-11-08).
