#!/bin/bash
# Snapshot the book and app.db while the server runs. Reads the same environment file.
# Old backups are removed only after a new one has passed its check.
#
# The service runs this as root, so that the backups belong to root and the web server can
# read them but not remove them. Everything that opens the book still runs as its owner.
set -euo pipefail
umask 077

: "${GNCWEB_BOOK:?}" "${GNCWEB_DATA:?}"

snapshot() { # source, name, a table it must contain
    # sqlite3 would create a missing source and back up nothing.
    [[ -f $1 ]] || { echo "Missing: $1" >&2; exit 1; }
    # Reading first holds one view of the file. Without it, every change made meanwhile
    # starts the copy again, and a busy book is never finished.
    sqlite3 -bail -cmd '.timeout 30000' "$1" 'BEGIN; SELECT count(*) FROM sqlite_master;' \
        ".backup '$2'" >/dev/null
    # The copy still names the running server as the one using the book, so another machine
    # would refuse to open it. Nothing uses the copy, so clear that, here and never in the book.
    local locked
    locked=$(sqlite3 -bail "$2" "SELECT count(*) FROM sqlite_master WHERE name = 'gnclock';")
    if [[ $locked == 1 ]]; then
        # Leaving write-ahead mode puts the change in the file itself. Opening it turns that on again.
        sqlite3 -bail "$2" 'DELETE FROM gnclock; PRAGMA journal_mode = DELETE;' >/dev/null
    fi
    local check
    check=$(sqlite3 -bail "$2" 'PRAGMA integrity_check;')
    [[ $check == ok ]] || { echo "Damaged: $1: $check" >&2; exit 1; }
    sqlite3 -bail "$2" "SELECT 1 FROM $3 LIMIT 1;" >/dev/null
}

if [[ ${1:-} == --snapshot ]]; then
    cd "$2"
    snapshot "$GNCWEB_BOOK" book.gnucash books
    snapshot "$GNCWEB_DATA/app.db" app.db users
    sha256sum book.gnucash app.db >SHA256SUMS
    # The files that this app.db speaks of. An app.db from before there were any has no such table.
    if [[ $(sqlite3 -bail app.db "SELECT count(*) FROM sqlite_master WHERE name = 'attachments';") == 1 ]]; then
        sqlite3 -bail app.db 'SELECT DISTINCT sha256 FROM attachments;' >files.txt
    else
        : >files.txt
    fi
    exit
fi

: "${GNCWEB_BACKUPS:?}"
keep=${GNCWEB_BACKUPS_KEEP:-30}
[[ $keep =~ ^[1-9][0-9]*$ ]] || { echo "GNCWEB_BACKUPS_KEEP must be 1 or more" >&2; exit 2; }

as_owner=()
service=
if [[ $EUID == 0 ]]; then
    service=$(stat -c %u "$GNCWEB_DATA")
    group=$(stat -c %g "$GNCWEB_DATA")
    [[ $service != 0 ]] || { echo "$GNCWEB_DATA must belong to the service user" >&2; exit 1; }
    as_owner=(setpriv --reuid="$service" --regid="$group" --clear-groups --no-new-privs)
fi

enter() { # Go to a backup folder. In a folder of its own, the web server could remove backups.
    local folder
    for folder in "$1" "$(dirname "$1")"; do
        [[ -z $service || $(stat -c %u "$folder") != "$service" ]] ||
            { echo "$folder belongs to the web server's user. Keep backups in a folder of root's." >&2; exit 1; }
    done
    cd "$1"
}

failed=0
store_files() { # Attached files never change, so all backups in this folder share one copy of each.
    # A lost receipt must not stop the backup of the book. It is reported, and the script fails at the end.
    local file
    while read -r file; do
        [[ $file =~ ^[0-9a-f]{64}$ ]] || { echo "Not a file name: $file" >&2; exit 1; }
        [[ ! -e files/$file ]] || continue
        mkdir -p files
        # Read as the owner, so that a link put there cannot make root copy something else. Only an
        # ordinary file: a pipe or a device would never end.
        # shellcheck disable=SC2016  # Expanded by the inner shell.
        "${as_owner[@]}" bash -c '[[ -f $1 ]] && exec cat -- "$1"' _ "$GNCWEB_DATA/files/$file" >files/.partial ||
            { echo "An attached file is missing or could not be copied: $file" >&2; failed=1; continue; }
        [[ $(sha256sum <files/.partial) == "$file  -" ]] || { echo "Damaged: $file" >&2; failed=1; continue; }
        if [[ -n $service && $1 == readable ]]; then
            chgrp "$group" files files/.partial
            chmod 750 files
            chmod 640 files/.partial
        fi
        sync files/.partial
        mv files/.partial "files/$file"
    done <"$work/files.txt"
    rm -f files/.partial
}

store() { # Copy the snapshot into this folder, check the copy, and remove old ones.
    store_files "$1"
    rm -rf .partial
    mkdir .partial
    cp --no-dereference "$work"/{book.gnucash,app.db,SHA256SUMS} .partial/
    (cd .partial && sha256sum --quiet -c SHA256SUMS)
    if [[ -n $service && $1 == readable ]]; then
        chgrp -R "$group" .partial
        chmod -R u=rwX,g=rX,o= .partial
    fi
    sync -f .partial
    [[ ! -e $name ]] || { echo "$name already exists" >&2; exit 1; }
    mv .partial "$name"
    # Names sort by age. Anything not named by this script is left alone.
    find . -maxdepth 1 -type d -regextype posix-extended -regex '\./[0-9]{8}T[0-9]{6}Z' -printf '%f\n' |
        sort -r | tail -n "+$((keep + 1))" | while read -r old; do
            rm -rf -- "./$old"
            echo "Removed $old from $PWD"
        done
}

if [[ ! -d $GNCWEB_BACKUPS ]]; then
    mkdir -p "$GNCWEB_BACKUPS"
    if [[ -n $service ]]; then
        chgrp "$group" "$GNCWEB_BACKUPS"
        chmod 750 "$GNCWEB_BACKUPS"
    fi
fi
enter "$GNCWEB_BACKUPS"
exec 9>.lock
flock -n 9 || { echo "Another backup is running" >&2; exit 1; }

work=$(mktemp -d /var/tmp/gncweb-backup.XXXXXX)
trap 'rm -rf "$work" .partial' EXIT  # Half a copy would keep a full disk full.
if [[ -n $service ]]; then chown "$service" "$work"; fi
"${as_owner[@]}" "$(readlink -f "$0")" --snapshot "$work"

name=$(date -u +%Y%m%dT%H%M%SZ)
store readable
echo "Saved $GNCWEB_BACKUPS/$name"

[[ -n ${GNCWEB_BACKUPS_COPY:-} ]] || exit "$failed"
# Not created here: if it is on a disk or share that is not mounted, this must fail.
enter "$GNCWEB_BACKUPS_COPY"
store private
echo "Copied to $GNCWEB_BACKUPS_COPY/$name"
exit "$failed"
