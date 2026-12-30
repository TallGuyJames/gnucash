#!/bin/bash
# Install the headless engine build. Run as root: install_engine.sh SOURCE_DIR BUILD_DIR
# The build leaves out GnuCash's settings schemas along with the desktop program, but the
# engine still reads its defaults from them, so they are compiled into the prefix here.
# With DESTDIR set, everything goes under that folder instead, as for any CMake install.
set -euo pipefail
source_dir="$1" build_dir="$2"
prefix="$(sed -n 's/^CMAKE_INSTALL_PREFIX:PATH=//p' "$build_dir/CMakeCache.txt")"
cmake --install "$build_dir" >/dev/null  # adds DESTDIR itself
prefix="${DESTDIR:-}$prefix"
schemas="$prefix/share/glib-2.0/schemas"
mkdir -p "$schemas"
for file in "$source_dir"/gnucash/gschemas/*.gschema.xml.in; do
    sed 's/@[A-Z_]*@/gnucash/g' "$file" > "$schemas/$(basename "$file" .in)"
done
glib-compile-schemas --strict "$schemas"

"$(dirname "$0")/build_library.sh" "$source_dir" "$build_dir" "$prefix"
echo "Installed in $prefix"
