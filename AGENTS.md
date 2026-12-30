# AGENTS.md

- `x_read.py` — baca satu postingan X publik (tangga fallback fx → vx → syndication).
- `x_thread.py` — rangkai thread balasan-diri utuh (maks 100 postingan).
- `SKILL.md` — playbook skill untuk agen.
- Tes: `python3 x_read.py "https://x.com/<user>/status/<id>"` harus keluar teks postingan; `ruff check .` bersih.
- Jangan scrape x.com mentah; jangan sertakan kredensial/cookie apa pun.
