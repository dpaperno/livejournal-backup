# Sends requests faster than allowed, from two processes in turn, and checks the times the server saw.
import sys, os, subprocess, tempfile, threading, time, urllib.request, xmlrpc.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1]); import hourly
real = (hourly.LIMIT, hourly.WINDOW)
def setup(path): hourly.FILE = path; hourly.HOSTS = ('127.0.0.1',); hourly.LIMIT = 6; hourly.WINDOW = 3; hourly.install()
def send(port, n):
    base = 'http://127.0.0.1:%d/' % port
    for i in range(n):
        if i % 3 == 2: xmlrpc.client.ServerProxy(base).ping()
        else: urllib.request.urlopen(base + ('moved' if i % 3 else 'x')).read()
if len(sys.argv) > 3: setup(sys.argv[3]); send(int(sys.argv[4]), 4); sys.exit()
def check(n, ok, x=''): print('PASS' if ok else 'FAIL', n, x)
seen = []
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        seen.append(time.time()); moved = self.path == '/moved'
        self.send_response(302 if moved else 200)
        if moved: self.send_header('Location', '/x')
        self.send_header('Content-Length', '0'); self.end_headers()
    def do_POST(self):
        seen.append(time.time()); self.rfile.read(int(self.headers['Content-Length']))
        b = xmlrpc.client.dumps((1,), methodresponse=True).encode()
        self.send_response(200); self.send_header('Content-Type', 'text/xml'); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)
srv = ThreadingHTTPServer(('127.0.0.1', 0), H); port = srv.server_address[1]; threading.Thread(target=srv.serve_forever, daemon=True).start()
log = os.path.join(tempfile.mkdtemp(dir=sys.argv[2]), 'requests.log'); setup(log)
send(port, 4)  # 5 requests: one is redirected
r = subprocess.run([sys.executable, __file__, sys.argv[1], sys.argv[2], log, str(port)], capture_output=True, text=True)
send(port, 4)
check('second process ran', r.returncode == 0, r.stderr)
check('real limit is 1000 in at least an hour', real[0] == 1000 and real[1] >= 3600, real)
check('redirects and XML-RPC are counted too', len(seen) == 15 and len(hourly.recorded()) == 15, (len(seen), len(hourly.recorded())))
most = max(sum(t <= u < t + 2.9 for u in seen) for t in seen)
check('never more than the limit in any window, across restarts', most == 6, most)
n = len(hourly.recorded()); hourly.HOSTS = ('livejournal.com',); send(port, 1)
check('other sites are not counted', len(hourly.recorded()) == n)
