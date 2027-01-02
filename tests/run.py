"""Run all tests in temporary folders. Never contacts the real LiveJournal."""
import os, subprocess, sys, tempfile
here = os.path.dirname(os.path.abspath(__file__)); root = os.path.dirname(here)
env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
start = lambda name, *a: subprocess.Popen([sys.executable, "-W", "ignore", os.path.join(here, name), root, *a],
                                          env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
failed = False
def finish(label, p):
    global failed
    out = p.communicate(timeout=300)[0].decode("utf-8", "replace"); bad = p.returncode != 0 or "FAIL" in out
    failed |= bad; print("== %s: %s, %d checks" % (label, "FAILED" if bad else "ok", out.count("PASS")))
    if bad: print(out)
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
    dirs = [os.path.join(t, n) for n in ("group", "single", "wait", "pub", "hourly", "pictures")]
    for d in dirs: os.mkdir(d)
    h, f = start("hourly_limit.py", dirs[4]), start("slow_pictures.py", dirs[5])
    a, b, c = start("fake_livejournal.py", dirs[0]), start("fake_livejournal.py", dirs[1], "single"), start("waiting.py", dirs[2])
    finish("backup, 50 entries per request", a); finish("backup, one entry per request", b); finish("waiting for LiveJournal", c); finish("hourly limit", h); finish("slow pictures", f)
    finish("privacy of the public version", start("privacy.py", os.path.join(dirs[0], "me"), dirs[3]))
sys.exit(failed)
