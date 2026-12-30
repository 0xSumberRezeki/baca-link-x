"""Unit test offline untuk Baca Link X (x_core, x_read, x_thread)."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import x_core
import x_read
import x_thread


class TestParsing(unittest.TestCase):
    def test_parse_ref_variants(self) -> None:
        cases = [
            ("https://x.com/naval/status/1002103360646823936", ("naval", "1002103360646823936")),
            ("https://twitter.com/naval/status/1002103360646823936?s=20&t=abc", ("naval", "1002103360646823936")),
            ("https://mobile.x.com/User_1/statuses/12345678901/photo/1", ("User_1", "12345678901")),
            ("https://fxtwitter.com/i/status/12345678901", ("i", "12345678901")),
            ("https://fixupx.com/elonmusk/status/12345678901", ("elonmusk", "12345678901")),
            ("1002103360646823936", ("i", "1002103360646823936")),
            ("not-a-url", (None, None)),
            ("", (None, None)),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(x_core.parse_ref(raw), expected)

    def test_parse_handle(self) -> None:
        self.assertEqual(x_core.parse_handle("@naval"), "naval")
        self.assertEqual(x_core.parse_handle("https://x.com/elonmusk?s=20"), "elonmusk")
        self.assertIsNone(x_core.parse_handle("https://x.com/home"))
        self.assertIsNone(x_core.parse_handle("bad handle!"))


class TestNormalizationAndEdgeCases(unittest.TestCase):
    def test_fx_rich_article_quote_poll_community_note_and_null_safety(self) -> None:
        payload = {
            "id": "999",
            "url": "https://x.com/alice/status/999",
            "text": "Baca artikel ini",
            "created_at": "Wed Dec 30 00:00:00 +0000 2026",
            "likes": 10,
            "retweets": 2,
            "replies": 1,
            "author": {"name": "Alice", "screen_name": "alice"},
            "quote": {"id": "888", "author": None, "text": "Kutipan tanpa author"},
            "community_note": {"text": "Konteks tambahan terverifikasi."},
            "poll": {
                "choices": [{"label": "Ya", "count": 70, "percentage": 70.0}],
                "total_votes": 100,
            },
            "article": {
                "title": "Panduan Ringkas",
                "content": {
                    "blocks": [
                        {"type": "header-two", "text": "Bagian 1"},
                        {"type": "unordered-list-item", "text": "Poin A"},
                        {"type": "ordered-list-item", "text": "Langkah 1"},
                        {"type": "ordered-list-item", "text": "Langkah 2"},
                        {"type": "code-block", "text": "print('hi')"},
                    ]
                },
            },
            "media": {"all": [{"type": "photo", "url": "https://pbs.twimg.com/img.jpg", "altText": "Diagram"}]},
        }
        post = x_core.normalize_fx_post(payload)
        self.assertEqual(post["quote"]["author_handle"], "?")
        self.assertEqual(post["community_note"], "Konteks tambahan terverifikasi.")
        self.assertEqual(post["poll"]["total_votes"], 100)
        self.assertIn("## Bagian 1", post["article"]["body"])
        self.assertIn("- Poin A", post["article"]["body"])
        self.assertIn("1. Langkah 1", post["article"]["body"])
        self.assertIn("2. Langkah 2", post["article"]["body"])
        self.assertIn("```\nprint('hi')\n```", post["article"]["body"])
        self.assertEqual(post["media"][0]["alt"], "Diagram")
        self.assertFalse(post["possibly_truncated"])

        md = x_core.format_post_markdown(post)
        self.assertIn("![Diagram](https://pbs.twimg.com/img.jpg)", md)
        self.assertIn("Catatan Komunitas", md)

    def test_truncation_detection_ignores_trailing_tco_but_flags_truncated_prose(self) -> None:
        normal_with_media = {
            "text": "Halo dunia",
            "raw_text": {"text": "Halo dunia https://t.co/abc123", "display_text_range": [0, 10]},
            "is_note_tweet": False,
        }
        truncated_note = {
            "text": "Awal tulisan panjang",
            "raw_text": {
                "text": "Awal tulisan panjang yang ternyata masih bersambung cukup panjang di belakang.",
                "display_text_range": [0, 20],
            },
            "is_note_tweet": False,
        }
        self.assertFalse(x_core.normalize_fx_post(normal_with_media)["possibly_truncated"])
        t_post = x_core.normalize_fx_post(truncated_note)
        self.assertTrue(t_post["possibly_truncated"])
        self.assertIn("display_text_range", t_post["truncation_reason"])

    def test_oembed_html_extraction(self) -> None:
        oembed = {
            "url": "https://twitter.com/naval/status/1002103360646823936",
            "author_name": "Naval",
            "author_url": "https://twitter.com/naval",
            "html": (
                '<blockquote class="twitter-tweet">'
                '<p lang="en">Baris 1<br>Baris 2 &amp; selesai</p>'
                '&mdash; Naval (@naval) <a href="https://twitter.com/naval/status/1">May 31, 2018</a>'
                "</blockquote>"
            ),
        }
        post = x_core.normalize_oembed_post(oembed, "naval", "1002103360646823936")
        self.assertEqual(post["source"], "oembed")
        self.assertEqual(post["text"], "Baris 1\nBaris 2 & selesai")
        self.assertEqual(post["author"]["screen_name"], "naval")
        self.assertEqual(post["created_at"], "May 31, 2018")


class TestFallbackAndRateLimits(unittest.TestCase):
    def test_read_post_falls_back_to_vxtwitter_properly(self) -> None:
        vx_resp = {
            "tweetID": "1234567890",
            "tweetURL": "https://twitter.com/alice/status/1234567890",
            "user_name": "Alice",
            "user_screen_name": "alice",
            "date": "Wed Dec 30 00:00:00 +0000 2026",
            "text": "Halo dari VxTwitter",
            "likes": 5,
            "retweets": 1,
            "replies": 0,
            "mediaURLs": ["https://pbs.twimg.com/a.jpg"],
        }

        def fake_fetch(url: str, timeout: int = 20) -> dict:
            if "api.fxtwitter.com" in url:
                raise x_core.FetchError("HTTP_ERROR", "HTTP 502", status_code=502)
            if "api.vxtwitter.com" in url:
                return vx_resp
            raise AssertionError(f"Unexpected URL {url}")

        with mock.patch.object(x_core, "fetch_json", side_effect=fake_fetch):
            post = x_core.read_post("https://x.com/alice/status/1234567890")
        self.assertEqual(post["source"], "vxtwitter")
        self.assertEqual(post["text"], "Halo dari VxTwitter")
        self.assertEqual(post["media"][0]["url"], "https://pbs.twimg.com/a.jpg")

    def test_read_post_stops_immediately_on_429(self) -> None:
        calls: list[str] = []

        def fake_fetch(url: str, timeout: int = 20) -> dict:
            calls.append(url)
            raise x_core.FetchError("RATE_LIMITED", "HTTP 429", status_code=429)

        with mock.patch.object(x_core, "fetch_json", side_effect=fake_fetch), self.assertRaises(
            x_core.FetchError
        ) as ctx:
            x_core.read_post("https://x.com/alice/status/1234567890")
        self.assertEqual(ctx.exception.code, "RATE_LIMITED")
        self.assertEqual(len(calls), 1)

    def test_read_post_detects_tombstone(self) -> None:
        def fake_fetch(url: str, timeout: int = 20) -> dict:
            if "cdn.syndication.twimg.com" in url:
                return {"__typename": "TweetTombstone"}
            raise x_core.FetchError("NOT_FOUND", "404", status_code=404)

        with mock.patch.object(x_core, "fetch_json", side_effect=fake_fetch), self.assertRaises(
            x_core.FetchError
        ) as ctx:
            x_core.read_post("https://x.com/alice/status/1234567890")
        self.assertEqual(ctx.exception.code, "TOMBSTONE")

    def test_read_post_falls_back_all_the_way_to_oembed(self) -> None:
        def fake_fetch(url: str, timeout: int = 20) -> dict:
            if "publish.twitter.com/oembed" in url:
                return {
                    "url": "https://x.com/alice/status/1234567890",
                    "author_name": "Alice",
                    "author_url": "https://x.com/alice",
                    "html": "<blockquote><p>Teks cadangan oEmbed</p><a>Dec 30, 2026</a></blockquote>",
                }
            raise x_core.FetchError("HTTP_ERROR", "fail", status_code=503)

        with mock.patch.object(x_core, "fetch_json", side_effect=fake_fetch):
            post = x_core.read_post("https://x.com/alice/status/1234567890")
        self.assertEqual(post["source"], "oembed")
        self.assertEqual(post["text"], "Teks cadangan oEmbed")

    def test_thread_auto_chaining_merges_batches_uniquely(self) -> None:
        def mk(pid: str, txt: str) -> dict:
            return {
                "id": pid,
                "url": f"https://x.com/naval/status/{pid}",
                "text": txt,
                "author": {"name": "Naval", "screen_name": "naval"},
            }

        def fake_fetch(url: str, timeout: int = 20) -> dict:
            if url.endswith("/2/thread/100001"):
                return {"thread": [mk("100001", "P1"), mk("100002", "P2")]}
            if url.endswith("/2/thread/100002"):
                return {"thread": [mk("100001", "P1"), mk("100002", "P2"), mk("100003", "P3")]}
            if url.endswith("/2/thread/100003"):
                return {"thread": [mk("100001", "P1"), mk("100002", "P2"), mk("100003", "P3")]}
            raise AssertionError(f"Unexpected URL {url}")

        with mock.patch.object(x_core, "fetch_json", side_effect=fake_fetch):
            res = x_core.read_thread("https://x.com/naval/status/100001")
        self.assertEqual(res["count"], 3)
        self.assertEqual([p["id"] for p in res["posts"]], ["100001", "100002", "100003"])
        self.assertEqual(res["source"], "fxtwitter_v2")


class TestCLI(unittest.TestCase):
    def test_x_read_missing_args_returns_2_without_traceback(self) -> None:
        err = io.StringIO()
        with redirect_stderr(err):
            code = x_read.main([])
        self.assertEqual(code, 2)
        self.assertIn("usage:", err.getvalue())

    def test_x_thread_missing_args_returns_2(self) -> None:
        err = io.StringIO()
        with redirect_stderr(err):
            code = x_thread.main([])
        self.assertEqual(code, 2)

    def test_x_read_json_error_output(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            code = x_read.main(["bukan-url", "--json"])
        self.assertEqual(code, 1)
        payload = json.loads(out.getvalue())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error_code"], "INVALID_URL")

    def test_x_read_batch_file(self) -> None:
        sample = {
            "ok": True,
            "source": "fxtwitter",
            "id": "100001",
            "url": "https://x.com/a/status/100001",
            "author": {"name": "A", "screen_name": "a", "followers": 1},
            "created_at": "2026",
            "lang": "id",
            "text": "Halo",
            "stats": {},
            "article": None,
            "quote": None,
            "media": [],
            "poll": None,
            "community_note": None,
            "translation": None,
            "replying_to": None,
            "replying_to_status": None,
            "possibly_truncated": False,
            "truncation_reason": None,
        }
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "urls.txt"
            f.write_text("# komentar\nhttps://x.com/a/status/100001\n\n", encoding="utf-8")
            out = io.StringIO()
            with mock.patch.object(x_core, "read_post", return_value=sample), redirect_stdout(out):
                code = x_read.main(["--batch", str(f), "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["count"], 1)
        self.assertTrue(data["ok"])


if __name__ == "__main__":
    unittest.main()
