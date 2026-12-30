# Stand-ins for the two GUI Scheme modules the reports import. Used only when
# WITH_GNUCASH is OFF; otherwise gnucash/html and gnucash/gnome-utils
# provide the same targets and modules.

set(report_headless_SCHEME html.scm gnome-utils.scm)

if (NOT WITH_GNUCASH)

gnc_add_scheme_targets(scm-gnc-html
    SOURCES html.scm
    OUTPUT_DIR gnucash
    DEPENDS scm-core-utils
    MAKE_LINKS)

gnc_add_scheme_targets(scm-gnome-utils
    SOURCES gnome-utils.scm
    OUTPUT_DIR gnucash
    DEPENDS scm-core-utils
    MAKE_LINKS)

endif()

set_dist_list(report_headless_DIST CMakeLists.txt ${report_headless_SCHEME})
