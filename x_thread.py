#!/usr/bin/env python3
"""Baca THREAD X (Twitter) publik dari satu URL — tanpa login/API key.
Cara kerja (kode sendiri, endpoint publik):
1. Ambil postingan via endpoint embed resmi X (cdn.syndication.twimg.com/tweet-result).
2. Telusuri ke ATAS: ikuti in_reply_to sampai akar thread.
3. Telusuri ke BAWAH: ambil HTML halaman publik postingan terakhir (terbuka tanpa login),
   kumpulkan kandidat ID status di dalamnya, lalu verifikasi satu-satu via syndication —
   hanya balasan-diri penulis yang parent-nya = postingan terakhir yang dirangkai.
Pakai: python3 x_thread.py <url-x>
"""
import json, re, sys, urllib.request

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"}
_cache = {}

def fetch_json(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8", "replace"))

def fetch_text(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read().decode("utf-8", "replace")

def get_post(tid):
    if tid in _cache:
        return _cache[tid]
    d = fetch_json(f"https://cdn.syndication.twimg.com/tweet-result?id={tid}&token=x")
    if d.get("__typename") == "TweetTombstone":
        _cache[tid] = None
        return None
    u = d.get("user", {})
    p = {
        "id": d.get("id_str", tid),
        "text": d.get("text", ""),
        "author": u.get("screen_name", "?"),
        "author_id": u.get("id_str", ""),
        "name": u.get("name", ""),
        "parent": d.get("in_reply_to_status_id_str"),
        "created": d.get("created_at", ""),
        "likes": d.get("favorite_count", 0),
    }
    _cache[tid] = p
    return p

def page_candidates(user, tid):
    try:
        html = fetch_text(f"https://x.com/{user}/status/{tid}")
    except Exception:
        return []
    ids = re.findall(r"status/(\d{5,})", html)
    seen, out = set(), []
    for i in ids:
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out

def main():
    m = re.search(r"(?:x\.com|twitter\.com)/([^/]+)/status/(\d+)", sys.argv[1])
    if not m:
        print("URL tidak dikenali. Format: https://x.com/<user>/status/<id>")
        return
    start = get_post(m.group(2))
    if not start:
        print("Postingan tidak bisa dibaca (dihapus / privat / dibatasi usia).")
        return
    author_id = start["author_id"]
    # Ke atas: sampai akar
    chain = [start]
    cur = start
    while cur.get("parent") and len(chain) < 100:
        parent = get_post(cur["parent"])
        if not parent:
            break
        chain.insert(0, parent)
        cur = parent
    # Ke bawah: rangkai balasan-diri penulis
    tail = chain[-1]
    seen_ids = {p["id"] for p in chain}
    for _ in range(100):
        cands = sorted((c for c in page_candidates(tail["author"], tail["id"]) if c not in seen_ids), key=int)
        nxt = None
        for c in cands:
            if int(c) < int(tail["id"]):
                continue
            p = get_post(c)
            if p and p["parent"] == tail["id"] and p["author_id"] == author_id:
                nxt = p
                break
        if not nxt:
            break
        chain.append(nxt)
        seen_ids.add(nxt["id"])
        tail = nxt
    root = chain[0]
    print(f"THREAD oleh {root['name']} (@{root['author']}) — {len(chain)} postingan")
    print(f"Akar: https://x.com/{root['author']}/status/{root['id']} • {root['created']}")
    print("=" * 60)
    for i, p in enumerate(chain, 1):
        print(f"\n[{i}] {p['text']}")

if __name__ == "__main__":
    main()
