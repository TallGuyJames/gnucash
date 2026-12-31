#!/bin/bash
# Try a release for real: install, upgrade, failed upgrades, backup and daily job.
#
#   rehearse.sh FILE.tar.gz      as root, on a Debian 13 machine with systemd
#
# The release must be built for the prefix /opt/gncweb-rehearsal-engine, so that it cannot
# touch a real installation. Everything it makes is named gncweb-rehearsal and is removed at
# the end. Port 8941. For two at once, set NAME and PORT, and build for the prefix /opt/NAME-engine.
set -euo pipefail
name=${NAME:-gncweb-rehearsal} port=${PORT:-8941} archive=$(realpath "$1")
here=$(dirname "$(readlink -f "$0")")
installer=$here/../../deploy/install_release.sh
state=/var/lib/$name backups=/var/backups/$name url=http://127.0.0.1:$port
work=$(mktemp -d)

remove() {
    systemctl disable --quiet --now $name.service $name-backup.timer $name-maintenance.timer $name-update.timer 2>/dev/null || true
    rm -rf "/opt/${name:?}" "/etc/${name:?}" "${state:?}" "${backups:?}" "${backups:?}-second" /etc/systemd/system/$name{,-backup,-maintenance,-update}.{service,timer} \
        /etc/systemd/system/$name-failed@.service{,.d}
    rm -f /opt/$name-engine "/run/$name-install.lock"
    systemctl daemon-reload
    systemctl reset-failed "$name*" 2>/dev/null || true
    ! id $name >/dev/null 2>&1 || userdel $name
}
[[ ! -e /opt/$name && ! -e $state && ! -e $backups ]] || { echo "Left over from an earlier rehearsal: /opt/$name, $state or $backups" >&2; exit 1; }
# shellcheck disable=SC2154  # Set inside the trap.
trap 'status=$?; remove; rm -rf "$work"; [[ $status == 0 ]] || echo "FAILED at line $LINENO"; exit $status' EXIT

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
    -e '$a GNCWEB_START_TIMEOUT=60' \
    -e '$a GNCWEB_DEV_USER=dev@example.com' /etc/$name/gncweb.env
must_not "$archive"
is "the sign-in bypass is refused" "$(grep -c 'without signing in' "$work/log") $(systemctl is-active $name || true)" "1 inactive"
# Only the server's own check is left when somebody edits the settings later.
if (cd /opt/$name/current && GNCWEB_BOOK=/x GNCWEB_DATA=/x GNCWEB_DEV_USER=dev@example.com python3 -c \
    'from web.api.settings import Settings; Settings.from_env()') 2>/dev/null; then bad "the server accepts the sign-in bypass"; fi
echo GNCWEB_REHEARSAL=1 >>/etc/$name/gncweb.env
settings=$(sha256sum /etc/$name/gncweb.env)

must "$archive"
is "running" "$(running) $(count)" "$first 0"
is "settings with spaces arrive whole" "$(ask me | python3 -c 'import json, sys; print(json.load(sys.stdin)["instance_name"])')" "Example Company"
is "files are private" "$(stat -c '%a %U' $state $state/book.gnucash /etc/$name/gncweb.env | tr '\n' ' ')" \
    "700 $name 600 $name 640 root "
is "too much memory ends one process, and never slows everybody" "$(systemctl show $name -p MemoryHigh -p MemoryMax -p OOMPolicy | sort | tr '\n' ' ')" \
    "MemoryHigh=infinity MemoryMax=1572864000 OOMPolicy=continue "
add Checking
must "$archive"
is "running it again keeps the book" "$(count)" 1

must "$work/90.1.tar.gz"
is "upgrade" "$(running) $(count) $(find $backups -mindepth 1 -maxdepth 1 -name '2*' | wc -l)" "90.1 1 1"
add Savings

must_not "$work/90.5.tar.gz"
is "damaged file is refused" "$(running) $(count)" "90.1 2"

must_not "$work/90.2.tar.gz"
is "server that cannot start: back to the old one" "$(running) $(count)" "90.1 2"

