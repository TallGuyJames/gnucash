;; Runs one GnuCash report without a GUI.
;;
;;   guile -s run.scm WORKDIR
;;
;; WORKDIR/request.json holds the book, the report's template GUID and typed
;; option values, all checked by __init__.py. The result goes to
;; WORKDIR/out.html. A problem with the request goes to WORKDIR/error.json and
;; the exit status is 3. Values are only ever data here: nothing is evaluated.

(use-modules (ice-9 match)
             (ice-9 textual-ports)
             (srfi srfi-1)
             (system foreign)
             (system foreign-library)
             (gnucash json)
             (gnucash core-utils)
             (gnucash engine)
             (gnucash utilities)
             (gnucash app-utils)
             (gnucash report)
             (gnucash reports))

(define workdir (cadr (command-line)))

(define (write-file name text)
  (call-with-output-file (string-append workdir "/" name)
    (lambda (port) (put-string port text))
    #:encoding "UTF-8"))

(define (fail code message field)
  (write-file "error.json"
              (scm->json-string `(("code" . ,code) ("message" . ,message)
                                  ("field" . ,(or field #nil)))))
  (primitive-_exit 3))

;; The session calls are not wrapped for Guile, so call the library directly.
(define engine (load-foreign-library "libgnc-engine"))
(define (c-function name returns . args)
  (foreign-library-function engine name #:return-type returns #:arg-types args))
(define engine-init (c-function "gnc_engine_init" void int '*))
(define set-date-format (c-function "qof_date_format_set" void int))
(define set-account-separator (c-function "gnc_set_account_separator" void '*))
(define current-session (c-function "gnc_get_current_session" '*))
(define session-begin (c-function "qof_session_begin" void '* '* int))
(define session-load (c-function "qof_session_load" void '* '*))
(define session-error (c-function "qof_session_get_error" int '*))
(define SESSION-READ-ONLY 4)
(define QOF-DATE-FORMAT-ISO 3)

(define (open-book path)
  (let ((session (current-session)))
    (define (check)
      (let ((err (session-error session)))
        (unless (zero? err)
          (fail "engine" (format #f "The book could not be opened (error ~a)." err) #f))))
    (session-begin session
                   (string->pointer (string-append "sqlite3://" path) "UTF-8")
                   SESSION-READ-ONLY)
    (check)
    (session-load session %null-pointer)
    (check)))

(define (iso->time64 text)
  (match (map string->number (string-split text #\-))
    ((year month day) (gnc-dmy2time64 day month year))))

(define (found object what field)
  (if (or (not object) (null? object))
      (fail "not_found" (string-append "That " what " does not exist in this book.") field)
      object))

(define (make-owner guid field book)
  (let ((owner (gncOwnerNew))
        (customer (gncCustomerLookupFlip guid book))
        (vendor (gncVendorLookupFlip guid book)))
    (match field
      ("customer" (gncOwnerInitCustomer owner (found customer "customer" field)))
      ("vendor" (gncOwnerInitVendor owner (found vendor "vendor" field))))
    owner))

;; JSON value -> what the option stores.
(define (convert kind value field book current)
  (define (account guid)
    (found (xaccAccountLookup guid book) "account" field))
  ;; `current` is what the option holds now.
  (match kind
    ((or "bool" "string" "number") value)
    ("choice" (or (string->number value) (string->symbol value)))
    ("date" (cons 'absolute (iso->time64 value)))
    ("accounts" (map account (vector->list value)))
    ("all_accounts" (gnc-account-get-descendants-sorted (gnc-get-current-root-account)))
    ((or "currency" "book_currency")
     (found (gnc-commodity-table-lookup (gnc-commodity-table-get-table book)
                                        "CURRENCY" value)
            "currency" field))
    ("owner" (make-owner value field book))
    ("invoice" (found (gncInvoiceLookupFlip value book) "invoice" field))
    ("budget" (found (gnc-budget-lookup value book) "budget" field))
    ;; The general journal has no dates of its own, only a query.
    ("query_start" (add-dates current (iso->time64 value) #f))
    ("query_end" (add-dates current #f (gnc:time64-end-day-time (iso->time64 value))))))

(define (add-dates query-scm from to)
  (let ((query (gnc-scm2query query-scm)))
    (xaccQueryAddDateMatchTT query (->bool from) (or from 0) (->bool to) (or to 0) QOF-QUERY-AND)
    (gnc-query2scm query)))

;; gnc-set-option only prints a warning when it refuses a value, so read it back.
(define (set-option! db book spec)
  (match (vector->list spec)
    ((section name kind value field)
     (unless (gnc-lookup-option db section name)
       (fail "engine" (format #f "The report has no option ~a / ~a." section name) field))
     (let ((converted (convert kind value field book
                                (gnc-optiondb-lookup-value db section name))))
       (gnc-set-option db section name converted)
       (when (member kind '("bool" "string" "choice" "number"))
         (unless (equal? converted (gnc-optiondb-lookup-value db section name))
           (fail "engine" (format #f "The report refused ~a / ~a." section name) field)))))))

(define (main request)
  (define (get key) (assoc-ref request key))
  (debug-set! stack 200000)
  (engine-init 0 %null-pointer)
  (set-date-format QOF-DATE-FORMAT-ISO)
  ;; The library starts with "."; the desktop and web/engine use ":".
  (set-account-separator (string->pointer ":"))
  (report-module-loader '((gnucash report stylesheets)))
  (open-book (get "book"))
  (let* ((template (get "template"))
         (options (gnc:make-report-options template))
         (book (gnc-get-current-book)))
    (unless options (fail "engine" "The report is not installed." #f))
    (for-each (lambda (spec) (set-option! (gnc:optiondb options) book spec))
              (vector->list (get "options")))
    (match (gnc:render-report (gnc-report-find (gnc:make-report template options)))
      (((? string? html) _) (write-file "out.html" html))
      ((_ err)
       (format (current-error-port) "~a\n" err)
       (fail "engine" "The report could not be produced." #f))))
  ;; Skip exit handlers: there is nothing to save.
  (primitive-_exit 0))

(main (call-with-input-file (string-append workdir "/request.json")
        json->scm #:encoding "UTF-8"))
