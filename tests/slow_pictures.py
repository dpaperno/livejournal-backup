# Runs images.py with a fake Flickr and a fake clock. Sends nothing.
import sys, os, json, sqlite3
sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1]); import images
def check(n, ok, x=''): print('PASS' if ok else 'FAIL', n, x)
JPG = b'\xff\xd8\xff123'; clock = [0.0]; asked = []; waits = []
class Time:
    time = staticmethod(lambda: clock[0]); strftime = staticmethod(lambda f: 'now')
    @staticmethod
    def sleep(s): clock[0] += s; waits.append(s)
images.time = Time
def journal(name, n, old=None):
    d = os.path.join(sys.argv[2], name); os.makedirs(d + '/photos'); c = sqlite3.connect(d + '/journal.db')
    c.execute('create table entries(event)'); c.execute('create table comments(body)')
    c.execute('insert into entries values(?)', (''.join('<img src="http://farm%d.staticflickr.com/%d.jpg">' % (i % 9, i) for i in range(n)) + '<img src="http://other.example/a.jpg">',))
    c.commit(); c.close(); return d
def go(d, answer):
    del asked[:], waits[:]
    def fetch(u):
        asked.append((clock[0], u)); e = answer(u, len(asked))
        return (JPG, 'jpg', None, False) if e is None else (None, None, e, e in ('HTTP 403', 'HTTP 404'))
    images.fetch = fetch; images.run(d); return json.load(open(d + '/photos/index.json', encoding='utf-8'))
ok = lambda ix: sum('file' in r for r in ix.values())
gaps = lambda: [b[0] - a[0] for a, b in zip(asked[1:], asked[2:])]
d = journal('fine', 12); ix = go(d, lambda u, n: None)
check('all saved, one at a time, 5 s apart', ok(ix) == 13 and min(gaps()) >= 5, gaps())
go(d, lambda u, n: None); check('a rerun asks for nothing again', not asked)
ix = go(journal('gone', 6), lambda u, n: 'HTTP 404' if '/3.' in u else None)
check('a missing picture is no block', ok(ix) == 6 and max(waits) == 5 and ix['http://farm3.staticflickr.com/3.jpg']['permanent'])
d = journal('blocked', 40); ix = go(d, lambda u, n: 'HTTP 403' if 'flickr' in u else None)
flickr = len(asked) - 1
check('a block: few requests, waits of 1, 3, 6, 12 h, then stops', flickr == 7 and [w for w in waits if w > 60] == [3600, 10800, 21600, 43200], (flickr, waits))
check('a blocked picture is not marked as gone', not any(r.get('permanent') for r in ix.values()))
ix = go(d, lambda u, n: None); check('the next run gets them all', ok(ix) == 41, ok(ix))
ix = go(journal('busy', 20), lambda u, n: 'HTTP 429' if n == 6 else None)
check('429: stops at once, then goes slower, and misses nothing', ok(ix) == 21 and waits.count(3600) == 1 and min(w for w in waits[6:]) == 10, waits)
ix = go(journal('private', 9), lambda u, n: 'HTTP 403' if '/4.' in u else None)
check('one refused picture is tried twice, without holding up the rest', ok(ix) == 9 and sum('/4.' in u for _, u in asked) == 2, len(asked))
