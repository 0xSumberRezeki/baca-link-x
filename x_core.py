"""Inti pustaka Baca Link X — baca postingan, thread, dan balasan X publik tanpa login/API key.

Prinsip (selaras dengan Jalur Baca — Anak tangga 2):
- Stdlib Python murni (tanpa dependency eksternal).
- Hanya memakai endpoint embed/mirror publik tanpa login, cookie, atau bypass verifikasi.
- Hormati batas laju (HTTP 429): hentikan segera cakupan permintaan itu tanpa retry agresif.
"""

from __future__ import annotations

import html
import http.client
import json
import math
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any

USER_AGENT = "curl/8.0"
FX_V1 = "https://api.fxtwitter.com"
FX_V2 = "https://api.fxtwitter.com/2"
VX_V1 = "https://api.vxtwitter.com"
SYNDICATION_URL = "https://cdn.syndication.twimg.com/tweet-result"
OEMBED_URL = "https://publish.twitter.com/oembed"
MAX_BYTES = 2 * 1024 * 1024  # batas ukuran respons JSON (2 MiB)

TWEET_URL_RE = re.compile(
    r"(?:https?://)?(?:(?:www|mobile|m)\.)?"
    r"(?:x\.com|twitter\.com|fxtwitter\.com|vxtwitter\.com|fixupx\.com|fixvx\.com)/"
    r"([A-Za-z0-9_]{1,20})/status(?:es)?/(\d{5,25})",
    re.IGNORECASE,
)
BARE_ID_RE = re.compile(r"^\d{5,25}$")
HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,20}$")
LANG_RE = re.compile(r"^[a-z]{2}(?:-[A-Za-z]{2,4})?$")
TCO_ONLY_RE = re.compile(r"^\s*(?:https?://t\.co/[A-Za-z0-9]+\s*)+$")
CURSOR_RE = re.compile(r"[A-Za-z0-9_\-=+/%.:]{1,512}")


@dataclass
class FetchError(Exception):
    """Kesalahan terstruktur dengan error_code ramah agen."""

    code: str
    message: str
    status_code: int | None = None
    details: list[str] | None = None

    def __str__(self) -> str:
        return self.message

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": False,
            "error_code": self.code,
            "message": self.message,
        }
        if self.status_code is not None:
            out["status_code"] = self.status_code
        if self.details:
            out["details"] = self.details
        return out



def _s(value: Any) -> str:
    """String apa adanya; tipe lain (int/list/dict/None dari mirror) menjadi ""."""
    return value if isinstance(value, str) else ""


def _l(value: Any) -> list[Any]:
    """List apa adanya; tipe lain menjadi [] (string tidak diiterasi per karakter)."""
    return value if isinstance(value, list) else []


def _d(value: Any) -> dict[str, Any]:
    """Dict apa adanya; tipe lain menjadi {}."""
    return value if isinstance(value, dict) else {}


def _id_str(value: Any) -> str:
    """ID sebagai string hanya dari str/int; tipe lain menjadi ""."""
    if isinstance(value, bool):
        return ""
    return str(value) if isinstance(value, (str, int)) else ""


def _valid_id_or_none(value: Any) -> str | None:
    """ID chaining hanya bila lolos BARE_ID_RE; selain itu None (berhenti)."""
    candidate = _id_str(value)
    return candidate if BARE_ID_RE.match(candidate) else None


def _sanitize_cursor(value: Any) -> str | None:
    """Cursor pagination hanya bila charset aman shell/URL; selain itu None.

    Cursor berasal dari JSON mirror pihak ketiga dan akan disalin agen ke
    perintah shell, jadi karakter seperti $ ` ' " spasi wajib ditolak.
    """
    candidate = _s(value)
    return candidate if candidate and CURSOR_RE.fullmatch(candidate) else None


def parse_ref(value: str) -> tuple[str | None, str | None]:
    """Ekstrak (handle, tweet_id) dari URL X/Twitter/mirror atau ID angka murni."""
    cleaned = _s(value).strip()
    if not cleaned:
        return None, None
    m = TWEET_URL_RE.search(cleaned)
    if m:
        return m.group(1), m.group(2)
    if BARE_ID_RE.match(cleaned):
        return "i", cleaned
    return None, None


def parse_handle(value: str) -> str | None:
    """Normalisasi handle X dari '@user', 'user', atau 'https://x.com/user'."""
    cleaned = _s(value).strip()
    if not cleaned:
        return None
    m = re.search(
        r"(?:https?://)?(?:(?:www|mobile|m)\.)?(?:x\.com|twitter\.com)/([A-Za-z0-9_]{1,20})(?:[/?#]|$)",
        cleaned,
        re.IGNORECASE,
    )
    if m:
        candidate = m.group(1)
    else:
        candidate = cleaned.lstrip("@")
    if candidate.lower() in {"i", "home", "explore", "search", "settings", "notifications", "messages"}:
        return None
    return candidate if HANDLE_RE.match(candidate) else None


def calc_syndication_token(tweet_id: str) -> str:
    """Hitung token base-36 standar untuk endpoint syndication X."""
    val = (int(tweet_id) / 1e15) * math.pi
    chars = "0123456789abcdefghijklmnopqrstuvwxyz"
    int_part = int(val)
    frac_part = val - int_part
    digits: list[str] = []
    n = int_part
    while n:
        digits.append(chars[n % 36])
        n //= 36
    whole = "".join(reversed(digits)) or "0"
    frac: list[str] = []
    for _ in range(10):
        frac_part *= 36
        d = int(frac_part)
        frac.append(chars[d])
        frac_part -= d
    return (whole + "".join(frac)).replace("0", "").replace(".", "") or "x"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Tolak SEMUA redirect (keputusan keamanan P0): mirror tidak boleh
    mengalihkan agen ke host/skema lain, termasuk alamat internal."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        raise FetchError(
            "UNSAFE_REDIRECT",
            f"Redirect HTTP {code} ke {urllib.parse.urlparse(newurl).netloc or newurl!r} ditolak.",
            status_code=code,
        )


