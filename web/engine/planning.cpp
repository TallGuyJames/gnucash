/* Scheduled transactions and budgets for the web app.
 *
 * The Python bindings leave these parts of the engine out, and they use C++ and GLib types
 * that ctypes cannot build safely. These functions only move data between Python and the
 * engine: dates, instances, posting and period totals all come from the engine's own code.
 * planning.py declares them and calls them with Python's lock held.
 *
 * Dates are day numbers: GDate's Julian day and Python's date.toordinal() are the same
 * count. 0 means no date. Numbers are (numerator, denominator). Objects are addresses.
 * Built by web/deploy/install_engine.sh.
 */
#include <Python.h>
#include <config.h>
#include <SX-book.h>
#include <SX-ttinfo.hpp>
#include <SchedXaction.hpp>
#include <Transaction.h>
#include <gnc-budget.h>
#include <gnc-pricedb.h>
#include <gnc-session.h>
#include <gnc-sx-instance-model.h>
#include <libguile.h>
#include <qofinstance-p.h>

/* Reports load this library too, for sql_transaction.cpp, in a process without Python. */
#pragma weak _Py_NoneStruct

namespace
{
/* The instance model looks up the book through the engine's "current session". */
struct Current
{
    QofSession* before = gnc_current_session_exist () ? gnc_get_current_session () : nullptr;
    explicit Current (QofSession* session) { gnc_set_current_session (session); }
    ~Current () { gnc_set_current_session (before); }
};

GDate to_date (long day)
{
    GDate date;
    g_date_clear (&date, 1);
    if (day > 0)
        g_date_set_julian (&date, day);
    return date;
}

long from_date (const GDate* date)
{
    return date && g_date_valid (date) ? g_date_get_julian (date) : 0;
}

/* Adds `item`, giving up our reference to it. */
void append (PyObject* list, PyObject* item)
{
    PyList_Append (list, item);
    Py_DECREF (item);
}

PyObject* address (const void* pointer)
{
    return PyLong_FromVoidPtr (const_cast<void*> (pointer));
}

PyObject* guid_text (const GncGUID* guid)
{
    char text[GUID_ENCODING_LENGTH + 1] = "";
    if (guid)
        guid_to_string_buff (guid, text);
    return PyUnicode_FromString (text);
}

PyObject* number (gnc_numeric value)
{
    return Py_BuildValue ("(LL)", static_cast<long long> (value.num),
                          static_cast<long long> (value.denom));
}

PyObject* recurrence (const Recurrence* r)
{
    auto start = recurrenceGetDate (r);
    return Py_BuildValue ("(sIls)", recurrencePeriodTypeToString (recurrenceGetPeriodType (r)),
                          recurrenceGetMultiplier (r), from_date (&start),
                          recurrenceWeekendAdjustToString (recurrenceGetWeekendAdjust (r)));
}

/* Reads (period type, multiplier, first day, weekend rule). */
bool read_recurrence (PyObject* given, Recurrence* r)
{
    const char *type, *weekend;
    unsigned mult;
    long start;
    if (!PyArg_ParseTuple (given, "sIls", &type, &mult, &start, &weekend))
        return false;
    auto date = to_date (start);
    recurrenceSet (r, mult, recurrencePeriodTypeFromString (type), &date,
                   recurrenceWeekendAdjustFromString (weekend));
    return true;
}

/* The value of a template amount, or None if it needs a variable or cannot be read. */
PyObject* formula_value (const char* formula)
{
    if (!formula || !*formula)
        return number (gnc_numeric_zero ());
    auto variables = g_hash_table_new_full (g_str_hash, g_str_equal, g_free,
                         reinterpret_cast<GDestroyNotify> (gnc_sx_variable_free));
    auto value = gnc_numeric_zero ();
    bool fixed = gnc_sx_parse_vars_from_formula (formula, variables, &value) == 0
                 && g_hash_table_size (variables) == 0 && gnc_numeric_check (value) == GNC_ERROR_OK;
    g_hash_table_destroy (variables);
    if (!fixed)
        Py_RETURN_NONE;
    return number (value);
}

PyObject* template_split (Split* split)
{
    GncGUID* account = nullptr;
    char *debit = nullptr, *credit = nullptr;
    qof_instance_get (QOF_INSTANCE (split), "sx-account", &account, "sx-debit-formula", &debit,
                      "sx-credit-formula", &credit, nullptr);
    auto item = Py_BuildValue ("{s:N,s:N,s:N,s:z,s:z}", "account", guid_text (account),
                               "debit", formula_value (debit), "credit", formula_value (credit),
                               "memo", xaccSplitGetMemo (split),
                               "action", xaccSplitGetAction (split));
    guid_free (account);
    g_free (debit);
    g_free (credit);
    return item;
}

int add_template (Transaction* transaction, void* list)
{
    auto splits = PyList_New (0);
    for (auto node = xaccTransGetSplitList (transaction); node; node = node->next)
        append (splits, template_split (GNC_SPLIT (node->data)));
    auto currency = xaccTransGetCurrency (transaction);
    append (static_cast<PyObject*> (list),
            Py_BuildValue ("{s:z,s:z,s:z,s:z,s:N}",
                           "description", xaccTransGetDescription (transaction),
                           "num", xaccTransGetNum (transaction),
                           "notes", xaccTransGetNotes (transaction),
                           "currency", currency ? gnc_commodity_get_unique_name (currency) : nullptr,
                           "splits", splits));
    return 0;
}

GncSxInstances* only (GncSxInstanceModel* model, SchedXaction* sx)
{
    GncSxInstances* found = nullptr;
    auto copy = g_list_copy (gnc_sx_instance_model_get_sx_instances_list (model));
    for (auto node = copy; node; node = node->next)
    {
        auto instances = static_cast<GncSxInstances*> (node->data);
        if (instances->sx == sx)
            found = instances;
        else
            gnc_sx_instance_model_remove_sx_instances (model, instances->sx);
    }
    g_list_free (copy);
    return found;
}

/* As the desktop budget page adds up accounts inside an account that has no amount itself. */
struct Total
{
    GncBudget* budget;
    guint period;
    gnc_commodity* currency;
    bool found;
    gnc_numeric sum;
};

void add_child (Account* account, void* data);

Total budget_total (GncBudget* budget, Account* account, guint period)
{
    Total total { budget, period, gnc_account_get_currency_or_parent (account), false,
                  gnc_numeric_zero () };
    if (gnc_budget_is_account_period_value_set (budget, account, period))
    {
        total.found = true;
        total.sum = gnc_budget_get_account_period_value (budget, account, period);
    }
    else
        gnc_account_foreach_child (account, add_child, &total);
    return total;
}

void add_child (Account* account, void* data)
{
    auto parent = static_cast<Total*> (data);
    auto child = budget_total (parent->budget, account, parent->period);
    if (!child.found)
        return;
    parent->found = true;
    auto value = gnc_pricedb_convert_balance_nearest_price_t64 (
        gnc_pricedb_get_db (gnc_account_get_book (account)), child.sum, child.currency,
        parent->currency, gnc_budget_get_period_start_date (parent->budget, parent->period));
    parent->sum = gnc_numeric_add (parent->sum, value, GNC_DENOM_AUTO, GNC_HOW_DENOM_LCD);
}
}

