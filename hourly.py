"""Never send LiveJournal more than LIMIT requests in any hour.

Counts at the lowest level, just before a request leaves, so retries, redirects,
userpics and logins all count. The times are kept in a file, so stopping and
restarting a script, or running another one, does not start a new allowance.
"""
import http.client, os, threading, time, urllib.parse

LIMIT = 1000
WINDOW = 3660                        # an hour, plus a minute for clocks and slow connections
HOSTS = ("livejournal.com", "livejournal.net")
FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backup", "requests.log")
lock = threading.Lock()
real_putrequest = http.client.HTTPConnection.putrequest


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
    host = (host or self._tunnel_host or self.host).lower()
    if any(host == h or host.endswith("." + h) for h in HOSTS):
        take_turn()
    return real_putrequest(self, method, url, *args, **kw)


def install():
    http.client.HTTPConnection.putrequest = putrequest
