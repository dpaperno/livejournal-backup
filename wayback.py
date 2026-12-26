"""Look for pictures that images.py could not save in the Internet Archive's Wayback Machine.

Run:  python wayback.py     after images.py; safe to stop and rerun

This sends the addresses of the missing pictures, and nothing else, to archive.org.
It is slow on purpose: the archive refuses clients that hurry.
"""
import collections, glob, hashlib, json, os, sys, time
import urllib.error, urllib.parse, urllib.request
from images import HERE, kind

PAUSE = 2
BUSY_WAITS = [15, 60, 180]
ALBUM = 5  # this many missing from one folder: list the folder instead of asking one by one


class Busy(Exception):
    pass


def get(url, timeout=60):
    """Return the bytes, or None if the archive does not have it."""
    for wait in BUSY_WAITS + [None]:
        time.sleep(PAUSE)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "journal-picture-recovery"}), timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504):
                return None
        except OSError:
            pass
        if wait is None:
            raise Busy
        time.sleep(wait)


def key(url):
    """The same picture may be archived under http, https, www or :80."""
    p = urllib.parse.urlsplit(url)
    return (p.hostname or "").removeprefix("www.") + "/" + p.path.lstrip("/") + ("?" + p.query if p.query else "")


def copy_url(stamp, url):
    return "https://web.archive.org/web/%sid_/%s" % (stamp, urllib.parse.quote(url, safe="%/:=&?~#+!$,;'@()*[]"))


def run(journal_dir):
    photos = os.path.join(journal_dir, "photos")
    path = os.path.join(photos, "index.json")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        index = json.load(f)
    missing = [u for u, r in index.items() if not r.get("file") and not r.get("wayback")]
    folders = collections.defaultdict(list)
    for u in missing:
        folders[key(u).split("?")[0].rsplit("/", 1)[0]].append(u)
    print("%d pictures to look for" % len(missing), flush=True)
    found = busy = 0

    def save():
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(index, f, ensure_ascii=False, indent=0)
        os.replace(path + ".tmp", path)

    def take(url, address):
        nonlocal found
        b = get(address)
        if b and kind(b):
            name = hashlib.sha1(url.encode()).hexdigest()[:16] + "." + kind(b)
            with open(os.path.join(photos, name), "wb") as f:
                f.write(b)
            index[url] = {"file": name, "bytes": len(b), "source": "wayback"}
            found += 1
        else:
            index[url]["wayback"] = "none"

    try:
        for n, (folder, urls) in enumerate(sorted(folders.items(), key=lambda kv: -len(kv[1])), 1):
            try:
                if len(urls) >= ALBUM:
                    q = urllib.parse.urlencode({"url": folder + "/", "matchType": "prefix", "output": "json",
                                                "fl": "timestamp,original", "filter": "statuscode:200"})
                    raw = get("https://web.archive.org/cdx/search/cdx?" + q, 90)
                    if raw is None:
                        raise Busy
                    have = {key(o): (t, o) for t, o in json.loads(raw or b"[]")[1:]}
                    print("%s: %d missing, archive lists %d files" % (folder, len(urls), len(have)), flush=True)
                    for u in urls:
                        if key(u) in have:
                            take(u, copy_url(*have[key(u)]))
                        else:
                            index[u]["wayback"] = "none"
                else:
                    for u in urls:
                        take(u, copy_url("2010", u))
            except (Busy, ValueError):
                busy += len(urls)
                print("%s: archive busy, left for the next run" % folder, flush=True)
            save()
            if n % 25 == 0:
                print("%d/%d folders, %d recovered" % (n, len(folders), found), flush=True)
    finally:
        save()
    print("Recovered %d of %d; %d not checked because the archive was busy" % (found, len(missing), busy))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    for db in glob.glob(os.path.join(HERE, "backup", "*", "journal.db")):
        run(os.path.dirname(db))
