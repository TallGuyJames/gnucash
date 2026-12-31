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
5. Open the public address and sign in. Do this before you enter anything: so far sign-in has been
   tested only with made-up keys, not with a real Cloudflare team.

Do not rename the machine while the server runs: the lock in the book names the host.

| Folder | What is in it |
|---|---|
| `/opt/gncweb/releases/` | the three newest releases; `current` points at the one in use |
| `/opt/gnucash` | a link to the engine in the current release |
| `/etc/gncweb/gncweb.env` | settings |
| `/var/lib/gncweb/` | the book and `app.db` |
| `/var/backups/gncweb/` | backups |

`journalctl -u gncweb` is the log. This asks the running server whether the book is open:

    cd /opt/gncweb/current && runuser -u gncweb -- \
        env GNCWEB_DATA=/var/lib/gncweb/data python3 -m web.api.control check

`/healthz` says only that the web server is up.

## Upgrade

Run the new `install_release.sh` with the new file. It stops the server, makes a backup,
switches, and checks that the web server, the engine and the UI answer. If they do not, it goes
back to the old release, with the book and `app.db` from that backup. The files the new release
had changed are kept in `before-rollback-…` folders beside them.

Until the new release has passed that check, people can look but not change anything, so going back
never loses an entry. If the installer itself is killed half way,
for example by a power cut, that stays so: run it again. It carries on, and can still go back.

To go back later, install the older file the same way. An older release refuses an `app.db` that
a newer one has changed; then the installer goes back by itself, and you need to restore a
backup first.

Your settings, books, backups and any `systemctl edit` changes are never replaced. Look in
`web/deploy/gncweb.env.example` for new settings.

### From GitHub

With `GNCWEB_UPDATE_REPO` and `GNCWEB_UPDATE_KEY` in the settings, `gncweb-update.timer` looks for a
newer release every night and installs it as above. The book and the files stay on the machine:
nothing is sent to GitHub. It also looks two minutes after a start, to finish an upgrade that a power
cut broke off. It waits for another night if somebody used the app in the last five
minutes, and does not try a release again that was rolled back. To update at once, run
`systemctl start gncweb-update`, or `update.py --now` to ignore both.

A release on GitHub needs three files: the packed release, `release.json` with its `version`,
`file` and `sha256`, and `release.json.sig`, the base64 of the Ed25519 signature of
`release.json`. Keep the private key off the machines that run the app.

## Every day

- 03:30: `gncweb-backup.timer` makes a backup.
- 04:30: `gncweb-maintenance.timer` asks the server to enter scheduled transactions that are due
  and set to be entered by themselves, and to tidy its own records. Changes show in the audit log
  under "maintenance". If something needs attention the unit fails: see
  `systemctl status gncweb-maintenance`. Run it by hand with `systemctl start gncweb-maintenance`.
  New daily jobs go in `web/api/maintenance.py`.

Set `TZ` in the settings to your time zone: it decides what "today" is, and when these run. After
changing it, run the installer again.

To hear about a failed backup or daily job, set `GNCWEB_ON_FAILURE` to a command. Try it with
`systemctl start gncweb-failed@test`.

## Backups

`backup.sh` copies the book and `app.db` with SQLite's online backup, checks both copies, and
keeps the newest `GNCWEB_BACKUPS_KEEP`. It is safe while the server runs. The two files are
copied one after the other, so the audit log can be a moment newer than the book.

Attached files are kept once each in the folder `files` beside the backups, named by their SHA-256.
Every backup shares them, and they are never removed from there, not even when somebody removes a
file in the app. If a new file is missing or damaged, the book and all other files are still backed
up, and the backup unit fails so that you hear of it.

They go to `/var/backups/gncweb`, on the same disk as the book. Keep them elsewhere too. The folder
belongs to root: the web server can read the backups but not remove them, even if somebody takes
it over. For the same reason the backup refuses a folder that belongs to the service user.

Set `GNCWEB_BACKUPS_COPY` to have each new backup copied to a second folder and checked there. The
backup fails, and tells you, if that folder is missing. Give each book its own folder.

**The settings are not in the backups.** Keep a copy of `/etc/gncweb/gncweb.env` somewhere safe,
such as a password manager, and renew it when you change the file. Without it you can still
restore: fill in a new one from the example, with the team and audience tag from Cloudflare.

## Restore

On a new machine, do this first:

1. Run `./install_release.sh gncweb-….tar.gz`, with the release you used before or a newer one.
2. Put your saved `gncweb.env` in `/etc/gncweb/`, and
   `chown root:gncweb /etc/gncweb/gncweb.env && chmod 640 /etc/gncweb/gncweb.env`.
3. Copy the backup, a folder named like `20260131T023000Z`, and the folder `files` beside it, into
   `/var/backups/gncweb/`. Make that
   folder if it is missing. The installer refuses to go on until the book is in place.

Then, on any machine:

1. Stop the server: `systemctl stop gncweb`.
2. Check the backup: `cd /var/backups/gncweb/<name> && sha256sum -c SHA256SUMS`.
3. Move the files in use aside, if there are any. Do not delete them. This takes files ending in
   `-wal` and `-shm` too: left behind, they would be applied to the restored copy.

       cd /var/lib/gncweb
       aside=before-restore-$(date +%Y%m%dT%H%M%S)
       install -d -o gncweb -g gncweb -m 700 data "$aside"
       find . data -maxdepth 1 \( -name 'book.gnucash*' -o -name 'app.db*' -o -name files \) -exec mv -t "$aside" {} +

4. Copy the backup in:

       install -o gncweb -g gncweb -m 600 /var/backups/gncweb/<name>/book.gnucash book.gnucash
       install -o gncweb -g gncweb -m 600 /var/backups/gncweb/<name>/app.db data/app.db

5. Put the attached files back. Files added after the backup stay in the folder from step 3:

       if [ -d /var/backups/gncweb/files ]; then
           install -d -o gncweb -g gncweb -m 700 data/files
           find /var/backups/gncweb/files -type f -name '[0-9a-f]*' \
               -exec install -o gncweb -g gncweb -m 600 -t data/files {} +
       fi

6. Start the server with `systemctl start gncweb`, or on a new machine by running the installer
   again. Sign in, and compare a few balances with what you expect.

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