must_not "$work/90.3.tar.gz"
is "engine that cannot start: back, with app.db restored" "$(running) $(count)" "90.1 2"
is "newer files are set aside" "$(sqlite3 "$(find $state/data -path '*before-rollback*/app.db' | sort | tail -1)" \
    "SELECT count(*) FROM migrations WHERE name = '9999_newer'")" 1

# The new server answers while the installer still waits for the UI.
(
    end=$((SECONDS + 200))
    until [[ $(running) == 90.4 ]] && curl -sf "$url/healthz" >/dev/null; do
        [[ $SECONDS -lt $end ]] || exit 1
        sleep 0.2
    done
    curl -s -o "$work/refused" -w '%{http_code}' -H "Origin: $url" -H 'Content-Type: application/json' \
        -d '{"name": "Lost", "type": "BANK"}' "$url/api/v1/accounts" >"$work/code"
    count >"$work/seen"
) &
must_not "$work/90.4.tar.gz"
wait
is "missing UI: back to the old one" "$(running) $(count)" "90.1 2"
is "no changes while a release is tried, only reading" \
    "$(<"$work/code") $(<"$work/seen") $(grep -c 'being updated' "$work/refused")" "503 2 1"
add Cash
is "changes work again after going back" "$(count)" 3

# A power cut: the installer and the server die at once, at the worst moments.
cut() { # FILE UNTIL-COMMAND
    setsid "$installer" --name $name "$1" >"$work/log" 2>&1 &
    local group=$! end=$((SECONDS + 200))
    until eval "$2"; do [[ $SECONDS -lt $end ]] || bad "never got to: $2"; sleep 0.05; done
    kill -9 -- -$group
    systemctl kill --signal=KILL $name.service 2>/dev/null || true
    wait $group 2>/dev/null || true
    sleep 1
    systemctl stop $name.service
    systemctl reset-failed $name.service 2>/dev/null || true
    systemctl start $name.service || true  # As at boot.
}
cut "$work/90.3.tar.gz" '[[ $(running) == 90.3 ]]'
must_not "$work/90.3.tar.gz"
is "power cut while a broken release is tried: still goes back" "$(running) $(count)" "90.1 3"
asides() { find $state -name 'before-rollback-*' | wc -l; }
# shellcheck disable=SC2034  # Used by the next line, inside cut.
before=$(asides)
cut "$work/90.3.tar.gz" '[[ $(asides) -gt $before ]]'
must_not "$work/90.3.tar.gz"
is "power cut while going back" "$(running) $(count)" "90.1 3"
cut "$work/90.3.tar.gz" '[[ $(running) == 90.3 ]]'
systemctl stop $name.service
mv $state/data/app.db $state/data/cut-off-here  # The moment between moving it away and putting it back.
must "$archive"
is "power cut while going back, then a good release" "$(running) $(count) $(ask 'audit?op=accounts.create' | grep -o '"op"' | wc -l)" "$first 3 3"
must "$work/90.1.tar.gz"
cut "$work/90.4.tar.gz" 'systemctl is-active --quiet $name && [[ $(running) == 90.4 ]]'
must_not "$work/90.4.tar.gz"
add Drawer
is "power cut, then changes are allowed again" "$(running) $(count) $(find /opt/$name -maxdepth 1 -name "upgrade*" | wc -l)" "90.1 4 0"

echo GNCWEB_BACKUPS_KEEP=0 >>/etc/$name/gncweb.env
must_not "$archive"
is "no backup, no upgrade" "$(running) $(count)" "90.1 4"
sed -i '$d' /etc/$name/gncweb.env
must "$archive"
add Vault
is "going to another release still works" "$(running) $(count)" "$first 5"
is "settings are untouched" "$(sha256sum /etc/$name/gncweb.env)" "$settings"

id=$(ask reports/balance_sheet/run -d '{}' | python3 -c 'import json, sys; print(json.load(sys.stdin)["id"])')
is "a report" "$(ask "reports/pages/$id" | grep -c '<title>Balance sheet</title>')" 1
made() { python3 -c 'import json, sys; print(json.load(sys.stdin)["id"])'; }
sales=$(ask accounts -d '{"name": "Sales", "type": "INCOME"}' | made)
customer=$(ask customers -d '{"name": "Example Customer"}' | made)
id=$(ask invoices -d "{\"owner_id\": \"$customer\", \"date_opened\": \"2026-01-05\",
    \"lines\": [{\"account_id\": \"$sales\", \"description\": \"Work\", \"price\": \"20.00\"}]}" | made)
