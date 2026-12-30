#!/bin/bash
# Snapshot the book and app.db while the server runs. Reads the same environment file.
# Old backups are removed only after a new one has passed its check.
set -euo pipefail
umask 077

: "${GNCWEB_BOOK:?}" "${GNCWEB_DATA:?}" "${GNCWEB_BACKUPS:?}"
keep=${GNCWEB_BACKUPS_KEEP:-30}
[[ $keep =~ ^[1-9][0-9]*$ ]] || { echo "GNCWEB_BACKUPS_KEEP must be 1 or more" >&2; exit 2; }

mkdir -p "$GNCWEB_BACKUPS"
cd "$GNCWEB_BACKUPS"
exec 9>.lock
flock -n 9 || { echo "Another backup is running" >&2; exit 1; }
rm -rf .partial
mkdir .partial

snapshot() { # source, name, a table it must contain
    # sqlite3 would create a missing source and back up nothing.
    [[ -f $1 ]] || { echo "Missing: $1" >&2; exit 1; }
    # Reading first holds one view of the file. Without it, every change made meanwhile
    # starts the copy again, and a busy book is never finished.
    sqlite3 -bail -cmd '.timeout 30000' "$1" 'BEGIN; SELECT count(*) FROM sqlite_master;' \
        ".backup '.partial/$2'" >/dev/null
    # The copy still names the running server as the one using the book, so another machine
    # would refuse to open it. Nothing uses the copy, so clear that, here and never in the book.
    local locked
    locked=$(sqlite3 -bail ".partial/$2" "SELECT count(*) FROM sqlite_master WHERE name = 'gnclock';")
    if [[ $locked == 1 ]]; then
        # Leaving write-ahead mode puts the change in the file itself. Opening it turns that on again.
        sqlite3 -bail ".partial/$2" 'DELETE FROM gnclock; PRAGMA journal_mode = DELETE;' >/dev/null
    fi
    local check
    check=$(sqlite3 -bail ".partial/$2" 'PRAGMA integrity_check;')
    [[ $check == ok ]] || { echo "Damaged: $1: $check" >&2; exit 1; }
    sqlite3 -bail ".partial/$2" "SELECT 1 FROM $3 LIMIT 1;" >/dev/null
}

snapshot "$GNCWEB_BOOK" book.gnucash books
snapshot "$GNCWEB_DATA/app.db" app.db users
(cd .partial && sha256sum book.gnucash app.db >SHA256SUMS)
sync -f .partial

name=$(date -u +%Y%m%dT%H%M%SZ)
[[ ! -e $name ]] || { echo "$name already exists" >&2; exit 1; }
mv .partial "$name"
echo "Saved $GNCWEB_BACKUPS/$name"

prune() { # Names sort by age. Anything not named by this script is left alone.
    find . -maxdepth 1 -type d -regextype posix-extended -regex '\./[0-9]{8}T[0-9]{6}Z' -printf '%f\n' |
        sort -r | tail -n "+$((keep + 1))" | while read -r old; do
            rm -rf -- "./$old"
            echo "Removed $old from $PWD"
        done
}
prune

[[ -n ${GNCWEB_BACKUPS_COPY:-} ]] || exit 0
# Not created here: if it is on a disk or share that is not mounted, this must fail.
cd "$GNCWEB_BACKUPS_COPY"
rm -rf .partial
cp -r "$GNCWEB_BACKUPS/$name" .partial
(cd .partial && sha256sum --quiet -c SHA256SUMS)
sync -f .partial
mv .partial "$name"
echo "Copied to $GNCWEB_BACKUPS_COPY/$name"
prune
