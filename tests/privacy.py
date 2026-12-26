"""Privacy and safety checks for publish.py on the fake journal from test_backup.py."""
import sys, os, json, sqlite3, shutil, re
sys.dont_write_bytecode = True; sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, sys.argv[1]); import publish
src, out = sys.argv[2], sys.argv[3]
def check(n, ok, x=''): print('PASS' if ok else 'FAIL', n, x)
work = os.path.join(out, 'j'); shutil.copytree(src, work); os.makedirs(work + '/photos')
png = b'\x89PNG\r\n\x1a\n'
for f in ('pub.png', 'sec.png'): open(work + '/photos/' + f, 'wb').write(png)
json.dump({'http://a/p.png': {'file': 'pub.png'}, 'http://a/s.png': {'file': 'sec.png'}}, open(work + '/photos/index.json', 'w'))
c = sqlite3.connect(work + '/journal.db')
evil = '<img src="http://a/p.png" onerror="alert(1)"><script>bad()</script><a href="javascript:x()">j</a><img src="http://gone/1.jpg">\n<img src=http://gone/2.jpg><lj-cut text="ещё">скрыто <b>жирный</lj-cut> после <lj user="some_one"/>'
c.execute('update entries set event=? where itemid=1', (evil,))
c.execute("update entries set event='СЕКРЕТ <img src=\"http://a/s.png\">' where itemid=5")
c.execute('delete from entry_security where itemid=2')            # unknown privacy
c.execute("update entries set event='НЕИЗВЕСТНО' where itemid=2")
c.execute("update comments set state='S', body='СКРЫТЫЙ' where entryid=1"); c.commit(); c.close()
for wc in (False, True):
    publish.build(work, out + '/site', wc)
    d = {k: open(out + '/site/j/%s/data.js' % k, encoding='utf-8').read() for k in ('public', 'complete')}
    p = json.loads(d['public'][len('window.JOURNAL='):-2]); a = json.loads(d['complete'][len('window.JOURNAL='):-2])
    want = [i for i in range(1, 621) if i % 5 and i % 7 and i not in (2, 77)]
    check('public has exactly the public entries', sorted(e['i'] for e in p['entries']) == want, len(want))
    check('no private text, tags, unknown entries or screened comments in public', not re.search('СЕКРЕТ|тайный|НЕИЗВЕСТНО|СКРЫТЫЙ', d['public']))
    check('private photo only in complete', os.listdir(out + '/site/j/public/photos') == ['pub.png'] and len(os.listdir(out + '/site/j/complete/photos')) == 2)
    check('comments in public: %s' % wc, any(e['c'] for e in p['entries']) == wc)
check('complete has everything', len(a['entries']) == 619)
h = next(e['h'] for e in a['entries'] if e['i'] == 1); print(h)
check('markup made safe', not re.search('script|onerror|javascript|bad\\(', h) and 'data-n="2"' in h and h.count('<details>') == h.count('</details>') == 1)