is "an invoice as PDF" "$(ask "invoices/$id.pdf" | head -c 5)" "%PDF-"
printf '%%PDF-1.7 a receipt' >"$work/receipt"
file=$(curl -sSf -H "Origin: $url" -H 'Content-Type: application/octet-stream' --data-binary @"$work/receipt" \
    "$url/api/v1/attachments?kind=invoice&object_id=$id&name=Receipt.pdf" | made)
is "an attached file" "$(ask "attachments/$file/file")" "$(<"$work/receipt")"
food=$(ask accounts -d '{"name": "Food", "type": "EXPENSE"}' | made)
bank=$(ask accounts | python3 -c 'import json, sys; print(next(a["id"] for a in json.load(sys.stdin)["items"] if a["name"] == "Checking"))')
ask scheduled -d "{\"name\": \"Lunch\", \"frequency\": \"monthly\", \"start_date\": \"$(TZ=America/Chicago date +%F)\", \"auto_create\": true,
    \"splits\": [{\"account_id\": \"$food\", \"value\": \"12.50\"}, {\"account_id\": \"$bank\", \"value\": \"-12.50\"}]}" >/dev/null
systemctl start $name-backup.service $name-maintenance.service
is "daily job" "$(ask 'audit?email=maintenance' | grep -c scheduled.run_automatic)" 1
newest=$(find $backups -mindepth 1 -maxdepth 1 -name '2*' | sort | tail -1)
is "backups belong to root" "$(stat -c '%U %G %a' $backups "$newest" "$newest/book.gnucash" | tr '\n' ' ')" \
    "root $name 750 root $name 750 root $name 640 "
if runuser -u $name -- rm -rf "$newest" 2>/dev/null; then bad "the web server must not remove a backup"; fi
is "the web server can read a backup but not remove it" \
    "$(cd "$newest" && runuser -u $name -- sha256sum --quiet -c SHA256SUMS && ls | wc -l)" 3
is "timers use the time zone of the settings" "$(systemctl show $name-backup.timer $name-maintenance.timer -p TimersCalendar | grep -o '0[0-9]:[0-9:]* America/Chicago')" \
    $'03:30:00 America/Chicago\n04:30:00 America/Chicago'
is "timers" "$(systemctl is-active $name-backup.timer $name-maintenance.timer | tr '\n' ' ')" "active active "
is "stops cleanly" "$(systemctl stop $name && sqlite3 $state/book.gnucash 'SELECT count(*) FROM gnclock')" 0
# shellcheck disable=SC2016  # Expanded when the unit fails.
echo 'GNCWEB_ON_FAILURE=echo "$GNCWEB_FAILED" >>$GNCWEB_DATA/alerts' >>/etc/$name/gncweb.env
mkdir -p /etc/systemd/system/$name-failed@.service.d
printf '[Service]\nReadWritePaths=%s\n' $state >/etc/systemd/system/$name-failed@.service.d/test.conf
systemctl daemon-reload
if systemctl start $name-maintenance.service 2>/dev/null; then bad "the daily job must fail while the server is down"; fi
pass "daily job reports a stopped server"
second=$backups-second
echo GNCWEB_BACKUPS_COPY=$second >>/etc/$name/gncweb.env
if systemctl start $name-backup.service 2>/dev/null; then bad "a missing second folder must be noticed"; fi
command install -d -o $name $second
sleep 1.1
if systemctl start $name-backup.service 2>/dev/null; then bad "a folder of the web server must be refused"; fi
chown root $second
sleep 1.1  # Backups are named to the second.
systemctl start $name-backup.service
is "second backup folder" "$(find $second -name book.gnucash | wc -l)" 1
for _ in {1..50}; do [[ $(wc -l <$state/data/alerts || true) != 3 ]] || break; sleep 0.1; done
is "failures run the command" "$(sort -u $state/data/alerts | tr '\n' ' ')" "$name-backup $name-maintenance "

