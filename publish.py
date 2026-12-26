"""Turn the backup into a searchable website that works from a folder or any web host.

Run:  python publish.py              builds both versions in site/<journal>/
      python publish.py --comments   also puts other people's comments in the public one

public/    only entries LiveJournal says are public. Entries whose privacy setting is
           not known yet are left out.
complete/  everything, private entries included. Do not upload this one publicly.
<journal>-complete.zip  the same, to hand to people: unzip, then open index.html.
"""
import argparse, glob, html, json, os, re, shutil, sqlite3, sys
from html.parser import HTMLParser
from images import image_urls

HERE = os.path.dirname(os.path.abspath(__file__))
VOID = {"br", "hr"}
KEEP = set("a b i u s em strong strike small big sub sup p div span blockquote ul ol li table tbody thead tr td th "
           "pre code center h1 h2 h3 h4 h5 h6".split()) | VOID
GRID = {"table", "tbody", "thead", "tr"}
GONE = '<span class="gone" data-n="1"></span>'
esc = html.escape


class Clean(HTMLParser):
    """Rebuild entry HTML from an allow-list: no scripts, styles, handlers or remote images."""

    def __init__(self, photos, pre=False):
        super().__init__(convert_charrefs=True)
        self.photos, self.pre = photos, pre
        self.out, self.text, self.stack, self.used, self.skip = [], [], [], [], 0

    def link(self, url, label):
        if re.match(r"(https?:)?//", url or "", re.I):
            self.out.append('<a href="%s" rel="noopener">%s</a>' % (esc(url), esc(label)))

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag in ("script", "style"):
            self.skip += 1
        elif tag == "img":
            url = next(image_urls('<img src="%s">' % a.get("src", "").replace('"', "")), None)
            f = self.photos.get(url, {}).get("file")
            if f:
                self.used.append(f)
                self.out.append('<img src="photos/%s" alt="%s" loading="lazy">' % (f, esc(a.get("alt", ""))))
            elif url and "stat.livejournal.com" not in url:
                self.out.append(GONE)
        elif tag == "lj":
            who = a.get("user") or a.get("comm")
            if who:
                self.link("https://%s.livejournal.com/" % who.replace("_", "-"), who)
                self.text.append(who)
        elif tag == "lj-cut":
            self.stack.append("details")
            self.out.append("<details><summary>%s</summary>" % esc(a.get("text") or "Читать дальше"))
            self.text.append(" " + a.get("text", "") + " ")
        elif tag in ("iframe", "embed"):
            self.link(a.get("src"), "Видео")
        elif tag == "lj-embed":
            self.out.append('<span class="note">Встроенное видео не сохранилось</span>')
        elif tag in KEEP or tag == "font":
            tag = "span" if tag == "font" else tag
            extra = ""
            if tag == "a" and re.match(r"(https?:|mailto:|//)", a.get("href", "").strip(), re.I):
                extra = ' href="%s" rel="noopener"' % esc(a["href"].strip())
            for k in ("colspan", "rowspan"):
                if a.get(k, "").isdigit():
                    extra += ' %s="%s"' % (k, a[k])
            self.out.append("<%s%s>" % (tag, extra))
            if tag not in VOID:
                self.stack.append(tag)
            self.text.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        tag = {"font": "span", "lj-cut": "details"}.get(tag, tag)
        if tag in self.stack:
            while True:
                t = self.stack.pop()
                self.out.append("</%s>" % t)
                if t == tag:
                    break

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID | {"img", "lj"}:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self.skip:
            return
        self.text.append(data)
        if self.stack and self.stack[-1] in GRID and not data.strip():
            return
        data = esc(data, quote=False)
        if not self.pre and "pre" not in self.stack and not (self.stack and self.stack[-1] in GRID):
            data = data.replace("\n", "<br>")
        self.out.append(data)


def clean(source, photos, pre=False):
    p = Clean(photos, pre)
    p.feed((source or "").replace("\r\n", "\n").replace("\r", "\n"))
    p.close()
    out = "".join(p.out) + "".join("</%s>" % t for t in reversed(p.stack))
    run = re.compile(r"%s(?:(?:\s|<br>)*%s)+" % (re.escape(GONE), re.escape(GONE)))
    out = run.sub(lambda m: GONE.replace('"1"', '"%d"' % m.group(0).count("gone")), out)
    out = re.sub(r"^(?:\s|<br>)+|(?:\s|<br>)+$", "", out)
    return out, p.used, re.sub(r"\s+", " ", "".join(p.text)).strip()


