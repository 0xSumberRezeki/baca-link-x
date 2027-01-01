#!/usr/bin/env python3
"""Baca THREAD X (Twitter) publik utuh dari satu URL/ID — tanpa login/API key.

Jalur utama: FxTwitter v2 `/2/thread/<id>` dengan auto-chaining ke tweet terakhir
agar thread panjang (>31 postingan) tetap terangkai penuh dalam beberapa detik.
Cadangan: telusuri rantai ke atas lewat VxTwitter (`replyingToID`) bila v2 bermasalah.

Contoh pakai:
  python3 x_thread.py "https://x.com/user/status/1234567890"
  python3 x_thread.py "https://x.com/user/status/1234567890" --markdown
  python3 x_thread.py "https://x.com/user/status/1234567890" --json
  python3 x_thread.py "https://x.com/user/status/1234567890" --replies 15
"""

from __future__ import annotations

import argparse
import json
import sys

from x_core import (
    FetchError,
    format_replies_text,
    format_thread_markdown,
    format_thread_text,
    read_replies,
    read_thread,
)


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="x_thread.py",
        description="Rangkai thread X (Twitter) publik utuh dari satu URL atau ID.",
    )
    p.add_argument(
        "ref",
        nargs="?",
        help="URL salah satu postingan dalam thread, atau ID angka.",
    )
    p.add_argument(
        "--max-posts",
        type=int,
        default=100,
        help="Batas maksimal postingan yang dirangkai (default: 100).",
    )
    p.add_argument(
        "--max-hops",
        type=int,
        default=8,
        help="Batas maksimal chaining request ke FxTwitter v2 (default: 8).",
    )
    p.add_argument(
        "--replies",
        type=int,
        metavar="N",
        help="Tambahkan hingga N balasan publik pada postingan akar.",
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


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.ref:
        parser.print_help(sys.stderr)
        return 2

    try:
        thread_data = read_thread(
            args.ref,
            max_posts=args.max_posts,
            max_hops=args.max_hops,
            timeout=args.timeout,
        )
        replies_data = None
        if args.replies is not None and args.replies > 0:
            try:
                replies_data = read_replies(
                    thread_data["root_id"],
                    count=args.replies,
                    timeout=args.timeout,
                )
            except FetchError as exc:
                if exc.code == "RATE_LIMITED":
                    raise
                thread_data["replies_warning"] = exc.message

        if args.json:
            if replies_data is not None:
                thread_data["replies"] = replies_data.get("replies") or []
                thread_data["next_cursor"] = replies_data.get("next_cursor")
            print(json.dumps(thread_data, ensure_ascii=False, indent=2))
            return 0

        if args.markdown:
            print(format_thread_markdown(thread_data))
        else:
            print(format_thread_text(thread_data))

        if replies_data is not None:
            print()
            print(format_replies_text({"replies": replies_data["replies"], "total_in_page": replies_data["total_in_page"], "next_cursor": replies_data["next_cursor"]}))
        return 0
    except FetchError as exc:
        if args.json:
            print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2))
        else:
            print(f"Gagal [{exc.code}]: {exc.message}", file=sys.stderr)
            if exc.details:
                for item in exc.details:
                    print(f"  - {item}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 — catch-all disengaja: --json harus selalu JSON valid
        err = FetchError("INTERNAL_ERROR", f"Galat internal: {type(exc).__name__}: {exc}")
        if args.json:
            print(json.dumps(err.to_dict(), ensure_ascii=False, indent=2))
        else:
            print(f"Gagal [{err.code}]: {err.message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