# With Cloudflare sign-in, as in real use. No token: nobody can sign in here.
sed -i -e '/GNCWEB_DEV_USER/d' -e '/GNCWEB_REHEARSAL/d' -e '/GNCWEB_ON_FAILURE/d' -e '/GNCWEB_BACKUPS_COPY/d' /etc/$name/gncweb.env
printf '%s\n' GNCWEB_CF_TEAM=rehearsal "GNCWEB_CF_AUD=$(printf 'a%.0s' {1..64})" GNCWEB_ADMIN_EMAIL=owner@rehearsal.test >>/etc/$name/gncweb.env
accounts() { (cd /opt/$name/current && runuser -u $name -- env GNCWEB_DATA=$state/data GNCWEB_PORT=$port \
    python3 -m web.api.control check) | python3 -c 'import json, sys; print(json.load(sys.stdin)["accounts"])'; }
must "$archive"
is "Cloudflare sign-in: installs" "$(running) $(accounts)" "$first 7"
is "Cloudflare sign-in: closed without a token" \
    "$(for path in / /api/v1/me /healthz; do curl -s -o /dev/null -w '%{http_code} ' "$url$path"; done)" "401 401 200 "
must "$work/90.1.tar.gz"
is "Cloudflare sign-in: upgrades" "$(running) $(accounts)" "90.1 7"
must_not "$work/90.2.tar.gz"
is "Cloudflare sign-in: goes back" "$(running) $(accounts) $(find $state/data -name on-trial | wc -l)" "90.1 7 0"

# Everything is lost except a backup and the settings. These are the steps in web/deploy/README.md.
newest=$(find $backups -mindepth 1 -maxdepth 1 -name '2*' | sort | tail -1)
id=$(basename "$newest")
cp -r "$newest" "$work/saved"
cp -r $backups/files "$work/files"
cp /etc/$name/gncweb.env "$work/saved.env"
remove
is "empty machine" "$(ls -d /opt/$name $state $backups /etc/$name 2>/dev/null | wc -l)" 0
must "$archive"
is "a new machine waits for settings" "$(grep -c 'Not started' "$work/log")" 1
cp "$work/saved.env" /etc/$name/gncweb.env
chown root:$name /etc/$name/gncweb.env && chmod 640 /etc/$name/gncweb.env
mkdir -p $backups
cp -r "$work/saved" "$backups/$id"
cp -r "$work/files" $backups/
must_not "$archive"
is "no empty book in place of a lost one" "$(grep -c 'there are backups' "$work/log") $(find $state -name "book*" | wc -l)" "1 0"
systemctl stop $name
(cd "$backups/$id" && sha256sum --quiet -c SHA256SUMS)
cd $state
aside=before-restore-$(date +%Y%m%dT%H%M%S)
command install -d -o $name -g $name -m 700 data "$aside"
find . data -maxdepth 1 \( -name 'book.gnucash*' -o -name 'app.db*' -o -name files \) -exec mv -t "$aside" {} +
command install -o $name -g $name -m 600 "$backups/$id/book.gnucash" book.gnucash
command install -o $name -g $name -m 600 "$backups/$id/app.db" data/app.db
command install -d -o $name -g $name -m 700 data/files
# shellcheck disable=SC2033  # find runs the real install.
find $backups/files -type f -name '[0-9a-f]*' -exec install -o $name -g $name -m 600 -t data/files {} +
cd /
is "the attached file is back" "$(cat $state/data/files/*) $(stat -c '%a %U' $state/data/files/*)" "$(<"$work/receipt") 600 $name"
must "$archive"
is "restored on an empty machine" "$(running) $(accounts) $(sqlite3 $state/data/app.db 'SELECT group_concat(email) FROM (SELECT email FROM users ORDER BY email)')" \
    "$first 7 dev@example.com"
systemctl start $name-backup.service
pass "backups work after a restore"

# Each example value alone makes the installer wait.
for line in GNCWEB_CF_TEAM=example GNCWEB_CF_AUD=replace-with-the-application-audience-tag GNCWEB_ADMIN_EMAIL=admin@example.com; do
    sed "s/^${line%%=*}=.*/$line/" "$work/saved.env" >/etc/$name/gncweb.env
    must "$archive"
    is "refused: $line" "$(grep -c 'Not started' "$work/log")" 1
done
echo "All good."
