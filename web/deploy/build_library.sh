#!/bin/bash
# Build our own additions to the engine: build_library.sh SOURCE_DIR BUILD_DIR PREFIX
# PREFIX holds an installed engine. install_engine.sh runs this. The library looks for the
# engine beside itself, so PREFIX may be a staging folder.
set -euo pipefail
source_dir="$1" build_dir="$2" prefix="$3"
here="$(cd "$(dirname "$0")" && pwd)"
lib="$source_dir/libgnucash"
g++ -std=c++17 -O2 -Wall -Werror -shared -fPIC -o "$prefix/lib/libgncweb.so" \
    "$here"/../engine/*.cpp -DHAVE_CONFIG_H \
    -I"$build_dir/common" -I"$source_dir/common" -I"$lib/engine" -I"$lib/core-utils" \
    -I"$lib/app-utils" -I"$build_dir/libgnucash/core-utils" -I"$lib/backend/sql" \
    -I"$source_dir/borrowed/libc" $(pkg-config --cflags gobject-2.0 python3 guile-3.0) \
    -L"$prefix/lib" -lgnc-backend-sql -lgnc-expressions -lgnc-engine -Wl,-rpath,'$ORIGIN' \
    $(pkg-config --libs guile-3.0)
