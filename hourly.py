"""Keep to LiveJournal's rules for bots: https://www.livejournal.com/bots/

Every request to LiveJournal names a contact email, as the rules require. The address
goes to LiveJournal only. Requests start at least GAP seconds apart (the rules allow five
a second), and there are never more than LIMIT in any hour.

Counts at the lowest level, just before a request leaves, so retries, redirects,
userpics and logins all count. The times are kept in a file, so stopping and
restarting a script, or running another one, does not start a new allowance.
"""
import http.client, os, re, threading, time, urllib.parse

LIMIT = 1000
WINDOW = 3660                        # an hour, plus a minute for clocks and slow connections
GAP = 1
HOSTS = ("livejournal.com", "livejournal.net")
FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backup", "requests.log")
CONTACT_FILE = os.path.join(os.path.dirname(FILE), "contact.txt")
lock = threading.Lock()
real_putrequest = http.client.HTTPConnection.putrequest
real_putheader = http.client.HTTPConnection.putheader


class NoContact(Exception):
    pass


def contact():
    if os.path.exists(CONTACT_FILE):
        with open(CONTACT_FILE, encoding="ascii") as f:
            return f.read().strip()
    return ""


def ask_contact():
    old = contact()
    print("LiveJournal's rules for bots require a contact email. It is sent to LiveJournal only.")
    while True:
        new = input("Contact email%s: " % (" (Enter for %s)" % old if old else "")).strip() or old
        if new.isascii() and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", new):
            break
        print("That does not look like an email address.")
    os.makedirs(os.path.dirname(CONTACT_FILE), exist_ok=True)
    with open(CONTACT_FILE, "w", encoding="ascii") as f:
        f.write(new + "\n")


def is_livejournal(host):
    host = (host or "").lower()
    return any(host == h or host.endswith("." + h) for h in HOSTS)


def recorded():
    if not os.path.exists(FILE):
        return []
    with open(FILE, encoding="ascii") as f:
        return sorted(float(line) for line in f if line.strip())


def take_turn():
    """Return once another request is allowed, having recorded it."""
    with lock:
        while True:
            now = time.time()
            times = recorded()
            if times and 0 <= now - times[-1] < GAP:
                time.sleep(GAP - (now - times[-1]))
                continue
            recent = [t for t in times if abs(now - t) < WINDOW]
            if len(recent) < LIMIT:
                break
            wait = max(1, min(WINDOW, recent[-LIMIT] + WINDOW - now))
            print("%s  %d requests in the last hour, continuing in %d min (this is normal, leave it running)"
                  % (time.strftime("%H:%M"), len(recent), wait // 60 + 1), flush=True)
            time.sleep(wait)
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
        old = len(times) > 10 * LIMIT  # drop times that no longer matter
        with open(FILE, "w" if old else "a", encoding="ascii") as f:
            f.write("".join("%.3f\n" % t for t in (recent if old else []) + [now]))


def putrequest(self, method, url, *args, **kw):
    host = urllib.parse.urlsplit(url).hostname if "://" in url[:8] else None  # through a proxy
    self.to_livejournal = is_livejournal(host or self._tunnel_host or self.host)
    if self.to_livejournal:
        if not contact():
            raise NoContact("run backup.py first: it asks for the contact email LiveJournal requires")
        take_turn()
    return real_putrequest(self, method, url, *args, **kw)


def putheader(self, name, *values):
    if getattr(self, "to_livejournal", False) and str(name).lower() == "user-agent":
        values = ("livejournal-backup/1.0; %s" % contact(),)
    return real_putheader(self, name, *values)


def install():
    http.client.HTTPConnection.putrequest = putrequest
    http.client.HTTPConnection.putheader = putheader
