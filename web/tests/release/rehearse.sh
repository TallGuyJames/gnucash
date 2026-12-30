#!/bin/bash
# Try a release for real: install, upgrade, failed upgrades, backup and daily job.
#
#   rehearse.sh FILE.tar.gz      as root, on a Debian 13 machine with systemd
#
# The release must be built for the prefix /opt/gncweb-rehearsal-engine, so that it cannot
# touch a real installation. Everything it makes is named gncweb-rehearsal and is removed at
# the end. Port 8941.
set -euo pipefail
name=gncweb-rehearsal port=8941 archive=$(realpath "$1")
here=$(dirname "$(readlink -f "$0")")
installer=$here/../../deploy/install_release.sh
state=/var/lib/$name url=http://127.0.0.1:$port
work=$(mktemp -d)

clean() {
    systemctl disable --quiet --now $name.service $name-backup.timer $name-maintenance.timer 2>/dev/null || true
    rm -rf "/opt/${name:?}" "/etc/${name:?}" "${state:?}" /etc/systemd/system/$name{,-backup,-maintenance}.{service,timer} \
        /etc/systemd/system/$name-failed@.service{,.d}
    rm -f /opt/$name-engine "/run/$name-install.lock"
    systemctl daemon-reload
    systemctl reset-failed "$name*" 2>/dev/null || true
    ! id $name >/dev/null 2>&1 || userdel $name
    rm -rf "$work"
}
[[ ! -e /opt/$name && ! -e $state ]] || { echo "Left over from an earlier rehearsal: /opt/$name or $state" >&2; exit 1; }
# shellcheck disable=SC2154  # Set inside the trap.
trap 'status=$?; clean; [[ $status == 0 ]] || echo "FAILED at line $LINENO"; exit $status' EXIT

pass() { echo "ok    $*"; }
bad() { echo "WRONG $*" >&2; exit 1; }
is() { [[ $2 == "$3" ]] || bad "$1: expected '$3', got '$2'"; pass "$1"; }
install() { "$installer" --name $name "$1" >"$work/log" 2>&1; }
must() { install "$1" || { cat "$work/log"; bad "installing $(basename "$1")"; }; }
must_not() { if install "$1"; then cat "$work/log"; bad "$(basename "$1") should have been refused"; fi; }
running() { basename "$(readlink /opt/$name/current)"; }
ask() { curl -sSf -H "Origin: $url" -H 'Content-Type: application/json' "$url/api/v1/$1" "${@:2}"; }
count() { ask accounts | python3 -c 'import json, sys; print(len(json.load(sys.stdin)["items"]))'; }
add() { ask accounts -d "{\"name\": \"$1\", \"type\": \"BANK\"}" >/dev/null; }

variant() { # VERSION SHELL-CODE: the same release with something changed
    local folder=$work/gncweb-$1
    mkdir "$folder"
    tar -xzf "$archive" --strip-components=1 -C "$folder"
    echo "$1" >"$folder/VERSION"
    (cd "$folder" && find web -name __pycache__ -prune -exec rm -rf {} + && eval "$2")
    tar -czf "$work/$1.tar.gz" -C "$work" "gncweb-$1"
    (cd "$work" && sha256sum "$1.tar.gz" >"$1.tar.gz.sha256")
    rm -rf "$folder"
}
variant 90.1 true
variant 90.2 'echo "import nothing_like_this" >>web/api/app.py'
variant 90.3 'echo "CREATE TABLE newer (x);" >web/api/migrations/9999_newer.sql; echo "raise SystemExit(1)" >>web/engine/book.py'
variant 90.4 'rm web/ui/dist/index.html'
variant 90.5 true
echo x >>"$work/90.5.tar.gz"
first=$(tar -xzOf "$archive" --wildcards '*/VERSION')

must "$archive"
is "first run waits for settings" "$(grep -c 'Not started' "$work/log") $(systemctl is-active $name || true)" "1 inactive"
sed -i -e '/GNCWEB_CF_/d' -e '/^GNCWEB_ADMIN_EMAIL/d' -e "s/^GNCWEB_PORT=.*/GNCWEB_PORT=$port/" \
    -e '$a GNCWEB_DEV_USER=dev@example.com' /etc/$name/gncweb.env
settings=$(sha256sum /etc/$name/gncweb.env)

