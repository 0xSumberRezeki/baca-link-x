#!/usr/bin/env python3
"""Baca isi postingan, balasan, atau profil X (Twitter) publik tanpa login/API key.

Tangga fallback single-post:
  1) api.fxtwitter.com  2) api.vxtwitter.com  3) cdn.syndication.twimg.com  4) publish.twitter.com/oembed

Contoh pakai:
  python3 x_read.py "https://x.com/user/status/1234567890"
  python3 x_read.py "https://x.com/user/status/1234567890" --translate id
  python3 x_read.py "https://x.com/user/status/1234567890" --replies 20
  python3 x_read.py "https://x.com/user/status/1234567890" --json
  python3 x_read.py "https://x.com/user/status/1234567890" --markdown
  python3 x_read.py --user elonmusk
  python3 x_read.py --batch urls.txt
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from x_core import (
    FetchError,
    format_post_markdown,
    format_post_text,
    format_replies_text,
    format_user_text,
    read_batch,
    read_post,
    read_replies,
    read_user,
)


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="x_read.py",
        description="Baca postingan, balasan, atau profil X (Twitter) publik tanpa login/API key.",
    )
    p.add_argument(
        "refs",
        nargs="*",
        help="Satu atau beberapa URL postingan X/Twitter atau ID angka.",
    )
    p.add_argument(
        "--translate",
        metavar="LANG",
        help="Terjemahkan postingan via FxTwitter (contoh: id, en, ja).",
    )
    p.add_argument(
        "--replies",
        nargs="?",
        const=20,
        type=int,
        metavar="N",
        help="Baca postingan beserta hingga N balasan/komentar publik (default: 20).",
    )
    p.add_argument(
        "--cursor",
        help="Cursor halaman berikutnya untuk --replies.",
    )
    p.add_argument(
        "--user",
        metavar="HANDLE",
        help="Baca profil publik akun X (contoh: elonmusk atau https://x.com/elonmusk).",
    )
    p.add_argument(
        "--batch",
        metavar="FILE",
        help="Baca banyak URL/ID dari file (satu per baris; baris kosong dan # diabaikan).",
    )
    fmt = p.add_mutually_exclusive_group()
    fmt.add_argument("--json", action="store_true", help="Keluarkan output JSON terstruktur.")
    fmt.add_argument("--markdown", action="store_true", help="Keluarkan output format Markdown.")
    p.add_argument(
        "--timeout",
        type=int,
        default=20,
        help="Batas waktu HTTP per permintaan dalam detik (default: 20).",
    )
    return p


def _emit_error(exc: FetchError, as_json: bool) -> int:
    if as_json:
        print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"Gagal [{exc.code}]: {exc.message}", file=sys.stderr)
        if exc.details:
            for item in exc.details:
                print(f"  - {item}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        # Mode 1: Profil user
        if args.user:
            data = read_user(args.user, timeout=args.timeout)
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            else:
                print(format_user_text(data))
            return 0

        # Mode 2: Batch dari file
        if args.batch:
            path = Path(args.batch)
            if not path.is_file():
                raise FetchError("FILE_NOT_FOUND", f"File batch tidak ditemukan: {args.batch}")
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            batch = read_batch(lines, translate=args.translate, timeout=args.timeout)
            if args.json:
                print(json.dumps(batch, ensure_ascii=False, indent=2))
            else:
                for idx, item in enumerate(batch["results"], 1):
                    if idx > 1:
                        print("\n" + "=" * 60 + "\n")
                    if item.get("ok"):
                        print(format_post_markdown(item) if args.markdown else format_post_text(item))
                    else:
                        print(f"[{item.get('input', idx)}] Gagal [{item.get('error_code')}]: {item.get('message')}")
            return 0 if batch["ok"] else 1

        if not args.refs:
            parser.print_help(sys.stderr)
            return 2

        # Mode 3: Replies / komentar publik
        if args.replies is not None:
            if len(args.refs) > 1:
                raise FetchError("INVALID_ARGS", "Mode --replies hanya menerima satu URL/ID postingan.")
            conv = read_replies(
                args.refs[0],
                count=args.replies,
                cursor=args.cursor,
                timeout=args.timeout,
            )
            if args.json:
                print(json.dumps(conv, ensure_ascii=False, indent=2))
            else:
                print(format_replies_text(conv))
            return 0

        # Mode 4: Banyak URL langsung di argumen
        if len(args.refs) > 1:
            batch = read_batch(args.refs, translate=args.translate, timeout=args.timeout)
            if args.json:
                print(json.dumps(batch, ensure_ascii=False, indent=2))
            else:
                for idx, item in enumerate(batch["results"], 1):
                    if idx > 1:
                        print("\n" + "=" * 60 + "\n")
                    if item.get("ok"):
                        print(format_post_markdown(item) if args.markdown else format_post_text(item))
                    else:
                        print(f"[{item.get('input', idx)}] Gagal [{item.get('error_code')}]: {item.get('message')}")
            return 0 if batch["ok"] else 1

        # Mode 5 (default): Satu postingan
        post = read_post(args.refs[0], translate=args.translate, timeout=args.timeout)
        if args.json:
            print(json.dumps(post, ensure_ascii=False, indent=2))
        elif args.markdown:
            print(format_post_markdown(post))
        else:
            print(format_post_text(post))
        return 0
    except FetchError as exc:
        return _emit_error(exc, as_json=args.json)
    except Exception as exc:  # noqa: BLE001 — catch-all disengaja: --json harus selalu JSON valid
        return _emit_error(
            FetchError("INTERNAL_ERROR", f"Galat internal: {type(exc).__name__}: {exc}"),
            as_json=args.json,
        )


if __name__ == "__main__":
    raise SystemExit(main())