extern "C"
{
/* The engine reads template amounts with its expression parser, which needs Guile. */
void gncweb_start_guile ()
{
    scm_init_guile ();
}

/* Scheduled transactions */

PyObject* gncweb_sx_list (QofBook* book)
{
    auto list = PyList_New (0);
    for (auto node = gnc_book_get_schedxactions (book)->sx_list; node; node = node->next)
        append (list, address (node->data));
    return list;
}

PyObject* gncweb_sx_read (QofSession* session, SchedXaction* sx)
{
    Current current { session };
    gboolean automatic, notify;
    xaccSchedXactionGetAutoCreate (sx, &automatic, &notify);

    auto schedule = PyList_New (0);
    for (auto node = gnc_sx_get_schedule (sx); node; node = node->next)
        append (schedule, recurrence (static_cast<Recurrence*> (node->data)));
    auto summary = recurrenceListToCompactString (gnc_sx_get_schedule (sx));

    auto templates = PyList_New (0);
    xaccAccountForEachTransaction (gnc_sx_get_template_transaction_account (sx), add_template,
                                   templates);

    auto state = gnc_sx_create_temporal_state (sx);
    auto next = xaccSchedXactionGetNextInstance (sx, state);
    gnc_sx_destroy_temporal_state (state);

    auto result = Py_BuildValue (
        "{s:N,s:z,s:i,s:i,s:i,s:l,s:l,s:l,s:l,s:i,s:i,s:i,s:i,s:i,s:s,s:N,s:N}",
        "id", guid_text (qof_instance_get_guid (QOF_INSTANCE (sx))),
        "name", xaccSchedXactionGetName (sx),
        "enabled", xaccSchedXactionGetEnabled (sx),
        "automatic", automatic,
        "notify", notify,
        "start", from_date (xaccSchedXactionGetStartDate (sx)),
        "end", from_date (xaccSchedXactionGetEndDate (sx)),
        "last", from_date (xaccSchedXactionGetLastOccurDate (sx)),
        "next", from_date (&next),
        "count", xaccSchedXactionGetNumOccur (sx),
        "remaining", xaccSchedXactionGetRemOccur (sx),
        "instances", gnc_sx_get_instance_count (sx, nullptr),
        "create_days", xaccSchedXactionGetAdvanceCreation (sx),
        "remind_days", xaccSchedXactionGetAdvanceReminder (sx),
        "summary", summary,
        "schedule", schedule,
        "templates", templates);
    g_free (summary);
    return result;
}

/* The dates postponed in the desktop program. Only XML files hold them: the SQL backend does
 * not save them. */
PyObject* gncweb_sx_postponed (SchedXaction* sx)
{
    auto dates = PyList_New (0);
    for (auto node = gnc_sx_get_defer_instances (sx); node; node = node->next)
    {
        auto date = xaccSchedXactionGetNextInstance (sx, static_cast<SXTmpStateData*> (node->data));
        append (dates, PyLong_FromLong (from_date (&date)));
    }
    return dates;
}

/* The dates a schedule gives after a day, at most `count` of them. */
PyObject* gncweb_schedule_dates (PyObject* schedule, long after, int count)
{
    GList* list = nullptr;
    for (Py_ssize_t i = 0; i < PyList_Size (schedule); i++)
    {
        auto r = g_new0 (Recurrence, 1);
        list = g_list_append (list, r);
        if (!read_recurrence (PyList_GetItem (schedule, i), r))
        {
            recurrenceListFree (&list);
            return nullptr;
        }
    }
    auto summary = recurrenceListToCompactString (list);
    auto dates = PyList_New (0);
    auto previous = to_date (after);
    for (int i = 0; i < count; i++)
    {
        GDate next;
        g_date_clear (&next, 1);
        recurrenceListNextInstance (list, &previous, &next);
        if (!g_date_valid (&next))
            break;
        append (dates, PyLong_FromLong (from_date (&next)));
        previous = next;
    }
    auto result = Py_BuildValue ("(sN)", summary, dates);
    g_free (summary);
    recurrenceListFree (&list);
    return result;
}

/* Changes what `fields` holds. With no `sx`, makes one with the GUID `id`, if given. */
PyObject* gncweb_sx_write (QofSession* session, SchedXaction* sx, const GncGUID* id,
                           PyObject* fields)
{
    Current current { session };
    auto book = qof_session_get_book (session);
    auto get = [fields] (const char* name) { return PyDict_GetItemString (fields, name); };
    auto whole = [&get] (const char* name) { return PyLong_AsLong (get (name)); };

    GList* schedule = nullptr;
    if (auto given = get ("schedule"))
        for (Py_ssize_t i = 0; i < PyList_Size (given); i++)
        {
            auto r = g_new0 (Recurrence, 1);
            schedule = g_list_append (schedule, r);
            if (!read_recurrence (PyList_GetItem (given, i), r))
            {
                recurrenceListFree (&schedule);
                return nullptr;
            }
        }

    TTInfoVec templates;
    if (auto given = get ("template"))
    {
        const char *description, *num, *notes;
        unsigned long long currency;
        PyObject* splits;
        if (!PyArg_ParseTuple (given, "sssKO", &description, &num, &notes, &currency, &splits))
            return nullptr;
        auto info = std::make_shared<TTInfo> ();
        info->set_description (description);
        info->set_num (num);
        info->set_notes (notes);
        info->set_currency (reinterpret_cast<gnc_commodity*> (currency));
        for (Py_ssize_t i = 0; i < PyList_Size (splits); i++)
        {
            unsigned long long account;
            const char *debit, *credit, *memo, *action;
            if (!PyArg_ParseTuple (PyList_GetItem (splits, i), "Kzzss", &account, &debit,
                                   &credit, &memo, &action))
                return nullptr;
            auto split = std::make_shared<TTSplitInfo> ();
            split->set_account (reinterpret_cast<Account*> (account));
            debit ? split->set_debit_formula (debit) : split->set_credit_formula (credit);
            split->set_memo (memo);
            split->set_action (action);
            info->append_template_split (split);
        }
        templates.push_back (info);
    }

    bool made = !sx;
    if (made)
    {
        sx = xaccSchedXactionMalloc (book);
        if (id)
        {
            /* The engine finds the template account by the scheduled transaction's GUID. */
            auto account = gnc_sx_get_template_transaction_account (sx);
            char name[GUID_ENCODING_LENGTH + 1];
            guid_to_string_buff (id, name);
            qof_instance_set_guid (QOF_INSTANCE (sx), id);
            xaccAccountSetName (account, name);
        }
    }
    gnc_sx_begin_edit (sx);
    if (made)
        gnc_sx_set_instance_count (sx, 1);
    if (get ("name"))
        xaccSchedXactionSetName (sx, PyUnicode_AsUTF8 (get ("name")));
    if (get ("start"))
    {
        auto date = to_date (whole ("start"));
        xaccSchedXactionSetStartDate (sx, &date);
    }
    if (get ("end"))
    {
        auto date = to_date (whole ("end"));
        xaccSchedXactionSetEndDate (sx, &date);
    }
    if (get ("count"))
    {
        xaccSchedXactionSetNumOccur (sx, whole ("count"));
        xaccSchedXactionSetRemOccur (sx, whole ("remaining"));
    }
    if (schedule)
    {
        auto old = gnc_sx_get_schedule (sx);
        gnc_sx_set_schedule (sx, schedule);
        recurrenceListFree (&old);
    }
    if (get ("enabled"))
        xaccSchedXactionSetEnabled (sx, whole ("enabled"));
    if (get ("automatic"))
        xaccSchedXactionSetAutoCreate (sx, whole ("automatic"), whole ("notify"));
    if (get ("create_days"))
        xaccSchedXactionSetAdvanceCreation (sx, whole ("create_days"));
    if (get ("remind_days"))
        xaccSchedXactionSetAdvanceReminder (sx, whole ("remind_days"));
    if (!templates.empty ())
    {
        xaccSchedXactionSetTemplateTrans (sx, templates, book);
        auto splits = xaccSchedXactionGetSplits (sx);
        g_list_foreach (splits, gnc_sx_scrub_split_numerics, nullptr);
        g_list_free (splits);
    }
    gnc_sx_commit_edit (sx);
    if (made)
        gnc_sxes_add_sx (gnc_book_get_schedxactions (book), sx);
    return address (sx);
}

void gncweb_sx_delete (QofBook* book, SchedXaction* sx)
{
    gnc_sxes_del_sx (gnc_book_get_schedxactions (book), sx);
    gnc_sx_begin_edit (sx);
    xaccSchedXactionDestroy (sx);
}

/* Every occurrence not yet dealt with, up to a day: [(sx, [(day, state, number)])]. */
PyObject* gncweb_sx_instances (QofSession* session, long through)
{
    Current current { session };
    auto end = to_date (through);
    auto model = gnc_sx_get_instances (&end, FALSE);
    auto list = PyList_New (0);
    for (auto node = gnc_sx_instance_model_get_sx_instances_list (model); node; node = node->next)
    {
        auto instances = static_cast<GncSxInstances*> (node->data);
        auto found = PyList_New (0);
        for (auto item = instances->instance_list; item; item = item->next)
        {
            auto instance = static_cast<GncSxInstance*> (item->data);
            append (found, Py_BuildValue ("(lii)", from_date (&instance->date), instance->state,
                                          gnc_sx_get_instance_count (instances->sx,
                                                                     instance->temporal_state)));
        }
        append (list, Py_BuildValue ("(NN)", address (instances->sx), found));
    }
    g_object_unref (model);
    return list;
}

/* Deals with the first occurrences of one scheduled transaction, as the desktop program's
 * "since last run" window does. `choices` is [(day, post)]; it must match the start of what
 * the engine still has to do, or nothing happens and the result is None. Otherwise the
 * result is (GUIDs of the new transactions, errors). */
PyObject* gncweb_sx_process (QofSession* session, SchedXaction* sx, long through,
                             PyObject* choices)
{
    Current current { session };
    auto end = to_date (through);
    auto model = gnc_sx_get_instances (&end, FALSE);
    auto instances = only (model, sx);
    auto count = PyList_Size (choices);
    auto node = instances ? instances->instance_list : nullptr;
    bool matches = instances && count > 0;
    for (Py_ssize_t i = 0; matches && i < count; i++)
    {
        long day;
        int post;
        if (!PyArg_ParseTuple (PyList_GetItem (choices, i), "lp", &day, &post))
        {
            g_object_unref (model);
            return nullptr;
        }
        matches = node && from_date (&static_cast<GncSxInstance*> (node->data)->date) == day;
        if (matches)
        {
            gnc_sx_instance_model_change_instance_state (
                model, static_cast<GncSxInstance*> (node->data),
                post ? SX_INSTANCE_STATE_TO_CREATE : SX_INSTANCE_STATE_IGNORED);
            node = node->next;
        }
    }
    if (!matches)
    {
        g_object_unref (model);
        Py_RETURN_NONE;
    }
    if (node) /* leaves this one and all later ones for another time */
        gnc_sx_instance_model_change_instance_state (
            model, static_cast<GncSxInstance*> (node->data), SX_INSTANCE_STATE_REMINDER);

    GList *guids = nullptr, *errors = nullptr;
    gnc_sx_instance_model_effect_change (model, FALSE, &guids, &errors);
    auto made = PyList_New (0), problems = PyList_New (0);
    for (auto item = guids; item; item = item->next)
        append (made, guid_text (static_cast<GncGUID*> (item->data)));
    for (auto item = errors; item; item = item->next)
        append (problems, PyUnicode_FromString (static_cast<char*> (item->data)));
    g_list_free (guids);
    g_list_free_full (errors, g_free);
    g_object_unref (model);
    return Py_BuildValue ("(NN)", made, problems);
}

/* Budgets */

PyObject* gncweb_budget_list (QofBook* book)
{
    auto list = PyList_New (0);
    qof_collection_foreach (qof_book_get_collection (book, GNC_ID_BUDGET),
                            [] (QofInstance* budget, void* data)
                            { append (static_cast<PyObject*> (data), address (budget)); }, list);
    return list;
}

PyObject* gncweb_budget_read (GncBudget* budget)
{
    auto r = gnc_budget_get_recurrence (budget);
    auto count = gnc_budget_get_num_periods (budget);
    auto starts = PyList_New (0); /* one more than there are periods */
    for (guint i = 0; i <= count; i++)
    {
        GDate date;
        recurrenceNthInstance (r, i, &date);
        append (starts, PyLong_FromLong (from_date (&date)));
    }
    auto amounts = PyList_New (0);
    auto accounts = gnc_account_get_descendants (
        gnc_book_get_root_account (qof_instance_get_book (QOF_INSTANCE (budget))));
    for (auto node = accounts; node; node = node->next)
        for (guint i = 0; i < count; i++)
        {
            auto account = GNC_ACCOUNT (node->data);
            if (gnc_budget_is_account_period_value_set (budget, account, i))
                append (amounts, Py_BuildValue (
                    "(NIN)", guid_text (xaccAccountGetGUID (account)), i,
                    number (gnc_budget_get_account_period_value (budget, account, i))));
        }
    g_list_free (accounts);
    return Py_BuildValue ("{s:N,s:s,s:s,s:N,s:N,s:N}",
                          "id", guid_text (gnc_budget_get_guid (budget)),
                          "name", gnc_budget_get_name (budget),
                          "description", gnc_budget_get_description (budget),
                          "recurrence", recurrence (r), "starts", starts, "amounts", amounts);
}

/* Changes what `fields` holds, in one save. With no `budget`, makes one, copying `source` if
 * given. `amounts` is [(account, period, (numerator, denominator) or None)]. */
PyObject* gncweb_budget_write (QofBook* book, GncBudget* budget, const GncBudget* source,
                               const GncGUID* id, PyObject* fields)
{
    auto get = [fields] (const char* name) { return PyDict_GetItemString (fields, name); };
    Recurrence r;
    if (get ("recurrence") && !read_recurrence (get ("recurrence"), &r))
        return nullptr;
    struct Amount { const Account* account; guint period; gnc_numeric value; bool set; };
    std::vector<Amount> amounts;
    if (auto given = get ("amounts"))
        for (Py_ssize_t i = 0; i < PyList_Size (given); i++)
        {
            unsigned long long account;
            long long num = 0, denom = 1;
            unsigned period;
            PyObject* value;
            if (!PyArg_ParseTuple (PyList_GetItem (given, i), "KIO", &account, &period, &value)
                || (value != Py_None && !PyArg_ParseTuple (value, "LL", &num, &denom)))
                return nullptr;
            amounts.push_back ({ reinterpret_cast<Account*> (account), period,
                                 gnc_numeric_create (num, denom), value != Py_None });
        }

    if (!budget)
    {
        /* A new budget is first saved at its first commit, so its GUID can still change. */
        budget = gnc_budget_new (book);
        if (id)
            qof_instance_set_guid (QOF_INSTANCE (budget), id);
    }
    gnc_budget_begin_edit (budget);
    if (source)
    {
        gnc_budget_set_description (budget, gnc_budget_get_description (source));
        gnc_budget_set_recurrence (budget, gnc_budget_get_recurrence (source));
        gnc_budget_set_num_periods (budget, gnc_budget_get_num_periods (source));
        auto accounts = gnc_account_get_descendants (gnc_book_get_root_account (book));
        for (auto node = accounts; node; node = node->next)
            for (guint i = 0; i < gnc_budget_get_num_periods (source); i++)
            {
                auto account = GNC_ACCOUNT (node->data);
                if (gnc_budget_is_account_period_value_set (source, account, i))
                    gnc_budget_set_account_period_value (
                        budget, account, i,
                        gnc_budget_get_account_period_value (source, account, i));
                if (auto note = gnc_budget_get_account_period_note (source, account, i))
                    gnc_budget_set_account_period_note (budget, account, i, note);
            }
        g_list_free (accounts);
    }
    if (get ("name"))
        gnc_budget_set_name (budget, PyUnicode_AsUTF8 (get ("name")));
    if (get ("description"))
        gnc_budget_set_description (budget, PyUnicode_AsUTF8 (get ("description")));
    if (get ("recurrence"))
        gnc_budget_set_recurrence (budget, &r);
    if (get ("periods"))
        gnc_budget_set_num_periods (budget, PyLong_AsLong (get ("periods")));
    for (auto& amount : amounts)
        if (amount.set)
            gnc_budget_set_account_period_value (budget, amount.account, amount.period,
                                                 amount.value);
        else
            gnc_budget_unset_account_period_value (budget, amount.account, amount.period);
    gnc_budget_commit_edit (budget);
    return address (budget);
}

/* One account over all periods: [(budgeted or None, actual)], accounts inside it included. */
PyObject* gncweb_budget_compare (GncBudget* budget, Account* account)
{
    auto list = PyList_New (0);
    for (guint i = 0; i < gnc_budget_get_num_periods (budget); i++)
    {
        auto total = budget_total (budget, account, i);
        append (list, Py_BuildValue (
            "(NN)", total.found ? number (total.sum) : Py_NewRef (Py_None),
            number (gnc_budget_get_account_period_actual_value (budget, account, i))));
    }
    return list;
}

/* What happened in an account over the budget's periods, if they had started on `start`. */
PyObject* gncweb_budget_history (const GncBudget* budget, Account* account, long start)
{
    auto r = *gnc_budget_get_recurrence (budget);
    auto date = to_date (start);
    recurrenceSet (&r, r.mult, r.ptype, &date, r.wadj);
    auto list = PyList_New (0);
    for (guint i = 0; i < gnc_budget_get_num_periods (budget); i++)
        append (list, number (xaccAccountGetNoclosingBalanceChangeForPeriod (
            account, recurrenceGetPeriodTime (&r, i, FALSE), recurrenceGetPeriodTime (&r, i, TRUE),
            TRUE)));
    return list;
}
}
