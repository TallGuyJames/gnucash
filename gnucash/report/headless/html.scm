;; html.scm: (gnucash html) without GTK or WebKit, for WITH_GNUCASH=OFF.
;; Must build the same URLs as gnc_build_url in gnucash/html/gnc-html.cpp.
;;
;; This program is free software; you can redistribute it and/or
;; modify it under the terms of the GNU General Public License as
;; published by the Free Software Foundation; either version 2 of
;; the License, or (at your option) any later version.

(define-module (gnucash html))

(define-syntax-rule (define-url-types (name type) ...)
  (begin (define-public name type) ...))

(define-url-types
  (URL-TYPE-FILE "file")
  (URL-TYPE-JUMP "jump")
  (URL-TYPE-HTTP "http")
  (URL-TYPE-FTP "ftp")
  (URL-TYPE-SECURE "secure")
  (URL-TYPE-REGISTER "register")
  (URL-TYPE-ACCTTREE "accttree")
  (URL-TYPE-REPORT "report")
  (URL-TYPE-OPTIONS "options")
  (URL-TYPE-SCHEME "scheme")
  (URL-TYPE-HELP "help")
  (URL-TYPE-XMLDATA "xmldata")
  (URL-TYPE-PRICE "price")
  (URL-TYPE-BUDGET "budget")
  (URL-TYPE-OTHER "other"))

;; Types with no entry here (jump, other, customer, ...) have no protocol.
(define protocols
  '(("file" . "file:")
    ("http" . "http:")
    ("ftp" . "ftp:")
    ("secure" . "https:")
    ("register" . "gnc-register:")
    ("accttree" . "gnc-acct-tree:")
    ("report" . "gnc-report:")
    ("options" . "gnc-options:")
    ("scheme" . "gnc-scm:")
    ("help" . "gnc-help:")
    ("xmldata" . "gnc-xml:")
    ("price" . "gnc-price:")
    ("budget" . "gnc-budget:")))

(define-public (gnc-build-url type location label)
  (string-append (or (assoc-ref protocols (string-downcase type)) "")
                 (or location "")
                 (if label (string-append "#" label) "")))