def fetch_json(url: str, timeout: float = 20) -> dict[str, Any]:
    """Ambil JSON dengan tenggat total tuntas, termasuk DNS/header/baca lambat.

    Fetch dijalankan di thread daemon dan di-join selama `timeout` detik;
    server slow-drip tidak bisa menahan pemanggil melewati tenggat.
    """
    if timeout is None or timeout <= 0:
        raise FetchError("NETWORK_ERROR", f"Timeout tidak valid: {timeout!r}")
    result: dict[str, Any] = {}
    error: list[BaseException] = []

    def _run() -> None:
        try:
            result.update(_fetch_json_once(url, timeout=timeout))
        except BaseException as exc:  # noqa: BLE001 — diteruskan ke thread pemanggil
            error.append(exc)

    worker = threading.Thread(target=_run, daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise FetchError("TIMEOUT", f"Tenggat total {timeout} detik terlampaui.")
    if error:
        raise error[0]
    return result


def _fetch_json_once(url: str, timeout: float = 20) -> dict[str, Any]:
    """Ambil JSON dari endpoint publik; lempar FetchError untuk HTTP/jaringan.

    Pagar P0: redirect ditolak semua, respons dibaca per potongan dengan
    batas MAX_BYTES dan tenggat total `timeout` detik (bukan hanya per
    operasi socket), galat HTTP/JSON bersarang menjadi FetchError.
    """
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    opener = urllib.request.build_opener(_NoRedirectHandler())
    deadline = time.monotonic() + timeout
    try:
        with opener.open(req, timeout=timeout) as resp:
            chunks: list[bytes] = []
            total = 0
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise FetchError("NETWORK_ERROR", f"Tenggat total {timeout} detik terlampaui.")
                read1 = getattr(resp, "read1", None)
                chunk = read1(min(65536, MAX_BYTES + 1 - total)) if callable(read1) else resp.read(min(65536, MAX_BYTES + 1 - total))
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_BYTES:
                    raise FetchError(
                        "INVALID_RESPONSE",
                        f"Respons melebihi batas {MAX_BYTES} byte.",
                    )
                chunks.append(chunk)
            raw = b"".join(chunks).decode("utf-8", "replace")
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise FetchError("INVALID_RESPONSE", f"JSON tidak valid: {exc}") from exc
        if not isinstance(data, dict):
            raise FetchError("INVALID_RESPONSE", "Respons bukan objek JSON.")
        return data
    except FetchError:
        raise
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code == 429:
            raise FetchError(
                "RATE_LIMITED",
                f"Batas laju (HTTP 429) dari {urllib.parse.urlparse(url).netloc}. Berhenti sesuai pagar laju.",
                status_code=429,
            ) from exc
        if exc.code == 404:
            raise FetchError(
                "NOT_FOUND",
                f"HTTP 404 dari {urllib.parse.urlparse(url).netloc}.",
                status_code=404,
            ) from exc
        raise FetchError(
            "HTTP_ERROR",
            f"HTTP {exc.code} dari {urllib.parse.urlparse(url).netloc}.",
            status_code=exc.code,
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, http.client.HTTPException) as exc:
        raise FetchError("NETWORK_ERROR", f"Gagal koneksi: {exc}") from exc


def _extract_article(article: dict[str, Any] | None) -> dict[str, Any] | None:
    """Konversi objek Artikel X (FxTwitter / VxTwitter) menjadi judul + body Markdown bersih."""
    if not isinstance(article, dict):
        return None
    title = _s(article.get("title")).strip()
    content = article.get("content")
    blocks: list[dict[str, Any]] = []
    entity_map: dict[str, Any] = {}
    if isinstance(content, dict):
        blocks = _l(content.get("blocks"))
        raw_map = content.get("entityMap") or {}
        if isinstance(raw_map, dict):
            entity_map = raw_map
        elif isinstance(raw_map, list):
            entity_map = {str(item.get("key", idx)): item.get("value", item) for idx, item in enumerate(raw_map) if isinstance(item, dict)}

    lines: list[str] = []
    ordered_idx = 0
    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = (_s(block.get("type")) or "unstyled").lower()
        text = _s(block.get("text")).strip()
        if not text:
            ordered_idx = 0
            continue

        # Kumpulkan tautan dari entityRanges jika tersedia
        extra_links: list[str] = []
        for er in _l(block.get("entityRanges")):
            if not isinstance(er, dict):
                continue
            key = str(er.get("key", ""))
            ent = entity_map.get(key)
            if isinstance(ent, dict):
                ent_data = _d(ent.get("data")) or _d(_d(ent.get("value")).get("data"))
                if isinstance(ent_data, dict):
                    href = _s(ent_data.get("url")) or _s(ent_data.get("href"))
                    if href and href not in text and href not in extra_links:
                        extra_links.append(href)

        if btype == "ordered-list-item":
            ordered_idx += 1
            prefix = f"{ordered_idx}. "
        else:
            ordered_idx = 0
            if btype == "header-one":
                prefix = "# "
            elif btype == "header-two":
                prefix = "## "
            elif btype == "header-three":
                prefix = "### "
            elif btype == "unordered-list-item":
                prefix = "- "
            elif btype == "blockquote":
                prefix = "> "
            elif btype == "code-block":
                lines.append(f"```\n{text}\n```")
                continue
            else:
                prefix = ""

        line = f"{prefix}{text}"
        if extra_links:
            line += " (" + ", ".join(extra_links) + ")"
        lines.append(line)

    body = "\n\n".join(lines).strip()
    if not body:
        preview = _s(article.get("preview_text")).strip()
        body = preview

    if not title and not body:
        return None
    return {
        "title": title,
        "body": body,
    }


def _detect_truncation(tweet: dict[str, Any]) -> tuple[bool, str | None]:
    """Deteksi apakah teks panjang (note_tweet) kemungkinan terpotong diam-diam oleh mirror."""
    text = _s(tweet.get("text")).strip()
    raw_text = tweet.get("raw_text")
    if isinstance(raw_text, dict):
        full_raw = _s(raw_text.get("text"))
        disp = raw_text.get("display_text_range")
        if (
            isinstance(disp, list)
            and len(disp) == 2
            and isinstance(disp[0], int)
            and isinstance(disp[1], int)
            and disp[1] < len(full_raw)
        ):
            tail = full_raw[disp[1] :]
            if tail.strip() and not TCO_ONLY_RE.match(tail):
                return (
                    True,
                    f"display_text_range berakhir di {disp[1]} dari {len(full_raw)} karakter (potensi note_tweet terpotong).",
                )
    if text.endswith("…") and not tweet.get("article") and not tweet.get("is_note_tweet"):
        return True, "teks berakhir dengan elipsis (…) — kemungkinan post panjang terpotong."
    return False, None


def _extract_fx_media(media_obj: Any) -> list[dict[str, str]]:
    """Normalisasi daftar media dari payload FxTwitter v1/v2."""
    if not isinstance(media_obj, dict):
        return []
    items = media_obj.get("all")
    if not isinstance(items, list) or not items:
        items = []
        for bucket in ("photos", "videos", "external"):
            b = media_obj.get(bucket)
            if isinstance(b, list):
                items.extend(b)
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        url = _s(item.get("url"))
        if not url or url in seen:
            continue
        seen.add(url)
        entry: dict[str, str] = {
            "type": _s(item.get("type")) or "media",
            "url": url,
        }
        alt = (_s(item.get("altText")) or _s(item.get("alt_text"))).strip()
        if alt:
            entry["alt"] = alt
        out.append(entry)
    return out


def _extract_poll(poll_obj: Any) -> dict[str, Any] | None:
    """Normalisasi polling dari FxTwitter atau VxTwitter."""
    if not isinstance(poll_obj, dict):
        return None
    raw_choices = _l(poll_obj.get("choices")) or _l(poll_obj.get("options"))
    if not isinstance(raw_choices, list) or not raw_choices:
        return None
    choices: list[dict[str, Any]] = []
    for ch in raw_choices:
        if not isinstance(ch, dict):
            continue
        label = _s(ch.get("label")) or _s(ch.get("text"))
        if not label:
            continue
        choices.append(
            {
                "label": label,
                "votes": ch.get("count") if ch.get("count") is not None else ch.get("votes"),
                "percentage": ch.get("percentage"),
            }
        )
    if not choices:
        return None
    return {
        "choices": choices,
        "total_votes": poll_obj.get("total_votes") or poll_obj.get("totalVotes"),
        "ends_at": poll_obj.get("ends_at") or poll_obj.get("endsAt"),
    }


def normalize_fx_post(t: dict[str, Any], source: str = "fxtwitter") -> dict[str, Any]:
    """Normalisasi objek tweet FxTwitter (v1 maupun v2) ke skema terpadu."""
    author = t.get("author") if isinstance(t.get("author"), dict) else {}
    screen_name = _s(author.get("screen_name"))
    tid = _id_str(t.get("id"))
    url = _s(t.get("url")) or (f"https://x.com/{screen_name or 'i'}/status/{tid}" if tid else "")

    retweets = t.get("retweets") if t.get("retweets") is not None else t.get("reposts")
    truncated, trunc_reason = _detect_truncation(t)

    quote_out = None
    q = t.get("quote")
    if isinstance(q, dict):
        qa = q.get("author") if isinstance(q.get("author"), dict) else {}
        quote_out = {
            "id": _id_str(q.get("id")),
            "url": _s(q.get("url")),
            "author_name": _s(qa.get("name")),
            "author_handle": _s(qa.get("screen_name")) or "?",
            "text": _s(q.get("text")).strip(),
            "media": _extract_fx_media(q.get("media")),
        }

    comm_note = None
    cn = t.get("community_note")
    if isinstance(cn, dict) and cn.get("text"):
        comm_note = _s(cn["text"]).strip()
    elif isinstance(cn, str) and cn.strip():
        comm_note = cn.strip()

    translation_out = None
    tr = t.get("translation")
    if isinstance(tr, dict) and tr.get("text"):
        translation_out = {
            "text": _s(tr["text"]).strip(),
            "source_lang": tr.get("source_lang"),
            "target_lang": tr.get("target_lang"),
            "provider": tr.get("provider"),
        }

    return {
        "ok": True,
        "source": source,
        "id": tid,
        "url": url,
        "author": {
            "name": _s(author.get("name")),
            "screen_name": screen_name,
            "followers": author.get("followers"),
        },
        "created_at": _s(t.get("created_at")),
        "lang": t.get("lang"),
        "text": _s(t.get("text")).strip(),
        "stats": {
            "likes": t.get("likes"),
            "retweets": retweets,
            "replies": t.get("replies"),
            "quotes": t.get("quotes"),
            "bookmarks": t.get("bookmarks"),
            "views": t.get("views"),
        },
        "article": _extract_article(t.get("article")),
        "quote": quote_out,
        "media": _extract_fx_media(t.get("media")),
        "poll": _extract_poll(t.get("poll")),
        "community_note": comm_note,
        "translation": translation_out,
        "replying_to": _s(t.get("replying_to")) or None,
        "replying_to_status": _valid_id_or_none(t.get("replying_to_status")),
        "possibly_truncated": truncated,
        "truncation_reason": trunc_reason,
    }


def normalize_vx_post(d: dict[str, Any]) -> dict[str, Any]:
    """Normalisasi objek tweet VxTwitter (field top-level, bukan dibungkus key 'tweet')."""
    media: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for item in _l(d.get("media_extended")):
        if not isinstance(item, dict):
            continue
        murl = _s(item.get("url"))
        if murl and murl not in seen_urls:
            seen_urls.add(murl)
            entry = {"type": _s(item.get("type")) or "media", "url": murl}
            alt = _s(item.get("altText")).strip()
            if alt:
                entry["alt"] = alt
            media.append(entry)
    for raw_murl in _l(d.get("mediaURLs")):
        murl = _s(raw_murl)
        if murl and murl not in seen_urls:
            seen_urls.add(murl)
            media.append({"type": "media", "url": murl})

    quote_out = None
    qrt = d.get("qrt")
    if isinstance(qrt, dict):
        quote_out = {
            "id": _id_str(qrt.get("tweetID")),
            "url": _s(qrt.get("tweetURL")) or _s(d.get("qrtURL")),
            "author_name": _s(qrt.get("user_name")),
            "author_handle": _s(qrt.get("user_screen_name")) or "?",
            "text": _s(qrt.get("text")).strip(),
            "media": [],
        }

    comm_note = None
    cn = d.get("communityNote")
    if isinstance(cn, dict) and cn.get("text"):
        comm_note = _s(cn["text"]).strip()
    elif isinstance(cn, str) and cn.strip():
        comm_note = cn.strip()

    tid = _id_str(d.get("tweetID"))
    handle = _s(d.get("user_screen_name"))
    return {
        "ok": True,
        "source": "vxtwitter",
        "id": tid,
        "url": _s(d.get("tweetURL")) or (f"https://x.com/{handle or 'i'}/status/{tid}" if tid else ""),
        "author": {
            "name": _s(d.get("user_name")),
            "screen_name": handle,
            "followers": None,
        },
        "created_at": _s(d.get("date")),
        "lang": d.get("lang"),
        "text": _s(d.get("text")).strip(),
        "stats": {
            "likes": d.get("likes"),
            "retweets": d.get("retweets"),
            "replies": d.get("replies"),
            "quotes": None,
            "bookmarks": None,
            "views": None,
        },
        "article": _extract_article(d.get("article")),
        "quote": quote_out,
        "media": media,
        "poll": _extract_poll(d.get("pollData")),
        "community_note": comm_note,
        "translation": None,
        "replying_to": _s(d.get("replyingTo")) or None,
        "replying_to_status": _valid_id_or_none(d.get("replyingToID")),
        "possibly_truncated": False,
        "truncation_reason": None,
    }


def normalize_syndication_post(d: dict[str, Any], tid: str) -> dict[str, Any]:
    """Normalisasi objek tweet dari endpoint syndication resmi X."""
    u = d.get("user") if isinstance(d.get("user"), dict) else {}
    handle = _s(u.get("screen_name"))
    post_id = _id_str(d.get("id_str")) or tid
    media: list[dict[str, str]] = []
    for ph in _l(d.get("photos")):
        if isinstance(ph, dict) and _s(ph.get("url")):
            media.append({"type": "photo", "url": _s(ph["url"])})
    return {
        "ok": True,
        "source": "syndication",
        "id": post_id,
        "url": f"https://x.com/{handle or 'i'}/status/{post_id}",
        "author": {
            "name": _s(u.get("name")),
            "screen_name": handle,
            "followers": u.get("followers_count"),
        },
        "created_at": _s(d.get("created_at")),
        "lang": d.get("lang"),
        "text": (_s(d.get("full_text")) or _s(d.get("text"))).strip(),
        "stats": {
            "likes": d.get("favorite_count"),
            "retweets": d.get("retweet_count"),
            "replies": d.get("conversation_count"),
            "quotes": None,
            "bookmarks": None,
            "views": None,
        },
        "article": None,
        "quote": None,
        "media": media,
        "poll": None,
        "community_note": None,
        "translation": None,
        "replying_to": _s(d.get("in_reply_to_screen_name")) or None,
        "replying_to_status": _valid_id_or_none(d.get("in_reply_to_status_id_str")),
        "possibly_truncated": False,
        "truncation_reason": None,
    }


class _OEmbedParagraphParser(HTMLParser):
    """Ekstrak teks bersih dari elemen <p> pertama dan tanggal dari tautan terakhir di oEmbed HTML."""

    def __init__(self) -> None:
        super().__init__()
        self._in_p = False
        self._p_done = False
        self._in_a = False
        self._p_parts: list[str] = []
        self._a_texts: list[str] = []
        self._cur_a: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        if low == "p" and not self._p_done:
            self._in_p = True
        elif low == "br" and self._in_p:
            self._p_parts.append("\n")
        elif low == "a":
            self._in_a = True
            self._cur_a = []

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low == "p" and self._in_p:
            self._in_p = False
            self._p_done = True
        elif low == "a" and self._in_a:
            self._in_a = False
            txt = "".join(self._cur_a).strip()
            if txt:
                self._a_texts.append(txt)

    def handle_data(self, data: str) -> None:
        if self._in_p:
            self._p_parts.append(data)
        if self._in_a:
            self._cur_a.append(data)

    @property
    def text(self) -> str:
        return html.unescape("".join(self._p_parts)).strip()

    @property
    def date_hint(self) -> str:
        return html.unescape(self._a_texts[-1]).strip() if self._a_texts else ""


def normalize_oembed_post(d: dict[str, Any], user: str, tid: str) -> dict[str, Any]:
    """Normalisasi respons dari publish.twitter.com/oembed."""
    parser = _OEmbedParagraphParser()
    parser.feed(_s(d.get("html")))
    author_url = _s(d.get("author_url"))
    handle = parse_handle(author_url) or (user if user != "i" else "")
    return {
        "ok": True,
        "source": "oembed",
        "id": tid,
        "url": _s(d.get("url")) or f"https://x.com/{handle or 'i'}/status/{tid}",
        "author": {
            "name": _s(d.get("author_name")),
            "screen_name": handle,
            "followers": None,
        },
        "created_at": parser.date_hint,
        "lang": None,
        "text": parser.text,
        "stats": {
            "likes": None,
            "retweets": None,
            "replies": None,
            "quotes": None,
            "bookmarks": None,
            "views": None,
        },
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


def read_post(ref: str, translate: str | None = None, timeout: int = 20) -> dict[str, Any]:
    """Baca satu postingan X publik dengan tangga fallback 4 lapis:
    1) FxTwitter v1  2) VxTwitter  3) Syndication resmi X  4) oEmbed resmi X.
    """
    user, tid = parse_ref(ref)
    if not tid or not user:
        raise FetchError(
            "INVALID_URL",
            "URL/ID tidak dikenali. Gunakan format https://x.com/<user>/status/<id> atau ID angka.",
        )

    lang_suffix = ""
    if translate:
        t_clean = translate.strip().lower()
        if not LANG_RE.match(t_clean):
            raise FetchError("INVALID_LANG", f"Kode bahasa terjemahan tidak valid: {translate!r} (contoh: id, en, ja).")
        lang_suffix = f"/{t_clean}"

    errors: list[str] = []

    # 1) FxTwitter v1
    try:
        d = fetch_json(f"{FX_V1}/{user}/status/{tid}{lang_suffix}", timeout=timeout)
        if isinstance(d.get("tweet"), dict):
            return normalize_fx_post(d["tweet"], source="fxtwitter")
        errors.append(f"fxtwitter: respons tidak memuat objek tweet (code={d.get('code')})")
    except FetchError as exc:
        if exc.code == "RATE_LIMITED":
            raise
        errors.append(f"fxtwitter: {exc.message}")

    # 2) VxTwitter
    try:
        d = fetch_json(f"{VX_V1}/{user}/status/{tid}", timeout=timeout)
        if d.get("text") is not None or d.get("article") or d.get("mediaURLs"):
            return normalize_vx_post(d)
        errors.append("vxtwitter: respons kosong")
    except FetchError as exc:
        if exc.code == "RATE_LIMITED":
            raise
        errors.append(f"vxtwitter: {exc.message}")

    # 3) Syndication resmi X
    try:
        tok = calc_syndication_token(tid)
        d = fetch_json(f"{SYNDICATION_URL}?id={tid}&token={tok}", timeout=timeout)
        if d.get("__typename") == "TweetTombstone":
            raise FetchError(
                "TOMBSTONE",
                "Postingan tidak bisa dibaca: sudah dihapus, akun privat, atau dibatasi usia.",
            )
        if d.get("text") or d.get("full_text"):
            return normalize_syndication_post(d, tid)
        errors.append("syndication: respons tidak memuat teks")
    except FetchError as exc:
        if exc.code in {"RATE_LIMITED", "TOMBSTONE"}:
            raise
        errors.append(f"syndication: {exc.message}")

    # 4) oEmbed resmi X
    try:
        canonical = urllib.parse.quote(f"https://x.com/{user}/status/{tid}", safe="")
        d = fetch_json(f"{OEMBED_URL}?url={canonical}&omit_script=true", timeout=timeout)
        if d.get("html"):
            return normalize_oembed_post(d, user, tid)
        errors.append("oembed: respons tidak memuat HTML")
    except FetchError as exc:
        if exc.code == "RATE_LIMITED":
            raise
        errors.append(f"oembed: {exc.message}")

    raise FetchError(
        "ALL_SOURCES_FAILED",
        "Semua jalur publik gagal membaca postingan (mungkin terhapus, akun privat, atau dibatasi usia).",
        details=errors,
    )


def _merge_thread_items(existing: list[dict[str, Any]], incoming: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Gabungkan item thread secara unik sambil menjaga urutan kronologis."""
    by_id: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for item in existing + incoming:
        pid = str(item.get("id") or "")
        if not pid:
            continue
        if pid not in by_id:
            order.append(pid)
        by_id[pid] = item
    return [by_id[pid] for pid in order]


def read_thread(
    ref: str,
    max_posts: int = 100,
    max_hops: int = 8,
    timeout: int = 20,
) -> dict[str, Any]:
    """Baca thread utuh dari satu URL/ID.

    Jalur utama: FxTwitter v2 `/2/thread/<id>` dengan auto-chaining ke tweet terakhir
    (sehingga thread >31 tweet seperti thread 41 tweet @naval tetap terangkai penuh dalam 2 request).
    Fallback: telusuri ke atas lewat VxTwitter (`replyingToID`) lalu Syndication jika v2 gagal.
    """
    user, tid = parse_ref(ref)
    if not tid or not user:
        raise FetchError(
            "INVALID_URL",
            "URL/ID tidak dikenali. Gunakan format https://x.com/<user>/status/<id> atau ID angka.",
        )

    errors: list[str] = []

    # 1) Jalur utama: FxTwitter v2 /2/thread/<id> + auto-chaining
    try:
        posts: list[dict[str, Any]] = []
        queried_ids: set[str] = set()
        cur_id = tid
        hops = 0

        while cur_id and cur_id not in queried_ids and hops < max_hops and len(posts) < max_posts:
            queried_ids.add(cur_id)
            hops += 1
            d = fetch_json(f"{FX_V2}/thread/{cur_id}", timeout=timeout)
            raw_list = _l(d.get("thread"))
            if not raw_list and isinstance(d.get("status"), dict):
                raw_list = [d["status"]]
            if not raw_list:
                break

            normalized = [normalize_fx_post(s, source="fxtwitter_v2") for s in raw_list if isinstance(s, dict)]
            prev_len = len(posts)
            posts = _merge_thread_items(posts, normalized)
            if len(posts) >= max_posts:
                posts = posts[:max_posts]
                break

            if not posts:
                break
            tail_id = posts[-1]["id"]
            if (
                not BARE_ID_RE.match(_s(tail_id))
                or tail_id in queried_ids
                or (hops > 1 and len(posts) == prev_len)
            ):
                break
            cur_id = tail_id

        if posts:
            root = posts[0]
            return {
                "ok": True,
                "source": "fxtwitter_v2",
                "hops": hops,
                "complete_hint": len(posts) < max_posts,
                "author": root["author"],
                "root_id": root["id"],
                "root_url": root["url"],
                "count": len(posts),
                "posts": posts,
            }
        errors.append("fxtwitter_v2: thread kosong")
    except FetchError as exc:
        if exc.code == "RATE_LIMITED":
            raise
        errors.append(f"fxtwitter_v2: {exc.message}")

    # 2) Fallback: telusuri ke atas lewat VxTwitter (replyingToID)
    try:
        chain: list[dict[str, Any]] = []
        seen: set[str] = set()
        cur_id = tid
        while cur_id and cur_id not in seen and len(chain) < max_posts:
            seen.add(cur_id)
            d = fetch_json(f"{VX_V1}/i/status/{cur_id}", timeout=timeout)
            if d.get("text") is None and not d.get("article"):
                break
            post = normalize_vx_post(d)
            chain.insert(0, post)
            parent_id = post.get("replying_to_status")
            if not parent_id or not BARE_ID_RE.match(_s(parent_id)):
                break
            cur_id = parent_id
        if chain:
            root = chain[0]
            return {
                "ok": True,
                "source": "vxtwitter_upward_fallback",
                "hops": len(chain),
                "complete_hint": False,
                "note": "Jalur cadangan VxTwitter hanya menelusuri ke atas sampai akar (balasan di bawah URL awal mungkin belum tercakup).",
                "author": root["author"],
                "root_id": root["id"],
                "root_url": root["url"],
                "count": len(chain),
                "posts": chain,
            }
        errors.append("vxtwitter_fallback: tidak ada postingan yang terbaca")
    except FetchError as exc:
        if exc.code == "RATE_LIMITED":
            raise
        errors.append(f"vxtwitter_fallback: {exc.message}")

    raise FetchError(
        "ALL_SOURCES_FAILED",
        "Gagal merangkai thread dari semua jalur publik.",
        details=errors,
    )


def read_replies(
    ref: str,
    count: int = 20,
    cursor: str | None = None,
    timeout: int = 20,
) -> dict[str, Any]:
    """Baca postingan akar + balasan/komentar publik lewat FxTwitter v2 `/2/conversation/<id>`."""
    _, tid = parse_ref(ref)
    if not tid:
        raise FetchError(
            "INVALID_URL",
            "URL/ID tidak dikenali. Gunakan format https://x.com/<user>/status/<id> atau ID angka.",
        )

    if cursor is not None and _sanitize_cursor(cursor) is None:
        raise FetchError("INVALID_CURSOR", "Cursor tidak valid: hanya [A-Za-z0-9_-=+/%.:] maks 512 karakter.")
    url = f"{FX_V2}/conversation/{tid}"
    if cursor:
        url += "?" + urllib.parse.urlencode({"cursor": cursor})

    d = fetch_json(url, timeout=timeout)
    status = d.get("status")
    root = normalize_fx_post(status, source="fxtwitter_v2") if isinstance(status, dict) else None
    thread_items = [
        normalize_fx_post(s, source="fxtwitter_v2")
        for s in _l(d.get("thread"))
        if isinstance(s, dict)
    ]
    raw_replies = [
        normalize_fx_post(s, source="fxtwitter_v2")
        for s in _l(d.get("replies"))
        if isinstance(s, dict)
    ]
    limited_replies = raw_replies[: max(0, count)]
    cur_obj = d.get("cursor") if isinstance(d.get("cursor"), dict) else {}
    return {
        "ok": True,
        "source": "fxtwitter_v2",
        "root": root,
        "thread": thread_items,
        "replies": limited_replies,
        "total_in_page": len(raw_replies),
        "next_cursor": _sanitize_cursor(cur_obj.get("bottom")),
    }


def read_user(handle_or_url: str, timeout: int = 20) -> dict[str, Any]:
    """Baca info profil publik lewat FxTwitter v2 `/2/profile/<handle>`."""
    handle = parse_handle(handle_or_url)
    if not handle:
        raise FetchError("INVALID_HANDLE", f"Handle X tidak valid: {handle_or_url!r}")

    errors: list[str] = []
    for label, url in (
        ("fxtwitter_v2", f"{FX_V2}/profile/{handle}"),
        ("fxtwitter_v1", f"{FX_V1}/{handle}"),
    ):
        try:
            d = fetch_json(url, timeout=timeout)
            u = d.get("user")
            if isinstance(u, dict) and _s(u.get("screen_name")):
                return {
                    "ok": True,
                    "source": label,
                    "user": {
                        "id": _id_str(u.get("id")),
                        "name": _s(u.get("name")),
                        "screen_name": _s(u.get("screen_name")) or handle,
                        "url": _s(u.get("url")) or f"https://x.com/{_s(u.get('screen_name')) or handle}",
                        "description": _s(u.get("description")).strip(),
                        "location": _s(u.get("location")),
                        "followers": u.get("followers"),
                        "following": u.get("following"),
                        "tweets": u.get("tweets") if u.get("tweets") is not None else u.get("statuses"),
                        "likes": u.get("likes"),
                        "joined": _s(u.get("joined")),
                        "website": _s(_d(u.get("website")).get("url")) or _s(u.get("website")),
                    },
                }
            errors.append(f"{label}: profil tidak ditemukan")
        except FetchError as exc:
            if exc.code == "RATE_LIMITED":
                raise
            errors.append(f"{label}: {exc.message}")

    raise FetchError(
        "USER_NOT_FOUND",
        f"Profil @{handle} tidak tersedia lewat endpoint publik saat ini (sebagian akun dibatasi/404 di mirror FxTwitter).",
        details=errors,
    )


def read_batch(
    refs: list[str],
    translate: str | None = None,
    delay: float = 0.25,
    timeout: int = 20,
) -> dict[str, Any]:
    """Baca beberapa URL/ID berurutan dengan jeda sopan; berhenti seketika bila kena HTTP 429."""
    results: list[dict[str, Any]] = []
    rate_limited = False
    for idx, raw_ref in enumerate(refs):
        cleaned = raw_ref.strip()
        if not cleaned or cleaned.startswith("#"):
            continue
        if idx > 0 and delay > 0:
            time.sleep(delay)
        try:
            item = read_post(cleaned, translate=translate, timeout=timeout)
            results.append(item)
        except FetchError as exc:
            err_dict = exc.to_dict()
            err_dict["input"] = cleaned
            results.append(err_dict)
            if exc.code == "RATE_LIMITED":
                rate_limited = True
                break
    return {
        "ok": not rate_limited and any(r.get("ok") for r in results),
        "rate_limited": rate_limited,
        "count": len(results),
        "results": results,
    }


def _fmt_stats(stats: dict[str, Any]) -> str:
    parts: list[str] = []
    labels = [
        ("likes", "Like"),
        ("retweets", "RT"),
        ("replies", "Balasan"),
        ("quotes", "Kutip"),
        ("bookmarks", "Simpan"),
        ("views", "Tayangan"),
    ]
    for key, label in labels:
        val = stats.get(key)
        if val is not None:
            parts.append(f"{label} {val}")
    return " • ".join(parts)


def format_post_text(post: dict[str, Any]) -> str:
    """Format postingan ke teks rapi berbahasa Indonesia."""
    a = post.get("author") or {}
    lines = [
        f"Penulis : {a.get('name') or '-'} (@{a.get('screen_name') or '?'})",
        f"Tanggal : {post.get('created_at') or '-'}",
        f"URL     : {post.get('url') or '-'}",
        f"Sumber  : {post.get('source') or '-'}",
    ]
    stats_line = _fmt_stats(post.get("stats") or {})
    if stats_line:
        lines.append(stats_line)

    if post.get("text"):
        lines.append(f"\n{post['text']}")

    tr = post.get("translation")
    if isinstance(tr, dict) and tr.get("text"):
        lines.append(f"\n[Terjemahan -> {tr.get('target_lang') or '?'}]:\n{tr['text']}")

    art = post.get("article")
    if isinstance(art, dict):
        title = art.get("title") or "Artikel X"
        lines.append(f"\n[Artikel X: {title}]")
        if art.get("body"):
            lines.append(art["body"])

    poll = post.get("poll")
    if isinstance(poll, dict):
        lines.append("\n[Polling]")
        for ch in _l(poll.get("choices")):
            pct = f" ({ch['percentage']}%)" if ch.get("percentage") is not None else ""
            votes = f" — {ch['votes']} suara" if ch.get("votes") is not None else ""
            lines.append(f"- {ch['label']}{pct}{votes}")
        if poll.get("total_votes") is not None:
            lines.append(f"Total suara: {poll['total_votes']}")

    cn = post.get("community_note")
    if cn:
        lines.append(f"\n[Catatan Komunitas]: {cn}")

    q = post.get("quote")
    if isinstance(q, dict):
        lines.append(f"\n[Mengutip @{q.get('author_handle', '?')}]: {q.get('text', '')}")
        if q.get("url"):
            lines.append(f"URL kutipan: {q['url']}")

    for m in _l(post.get("media")):
        alt = f" (alt: {m['alt']})" if m.get("alt") else ""
        lines.append(f"[Media {m.get('type', 'media')}]: {m.get('url')}{alt}")

    if post.get("possibly_truncated"):
        lines.append(
            f"\n[Peringatan]: {post.get('truncation_reason') or 'Teks mungkin terpotong di mirror publik.'}"
        )

    return "\n".join(lines)


def format_post_markdown(post: dict[str, Any]) -> str:
    """Format postingan ke Markdown siap simpan (catatan/Obsidian/dokumentasi)."""
    a = post.get("author") or {}
    name = a.get("name") or a.get("screen_name") or "X"
    handle = a.get("screen_name") or "?"
    lines = [
        f"## {name} (@{handle})",
        "",
        f"- **URL:** {post.get('url') or '-'}",
        f"- **Tanggal:** {post.get('created_at') or '-'}",
        f"- **Sumber:** `{post.get('source') or '-'}`",
    ]
    stats_line = _fmt_stats(post.get("stats") or {})
    if stats_line:
        lines.append(f"- **Statistik:** {stats_line}")

    if post.get("text"):
        lines.extend(["", post["text"]])

    tr = post.get("translation")
    if isinstance(tr, dict) and tr.get("text"):
        lines.extend(["", f"### Terjemahan ({tr.get('target_lang') or '?'})", "", tr["text"]])

    art = post.get("article")
    if isinstance(art, dict):
        lines.extend(["", f"### Artikel X: {art.get('title') or 'Tanpa Judul'}", "", art.get("body") or ""])

    poll = post.get("poll")
    if isinstance(poll, dict):
        lines.extend(["", "### Polling", ""])
        for ch in _l(poll.get("choices")):
            pct = f" ({ch['percentage']}%)" if ch.get("percentage") is not None else ""
            lines.append(f"- {ch['label']}{pct}")

    cn = post.get("community_note")
    if cn:
        lines.extend(["", f"> **Catatan Komunitas:** {cn}"])

    q = post.get("quote")
    if isinstance(q, dict):
        q_lines = "\n".join(f"> {ln}" for ln in (q.get("text") or "").splitlines())
        lines.extend(["", f"> **Mengutip @{q.get('author_handle', '?')}:**", q_lines])

    media = _l(post.get("media"))
    if media:
        lines.extend(["", "### Media", ""])
        for m in media:
            alt = m.get("alt") or m.get("type", "media")
            if m.get("type") == "photo":
                lines.append(f"![{alt}]({m['url']})")
            else:
                lines.append(f"- [{m.get('type', 'media')}]({m['url']})")

    if post.get("possibly_truncated"):
        lines.extend(["", f"> **Peringatan:** {post.get('truncation_reason')}"])

    return "\n".join(lines)


def format_thread_text(thread_data: dict[str, Any]) -> str:
    """Format thread lengkap ke teks rapi."""
    a = thread_data.get("author") or {}
    posts = _l(thread_data.get("posts"))
    lines = [
        f"THREAD oleh {a.get('name') or '-'} (@{a.get('screen_name') or '?'}) — {len(posts)} postingan",
        f"Akar   : {thread_data.get('root_url') or '-'}",
        f"Sumber : {thread_data.get('source') or '-'} ({thread_data.get('hops', 1)} request)",
    ]
    if thread_data.get("note"):
        lines.append(f"Catatan: {thread_data['note']}")
    lines.append("=" * 60)
    for idx, p in enumerate(posts, 1):
        lines.append(f"\n[{idx}] {p.get('text') or '(tanpa teks)'}")
        art = p.get("article")
        if isinstance(art, dict):
            lines.append(f"    [Artikel X: {art.get('title') or ''}]")
            if art.get("body"):
                lines.append(art["body"])
        q = p.get("quote")
        if isinstance(q, dict):
            lines.append(f"    [Mengutip @{q.get('author_handle', '?')}]: {q.get('text', '')}")
        for m in _l(p.get("media")):
            lines.append(f"    [Media {m.get('type', 'media')}]: {m.get('url')}")
        if p.get("possibly_truncated"):
            lines.append(f"    [Peringatan]: {p.get('truncation_reason')}")
    return "\n".join(lines)


def format_thread_markdown(thread_data: dict[str, Any]) -> str:
    """Format thread lengkap ke Markdown."""
    a = thread_data.get("author") or {}
    posts = _l(thread_data.get("posts"))
    lines = [
        f"# Thread oleh {a.get('name') or '-'} (@{a.get('screen_name') or '?'})",
        "",
        f"- **Akar:** {thread_data.get('root_url') or '-'}",
        f"- **Jumlah postingan:** {len(posts)}",
        f"- **Sumber:** `{thread_data.get('source') or '-'}`",
    ]
    if thread_data.get("note"):
        lines.append(f"- **Catatan:** {thread_data['note']}")
    for idx, p in enumerate(posts, 1):
        lines.extend(["", f"### {idx}.", "", p.get("text") or "*(tanpa teks)*"])
        q = p.get("quote")
        if isinstance(q, dict):
            lines.append(f"\n> **Mengutip @{q.get('author_handle', '?')}:** {q.get('text', '')}")
        for m in _l(p.get("media")):
            lines.append(f"\n- [{m.get('type', 'media')}]({m['url']})")
    return "\n".join(lines)


def format_replies_text(conv: dict[str, Any]) -> str:
    """Format hasil percakapan + balasan ke teks rapi."""
    lines: list[str] = []
    if conv.get("root"):
        lines.append("=== POSTINGAN AKAR ===")
        lines.append(format_post_text(conv["root"]))
    replies = _l(conv.get("replies"))
    lines.append(f"\n=== BALASAN ({len(replies)} ditampilkan dari {conv.get('total_in_page', len(replies))} di halaman ini) ===")
    for idx, r in enumerate(replies, 1):
        a = r.get("author") or {}
        st = _fmt_stats(r.get("stats") or {})
        meta = f" [{st}]" if st else ""
        lines.append(f"\n[{idx}] @{a.get('screen_name') or '?'} ({r.get('created_at') or '-'}){meta}")
        lines.append(f"    {r.get('text') or '(tanpa teks)'}")
    safe_cursor = _sanitize_cursor(conv.get("next_cursor"))
    if safe_cursor:
        lines.append(f"\n(Masih ada balasan berikutnya — pakai: --cursor '{safe_cursor}')")
    return "\n".join(lines)


def format_user_text(data: dict[str, Any]) -> str:
    """Format profil user ke teks rapi."""
    u = data.get("user") or {}
    lines = [
        f"Nama      : {u.get('name') or '-'} (@{u.get('screen_name') or '?'})",
        f"URL       : {u.get('url') or '-'}",
        f"Pengikut  : {u.get('followers')} • Mengikuti: {u.get('following')} • Postingan: {u.get('tweets')}",
    ]
    if u.get("location"):
        lines.append(f"Lokasi    : {u['location']}")
    if u.get("website"):
        lines.append(f"Situs     : {u['website']}")
    if u.get("joined"):
        lines.append(f"Bergabung : {u['joined']}")
    if u.get("description"):
        lines.append(f"\nBio:\n{u['description']}")
    return "\n".join(lines)
