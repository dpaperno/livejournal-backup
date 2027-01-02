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
# Flickr blocks clients that hurry, and then answers 403 for every picture.
SLOW_HOSTS = ("flickr.com", "staticflickr.com")
SLOW_GAP, SLOWEST_GAP = 5, 60        # seconds between pictures; doubled after each refusal
SLOW_WAITS = [3600, 3 * 3600, 6 * 3600, 12 * 3600]  # when refused; one request after each, then give up


def image_urls(html):
    for m in IMG.finditer(html or ""):
        u = (m.group(1) or m.group(2) or m.group(3) or "").strip().replace("&amp;", "&")
        if u.startswith("//"):
            u = "http:" + u
        if re.match(r"https?://", u, re.I):
            yield u


def is_slow(url):
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in SLOW_HOSTS)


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


def slowly(urls, get, record):
    """One picture at a time. When the site refuses, wait for hours rather than keep asking."""
    queue, gap, waited, row = collections.deque(urls), SLOW_GAP, 0, 0
    second_try, saved, last = set(), 0, time.time()
    while queue:
        time.sleep(gap)
        url = queue.popleft()
        rec = get(url)
        record(url, rec)
        if rec.get("file") or rec.get("permanent"):
            saved += "file" in rec
            waited = row = 0
        else:
            row += 1
            if url not in second_try:  # perhaps not this picture's fault: once more, at the end
                second_try.add(url); queue.append(url)
            # one odd failure is no block, but 429 is, and so is any failure right after a wait
            if row >= 3 or waited or rec["error"] == "HTTP 429":
                if waited == len(SLOW_WAITS):
                    print("Flickr still refuses (%s). Stopped; run images.py again in a day or two." % rec["error"], flush=True)
                    return
                wait, gap = SLOW_WAITS[waited], min(SLOWEST_GAP, gap * 2)
                waited += 1; row = 0
                print("%s  Flickr refuses (%s). Next try in %d h, then %d s between pictures"
                      % (time.strftime("%d.%m %H:%M"), rec["error"], wait // 3600, gap), flush=True)
                time.sleep(wait)
        if time.time() - last > 300:
            last = time.time()
            print("%s  Flickr: %d saved, %d to go, about %.1f h" % (time.strftime("%d.%m %H:%M"), saved, len(queue),
                  len(queue) * (gap + 1) / 3600), flush=True)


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
    todo.sort(key=lambda u: hourly.is_livejournal(urllib.parse.urlsplit(u).hostname))  # slow ones last, so they hold up nothing
    print("%d pictures in entries, %d still to try" % (len(urls), len(todo)), flush=True)
    quick, slow = [u for u in todo if not is_slow(u)], [u for u in todo if is_slow(u)]
    lock = threading.Lock()
    slots = collections.defaultdict(lambda: threading.Semaphore(PER_HOST))
    slots["livejournal"] = threading.Semaphore(1)  # its rules for bots: nothing in parallel
    down = collections.Counter()  # connection failures in a row, per host

    def save_index():
        with open(index_path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(index, f, ensure_ascii=False, indent=0)
        for attempt in range(10):
            try:
                return os.replace(index_path + ".tmp", index_path)
            except PermissionError:  # Windows: another program is reading it
                time.sleep(1)

    def one(url):
        host = re.sub(r"^lh\d\.", "", urllib.parse.urlsplit(url).netloc)
        if hourly.is_livejournal(urllib.parse.urlsplit(url).hostname):
            host = "livejournal"
        with lock:
            slot = slots[host]
        with slot:
            if down[host] >= 8 and not is_slow(url):
                return url, {"error": "host not answering"}
            b, ext, reason, permanent = fetch(url)
            with lock:
                if reason == "HTTP 429":  # told to slow down: leave the rest for another run
                    down[host] = 8
                elif down[host] < 8:
                    down[host] = 0 if b or permanent or reason.startswith("HTTP") else down[host] + 1
            if not b:
                if is_slow(url) and reason == "HTTP 403":
                    permanent = False  # blocked, not gone
                return url, {"error": reason, "permanent": permanent}
            name = hashlib.sha1(url.encode()).hexdigest()[:16] + "." + ext
            with open(os.path.join(photos, name), "wb") as f:
                f.write(b)
            return url, {"file": name, "bytes": len(b)}

    last = time.time()
    try:
        with cf.ThreadPoolExecutor(8) as ex:
            for n, f in enumerate(cf.as_completed([ex.submit(one, u) for u in quick]), 1):
                url, rec = f.result(); index[url] = rec
                if n % 100 == 0 or time.time() - last > 20:
                    last = time.time(); save_index()
                    print("%d/%d tried, %d saved in total" % (n, len(quick), sum("file" in v for v in index.values())), flush=True)
        save_index()
        if slow:
            print("%d pictures on Flickr, one every %d seconds. Safe to stop and rerun." % (len(slow), SLOW_GAP), flush=True)
            saved_at = time.time()

            def record(url, rec):
                nonlocal saved_at
                index[url] = rec
                if time.time() - saved_at > 60 or "file" not in rec:
                    saved_at = time.time(); save_index()

            slowly(slow, lambda u: one(u)[1], record)
    finally:
        save_index()
    per = collections.defaultdict(collections.Counter)
    for u in urls:
        r = index.get(u, {}); per[re.sub(r"^lh\d\.", "", urllib.parse.urlsplit(u).netloc)][r.get("error", "saved" if r else "not tried yet")] += 1
    for host, c in sorted(per.items(), key=lambda kv: -sum(kv[1].values())):
        print("%-32s %s" % (host, dict(c)))
    print("Saved %d of %d pictures, %.0f MB" % (sum("file" in index.get(u, {}) for u in urls), len(urls),
          sum(index.get(u, {}).get("bytes", 0) for u in urls) / 1e6))


if __name__ == "__main__":
    hourly.install()  # some pictures are on LiveJournal itself
    hourly.GAP = 10
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    for db in glob.glob(os.path.join(HERE, "backup", "*", "journal.db")):
        run(os.path.dirname(db))
