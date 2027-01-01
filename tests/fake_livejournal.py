"""Runs backup.py against a fake, flaky LiveJournal on localhost."""
import gc, sys, os, re, shutil, threading, tempfile, urllib.parse, sqlite3, xmlrpc.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import backup, hourly
N, C = 620, 1300
state = {'n': 0, 'flaky': True, 'dead_bodies': False, 'budget': 10**9, 'limited': 0, 'refill': True, 'served': [], 'ban': None, 'group': len(sys.argv) < 4, 'calls': 0}
SEC = lambda i: {'security': 'private'} if i % 5 == 0 else {'security': 'usemask', 'allowmask': 1} if i % 7 == 0 else {}
T = lambda i: '2005-01-%02d %02d:%02d:00' % (1 + i // 1440, i // 60 % 24, i % 60)

agents = set()
class H(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def log_message(self, *a): pass
    def parse_request(self):
        ok = super().parse_request(); agents.add(self.headers.get('User-Agent') if ok else 'bad'); state['all'] = state.get('all', 0) + ok; return ok
    def out(self, b, code=200, ct='text/xml'):
        self.send_response(code); self.send_header('Content-Type', ct)
        self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)
    def flake(self):
        state['n'] += 1
        if state['flaky'] and state['n'] % 9 == 0:
            self.close_connection = True; self.connection.close(); return True
    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length']))
        if state['ban'] and self.path.endswith(state['ban']): state['banhits'] = state.get('banhits', 0) + 1; return self.out(b'denied', 403)
        if self.flake(): return
        if self.path.endswith('flat'):
            ok = urllib.parse.parse_qs(body.decode())['password'] == ['good']
            return self.out(b'success\nOK\nljsession\nabc\n' if ok else b'success\nFAIL\nerrmsg\nbad\n', ct='text/plain')
        (p,), m = xmlrpc.client.loads(body); m = m.split('.')[-1]
        if m == 'syncitems':
            last = p['lastsync'] or ''
            r = {'syncitems': [{'item': 'L-%d' % i, 'action': 'create', 'time': T(i)} for i in range(1, N + 1) if T(i) > last][:500]}
        elif m == 'getevents':
            if state['budget'] <= 0:
                state['limited'] += 1
                if state['refill'] and state['limited'] % 3 == 0: state['budget'] = 200
                return self.out(xmlrpc.client.dumps(xmlrpc.client.Fault(404, "Client error:  Cannot post: You've exceeded a posting limit and will be able to continue posting within an hour.")).encode())
            state['budget'] -= 1; state['calls'] += 1
            fault = lambda c, x: self.out(xmlrpc.client.dumps(xmlrpc.client.Fault(c, x)).encode())
            if p['selecttype'] == 'multiple':
                if not state['group']: return fault(203, 'Invalid selecttype')
                ids = [int(x) for x in p['itemids'].split(',') if x != '77']
            else:
                ids = [int(p['itemid'])]
                if ids == [77]: return fault(500, 'broken entry')
            state['served'] += ids
            r = {'events': [dict({'itemid': i, 'anum': 1, 'eventtime': T(i), 'logtime': T(i), 'event_timestamp': 1104537600 + i * 60,
                 'subject': 'Тема %d' % i, 'event': xmlrpc.client.Binary(('текст %d %s' % (i, 'СЕКРЕТ' if SEC(i) else '')).encode()), 'url': 'http://x/%d.html' % i,
                 'props': {'taglist': 'тайный' if SEC(i) else 'город, море'}}, **SEC(i)) for i in ids]}
        elif m == 'getusertags': r = {'tags': []}
        else:
            b = 'http://127.0.0.1:%d/pic/' % port
            r = {'moods': [], 'pickws': ['кот', 'пёс', 'gone'], 'pickwurls': [b + '1', b + '2', b + '404'], 'defaultpicurl': b + '1', 'fullname': 'T', 'userid': 1}
        self.out(xmlrpc.client.dumps((r,), methodresponse=True, allow_none=True).encode())
    def do_GET(self):
        if self.path.startswith('/pic/'):
            k = self.path[5:]
            return self.out(b'', 404) if k == '404' else self.out(b'PIC' + k.encode(), ct='image/png')
        if self.flake(): return
        q = urllib.parse.parse_qs(self.path.split('?')[1]); s = int(q['startid'][0]); ids = range(s, min(C, s + min(int(q['numitems'][0]), 300) - 1) + 1)
        if q['get'] == ['comment_meta']:
            x = '<livejournal><maxid>%d</maxid><comments>%s</comments><usermaps><usermap id="2" user="bob"/></usermaps></livejournal>' % (C, ''.join('<comment id="%d" posterid="2" state="A"/>' % i for i in ids))
        else:
            if state['dead_bodies'] and s > 600: return self.out(b'', 503)
            x = '<livejournal><comments>%s</comments></livejournal>' % ''.join('<comment id="%d" jitemid="%d" posterid="2" parentid=""><body>ответ</body><date>2005-03-04T11:00:00Z</date></comment>' % (i, i % N + 1) for i in ids)
        self.out(x.encode())

srv = ThreadingHTTPServer(('127.0.0.1', 0), H); port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
work = tempfile.mkdtemp(dir=sys.argv[2]); os.chdir(work)
for f in ('stylesheet.css', 'user.png'): shutil.copy(os.path.join(backup.LJDUMP, f), '.')
backup.WAITS = [0, 0, 0]; backup.PAUSE = 0; backup.LIMIT_WAIT = 0; backup.install()
hourly.HOSTS = ('127.0.0.1',); hourly.LIMIT = 10**6; hourly.GAP = 0; hourly.CONTACT_FILE = os.path.join(work, 'contact.txt'); open(hourly.CONTACT_FILE, 'w').write('a@example.com'); hourly.FILE = os.path.join(work, 'requests.log')
url = 'http://127.0.0.1:%d' % port
real_out = sys.stdout; log = open('log.txt', 'w', encoding='utf-8')
def run(pw='good'):
    sys.stdout = log
    try: backup.backup(url, 'me', pw, 'me'); return 'done'
    except (backup.GaveUp, KeyError) as e: return '%s %s' % (type(e).__name__, e)
    finally: sys.stdout = real_out; gc.collect()
def check(n, ok, extra=''): print('PASS' if ok else 'FAIL', n, extra)
r = run('bad'); check('bad password detected', r.startswith("KeyError 'ljsession'"), r)
for path in ('flat', 'xmlrpc'):
    state.update(ban=path, banhits=0); r = run(); gc.collect()
    check('403 on %s stops after one request' % path, 'blocking' in r and state['banhits'] == 1, state['banhits'])
state['ban'] = None
# rate limit that never lifts: must stop, keep what it fetched, and not refetch it
state.update(budget=150 if not state['group'] else 5, refill=False)
r = run(); gc.collect(); check('endless rate limit stops the run', 'still rate-limited' in r, r)
first = set(state['served']); state['served'].clear()
state.update(budget=200, refill=True, dead_bodies=True)
full = N if state['group'] else 0
r = run(); check('persistent outage stops the run', r.startswith('GaveUp'), r)
state['dead_bodies'] = False
gc.collect(); r = run(); check('rerun completes', r == 'done', r)
check('entries fetched before the stop are not fetched again', not (first - {77}) & set(state['served']), len(first))
# recreate the real situation: 66 entries skipped by the old launcher and marked done
c = sqlite3.connect('me/journal.db'); c.execute('delete from entries where itemid between 300 and 365'); c.execute('drop table entry_security'); c.commit(); c.close()
L = ''.join("entry %d (Client error:  Cannot post: You've exceeded a posting limit)\n" % i for i in range(300, 366))
open('me/skipped.txt', 'a', encoding='utf-8').write(L); state.update(budget=30, calls=0)
r = run(); gc.collect(); check('run with 66 gaps completes', r == 'done', r)
check('gaps cleared from skipped.txt', 'posting limit' not in open('me/skipped.txt', encoding='utf-8').read())
calls = state['calls']; check('few requests when grouped', calls < 25 or not state['group'], calls)
check('no leftover partial file', not os.path.exists('me/partial.pickle'))
c = sqlite3.connect('me/journal.db'); q = lambda s: c.execute(s).fetchone()[0]
check('all entries but the broken one', q('select count(*) from entries') == N - 1, q('select count(*) from entries'))
check('no comments lost', q('select count(*) from comments') == C, q('select count(*) from comments'))
sec = dict(c.execute('select itemid, security from entry_security').fetchall())
check('privacy known and right for every entry', all(sec.get(i) == SEC(i).get('security', 'public') for (i,) in c.execute('select itemid from entries').fetchall()), len(sec))
c.close()
check('Cyrillic userpics kept apart', open('me/userpics/кот.png', 'rb').read() == b'PIC1' and open('me/userpics/пёс.png', 'rb').read() == b'PIC2')
sk = open('me/skipped.txt', encoding='utf-8').read(); check('skips recorded', 'entry 77' in sk and 'pic/404' in sk)
check('HTML has text and comment', all(w in open('me/entries/entry-5.html', encoding='utf-8').read() for w in ('текст 5', 'ответ')))
check('index written', os.path.exists('me/index.html'))
check('password not on disk', not any(b'good' in open(os.path.join(d, f), 'rb').read() for d, _, fs in os.walk('me') for f in fs))
check('every request counted towards the hourly limit', len(hourly.recorded()) >= state['all'] > 0, (len(hourly.recorded()), state['all']))
check('every request names the contact', agents == {'livejournal-backup/1.0; a@example.com'}, agents)
print('requests', state['n'])
shutil.copytree('me', os.path.join(sys.argv[2], 'me'))
