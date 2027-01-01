"""Back up a LiveJournal with ljdump over an unreliable connection.

Run:  python backup.py            entries, comments, userpics, HTML pages
      python backup.py --wait     same, but waits until LiveJournal answers, then starts

Pictures embedded in entries: run images.py. Shareable version: run publish.py.

ljdump itself is unmodified. This launcher adds retries and timeouts, keeps going
until nothing new arrives, and stops (without saving progress past the gap) if the
connection stays down, so a rerun fetches whatever was missed.
The password is only asked for, never written to disk.
"""
import argparse, http.client, io, os, pickle, shutil, socket, sys, time, types, warnings
import re, sqlite3, urllib.error, urllib.request, urllib.response, xmlrpc.client
from getpass import getpass

warnings.filterwarnings("ignore", category=SyntaxWarning)
warnings.filterwarnings("ignore", category=DeprecationWarning)

HERE = os.path.dirname(os.path.abspath(__file__))
LJDUMP = os.path.join(HERE, "ljdump-1.8.1", "ljdump-1.8.1")
sys.path.insert(0, LJDUMP)
import hourly, ljdump
from ljdumpsqlite import get_sync_status_or_defaults, insert_or_update_event

WAITS = [10, 30, 60, 300, 600]       # seconds between tries of one request
OUTAGE_WAITS = [3600, 3 * 3600, 6 * 3600, 24 * 3600]  # --wait: then every 24 hours. A dropped
                                     # connection can also be a block, which retries might prolong
PROGRESS = 20                        # answered requests after which OUTAGE_WAITS starts over
LIMIT_WAIT = 600                     # between tries while LiveJournal is rate-limiting
LIMIT_TRIES = 18                     # give up after about 3 hours of that
TIMEOUT = 20
PAUSE = 10                           # before each request; hourly.py enforces the limit of 1000 per hour
IMAGE_PAUSE = 1
BLOCKED = ("LiveJournal is blocking this connection (HTTP 403).\n"
           "Do not keep retrying. Open livejournal.com in a browser at most once a day, and run this\n"
           "again only once it opens normally, or write to the address on LiveJournal's error page")
BATCH = 1000                         # above the 500 entries LJ lists per run
skipped = []
partial = {}         # entries fetched in the unfinished batch, by id
answered = [0]       # requests LiveJournal has answered
partial_file = None  # same, on disk, so a stopped run need not fetch them again


class GaveUp(BaseException):
    """Not an Exception, so ljdump cannot swallow it and record a gap as done."""


class LoginRefused(GaveUp):
    pass


class Blocked(GaveUp):
    """LiveJournal said no (HTTP 403). Never retried, not even with --wait."""

    def __init__(self):
        super().__init__(BLOCKED)


def retry(what, fn):
    for wait in WAITS + [None]:
        try:
            time.sleep(PAUSE)
            result = fn()
            answered[0] += 1
            return result
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429:
                raise
            err = e
        except xmlrpc.client.ProtocolError as e:
            if e.errcode < 500 and e.errcode != 429:
                raise Blocked() if e.errcode == 403 else GaveUp("%s: HTTP %s" % (what, e.errcode))
            err = "HTTP %s" % e.errcode
        except (OSError, http.client.HTTPException) as e:
            err = e
        if wait is None:
            raise GaveUp("%s: %s" % (what, err))
        print("  connection problem (%s), retrying in %ss" % (err, wait), flush=True)
        time.sleep(wait)


real_urlopen = urllib.request.urlopen


def urlopen(req, data=None, timeout=None, **kw):
    if timeout is not None:  # embedded images: ljdump handles their failures itself
        time.sleep(IMAGE_PAUSE)
        return real_urlopen(req, data, timeout, **kw)

    def fetch():
        with real_urlopen(req, data, TIMEOUT, **kw) as r:
            return urllib.response.addinfourl(io.BytesIO(r.read()), r.headers, r.url, r.status)

    is_userpic = isinstance(req, str) and data is None
    try:
        return retry("userpic" if is_userpic else "LiveJournal", fetch)
    except urllib.error.HTTPError as e:
        if not is_userpic:
            raise Blocked() if e.code == 403 else GaveUp("LiveJournal refused a request: HTTP %s" % e.code)
        skipped.append("userpic %s (HTTP %s)" % (req, e.code))
        return urllib.response.addinfourl(io.BytesIO(b""), e.headers, req, e.code)


real_request = xmlrpc.client.Transport.request


GROUP = 50           # entries per request; LiveJournal allows up to 100
queue = []           # entry ids LiveJournal has just listed
group_ok = [True]


