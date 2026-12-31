#!/bin/bash
# Install or upgrade GnuCash web from a release file.
#
#   install_release.sh [--name NAME] [--no-start] FILE.tar.gz
#
# Run it as root on Debian 13, with FILE.tar.gz.sha256 beside the file. It is safe to run
# again. NAME (default gncweb) names the user, the units and the folders /opt/NAME, /etc/NAME
# and /var/lib/NAME. --no-start only puts everything in place, for building an image.
#
# Never changed: an existing /etc/NAME/gncweb.env and unit drop-ins. An upgrade stops the
# server, backs up, switches, and checks. If the check fails, the old release comes back with
# the book and app.db from that backup, and the newer files are set aside, not deleted. The exit
# code is then 3. It is 1 if the new release was never tried.
set -euo pipefail
umask 022

name=gncweb start=1 archive=
while [[ $# -gt 0 ]]; do
    case $1 in
        --name) name=${2:?--name needs a value}; shift ;;
        --no-start) start=0 ;;
        -*) sed -n '2,15s/^# \?//p' "$0"; exit 2 ;;
        *) archive=$1 ;;
    esac
    shift
done

say() { echo "==> $*"; }
fail() { echo "Error: $*" >&2; exit 1; }

[[ -n $archive ]] || fail "Name the release file. See the top of this script."
[[ $EUID == 0 ]] || fail "Run this as root."
command -v systemctl >/dev/null || fail "This needs a machine with systemd."
[[ $name =~ ^[a-z][a-z0-9-]{0,30}$ ]] || fail "The name may hold a-z, 0-9 and dashes."
[[ -f $archive && -f $archive.sha256 ]] || fail "$archive and $archive.sha256 must both exist."

base=/opt/$name config=/etc/$name/gncweb.env state=/var/lib/$name
current=$base/current
units=(gncweb.service gncweb-backup.service gncweb-backup.timer gncweb-maintenance.service gncweb-maintenance.timer
    gncweb-failed@.service gncweb-update.service gncweb-update.timer)
export DEBIAN_FRONTEND=noninteractive

exec 9>"/run/$name-install.lock"
flock -n 9 || fail "Another installation is running."

# Everything up to "switch" leaves a running server alone.

(cd "$(dirname "$archive")" && sha256sum --status -c "$(basename "$archive").sha256") ||
    fail "$archive is damaged: its checksum does not match."
mkdir -p "$base/releases"
rm -rf "$base/releases/.partial"
mkdir "$base/releases/.partial"
tar -xzf "$archive" --no-same-owner --strip-components=1 -C "$base/releases/.partial"
version=$(<"$base/releases/.partial/VERSION")
[[ $version =~ ^[0-9][A-Za-z0-9.-]+$ ]] || fail "The release has no usable version."
release=$base/releases/$version
if [[ -d $release ]]; then
    rm -rf "$base/releases/.partial"
else
    mv "$base/releases/.partial" "$release"
fi

fact() { sed -n "s/^$1=//p" "$release/RELEASE"; }
engine=$(fact engine)
[[ $(fact arch) == "$(dpkg --print-architecture)" ]] || fail "This release is for $(fact arch)."
[[ $(fact debian) == "$(sed -n 's/^VERSION_ID="\?\([0-9]*\)"\?$/\1/p' /etc/os-release)" ]] ||
    fail "This release is for Debian $(fact debian)."
# The engine has its own path built in, so that path becomes a link to the current release.
if [[ -L $engine ]]; then
    [[ $(readlink "$engine") == "$current/gnucash" ]] || fail "$engine belongs to another installation."
elif [[ -e $engine ]]; then
    fail "$engine is already there and is not ours. Move it away first."
fi

missing=()
while read -r package; do
    [[ $(dpkg-query -W -f '${db:Status-Status}' "$package" 2>/dev/null) == installed ]] || missing+=("$package")