def load(journal_dir):
    c = sqlite3.connect("%s/journal.db" % journal_dir)
    c.row_factory = sqlite3.Row
    index = os.path.join(journal_dir, "photos", "index.json")
    photos = json.load(open(index, encoding="utf-8")) if os.path.exists(index) else {}
    photos = {u: r for u, r in photos.items()
              if r.get("file") and os.path.exists(os.path.join(journal_dir, "photos", r["file"]))}
    sec = {}
    if c.execute("SELECT 1 FROM sqlite_master WHERE name = 'entry_security'").fetchone():
        sec = {r["itemid"]: r["security"] for r in c.execute("SELECT * FROM entry_security")}
    comments = {}
    for r in c.execute("SELECT * FROM comments ORDER BY id"):
        body, _, text = clean(r["body"], photos)
        gone = r["state"] == "D"
        comments.setdefault(r["entryid"], []).append(dict(
            i=r["id"], p=r["parentid"] or 0, u="" if gone else r["user"] or "", d=(r["date"] or "")[:16],
            h="" if gone else body, t="" if gone else text, s=r["state"] or ""))
    entries = []
    for r in c.execute("SELECT * FROM entries ORDER BY eventtime_unix DESC, itemid DESC"):
        body, used, text = clean(r["event"], photos, "opt_preformatted" in (r["raw_props"] or ""))
        subject = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html.unescape(r["subject"] or ""))).strip()
        entries.append(dict(
            i=r["itemid"], d=r["eventtime"][:16], s=subject, h=body, t=text, p=list(dict.fromkeys(used)),
            g=[t.strip() for t in (r["props_taglist"] or "").split(",") if t.strip()], u=r["url"] or "",
            m=r["props_current_music"] or "",
            v={"public": "public", "usemask": "friends", "private": "private"}.get(sec.get(r["itemid"]), "unknown"),
            c=comments.get(r["itemid"], [])))
    c.close()
    return entries


def write(entries, out, journal_dir, title, kind):
    """Build into a fresh folder, so nothing from an earlier build can linger."""
    marker = os.path.join(out, "data.js")
    if os.path.exists(out):
        if not os.path.exists(marker):
            sys.exit("%s exists but is not a site built by this script; not touching it" % out)
        shutil.rmtree(out)
    os.makedirs(os.path.join(out, "photos"))
    for f in {f for e in entries for f in e["p"]} | {
            f for e in entries for c in e["c"] for f in re.findall(r'src="photos/([^"]+)"', c["h"])}:
        shutil.copyfile(os.path.join(journal_dir, "photos", f), os.path.join(out, "photos", f))
    data = json.dumps(dict(title=title, kind=kind, entries=entries), ensure_ascii=False, separators=(",", ":"))
    with open(marker, "w", encoding="utf-8") as f:
        f.write("window.JOURNAL=" + data.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029") + ";\n")
    with open(os.path.join(HERE, "template.html"), encoding="utf-8") as f:
        page = f.read().replace("%TITLE%", esc(title))
    if kind == "complete":
        page = page.replace("<title>", '<meta name="robots" content="noindex">\n<title>')
    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)


def build(journal_dir, site, with_comments=False, title=None):
    name = os.path.basename(journal_dir)
    entries = load(journal_dir)
    if not entries:
        return
    public = [dict(e, c=[c for c in e["c"] if c["s"] in ("", "A", "F")] if with_comments else []) for e in entries if e["v"] == "public"]
    for kind, chosen in (("complete", entries), ("public", public)):
        out = os.path.join(site, name, kind)
        write(chosen, out, journal_dir, title or name, kind)
        size = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(out) for f in fs)
        print("%-9s %4d entries, %4d photos, %5.0f MB  %s" % (
            kind, len(chosen), len(os.listdir(os.path.join(out, "photos"))), size / 1e6, os.path.join(out, "index.html")))
    folder = os.path.join(site, name)
    done = shutil.make_archive(os.path.join(folder, "zip.tmp"), "zip", folder, "complete")
    target = os.path.join(folder, name + "-complete.zip")
    os.replace(done, target)
    print("zip       %.0f MB  %s" % (os.path.getsize(target) / 1e6, target))
    unknown = sum(e["v"] == "unknown" for e in entries)
    if unknown:
        print("Left out of public: %d entries whose privacy setting is not known yet. "
              "backup.py collects it next time LiveJournal answers." % unknown)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Build the shareable website from the backup")
    p.add_argument("--comments", action="store_true", help="include visible comments in the public version")
    p.add_argument("--title", help="name shown on the site (default: the journal name)")
    a = p.parse_args()
    for db in glob.glob(os.path.join(HERE, "backup", "*", "journal.db")):
        build(os.path.dirname(db), os.path.join(HERE, "site"), a.comments, a.title)
