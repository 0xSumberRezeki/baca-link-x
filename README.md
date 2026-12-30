# Baca Link X

Read public X (Twitter) posts, long-form X Articles, full threads, replies, and public profiles without login or API keys — **pure Python standard library** (zero dependencies).

Built to comply with **[Jalur Baca](https://github.com/sumberrezeki-labs/jalur-baca)** (Rung 2): no raw `x.com` HTML scraping, no browser cookies, no verification bypasses, and immediate stop on HTTP 429 rate limits.

## Capabilities & Fallback Ladder

* **Single Post (`x_read.py`)** — automatic 4-tier fallback:
  1. `api.fxtwitter.com` — full text, X Articles (Markdown formatted), quotes, polls, community notes, media + alt text, native translation (`--translate`), and silent `note_tweet` truncation detection.
  2. `api.vxtwitter.com` — full top-level JSON fallback.
  3. `cdn.syndication.twimg.com/tweet-result` — official X embed endpoint with `TweetTombstone` detection.
  4. `publish.twitter.com/oembed` — official X oEmbed fallback.
* **Full Thread (`x_thread.py`)** — `api.fxtwitter.com/2/thread/<id>` with **auto-chaining** (stitches long threads beyond the 31-post window in seconds) + VxTwitter upward-chain fallback.
* **Replies / Comments (`--replies`)** — public replies with `--cursor` pagination via `/2/conversation/<id>`.
* **Profiles, Batch & Structured Output** — `--user <handle>`, `--batch urls.txt`, `--markdown`, and `--json` (with machine-readable `error_code`).

## Usage

```bash
# Single post
python3 x_read.py "https://x.com/naval/status/1002103360646823936"

# Translate via FxTwitter
python3 x_read.py "https://x.com/naval/status/1002103360646823936" --translate id

# Markdown or structured JSON
python3 x_read.py "https://x.com/naval/status/1002103360646823936" --markdown
python3 x_read.py "https://x.com/naval/status/1002103360646823936" --json

# Replies / comments
python3 x_read.py "https://x.com/naval/status/1002103360646823936" --replies 20

# Full thread (auto-chaining)
python3 x_thread.py "https://x.com/naval/status/1002103360646823936"

# Public profile or batch file
python3 x_read.py --user elonmusk
python3 x_read.py --batch urls.txt
```

## Testing

```bash
python3 -m unittest discover -s tests -v
ruff check .
```

## Honest Limits

Only **public** posts can be read. Private accounts, deleted posts, age-restricted content, full user timelines, and keyword search are unavailable without login or the official X API.

## License

MIT — see [LICENSE](LICENSE).
