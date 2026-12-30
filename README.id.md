# Baca Link X

Baca postingan, Artikel X, thread utuh, balasan/komentar, dan profil publik X (Twitter) tanpa login atau API key — **Python stdlib murni** (tanpa `pip install`).

Dirancang selaras dengan pagar **[Jalur Baca](https://github.com/sumberrezeki-labs/jalur-baca)** (Anak tangga 2): tanpa scraping HTML mentah `x.com`, tanpa cookie/sesi user, tanpa bypass verifikasi, dan berhenti segera bila terkena HTTP 429.

## Fitur & Tangga Fallback

* **Single Post (`x_read.py`)** — 4 lapis fallback otomatis:
  1. `api.fxtwitter.com` — teks lengkap, Artikel X (diformat Markdown), kutipan, polling, catatan komunitas, media + alt text, terjemahan native (`--translate`), serta deteksi potensi pemotongan `note_tweet`.
  2. `api.vxtwitter.com` — cadangan JSON lengkap.
  3. `cdn.syndication.twimg.com/tweet-result` — endpoint embed resmi X dengan deteksi `TweetTombstone`.
  4. `publish.twitter.com/oembed` — endpoint oEmbed resmi X sebagai cadangan terakhir.
* **Thread Utuh (`x_thread.py`)** — `api.fxtwitter.com/2/thread/<id>` dengan **auto-chaining** (merangkai thread >31 postingan hingga utuh dalam hitungan detik) + fallback penelusuran ke atas lewat VxTwitter.
* **Balasan / Komentar (`--replies`)** — baca komentar publik beserta pagination `--cursor` via `/2/conversation/<id>`.
* **Profil & Batch** — `--user <handle>`, `--batch urls.txt`, dan format output teks, `--markdown`, atau `--json` (lengkap dengan `error_code`).

## Cara pakai

```bash
# Satu postingan
python3 x_read.py "https://x.com/naval/status/1002103360646823936"

# Terjemahkan ke Bahasa Indonesia
python3 x_read.py "https://x.com/naval/status/1002103360646823936" --translate id

# Output Markdown atau JSON terstruktur
python3 x_read.py "https://x.com/naval/status/1002103360646823936" --markdown
python3 x_read.py "https://x.com/naval/status/1002103360646823936" --json

# Baca balasan/komentar publik
python3 x_read.py "https://x.com/naval/status/1002103360646823936" --replies 20

# Rangkai thread utuh (otomatis auto-chaining)
python3 x_thread.py "https://x.com/naval/status/1002103360646823936"
python3 x_thread.py "https://x.com/naval/status/1002103360646823936" --markdown

# Baca profil publik atau banyak URL sekaligus
python3 x_read.py --user elonmusk
python3 x_read.py --batch urls.txt
```

## Pengujian

```bash
python3 -m unittest discover -s tests -v
ruff check .
```

## Batasan Jujur

Hanya postingan **publik** yang bisa dibaca. Akun privat, postingan terhapus, konten dibatasi usia, timeline profil penuh, dan pencarian kata kunci tidak tersedia tanpa login atau X API resmi.

## Lisensi

MIT — lihat [LICENSE](LICENSE).
