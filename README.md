# LiveJournal backup and offline site

Back up a LiveJournal, even over a connection that keeps dropping, and turn the backup into a website you can browse and search offline or put online.

It builds on [ljdump](https://github.com/GBirkel/ljdump) by Greg Hewgill, Garrett Birkel and contributors. An unmodified copy of version 1.8.1 is included.

## Quick start

You need [Python](https://www.python.org/downloads/) 3.9 or newer. There is nothing else to install.

```
python backup.py --wait     # 1. entries, comments, userpics
python images.py            # 2. pictures embedded in entries
python publish.py           # 3. build the website and a zip
```

Then open `site/<journal>/complete/index.html` in a browser.

### 1. backup.py

Asks for your username and password, then downloads everything into `backup/<journal>/`. The password is kept in memory only and never written to disk. You can stop at any time and run it again: it continues where it left off and later picks up only what is new.

- `--wait` waits until LiveJournal answers, checking every 30 minutes, and resumes by itself after an outage. Leave the window open and the computer awake.
- The scripts keep to [LiveJournal's rules for bots](https://www.livejournal.com/bots/). These require a contact email, so the script asks for one. It is sent with each request to LiveJournal and to no other site, and is kept in `backup/contact.txt`. Requests are never made in parallel.
- The script never sends LiveJournal more than 1,000 requests in any hour. Logins, retries and redirects all count, and so do requests from before a restart (their times are kept in `backup/requests.log`). In practice it stays near 360, because it pauses 10 seconds before each request. If LiveJournal still says the limit is reached, the script waits 10 minutes before trying again. The limit is enforced in `hourly.py`, which `images.py` uses too. Your own browsing is not counted.
- If LiveJournal refuses the connection outright (HTTP 403), the script stops, even with `--wait`. Do not keep retrying or work around a block. Check in a browser at most once a day, or write to the address on LiveJournal's error page.
- Entries that could not be fetched are listed in `skipped.txt` and tried again on the next run.

### 2. images.py

Saves the pictures your entries and comments embed from other sites. It needs no login and works while LiveJournal is down. Run it again later to retry pictures that failed for a temporary reason. Old hosts disappear, so do this soon.

Flickr blocks clients that hurry, so its pictures come last, one every 5 seconds (about 600 an hour). If Flickr refuses, the script waits 1, 3, 6 and then 12 hours, sending one request after each wait, and then stops.

For pictures that are already gone, `python wayback.py` looks for copies in the Internet Archive. It sends the archive the addresses of the missing pictures, including those from private entries, but no text or login. It can take an hour or more.

### 3. publish.py

Builds two versions in `site/<journal>/`:

| Folder | Contains | Use it for |
|---|---|---|
| `public/` | Only entries that LiveJournal marks as public | Any static host: GitHub Pages, Cloudflare Pages, Netlify |
| `complete/` and `<journal>-complete.zip` | Everything, including private and friends-only entries and screened comments | Yourself and people you trust |

- `--comments` includes visible comments in the public version. They were written by other people, so they are left out by default.
- `--title "My journal"` sets the name shown on the site.

The site has full-text search, tags, years and months, a photo wall and threaded comments. It needs no server: unzip and open `index.html`. The interface is in Russian; the texts are all in `template.html`.

**The complete version is not encrypted.** Anyone who has the zip can read all of it. Read through the public version before you publish it, too.

## What this adds to ljdump

ljdump does the downloading and keeps the SQLite database. Its files are not changed; the scripts here wrap it.

| | ljdump 1.8.1 alone | With these scripts |
|---|---|---|
| Dropped connection | The run ends and its progress is lost | Retries with growing pauses; entries already fetched are kept |
| Comment download fails | Those comments are marked as done and never fetched again | The run stops without marking them, so the next run gets them |
| LiveJournal's hourly limit | Not tracked; each refused entry is skipped for good | Never more than 1,000 requests in any hour; if refused anyway, waits, then continues; skipped entries are fetched later |
| LiveJournal's rules for bots | Sends no contact address | Sends the contact email the rules require |
| Entries per request | One | Up to 50, falling back to one if the server refuses |
| Large journals | Run by hand until nothing is new | Continues until nothing is new |
| Who may see an entry | Not saved | Saved, so a public version can be built safely |
| Missing userpic | Ends the run | Noted, and the run continues |
| Userpics with non-Latin names | Can overwrite each other | Kept apart |
| Embedded pictures | 200 per run | All in one run, in parallel, without a login |
| Pictures gone from their host | Lost | Looked up in the Internet Archive |
| Result | Plain HTML pages | Also a searchable site, a public-only version and a zip |

ljdump also supports Dreamwidth and has its own options. `backup.py` is for LiveJournal only; to use ljdump directly, see [its readme](ljdump-1.8.1/ljdump-1.8.1/README.md).

## Tests

The tests use a fake LiveJournal on your own computer and never contact the real one.

```
python tests/run.py
```

They cover dropped connections, rate limits, blocks, resuming, and that private entries never reach the public version. Fetching 50 entries at a time has so far been tested only against the fake server.

## Licence

The scripts here are under the licence in [LICENSE](LICENSE) (MIT License). The included ljdump is separate and keeps its own terms, at the top of [ljdump.py](ljdump-1.8.1/ljdump-1.8.1/ljdump.py).
