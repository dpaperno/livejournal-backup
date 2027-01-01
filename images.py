"""Save the pictures embedded in backed-up entries. Needs no LiveJournal login.

Run:  python images.py      (safe to stop and rerun; finished pictures are kept)

Pictures go to backup/<journal>/photos/, and photos/index.json records which file
belongs to which address, or why it could not be saved.
"""
import collections, concurrent.futures as cf, glob, hashlib, json, os, re, sqlite3, sys
import threading, time, urllib.error, urllib.parse, urllib.request

import hourly

HERE = os.path.dirname(os.path.abspath(__file__))
IMG = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""", re.I)
PER_HOST, MAX_BYTES = 3, 40_000_000


def image_urls(html):
    for m in IMG.finditer(html or ""):
        u = (m.group(1) or m.group(2) or m.group(3) or "").strip().replace("&amp;", "&")
        if u.startswith("//"):
            u = "http:" + u
        if re.match(r"https?://", u, re.I):
            yield u


def kind(b):
    for magic, ext in ((b"\xff\xd8\xff", "jpg"), (b"\x89PNG", "png"), (b"GIF8", "gif")):
        if b.startswith(magic):
            return ext
    return "webp" if b[:4] == b"RIFF" and b[8:12] == b"WEBP" else None


def candidates(url):
    yield url
    if "foto.mail.ru" in url and re.search(r"/s-\d+\.jpg", url):  # medium size gone: try the full size
        yield re.sub(r"/s-(\d+\.jpg)", r"/i-\1", url)


def fetch(url):
    """Return (bytes, ext, None, False) or (None, None, reason, permanent)."""
    reason, permanent = "", True
    for u in candidates(url):
        try:
            req = urllib.request.Request(urllib.parse.quote(u, safe="%/:=&?~#+!$,;'@()*[]"), headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                b = r.read(MAX_BYTES + 1)
            if len(b) <= MAX_BYTES and kind(b):
                return b, kind(b), None, False
            reason = "not a picture"
        except urllib.error.HTTPError as e:
            reason, permanent = "HTTP %d" % e.code, permanent and e.code in (400, 401, 403, 404, 410)
        except Exception as e:
            reason, permanent = type(e).__name__, False
    return None, None, reason, permanent


def run(journal_dir):
    conn = sqlite3.connect("%s/journal.db" % journal_dir)
    urls = []
    for table, col in (("entries", "event"), ("comments", "body")):
        for (html,) in conn.execute("SELECT %s FROM %s" % (col, table)):
            urls += image_urls(html)
    conn.close()
    urls = list(dict.fromkeys(urls))
    if not urls:
        return
    photos = os.path.join(journal_dir, "photos"); os.makedirs(photos, exist_ok=True)
    index_path = os.path.join(photos, "index.json")
    index = json.load(open(index_path, encoding="utf-8")) if os.path.exists(index_path) else {}
    todo = [u for u in urls if not index.get(u, {}).get("file") and not index.get(u, {}).get("permanent")]
    print("%d pictures in entries, %d still to try" % (len(urls), len(todo)), flush=True)
    lock = threading.Lock()
    slots = collections.defaultdict(lambda: threading.Semaphore(PER_HOST))
    slots["livejournal"] = threading.Semaphore(1)  # its rules for bots: nothing in parallel
    down = collections.Counter()  # connection failures in a row, per host

    def save_index():
        with open(index_path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(index, f, ensure_ascii=False, indent=0)
        os.replace(index_path + ".tmp", index_path)

    def one(url):
        host = re.sub(r"^lh\d\.", "", urllib.parse.urlsplit(url).netloc)
        if hourly.is_livejournal(urllib.parse.urlsplit(url).hostname):
            host = "livejournal"
        with lock:
            slot = slots[host]
        with slot:
            if down[host] >= 8:
                return url, {"error": "host not answering"}
            b, ext, reason, permanent = fetch(url)
            with lock:
                down[host] = 0 if b or permanent or reason.startswith("HTTP") else down[host] + 1
            if not b:
                return url, {"error": reason, "permanent": permanent}
            name = hashlib.sha1(url.encode()).hexdigest()[:16] + "." + ext
            with open(os.path.join(photos, name), "wb") as f:
                f.write(b)
            return url, {"file": name, "bytes": len(b)}

    last = time.time()
    try:
        with cf.ThreadPoolExecutor(8) as ex:
            for n, f in enumerate(cf.as_completed([ex.submit(one, u) for u in todo]), 1):
                url, rec = f.result(); index[url] = rec
                if n % 100 == 0 or time.time() - last > 20:
                    last = time.time(); save_index()
                    print("%d/%d tried, %d saved in total" % (n, len(todo), sum("file" in v for v in index.values())), flush=True)
    finally:
        save_index()
    per = collections.defaultdict(collections.Counter)
    for u in urls:
        r = index.get(u, {}); per[re.sub(r"^lh\d\.", "", urllib.parse.urlsplit(u).netloc)][r.get("error", "saved")] += 1
    for host, c in sorted(per.items(), key=lambda kv: -sum(kv[1].values())):
        print("%-32s %s" % (host, dict(c)))
    print("Saved %d of %d pictures, %.0f MB" % (sum("file" in index[u] for u in urls), len(urls),
          sum(index[u].get("bytes", 0) for u in urls) / 1e6))


if __name__ == "__main__":
    hourly.install()  # a few pictures are on LiveJournal itself
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    for db in glob.glob(os.path.join(HERE, "backup", "*", "journal.db")):
        run(os.path.dirname(db))