def request(self, host, handler, body, verbose=False):
    (args,), method = xmlrpc.client.loads(body)
    method = method.rsplit(".", 1)[-1]

    def send(data):
        def call():
            try:
                return real_request(self, host, handler, data, verbose)
            except (OSError, http.client.HTTPException):
                self.close()
                raise
        return within_limit(call)

    if method != "getevents":
        result = send(body)
        if method == "syncitems":
            queue[:] = [int(i["item"][2:]) for i in result[0]["syncitems"] if i["item"][0] == "L"]
        return result
    itemid = int(args["itemid"])
    if itemid not in partial and group_ok[0]:
        ids = [itemid] + [i for i in queue if i not in partial and i != itemid][:GROUP - 1]
        many = {k: v for k, v in args.items() if k != "itemid"}
        many.update(selecttype="multiple", itemids=",".join(map(str, ids)))
        data = xmlrpc.client.dumps((many,), "LJ.XMLRPC.getevents").encode("utf-8", "xmlcharrefreplace")
        try:
            for ev in send(data)[0]["events"]:
                remember(int(ev["itemid"]), ({"events": [ev]},))
        except xmlrpc.client.Fault as f:
            group_ok[0] = False
            print("  fetching entries one at a time (%s)" % f.faultString, flush=True)
    if itemid in partial:
        return partial[itemid]
    for attempt in range(3):
        try:
            result = send(body)
            break
        except xmlrpc.client.Fault as f:
            if attempt == 2:
                skipped.append("entry %d (%s)" % (itemid, f.faultString))
                raise
            time.sleep(WAITS[0])
    remember(itemid, result)
    return result


