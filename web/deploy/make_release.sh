#!/bin/bash
# Pack the engine, the web app and the built UI into one file that needs no build tools.
#
#   make_release.sh BUILD_DIR [OUT_DIR]
#
# Run it as an ordinary user, from a checkout with everything committed. BUILD_DIR is a CMake
# build of the same source, whose CMAKE_INSTALL_PREFIX is where the engine will live on the
# target, normally /opt/gnucash. Nothing is installed on this machine. Needs npm, a compiler
# and the same Debian release as the target.
set -euo pipefail
umask 022

[[ $# -ge 1 && $# -le 2 ]] || { sed -n '2,10s/^# \?//p' "$0"; exit 2; }
build=$(realpath "$1")
out=$(realpath -m "${2:-.}")
cd "$(git -C "$(dirname "$(readlink -f "$0")")" rev-parse --show-toplevel)"

fail() { echo "$*" >&2; exit 1; }
cached() { sed -n "s/^$1:[A-Z]*=//p" "$build/CMakeCache.txt"; }

# CMake rewrites this list of translatable files in the source folder. It does not matter here.
changes=$(git status --porcelain -- . ':(exclude)po/POTFILES.in')
[[ -z $changes ]] || fail "Commit or remove these changes first: $changes"
commit=$(git rev-parse HEAD)
source=$(cached CMAKE_HOME_DIRECTORY)
prefix=$(cached CMAKE_INSTALL_PREFIX)
[[ $prefix == /opt/?* ]] || fail "The engine must be built for a folder under /opt, not $prefix"
[[ $(cached CMAKE_BUILD_TYPE) != Debug ]] || fail "This is a debug build"
# The web app may differ from the build's checkout. The engine may not.
if [[ $(realpath "$source") != "$PWD" ]]; then
    git -C "$source" diff --quiet "$commit" -- . ':(exclude)web' ':(exclude).github' \
        ':(exclude)po/POTFILES.in' ||
        fail "$build was made from different engine source, in $source"
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
stamp=$(git show -s --format=%ct "$commit")
version="$(sed -n 's/^CMAKE_PROJECT_VERSION:[A-Z]*=//p' "$build/CMakeCache.txt")"
version="$version-$(date -u -d "@$stamp" +%Y%m%d%H%M%S)-${commit:0:10}"
arch=$(dpkg --print-architecture)
name="gncweb-$version"
root="$work/$name"
mkdir -p "$root" "$out"

echo "Engine"
cmake --build "$build" --parallel "${JOBS:-2}" >/dev/null
DESTDIR="$work/engine" web/deploy/install_engine.sh "$PWD" "$build" >/dev/null
mv "$work/engine$prefix" "$root/gnucash"
rm -rf "$root"/gnucash/{include,share/doc,share/man,lib/cmake,lib/pkgconfig}
find "$root/gnucash" -type f \( -name '*.so' -o -name '*.so.*' -o -perm -u+x \) -print0 |
    while IFS= read -r -d '' file; do
        [[ $(head -c 4 "$file" | tr -d '\0') != $'\x7fELF' ]] || printf '%s\0' "$file"
    done >"$work/binaries"
[[ -s $work/binaries ]] || fail "The engine has no binaries"
xargs -0 strip --strip-unneeded <"$work/binaries"
for needed in lib/libgncweb.so lib/gnucash/libgnc-report.so lib/gnucash/libgncmod-backend-dbi.so \
    share/glib-2.0/schemas/gschemas.compiled share/gnucash/accounts/C; do
    [[ -e $root/gnucash/$needed ]] || fail "The engine build has no $needed"
done

echo "Web app"
git archive "$commit" web LICENSE | tar -x -C "$root"
[[ -f $root/web/ui/package-lock.json ]] || fail "web/ui is not in this checkout"
(cd "$root/web/ui" && npm ci --no-audit --no-fund --loglevel=error && npm run build) >"$work/ui.log" 2>&1 </dev/null ||
    { tail -30 "$work/ui.log" >&2; fail "The UI did not build"; }
[[ -f $root/web/ui/dist/index.html ]] || fail "The UI build has no index.html"
mv "$root/web/ui/dist" "$work/dist"
rm -rf "$root/web/ui" "$root/web/tests"
mkdir "$root/web/ui"
mv "$work/dist" "$root/web/ui/dist"
# Compiled now, because the service cannot write here. Not tied to file dates.
python3 -m compileall -q --invalidation-mode unchecked-hash "$root/web" "$root"/gnucash/lib/python3*

echo "Packages"
{
    printf '%s\n' ca-certificates guile-3.0 libdbd-sqlite3 python3 python3-cryptography python3-fastapi \
        python3-httpx python3-jwt python3-multipart python3-uvicorn sqlite3 tzdata util-linux
    export LD_LIBRARY_PATH="$root/gnucash/lib:$root/gnucash/lib/gnucash"
    xargs -0 ldd <"$work/binaries" >"$work/ldd"
    if grep "not found" "$work/ldd" >&2; then fail "Some libraries are missing"; fi
    sed -n 's/.* => \(\/[^ ]*\) .*/\1/p' "$work/ldd" | sort -u | while read -r library; do
        library=$(realpath "$library")
        [[ $library == "$root"/* ]] || dpkg -S "$library" | sed 's/:.*//'
    done
} >"$work/packages"
sort -u "$work/packages" >"$root/PACKAGES"
echo "$version" >"$root/VERSION"
cat >"$root/RELEASE" <<EOF
engine=$prefix
arch=$arch
debian=$(sed -n 's/^VERSION_ID="\?\([0-9]*\)"\?$/\1/p' /etc/os-release)
commit=$commit
EOF

echo "Archive"
file="$name-debian$(sed -n 's/^debian=//p' "$root/RELEASE")-$arch.tar.gz"
tar --sort=name --mtime="@$stamp" --owner=0 --group=0 --numeric-owner -C "$work" -c "$name" | gzip -n >"$work/$file"
mv "$work/$file" "$out/$file"
(cd "$out" && sha256sum "$file" >"$file.sha256")
install -m 755 web/deploy/install_release.sh "$out/install_release.sh"
echo "Made $out/$file"
