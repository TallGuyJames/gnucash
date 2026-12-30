# Running GnuCash web

One server owns one book. Cloudflare Access must sit in front of it: the server listens on
127.0.0.1 and refuses any request without a valid Access token, except `/healthz`.

## Install

1. Install the packages: `python3-fastapi python3-uvicorn python3-jwt python3-cryptography
   python3-httpx python3-multipart sqlite3 weasyprint fonts-liberation`. Install the engine with
   `install_engine.sh`, from a build of this repository, which includes the reports. Reports
   also need `guile-3.0` and `util-linux`. WeasyPrint makes the invoice PDFs. The tests also need
   `poppler-utils`.
2. Create the user: `useradd --system --home-dir /var/lib/gncweb --shell /usr/sbin/nologin gncweb`.
3. Put this repository's `web` folder, with the built UI in `web/ui/dist`, at `/opt/gncweb/web`.
   It should belong to root.
4. Copy `gncweb.env.example` to `/etc/gncweb/gncweb.env` and fill it in.
5. Copy the `gncweb*.service` and `gncweb-backup.timer` files to `/etc/systemd/system/`, then
   run `systemctl daemon-reload`.
6. Put the book at the path in `GNCWEB_BOOK`, owned by `gncweb`. It must be in SQLite format
   and closed everywhere else. `web/engine/README.md` says how to convert an XML book.
   To start an empty book, run this as `gncweb` in `/opt/gncweb`:
   `umask 077; . web/env.sh && python3 -c 'from web.engine.book import Book; Book.create("/var/lib/gncweb/book.gnucash").close()'`.
   Do not rename the machine while the server runs: the lock in the book names the host.
7. Run `systemctl enable --now gncweb gncweb-backup.timer`.

`curl http://127.0.0.1:8000/healthz` says only that the web server is up. `journalctl -u gncweb`
says whether the book opened.

## Development

    . web/env.sh
    GNCWEB_BOOK=/tmp/book.gnucash GNCWEB_DATA=/tmp/gncweb GNCWEB_DEV_USER=dev@example.com \
        python3 -m web.api

This skips Cloudflare. It works only on 127.0.0.1 and only without the `GNCWEB_CF_` settings.

## Backups

`backup.sh` copies the book and `app.db` with SQLite's online backup, checks both copies, and
keeps the newest `GNCWEB_BACKUPS_KEEP`. It is safe while the server runs. The two files are
copied one after the other, so the audit log can be a moment newer than the book.

Backups sit on the same disk as the book unless you change `GNCWEB_BACKUPS`. Copy them elsewhere.

## Restore

1. Stop the server: `systemctl stop gncweb`.
2. Check the backup: `cd /var/lib/gncweb/backups/<name> && sha256sum -c SHA256SUMS`.
3. Move the current files aside. Do not delete them. Take any files ending in `-wal` and
   `-shm` too: left behind, they would be applied to the restored copy.

       cd /var/lib/gncweb && mkdir before-restore
       mv book.gnucash* data/app.db* before-restore/

4. Copy the backup in:

       install -o gncweb -g gncweb -m 600 backups/<name>/book.gnucash book.gnucash
       install -o gncweb -g gncweb -m 600 backups/<name>/app.db data/app.db

5. A backup made while the server ran still holds that server's lock. On the same machine the
   server normally clears it by itself. It refuses to open the book on another machine, or if
   the old server's process number now belongs to some other program. `journalctl -u gncweb`
   then says the book is open in another program. Once you are sure nothing else uses this
   copy, clear the lock:
   `sqlite3 book.gnucash 'DELETE FROM gnclock;'`
6. Start the server, sign in, and compare a few balances with what you expect.

People and roles come back as they were at the time of the backup. Anyone removed since then
has access again until you remove them.
