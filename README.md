# Baca Link X

Read public X (Twitter) posts and threads without login or an API key.

X blocks direct scraping, so this tool uses public embed endpoints with a fallback ladder:

1. `api.fxtwitter.com` — full JSON: verbatim text, author, date, likes/RTs/replies, media URLs, quoted posts, and X Article contents.
2. `api.vxtwitter.com` — backup.
3. `cdn.syndication.twimg.com/tweet-result` — X's official embed endpoint.

## Usage

```bash
# One post
python3 x_read.py "https://x.com/user/status/1234567890"

# A whole self-reply thread
python3 x_thread.py "https://x.com/user/status/1234567890"
```

Only public posts work. Private accounts, deleted posts, and age-restricted content cannot be read this way.

## License

MIT — see [LICENSE](LICENSE).