done <"$release/PACKAGES"
if [[ ${#missing[@]} -gt 0 ]]; then
    say "Installing ${#missing[@]} packages"
    apt-get update -qq
    apt-get install -y -qq --no-install-recommends "${missing[@]}" >/dev/null
fi

id "$name" >/dev/null 2>&1 ||
    useradd --system --user-group --home-dir "$state" --shell /usr/sbin/nologin "$name"
[[ -d $state ]] || install -d -o "$name" -g "$name" -m 700 "$state"

zone=  # systemd keeps the machine's time, usually UTC, unless a timer names a zone.
localize() { # The files in a release say gncweb and /opt/gnucash.
    sed -e "s#/opt/gnucash#$engine#g" -e "s#/opt/gncweb/#$base/#g" -e "s#/etc/gncweb/#/etc/$name/#g" \
        -e "s#/var/lib/gncweb#$state#g" -e "s#/var/backups/gncweb#/var/backups/$name#g" -e "s#gncweb\.service#$name.service#g" -e "s#gncweb-failed@#$name-failed@#g" \
        -e "s#^\(User\|Group\|StateDirectory\)=gncweb\$#\1=$name#" \
        -e "s#^OnCalendar=.*#&${zone:+ $zone}#" "$1"
}
if [[ ! -e $config ]]; then
    say "Writing an example $config"
    install -d -m 755 "/etc/$name"
    localize "$release/web/deploy/gncweb.env.example" | install -o root -g "$name" -m 640 /dev/stdin "$config"
fi

zone=$(sed -n "s/^TZ=[\"']\?\([A-Za-z0-9_+/-]*\)[\"']\?\$/\1/p" "$config" | tail -1)
systemd-analyze calendar "03:30${zone:+ $zone}" >/dev/null 2>&1 || fail "$config has a TZ that is not a time zone: $zone"

switch() { # Atomic: the link always points at a whole release.
    ln -sfn "$1" "$current.new"
    mv -T "$current.new" "$current"
    [[ -L $engine ]] || ln -s "$current/gnucash" "$engine"
    local unit
    for unit in "${units[@]}"; do
        [[ -f $1/web/deploy/$unit ]] || continue
        localize "$1/web/deploy/$unit" | install -m 644 /dev/stdin "/etc/systemd/system/$name${unit#gncweb}"
    done
    systemctl daemon-reload
}

# The server refuses these too. Asking here gives a first run a clear end instead of a failure.
unfilled() { grep -E '^GNCWEB_(CF_TEAM|CF_AUD|ADMIN_EMAIL)=' "$release/web/deploy/gncweb.env.example" | grep -qxFf - "$config"; }

# Asked before anything is stopped. The server refuses it too.
if grep -Eq '^[[:space:]]*GNCWEB_DEV_USER=.' "$config" && ! grep -qx 'GNCWEB_REHEARSAL=1' "$config"; then
    fail "GNCWEB_DEV_USER lets people in without signing in. Take it out of $config."
fi

timers=("$name-backup.timer" "$name-maintenance.timer")
previous=
[[ ! -L $current ]] || previous=$(readlink "$current")

if [[ $start == 0 || -z $previous ]] || unfilled; then
    [[ $start == 1 || -z $previous || $previous == "$release" ]] || fail "--no-start cannot upgrade an installation."
    if [[ -z $previous ]]; then
        switch "$release"
    fi
    # Not enabled while the example is unchanged: a first start would make its address the admin.
    if unfilled; then start=0; else
        systemctl enable --quiet "$name.service" "${timers[@]}"
    fi
    if [[ $start == 0 ]]; then
        say "Installed $version. Not started: fill in $config, then run this again."
        exit 0
    fi
    previous=$release
fi

with_settings() { # USER COMMAND...: with exactly the environment that systemd gives the server.
    systemd-run --quiet --pipe --wait --collect --expand-environment=no --service-type=exec \
        -p User="$1" -p UMask=0077 -p WorkingDirectory="$current" \
        -p Environment="GNUCASH_PREFIX=$engine" -p EnvironmentFile="$config" -- "${@:2}" 9>&-
}
as_service() { with_settings "$name" "$@"; }
# While this file is there the server refuses changes, because a rollback would lose them.
# shellcheck disable=SC2016
trial() { as_service bash -c "$1"' "$GNCWEB_DATA/on-trial"'; }

healthy() { # The web server, the engine with the book open, and the UI all answer.
    local end=$((SECONDS + 150)) answer=
    while [[ $SECONDS -lt $end ]]; do
        if answer=$(as_service python3 -m web.api.control check 2>&1); then
            sleep 2
            if systemctl is-active --quiet "$name.service"; then return 0; fi
        fi
        if systemctl is-failed --quiet "$name.service"; then break; fi
        sleep 1
    done
    echo "$answer" >&2
    journalctl -u "$name.service" --no-pager -o cat -n 30 >&2
    return 1
}

# While an upgrade is under way this names the old release and its backup, so that the next run
# can still go back after a power cut.
pending=$base/upgrade-in-progress
undo=0 switched=0 backup=
put_back() { # The book and app.db as they were before the upgrade.
    local aside
    aside=before-rollback-$(date -u +%Y%m%dT%H%M%SZ)
    # shellcheck disable=SC2016  # Expanded by the inner shell, which has the settings.
    as_service bash -euc '
        keep() { mkdir -p "$1/$aside"; for f in "$2" "$2-wal" "$2-shm"; do [[ ! -e $f ]] || mv "$f" "$1/$aside/"; done; }
        aside=$2 book=$GNCWEB_BOOK.restored app=$GNCWEB_DATA/app.db.restored
        trap "rm -f \"\$book\" \"\$app\"" EXIT
        # Copied in full before anything is moved, so that a full disk changes nothing.
        cp "$1/book.gnucash" "$book"
        cp "$1/app.db" "$app"
        sync "$book" "$app"
        keep "$(dirname "$GNCWEB_BOOK")" "$GNCWEB_BOOK"
        keep "$GNCWEB_DATA" "$GNCWEB_DATA/app.db"
        mv "$book" "$GNCWEB_BOOK"
        mv "$app" "$GNCWEB_DATA/app.db"
        echo "Restored $1. The newer files are in $aside, beside the restored ones."
    ' restore "$backup" "$aside"
}
roll_back() {
    local status=$? restored=1
    trap - EXIT
    [[ $undo == 1 ]] || exit "$status"
    set +e
    say "Going back to $(basename "$previous")"
    systemctl stop "$name.service"
    if [[ $switched == 1 ]]; then
        put_back || restored=0
        switch "$previous"
    fi
    if [[ $restored == 1 ]]; then
        rm -f "$pending"
        sync "$base"
        trial "rm -f"
    fi
    systemctl reset-failed "$name.service" 2>/dev/null
    systemctl start "$name.service" "${timers[@]}"
    if [[ $restored == 0 ]]; then
        echo "Error: $version was not installed, and the backup could not be put back: $backup" >&2
        echo "Nobody can change anything until that is done. Make room on the disk, then run this again." >&2
    elif healthy; then
        echo "Error: $version was not installed. $(basename "$previous") is running again." >&2
    else
        echo "Error: $version was not installed, and the old release does not start either." >&2
    fi
    exit $((switched ? 3 : 1))
}
trap roll_back EXIT

# shellcheck disable=SC2016
if [[ -f $pending ]] && trial "test -e"; then
    # Nothing could be changed since that backup was made, so it is still exact.
    { read -r previous && read -r backup; } <"$pending"
    [[ -d $previous && -d $backup ]] || fail "$pending names $previous and $backup, but they are not both there."
    say "An upgrade from $(basename "$previous") was interrupted. Carrying on"
    undo=1 switched=1
    systemctl stop "${timers[@]}" "$name.service"
    put_back  # It may have been cut off while going back, with a file missing.
elif ! as_service bash -c '[[ -f $GNCWEB_DATA/app.db ]]'; then
    # An empty book, or an empty list of users, must never take the place of a lost one.
    with_settings root bash -c '! compgen -G "$GNCWEB_BACKUPS/2*" >/dev/null' ||
        fail "app.db is missing, but there are backups. Restore one first: see web/deploy/README.md."
    # Never started before. Only now may a missing book mean that a new one is wanted.
    as_service bash -c '[[ -e $GNCWEB_BOOK ]] || {
        . web/env.sh
        python3 -c "import sys; from web.engine.book import Book; Book.create(sys.argv[1]).close()" "$GNCWEB_BOOK"
        echo "Made an empty book: $GNCWEB_BOOK"
    }'
    [[ $previous == "$release" ]] || { switch "$release"; previous=$release; }
elif [[ $previous != "$release" ]]; then
    say "Upgrading from $(basename "$previous")"
    undo=1
    systemctl stop "${timers[@]}" "$name.service"
    backup=$(with_settings root "$current/web/deploy/backup.sh" | sed -n 's/^Saved //p')
    [[ -n $backup ]] || fail "The backup did not work, so nothing was changed."
    say "Backed up to $backup"
    rm -f "$pending"  # An older one would name an older backup.
    sync "$base"
    trial touch
    trial sync
    printf '%s\n' "$previous" "$backup" >"$pending.new"
    sync "$pending.new"
    mv "$pending.new" "$pending"
    switched=1
fi
switch "$release"
systemctl reset-failed "$name.service" 2>/dev/null || true
systemctl restart "$name.service"
healthy || fail "The server is not healthy."
undo=0  # Before changes are allowed, so that none can be lost.
rm -f "$pending"
sync "$base"
trial "rm -f"
systemctl enable --quiet "$name.service" "${timers[@]}"
systemctl start "${timers[@]}"
# Not one of those timers: an older release does not have it. It does nothing until it is set up.
systemctl enable --quiet --now "$name-update.timer"

# Keep the three newest releases, and always the one in use and the one before it.
find "$base/releases" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | sort -rV | tail -n +4 | while read -r old; do
    [[ $base/releases/$old == "$release" || $base/releases/$old == "$previous" ]] || rm -rf "${base:?}/releases/$old"
done
say "$version is running."
