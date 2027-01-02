# Drives backup.main() with --wait through: down, up, drops twice, done; then a refused login and blocks.
import sys, io, os, tempfile, builtins, urllib.error
sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1]); import backup, hourly
def check(n, ok, x=''): print('PASS' if ok else 'FAIL', n, x)
backup.HERE = tempfile.mkdtemp(dir=sys.argv[2]); backup.install = lambda: None
hourly.CONTACT_FILE = os.path.join(backup.HERE, 'contact.txt')
builtins.input = lambda p: 'me' if 'username' in p else 'a@example.com' if p == 'Contact email: ' else ''; asked = []; backup.getpass = lambda p: asked.append(1) or 'pw'
sleeps = []; backup.time.sleep = sleeps.append
up = b'challenge\nabc'; down = ConnectionResetError('reset'); denied = urllib.error.HTTPError('u', 403, 'x', {}, None)
steps = [OSError('timed out'), down, up, down, down, up, down, up]
def probe(*a):
    s = steps.pop(0)
    if isinstance(s, BaseException): raise s
    return io.BytesIO(s)
backup.real_urlopen = probe; runs = []
def fake(server, u, p, j, images):
    runs.append((u, p, j))
    if len(runs) == 1: raise backup.GaveUp('dropped')
    if len(runs) == 2: raise backup.GaveUp('dropped again')
backup.backup = fake; sys.argv = ['backup.py', '--wait']
backup.main()
check('waits, resumes after a drop, then finishes', runs == [('me', 'pw', 'me')] * 3 and not steps)
check('password asked once', len(asked) == 1); check('waits 30 min between checks and after drops', sleeps == [1800] * 7, sleeps)
steps[:] = [b'challenge']; 
def refuse(*a): raise backup.LoginRefused('login refused')
backup.backup = refuse
try: backup.main(); r = 'returned'
except SystemExit as e: r = str(e)
check('refused login stops instead of repeating', 'login refused' in r)
def outcome():
    del sleeps[:], runs[:]
    try: backup.main(); return 'returned'
    except SystemExit as e: return str(e)
steps[:] = [denied]; backup.backup = fake; r = outcome()
check('blocked while waiting: stops at once', 'blocking' in r and not sleeps and not runs, r)
def block(*a): runs.append(1); raise backup.Blocked()
steps[:] = [up]; backup.backup = block; r = outcome()
check('blocked during the backup: stops at once', 'blocking' in r and 'Run this again' not in r and not sleeps and len(runs) == 1, r)
