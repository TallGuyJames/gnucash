# Source this to run the web app against an installed GnuCash engine.
# Set GNUCASH_PREFIX first if the engine is not in /opt/gnucash.
export GNUCASH_PREFIX="${GNUCASH_PREFIX:-/opt/gnucash}"
_repo="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." && pwd)"
_site="$(echo "$GNUCASH_PREFIX"/lib/python3*/site-packages)"
export PYTHONPATH="$_site:$_repo${PYTHONPATH:+:$PYTHONPATH}"
# Settings are GnuCash defaults, held in memory, never read from a user profile.
export GSETTINGS_SCHEMA_DIR="$GNUCASH_PREFIX/share/glib-2.0/schemas" GSETTINGS_BACKEND=memory
# These point the bindings at a build tree and would override the installed copy.
unset GNC_UNINSTALLED GNC_BUILDDIR _repo _site
