#!/bin/bash
# Install the headless engine build. Run as root: install_engine.sh SOURCE_DIR BUILD_DIR
# The build leaves out GnuCash's settings schemas along with the desktop program, but the
# engine still reads its defaults from them, so they are compiled into the prefix here.
set -euo pipefail
source_dir="$1" build_dir="$2"
prefix="$(sed -n 's/^CMAKE_INSTALL_PREFIX:PATH=//p' "$build_dir/CMakeCache.txt")"
cmake --install "$build_dir" >/dev/null
schemas="$prefix/share/glib-2.0/schemas"
mkdir -p "$schemas"
for file in "$source_dir"/gnucash/gschemas/*.gschema.xml.in; do
    sed 's/@[A-Z_]*@/gnucash/g' "$file" > "$schemas/$(basename "$file" .in)"
done
glib-compile-schemas --strict "$schemas"

here="$(cd "$(dirname "$0")" && pwd)"
lib="$source_dir/libgnucash"
g++ -std=c++17 -O2 -Wall -Werror -shared -fPIC -o "$prefix/lib/libgncweb.so" \
    "$here/../engine/sql_transaction.cpp" -DHAVE_CONFIG_H \
    -I"$build_dir/common" -I"$source_dir/common" -I"$lib/engine" -I"$lib/core-utils" \
    -I"$build_dir/libgnucash/core-utils" -I"$lib/backend/sql" -I"$source_dir/borrowed/libc" \
    $(pkg-config --cflags glib-2.0 gobject-2.0) \
    -L"$prefix/lib" -lgnc-backend-sql -lgnc-engine -Wl,-rpath,"$prefix/lib"
echo "Installed in $prefix"
