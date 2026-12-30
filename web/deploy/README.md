# Running GnuCash web

One server owns one book. For a second business, use a second machine or container.
Cloudflare Access must sit in front: the server listens on 127.0.0.1 and refuses any request
without a valid Access token, except `/healthz`.

## Install

You need a Debian 13 machine with systemd, and three files from a release: `gncweb-….tar.gz`,
its `.sha256`, and `install_release.sh`. As root:

1. Run `./install_release.sh gncweb-….tar.gz`. It installs the packages, the service user, the
   program and the units, writes an example `/etc/gncweb/gncweb.env`, and stops there.
2. Fill in that file. It holds everything that is particular to your site.
3. To use a book you have, put it at the path in `GNCWEB_BOOK`, owned by `gncweb`, closed
   everywhere else. It must be in SQLite format; `web/engine/README.md` says how to convert an
   XML book. To start with a chart of accounts instead:
   `runuser -u gncweb -- /opt/gncweb/current/web/deploy/new_book.sh /var/lib/gncweb/book.gnucash --chart business`.
   With neither, the next step makes an empty book and the app helps you set it up.
4. Run the same command again. It starts the server and checks it.

Do not rename the machine while the server runs: the lock in the book names the host.

| Folder | What is in it |
|---|---|
| `/opt/gncweb/releases/` | the three newest releases; `current` points at the one in use |
| `/opt/gnucash` | a link to the engine in the current release |
| `/etc/gncweb/gncweb.env` | settings |
| `/var/lib/gncweb/` | the book, `app.db` and backups |

`journalctl -u gncweb` is the log. This asks the running server whether the book is open:

    cd /opt/gncweb/current && runuser -u gncweb -- \
        env GNCWEB_DATA=/var/lib/gncweb/data python3 -m web.api.control check

`/healthz` says only that the web server is up.

## Upgrade

Run the new `install_release.sh` with the new file. It stops the server, makes a backup,
switches, and checks that the web server, the engine and the UI answer. If they do not, it goes
back to the old release, with the book and `app.db` from that backup. The files the new release
had changed are kept in `before-rollback-…` folders beside them.

To go back later, install the older file the same way. An older release refuses an `app.db` that
a newer one has changed; then the installer goes back by itself, and you need to restore a
backup first.

Your settings, books, backups and any `systemctl edit` changes are never replaced. Look in
`web/deploy/gncweb.env.example` for new settings.

## Every day

- 02:30: `gncweb-backup.timer` makes a backup.
- 03:30: `gncweb-maintenance.timer` asks the server to enter scheduled transactions that are due
  and set to be entered by themselves, and to tidy its own records. Changes show in the audit log
  under "maintenance". If something needs attention the unit fails: see
  `systemctl status gncweb-maintenance`. Run it by hand with `systemctl start gncweb-maintenance`.
  New daily jobs go in `web/api/maintenance.py`.

Set `TZ` in the settings if the machine's time zone is not yours: it decides what "today" is.

## Backups

`backup.sh` copies the book and `app.db` with SQLite's online backup, checks both copies, and
keeps the newest `GNCWEB_BACKUPS_KEEP`. It is safe while the server runs. The two files are
copied one after the other, so the audit log can be a moment newer than the book.

Backups sit on the same disk as the book unless you change `GNCWEB_BACKUPS`. Copy them elsewhere.
For a folder outside `/var/lib/gncweb`, run `systemctl edit gncweb-backup` and add
`[Service]` and `ReadWritePaths=/that/folder`.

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
   server clears it by itself. On another machine it will refuse to open the book. Once you are
   sure nothing else uses this copy, clear the lock:
   `sqlite3 book.gnucash 'DELETE FROM gnclock;'`
6. Start the server, sign in, and compare a few balances with what you expect.

People and roles come back as they were at the time of the backup. Anyone removed since then
has access again until you remove them.

## Making a release

On Debian 13, with the build tools, `npm`, and everything committed:

    cmake -S . -B ../build -G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo \
        -DCMAKE_INSTALL_PREFIX=/opt/gnucash -DWITH_GNUCASH=OFF -DWITH_AQBANKING=OFF \
        -DWITH_OFX=OFF -DWITH_PYTHON=ON -DWITH_SQL=ON
    web/deploy/make_release.sh ../build ../out

`web/tests/release/rehearse.sh` installs, upgrades and breaks a release on purpose, beside
whatever else is on the machine. It needs a release built with
`-DCMAKE_INSTALL_PREFIX=/opt/gncweb-rehearsal-engine`.

`.github/workflows/web.yml` builds and tests all this on GitHub, and keeps the release file for
14 days. The other workflows in that folder are GnuCash's own and are unchanged. They also run
on every push to a fork; turn them off under Actions on GitHub if you do not want them.

## Development

    . web/env.sh
    GNCWEB_BOOK=/tmp/book.gnucash GNCWEB_DATA=/tmp/gncweb GNCWEB_DEV_USER=dev@example.com \
        python3 -m web.api

This skips Cloudflare. It works only on 127.0.0.1 and only without the `GNCWEB_CF_` settings.