def within_limit(call):
    limited = 0
    while True:
        try:
            return retry("LiveJournal", call)
        except xmlrpc.client.Fault as f:
            if f.faultCode in (100, 101):
                raise LoginRefused("login refused: %s" % f.faultString)
            if not is_rate_limit(f):
                raise
            limited += 1
            if limited > LIMIT_TRIES:
                raise GaveUp("still rate-limited: %s" % f.faultString)
            print("  %s  LiveJournal's hourly limit reached, trying again in %d min (this is normal, leave it running)"
                  % (time.strftime("%H:%M"), LIMIT_WAIT // 60), flush=True)
            time.sleep(LIMIT_WAIT)


def remember(itemid, result):
    partial[itemid] = result
    if partial_file:
        with open(partial_file, "ab") as out:
            pickle.dump((itemid, result), out)


def is_rate_limit(fault):
    """LJ words its request limit as a *posting* limit, even for reads."""
    text = str(fault.faultString).lower()
    return "limit" in text or "within an hour" in text


def load_partial(journal):
    global partial_file
    partial_file = "%s/partial.pickle" % journal
    partial.clear()
    if os.path.exists(partial_file):
        with open(partial_file, "rb") as f:
            try:
                while True:
                    itemid, result = pickle.load(f)
                    partial[itemid] = result
            except (EOFError, pickle.UnpicklingError):
                pass  # end of file, or a last record cut short


def save_security(journal):
    """ljdump does not keep who may see an entry; publish.py must know."""
    conn = sqlite3.connect("%s/journal.db" % journal)
    conn.execute("CREATE TABLE IF NOT EXISTS entry_security (itemid INTEGER PRIMARY KEY, security TEXT, allowmask INTEGER)")
    for itemid, (r,) in partial.items():
        for ev in r["events"]:
            conn.execute("INSERT OR REPLACE INTO entry_security VALUES (?, ?, ?)",
                         (itemid, str(ev.get("security") or "public"), int(ev.get("allowmask") or 0)))
    conn.commit()
    conn.close()


def clear_partial(journal):
    save_security(journal)
    partial.clear()
    if os.path.exists(partial_file):
        os.remove(partial_file)


def recover_skipped(server, username, password, journal):
    """Fetch entries that ljdump would never go back for: those an earlier run skipped,
    and those saved without their privacy setting."""
    if sync_state(journal) is None:
        return
    save_security(journal)
    path = "%s/skipped.txt" % journal
    lines = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            lines = list(dict.fromkeys(f.read().splitlines()))
    todo = {int(m.group(1)): l for l in lines if (m := re.match(r"entry (\d+) ", l))}
    for (i,) in query(journal, lambda c: c.execute(
            "SELECT itemid FROM entries WHERE itemid NOT IN (SELECT itemid FROM entry_security) ORDER BY itemid").fetchall()):
        todo.setdefault(i, None)
    if not todo:
        return
    queue[:] = list(todo)
    ljdump.getljsession(server, username, password)  # fails early on a bad password
    print("Going back for %d entries skipped earlier or saved without their privacy setting" % len(todo), flush=True)
    proxy = xmlrpc.client.ServerProxy(server + "/interface/xmlrpc")
    conn = sqlite3.connect("%s/journal.db" % journal)
    recovered = set()
    try:
        for itemid in todo:
            try:
                r = proxy.LJ.XMLRPC.getevents(dict(
                    auth_method="clear", username=username, password=password, ver=1,
                    selecttype="one", itemid=str(itemid), usejournal=journal))
            except xmlrpc.client.Fault:
                continue  # genuinely broken: stays listed in skipped.txt
            if r["events"]:
                insert_or_update_event(conn.cursor(), False, r["events"][0])
                conn.commit()
                recovered.add(itemid)
    finally:
        conn.close()
        save_security(journal)
        del skipped[:]
        keep = [l for l in lines if not any(todo.get(i) == l for i in recovered)]
        if keep:
            with open(path, "w", encoding="utf-8") as f:
                f.write("".join(l + "\n" for l in keep))
        elif lines:
            os.remove(path)
        print("Recovered %d of %d" % (len(recovered), len(todo)), flush=True)


def install():
    hourly.install()
    socket.setdefaulttimeout(TIMEOUT)
    urllib.request.urlopen = urlopen
    xmlrpc.client.Transport.request = request
    # ljdump decodes an already-decoded name here, fails, and turns every non-ASCII
    # letter into "_", so Cyrillic userpic names of equal length overwrite each other.
    ljdump.codecs = types.SimpleNamespace(utf_8_decode=lambda s: (s, len(s)))


def query(journal, fn):
    conn = sqlite3.connect("%s/journal.db" % journal)
    try:
        return fn(conn.cursor())
    finally:
        conn.close()


def count(journal, table, where=""):
    return query(journal, lambda c: c.execute("SELECT COUNT(*) FROM %s %s" % (table, where)).fetchone()[0])


def sync_state(journal):
    if not os.path.exists("%s/journal.db" % journal):
        return None
    try:
        s = query(journal, lambda c: get_sync_status_or_defaults(c, "", 0))
    except sqlite3.OperationalError:
        return None
    return s["last_sync"], s["last_max_comment_id"]


def backup(server, username, password, journal, images=False):
    load_partial(journal)
    recover_skipped(server, username, password, journal)
    while True:
        before = sync_state(journal)
        del skipped[:]
        ljdump.ljdump(server, username, password, journal, max_to_fetch=BATCH, make_pages=False)
        if skipped:
            with open("%s/skipped.txt" % journal, "a", encoding="utf-8") as f:
                f.write("".join(s + "\n" for s in skipped))
        clear_partial(journal)
        if sync_state(journal) == before:
            break
        print("--- batch saved, checking for more ---", flush=True)
    while True:
        cached = count(journal, "cached_images", "WHERE cached = 1")
        ljdump.ljdumptohtml(username=username, journal_short_name=journal,
                            verbose=False, cache_images=images)
        if not images or count(journal, "cached_images", "WHERE cached = 1") == cached:
            break
    print("\nBackup complete: %d entries, %d comments" % (count(journal, "entries"), count(journal, "comments")))
    print("Open: %s" % os.path.abspath("%s/index.html" % journal))
    if os.path.exists("%s/skipped.txt" % journal):
        print("Some items could not be fetched, see: %s" % os.path.abspath("%s/skipped.txt" % journal))


def outage_waits():
    yield from OUTAGE_WAITS
    while True:
        yield OUTAGE_WAITS[-1]


def wait_until_up(server, waits):
    """One light request, at growing intervals, until the backup interface answers."""
    while True:
        try:
            with real_urlopen(server + "/interface/flat", b"mode=getchallenge", 25) as r:
                if b"challenge" in r.read():
                    return
            why = "unexpected answer"
        except urllib.error.HTTPError as e:
            if e.code == 403:
                raise Blocked()
            why = "HTTP %d" % e.code
        except (OSError, http.client.HTTPException) as e:
            why = str(e)
        pause = next(waits)
        print("%s  LiveJournal not available (%s), next check in %d h" % (time.strftime("%a %H:%M"), why, pause // 3600), flush=True)
        time.sleep(pause)


def main():
    p = argparse.ArgumentParser(description="Back up a LiveJournal, retrying through dropped connections")
    p.add_argument("--images", action="store_true", help="also save images embedded in entries")
    p.add_argument("--wait", action="store_true", help="wait until LiveJournal answers, and resume by itself after drops")
    args = p.parse_args()
    out = os.path.join(HERE, "backup")
    os.makedirs(out, exist_ok=True)
    os.chdir(out)
    for f in ("stylesheet.css", "user.png"):
        shutil.copyfile(os.path.join(LJDUMP, f), f)
    install()
    username = input("LiveJournal username: ").strip()
    password = getpass("Password (not shown as you type): ")
    journal = input("Journal to back up (Enter for your own): ").strip() or username
    hourly.ask_contact()
    server = "https://www.livejournal.com"
    waits = outage_waits()
    try:
        while True:
            if args.wait:
                wait_until_up(server, waits)
            start = answered[0]
            try:
                backup(server, username, password, journal, args.images)
                break
            except (LoginRefused, Blocked):
                raise
            except GaveUp as e:
                if not args.wait:
                    raise
                if answered[0] - start >= PROGRESS:
                    waits = outage_waits()
                pause = next(waits)
                print("\n%s  Interrupted (%s). Progress is saved; trying to resume in %d h."
                      % (time.strftime("%a %H:%M"), e, pause // 3600), flush=True)
                time.sleep(pause)
    except KeyError as e:
        if e.args != ("ljsession",):
            raise
        sys.exit("\nLiveJournal did not accept the login. Check the username and password.")
    except Blocked as e:
        sys.exit("\nStopped: %s.\nEverything fetched so far is saved." % e)
    except GaveUp as e:
        sys.exit("\nStopped: %s.\nEverything fetched so far is saved. Run this again to continue." % e)
    except KeyboardInterrupt:
        sys.exit("\nStopped. Finished batches are saved. Run this again to continue.")


if __name__ == "__main__":
    main()