must "$archive"
is "running" "$(running) $(count)" "$first 0"
is "settings with spaces arrive whole" "$(ask me | python3 -c 'import json, sys; print(json.load(sys.stdin)["instance_name"])')" "Example Company"
is "files are private" "$(stat -c '%a %U' $state $state/book.gnucash /etc/$name/gncweb.env | tr '\n' ' ')" \
    "700 $name 600 $name 640 root "
add Checking
must "$archive"
is "running it again keeps the book" "$(count)" 1

must "$work/90.1.tar.gz"
is "upgrade" "$(running) $(count) $(find $state/backups -mindepth 1 -maxdepth 1 -name '2*' | wc -l)" "90.1 1 1"
add Savings

must_not "$work/90.5.tar.gz"
is "damaged file is refused" "$(running) $(count)" "90.1 2"

must_not "$work/90.2.tar.gz"
is "server that cannot start: back to the old one" "$(running) $(count)" "90.1 2"

must_not "$work/90.3.tar.gz"
is "engine that cannot start: back, with app.db restored" "$(running) $(count)" "90.1 2"
is "newer files are set aside" "$(sqlite3 "$(find $state/data -path '*before-rollback*/app.db' | sort | tail -1)" \
    "SELECT count(*) FROM migrations WHERE name = '9999_newer'")" 1

must_not "$work/90.4.tar.gz"
is "missing UI: back to the old one" "$(running) $(count)" "90.1 2"

echo GNCWEB_BACKUPS_KEEP=0 >>/etc/$name/gncweb.env
must_not "$archive"
is "no backup, no upgrade" "$(running) $(count)" "90.1 2"
sed -i '$d' /etc/$name/gncweb.env
must "$archive"
is "going to another release still works" "$(running) $(count)" "$first 2"
is "settings are untouched" "$(sha256sum /etc/$name/gncweb.env)" "$settings"

id=$(ask reports/balance_sheet/run -d '{}' | python3 -c 'import json, sys; print(json.load(sys.stdin)["id"])')
is "a report" "$(ask "reports/pages/$id" | grep -c '<title>Balance sheet</title>')" 1
made() { python3 -c 'import json, sys; print(json.load(sys.stdin)["id"])'; }
sales=$(ask accounts -d '{"name": "Sales", "type": "INCOME"}' | made)
customer=$(ask customers -d '{"name": "Example Customer"}' | made)
id=$(ask invoices -d "{\"owner_id\": \"$customer\", \"date_opened\": \"2026-01-05\",
    \"lines\": [{\"account_id\": \"$sales\", \"description\": \"Work\", \"price\": \"20.00\"}]}" | made)
is "an invoice as PDF" "$(ask "invoices/$id.pdf" | head -c 5)" "%PDF-"
systemctl start $name-backup.service $name-maintenance.service
is "daily job" "$(ask 'audit?email=maintenance' | grep -c scheduled.run_automatic)" 1
is "timers" "$(systemctl is-active $name-backup.timer $name-maintenance.timer | tr '\n' ' ')" "active active "
is "stops cleanly" "$(systemctl stop $name && sqlite3 $state/book.gnucash 'SELECT count(*) FROM gnclock')" 0
# shellcheck disable=SC2016  # Expanded when the unit fails.
echo 'GNCWEB_ON_FAILURE=echo "$GNCWEB_FAILED" >>$GNCWEB_BACKUPS/../alerts' >>/etc/$name/gncweb.env
mkdir -p /etc/systemd/system/$name-failed@.service.d
printf '[Service]\nReadWritePaths=%s\n' $state >/etc/systemd/system/$name-failed@.service.d/test.conf
systemctl daemon-reload
if systemctl start $name-maintenance.service 2>/dev/null; then bad "the daily job must fail while the server is down"; fi
pass "daily job reports a stopped server"
mkdir $state/second
echo GNCWEB_BACKUPS_COPY=$state/second >>/etc/$name/gncweb.env
if systemctl start $name-backup.service 2>/dev/null; then bad "the service user cannot write there yet"; fi
chown $name $state/second
sleep 1.1  # Backups are named to the second.
systemctl start $name-backup.service
is "second backup folder" "$(find $state/second -name book.gnucash | wc -l)" 1
for _ in {1..50}; do [[ $(wc -l <$state/alerts || true) != 2 ]] || break; sleep 0.1; done
is "failures run the command" "$(sort $state/alerts | tr '\n' ' ')" "$name-backup $name-maintenance "
echo "All good."
