# Drives backup.main() with --wait through: down, 403, up, drop mid-backup, up again, done; then a refused login.
import sys, io, os, tempfile, builtins, urllib.error
sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1]); import backup
def check(n, ok, x=''): print('PASS' if ok else 'FAIL', n, x)
backup.HERE = tempfile.mkdtemp(dir=sys.argv[2]); backup.install = lambda: None
builtins.input = lambda p: 'me' if 'username' in p else ''; asked = []; backup.getpass = lambda p: asked.append(1) or 'pw'
sleeps = []; backup.time.sleep = sleeps.append
steps = [OSError('timed out'), urllib.error.HTTPError('u', 403, 'x', {}, None), b'challenge\nabc', ConnectionResetError('reset'), b'challenge\nabc']
def probe(*a):
    s = steps.pop(0)
    if isinstance(s, BaseException): raise s
    return io.BytesIO(s)
backup.real_urlopen = probe; runs = []
def fake(server, u, p, j, images):
    runs.append((u, p, j))
    if len(runs) == 1: raise backup.GaveUp('dropped')
backup.backup = fake; sys.argv = ['backup.py', '--wait']
backup.main()
check('waits, resumes after a drop, then finishes', runs == [('me', 'pw', 'me')] * 2 and not steps)
check('password asked once', len(asked) == 1); check('pauses: 30 min, 3 h when blocked, 30 after drop, 30', sleeps == [1800, 10800, 1800, 1800], sleeps)
steps[:] = [b'challenge']; 
def refuse(*a): raise backup.LoginRefused('login refused')
backup.backup = refuse
try: backup.main(); r = 'returned'
except SystemExit as e: r = str(e)
check('refused login stops instead of repeating', 'login refused' in r)
