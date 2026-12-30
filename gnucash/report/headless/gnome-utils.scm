;; gnome-utils.scm: (gnucash gnome-utils) without GTK, for WITH_GNUCASH=OFF.
;; Only what the reports call.
;;
;; This program is free software; you can redistribute it and/or
;; modify it under the terms of the GNU General Public License as
;; published by the Free Software Foundation; either version 2 of
;; the License, or (at your option) any later version.

(define-module (gnucash gnome-utils))

(define-public (gnucash-ui-is-running) #f)
(define-public (gnc-window-show-progress message percentage) #t)
