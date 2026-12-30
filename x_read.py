#!/usr/bin/env python3
"""Baca isi postingan X (Twitter) publik dari URL/ID — tanpa login/API key.
Tangga fallback: api.fxtwitter.com -> api.vxtwitter.com -> cdn.syndication.twimg.com
Pakai: python3 x_read.py <url-x-atau-id>
"""
import json, re, sys, urllib.request

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}

def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8", "replace"))

def parse(arg):
    m = re.search(r"(?:x\.com|twitter\.com)/([^/]+)/status/(\d+)", arg)
    if m:
        return m.group(1), m.group(2)
    if arg.isdigit():
        return "i", arg
    return None, None

def main():
    user, tid = parse(sys.argv[1])
    if not tid:
        print("URL tidak dikenali. Format: https://x.com/<user>/status/<id>")
        return
    # 1) FxTwitter
    try:
        d = fetch(f"https://api.fxtwitter.com/{user}/status/{tid}")
        t = d.get("tweet")
        if t:
            a = t.get("author", {})
            print(f"Penulis : {a.get('name')} (@{a.get('screen_name')})")
            print(f"Tanggal : {t.get('created_at')}")
            print(f"URL     : {t.get('url')}")
            print(f"Like {t.get('likes')} • RT {t.get('retweets')} • Balasan {t.get('replies')}")
            print(f"\n{t.get('text')}")
            art = t.get("article")
            if art:
                print(f"\n[Artikel X: {art.get('title')}]")
                blocks = ((art.get("content") or {}).get("blocks") or [])
                for b in blocks:
                    txt = (b.get("text") or "").strip()
                    if txt:
                        print(txt)
            q = t.get("quote")
            if q:
                print(f"\n[Mengutip @{q['author']['screen_name']}]: {q.get('text')}")
            media = (t.get("media") or {}).get("all") or []
            for m in media:
                print(f"[Media {m.get('type')}]: {m.get('url')}")
            return
    except Exception as e:
        print(f"(fxtwitter gagal: {e})", file=sys.stderr)
    # 2) VxTwitter
    try:
        d = fetch(f"https://api.vxtwitter.com/{user}/status/{tid}")
        if d.get("text"):
            print(f"Penulis : {d.get('user_name')} (@{d.get('user_screen_name')})")
            print(f"Tanggal : {d.get('date')}")
            print(f"URL     : {d.get('tweetURL')}")
            print(f"Like {d.get('likes')} • RT {d.get('retweets')} • Balasan {d.get('replies')}")
            print(f"\n{d.get('text')}")
            for u in d.get("mediaURLs") or []:
                print(f"[Media]: {u}")
            return
    except Exception as e:
        print(f"(vxtwitter gagal: {e})", file=sys.stderr)
    # 3) Syndication resmi (endpoint embed X)
    try:
        d = fetch(f"https://cdn.syndication.twimg.com/tweet-result?id={tid}&token=x")
        if d.get("__typename") == "TweetTombstone":
            print("Postingan tidak bisa dibaca: sudah dihapus / akun privat / dibatasi usia.")
            return
        u = d.get("user", {})
        print(f"Penulis : {u.get('name')} (@{u.get('screen_name')})")
        print(f"Tanggal : {d.get('created_at')}")
        print(f"\n{d.get('text')}")
        return
    except Exception as e:
        print(f"(syndication gagal: {e})", file=sys.stderr)
    print("Semua jalur gagal. Coba lagi nanti atau minta user kirim screenshot/teksnya.")

if __name__ == "__main__":
    main()
