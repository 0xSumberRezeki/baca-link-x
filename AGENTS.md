# AGENTS.md

- `x_core.py` — pustaka inti stdlib murni (parser URL, fallback 4 lapis fx → vx → syndication → oembed, auto-chaining thread, replies, profil, batch, deteksi truncasi `note_tweet`, pagar HTTP 429).
- `x_read.py` — CLI baca satu/banyak postingan, balasan (`--replies`), profil (`--user`), terjemahan (`--translate`), output teks/`--markdown`/`--json`.
- `x_thread.py` — CLI rangkai thread publik utuh (FxTwitter v2 auto-chaining + cadangan VxTwitter, maks default 100 postingan).
- `SKILL.md` — playbook Agent Skill standar (dengan YAML frontmatter).
- `tests/test_baca_link_x.py` — unit test offline (`unittest` stdlib).
- Tes:
  - `python3 -m unittest discover -s tests -v`
  - `ruff check .`
  - Smoke test live: `python3 x_read.py "https://x.com/naval/status/1002103360646823936"` dan `python3 x_thread.py "https://x.com/naval/status/1002103360646823936"`
- Jangan scrape x.com mentah; jangan sertakan kredensial/cookie apa pun; hormati HTTP 429 tanpa retry agresif.
