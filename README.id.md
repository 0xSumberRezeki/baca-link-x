# Baca Link X

Baca postingan dan thread publik X (Twitter) tanpa login atau API key.

X memblokir pengambilan langsung, jadi alat ini memakai endpoint embed publik dengan tangga cadangan:

1. `api.fxtwitter.com` — JSON lengkap: teks verbatim, penulis, tanggal, like/RT/balasan, URL media, tweet kutipan, dan isi Artikel X.
2. `api.vxtwitter.com` — cadangan.
3. `cdn.syndication.twimg.com/tweet-result` — endpoint embed resmi X.

## Cara pakai

```bash
# Satu postingan
python3 x_read.py "https://x.com/user/status/1234567890"

# Thread balasan-diri utuh
python3 x_thread.py "https://x.com/user/status/1234567890"
```

Hanya postingan publik yang bisa dibaca. Akun privat, postingan terhapus, dan konten dibatasi usia tidak bisa lewat jalur ini.

## Lisensi

MIT — lihat [LICENSE](LICENSE).
