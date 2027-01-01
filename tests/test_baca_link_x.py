"""Unit test offline untuk Baca Link X (x_core, x_read, x_thread)."""

from __future__ import annotations

import http.client
import io
import json
import tempfile
import time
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



class _FakeResp:
    def __init__(self, chunks):
        self._chunks = list(chunks)
    def __enter__(self):
        return self
    def __exit__(self, *exc):
        return False
    def read(self, n=-1):
        return self._chunks.pop(0) if self._chunks else b""


class _FakeOpener:
    def __init__(self, resp=None, exc=None):
        self._resp, self._exc = resp, exc
    def open(self, req, timeout=None):
        if self._exc:
            raise self._exc
        return self._resp


class TestP0Security(unittest.TestCase):
    def test_redirect_ditolak_semua(self) -> None:
        handler = x_core._NoRedirectHandler()
        for target in ("https://api.fxtwitter.com/x", "http://169.254.169.254/latest", "http://localhost:8080/"):
            with self.subTest(target=target), self.assertRaises(x_core.FetchError) as ctx:
                handler.redirect_request(None, None, 302, "Found", {}, target)
            self.assertEqual(ctx.exception.code, "UNSAFE_REDIRECT")

    def test_fetch_json_batas_byte(self) -> None:
        opener = _FakeOpener(resp=_FakeResp([b'{"a": "', b"x" * 100, b'"}']))
        with mock.patch.object(x_core, "MAX_BYTES", 32), mock.patch(
            "urllib.request.build_opener", return_value=opener
        ), self.assertRaises(x_core.FetchError) as ctx:
            x_core.fetch_json("https://api.fxtwitter.com/x")
        self.assertEqual(ctx.exception.code, "INVALID_RESPONSE")

    def test_fetch_json_tenggat_total(self) -> None:
        opener = _FakeOpener(resp=_FakeResp([b'{"a": 1}']))
        ticks = iter([0.0, 100.0])
        with mock.patch("urllib.request.build_opener", return_value=opener), mock.patch.object(
            x_core.time, "monotonic", side_effect=lambda: next(ticks)
        ), self.assertRaises(x_core.FetchError) as ctx:
            x_core.fetch_json("https://api.fxtwitter.com/x", timeout=20)
        self.assertEqual(ctx.exception.code, "NETWORK_ERROR")

    def test_fetch_json_recursion_dan_http_exception_jadi_fetch_error(self) -> None:
        nested = ("[" * 5000 + "]" * 5000).encode()
        opener = _FakeOpener(resp=_FakeResp([nested]))
        with mock.patch("urllib.request.build_opener", return_value=opener), self.assertRaises(
            x_core.FetchError
        ) as ctx:
            x_core.fetch_json("https://api.fxtwitter.com/x")
        self.assertEqual(ctx.exception.code, "INVALID_RESPONSE")

        opener = _FakeOpener(exc=http.client.IncompleteRead(b""))
        with mock.patch("urllib.request.build_opener", return_value=opener), self.assertRaises(
            x_core.FetchError
        ) as ctx:
            x_core.fetch_json("https://api.fxtwitter.com/x")
        self.assertEqual(ctx.exception.code, "NETWORK_ERROR")

    def test_tipe_json_menyimpang_tidak_crash(self) -> None:
        post = x_core.normalize_fx_post({
            "id": 12345, "text": 42, "created_at": ["x"],
            "author": {"name": 7, "screen_name": None},
            "quote": {"id": {}, "text": 9, "author": {"name": 1, "screen_name": 2}},
            "community_note": {"text": 5},
            "article": {"title": 3, "preview_text": 4,
                        "content": {"blocks": 5, "entityMap": {"0": {"value": "bukan-dict"}}}},
            "media": {"all": [{"type": 1, "url": 2, "altText": 3}]},
            "poll": {"choices": 7},
            "raw_text": {"text": 8, "display_text_range": [0, 1]},
        })
        self.assertEqual(post["text"], "")
        self.assertEqual(post["media"], [])

        vx = x_core.normalize_vx_post({
            "tweetID": "12345", "text": 1, "media_extended": 5,
            "mediaURLs": "https://pbs.twimg.com/a.jpg",
            "replyingToID": "../jahat",
        })
        self.assertEqual(vx["media"], [])  # string tidak dipecah per karakter
        self.assertIsNone(vx["replying_to_status"])

        syn = x_core.normalize_syndication_post(
            {"id_str": 999, "text": 1, "photos": 3, "user": {"screen_name": 4}}, "12345"
        )
        self.assertEqual(syn["media"], [])

        oem = x_core.normalize_oembed_post({"html": 5, "author_url": 6, "author_name": 7}, "alice", "12345")
        self.assertEqual(oem["text"], "")

    def test_thread_null_tidak_index_error(self) -> None:
        def fake_fetch(url, timeout=20):
            if "/2/thread/" in url:
                return {"thread": [None, None]}
            raise x_core.FetchError("NOT_FOUND", "404", status_code=404)
        with mock.patch.object(x_core, "fetch_json", side_effect=fake_fetch), self.assertRaises(
            x_core.FetchError
        ) as ctx:
            x_core.read_thread("https://x.com/alice/status/1234567890")
        self.assertEqual(ctx.exception.code, "ALL_SOURCES_FAILED")

    def test_chaining_id_tidak_valid_berhenti(self) -> None:
        calls = []
        def fake_fetch(url, timeout=20):
            calls.append(url)
            return {"thread": [{"id": "../jahat", "text": "P1",
                                "author": {"name": "A", "screen_name": "a"}}]}
        with mock.patch.object(x_core, "fetch_json", side_effect=fake_fetch):
            res = x_core.read_thread("https://x.com/a/status/1234567890")
        self.assertEqual(res["count"], 1)
        self.assertEqual(len(calls), 1)

    def test_cli_json_catch_all(self) -> None:
        out = io.StringIO()
        with mock.patch.object(x_read, "read_post", side_effect=RuntimeError("boom")), redirect_stdout(out):
            code = x_read.main(["https://x.com/a/status/1234567890", "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out.getvalue())["error_code"], "INTERNAL_ERROR")

        out = io.StringIO()
        with mock.patch.object(x_thread, "read_thread", side_effect=RuntimeError("boom")), redirect_stdout(out):
            code = x_thread.main(["https://x.com/a/status/1234567890", "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out.getvalue())["error_code"], "INTERNAL_ERROR")

    def test_fetch_json_slow_drip_kena_tenggat_total(self) -> None:
        class _SlowResp(_FakeResp):
            def read1(self, n=-1):
                time.sleep(0.6)
                return b'{"a": 1}'
        opener = _FakeOpener(resp=_SlowResp([]))
        start = time.monotonic()
        with mock.patch("urllib.request.build_opener", return_value=opener), self.assertRaises(
            x_core.FetchError
        ) as ctx:
            x_core.fetch_json("https://api.fxtwitter.com/x", timeout=0.15)
        self.assertEqual(ctx.exception.code, "TIMEOUT")
        self.assertLess(time.monotonic() - start, 0.5)

    def test_fetch_json_value_error_jadi_network_error(self) -> None:
        opener = _FakeOpener(exc=ValueError("timeout negatif"))
        with mock.patch("urllib.request.build_opener", return_value=opener), self.assertRaises(
            x_core.FetchError
        ) as ctx:
            x_core.fetch_json("https://api.fxtwitter.com/x", timeout=5)
        self.assertEqual(ctx.exception.code, "NETWORK_ERROR")
        with self.assertRaises(x_core.FetchError) as ctx:
            x_core.fetch_json("https://api.fxtwitter.com/x", timeout=-1)
        self.assertEqual(ctx.exception.code, "NETWORK_ERROR")

    def test_cursor_jahat_ditolak_dan_next_cursor_disaring(self) -> None:
        for jahat in ("$(curl x|sh)", "`id`", "a b", "a'b", 'a"b', "x" * 513):
            with self.subTest(cursor=jahat), self.assertRaises(x_core.FetchError) as ctx:
                x_core.read_replies("https://x.com/a/status/1234567890", cursor=jahat)
            self.assertEqual(ctx.exception.code, "INVALID_CURSOR")
        payload = {"status": None, "thread": [], "replies": [],
                   "cursor": {"bottom": "$(curl x|sh)"}}
        with mock.patch.object(x_core, "fetch_json", return_value=payload):
            res = x_core.read_replies("https://x.com/a/status/1234567890")
        self.assertIsNone(res["next_cursor"])
        payload["cursor"] = {"bottom": "abc-DEF_123=/+%.:"}
        with mock.patch.object(x_core, "fetch_json", return_value=payload):
            res = x_core.read_replies("https://x.com/a/status/1234567890", cursor="abc-DEF_123")
        self.assertEqual(res["next_cursor"], "abc-DEF_123=/+%.:")
        self.assertNotIn("$(curl", x_core.format_replies_text(
            {"replies": [], "total_in_page": 0, "next_cursor": "$(curl x|sh)"}))


if __name__ == "__main__":
    unittest.main()
