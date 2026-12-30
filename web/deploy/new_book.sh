#!/bin/bash
# Create a new book with a starter chart of accounts. See --help and --list.
set -euo pipefail
source "$(dirname "$(readlink -f "$0")")/../env.sh"
exec python3 -m web.engine.new_book "$@"
