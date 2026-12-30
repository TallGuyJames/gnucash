/* Lets one database transaction cover a whole web operation.
 *
 * The engine saves a transaction and each of its splits in separate database transactions,
 * so a crash in between would leave half an entry in the book. Its connection nests them
 * when one is already open, but offers no way to open one from outside. This adds that
 * without changing the engine. Built by web/deploy/install_engine.sh.
 *
 * While an operation runs, a Guard stands in for the engine's connection. After a full disk
 * or a read error SQLite ends the outer transaction by itself, and the engine, which carries
 * on with the next object, would then save that one alone. So after the first failure of any
 * kind the Guard refuses everything until the operation is rolled back.
 */
#include <config.h>
#include <string_view>
#include <gnc-engine.h>
#include <gnc-sql-backend.hpp>
#include <gnc-sql-connection.hpp>
#include <gnc-sql-result.hpp>
#include <qofbook.h>
#include <qofinstance-p.h>
#include <qofobject.h>
#include <qofsession.h>

namespace
{
class Guard final : public GncSqlConnection
{
public:
    Guard (QofBackend* backend, GncSqlConnection* real) : m_backend{backend}, real{real} {}
    ~Guard () override
    {
        if (!real) return;  // the usual end, see leave()
        // The engine closes the book, after a failed load for instance. Nothing is kept, and
        // the lock on the book can be cleared only outside the transaction.
        while (real->rollback_transaction ());
        delete real;
    }

    GncSqlResultPtr execute_select_statement (const GncSqlStatementPtr& stmt) noexcept override
    {
        auto result = real->execute_select_statement (stmt);
        check (real->dberror () == 0);
        return result;
    }
    int execute_nonselect_statement (const GncSqlStatementPtr& stmt) noexcept override
    {
        if (!check (!m_failed)) return -1;
        ++writes;
        m_wrote = true;
        auto rows = real->execute_nonselect_statement (stmt);
        check (rows >= 0 && real->dberror () == 0);
        return m_failed ? -1 : rows;
    }
    bool begin_transaction () noexcept override
    {
        m_wrote = false;
        return check (!m_failed) && check (real->begin_transaction ());
    }
    bool commit_transaction () noexcept override
    {
        return check (!m_failed) && check (real->commit_transaction ());
    }
    bool rollback_transaction () noexcept override
    {
        // The engine also rolls back, before writing, objects that have no table of their
        // own, such as addresses. That is no failure. Losing something written is.
        if (m_wrote) m_failed = true;
        return real->rollback_transaction ();
    }
    bool create_table (const std::string& name, const ColVec& cols) const noexcept override
    {
        return ddl (real->create_table (name, cols));
    }
    bool create_index (const std::string& name, const std::string& table,
                       const EntryVec& cols) const noexcept override
    {
        return ddl (real->create_index (name, table, cols));
    }
    bool add_columns_to_table (const std::string& name, const ColVec& cols)
        const noexcept override
    {
        return ddl (real->add_columns_to_table (name, cols));
    }
    GncSqlStatementPtr create_statement_from_sql (const std::string& sql)
        const noexcept override { return real->create_statement_from_sql (sql); }
    bool does_table_exist (const std::string& name) const noexcept override
    { return real->does_table_exist (name); }
    std::string quote_string (const std::string& text) const noexcept override
    { return real->quote_string (text); }
    int dberror () const noexcept override { return real->dberror (); }
    void set_error (QofBackendError error, unsigned int repeat, bool retry) noexcept override
    { real->set_error (error, repeat, retry); }
    bool verify () noexcept override { return real->verify (); }
    bool retry_connection (const char* msg) noexcept override
    { return real->retry_connection (msg); }

    /* Part of the operation is gone, so the rest must go too. */
    void fail () noexcept { check (false); }
    bool failed () const noexcept { return m_failed; }

private:
    /* Always tell the engine too: some of its callers ignore the returned value. */
    bool check (bool ok) const noexcept
    {
        if (ok) return true;
        m_failed = true;
        qof_backend_set_error (m_backend, ERR_BACKEND_SERVER_ERR);
        return false;
    }
    bool ddl (bool ok) const noexcept
    {
        ++writes;
        return check (ok && real->dberror () == 0);
    }

    QofBackend* m_backend;
    mutable bool m_failed = false;
    bool m_wrote = false;  // since the last begin

public:
    GncSqlConnection* real;
    mutable int writes = 0;        // tried, not only done
    int depth = 0;                 // web operations open, not the engine's own nesting
};

struct Reach : GncSqlBackend
{
    static constexpr auto member = &Reach::m_conn;
};

GncSqlBackend* sql_backend (QofBook* book)
{
    return dynamic_cast<GncSqlBackend*> (qof_book_get_backend (book));
}

Guard* guard (GncSqlBackend* backend)
{
    return backend ? dynamic_cast<Guard*> (backend->*Reach::member) : nullptr;
}

bool run (GncSqlConnection* conn, const char* sql)
{
    return conn->execute_nonselect_statement (conn->create_statement_from_sql (sql)) >= 0
        && conn->dberror () == 0;
}

/* Take the write lock now, waiting for another program to finish (see gncweb_loaded). Later
 * would be too late: once the operation has read the book, SQLite refuses at once if anyone
 * else has changed it since. The DELETE matches no row; asking is enough to get the lock. */
bool begin_writing (GncSqlConnection* conn)
{
    if (!conn->begin_transaction ()) return false;
    if (run (conn, "DELETE FROM gnclock WHERE 0")) return true;
    conn->rollback_transaction ();
    return false;
}

void leave (GncSqlBackend* backend, Guard* conn)
{
    if (--conn->depth) return;
    backend->*Reach::member = conn->real;
    conn->real = nullptr;
    delete conn;
}
}

extern "C"
{
bool gncweb_begin (QofBook* book)
{
    auto backend = sql_backend (book);
    if (!backend || !(backend->*Reach::member)) return false;
    auto conn = guard (backend);
    if (!conn)
        backend->*Reach::member = conn = new Guard (backend, backend->*Reach::member);
    auto ok = conn->depth++ ? conn->begin_transaction () : begin_writing (conn->real);
    if (!ok) leave (backend, conn);
    return ok;
}

/* For a session that has begun and not yet loaded its book: put the load in a transaction too.
 * The engine writes while it loads. It adds what an older file lacks, and "repairs" what it
 * finds wrong, which after a failed read is only what it did not get. */
bool gncweb_begin_loading (QofSession* session)
{
    auto backend = dynamic_cast<GncSqlBackend*> (qof_session_get_backend (session));
    if (!backend || !(backend->*Reach::member)) return false;
    auto conn = new Guard (backend, backend->*Reach::member);
    backend->*Reach::member = conn;
    conn->depth = 1;
    return conn->begin_transaction ();
}

/* After false, call gncweb_rollback. */
bool gncweb_commit (QofBook* book)
{
    auto backend = sql_backend (book);
    auto conn = guard (backend);
    if (!conn || !conn->commit_transaction ()) return false;
    leave (backend, conn);
    return true;
}

bool gncweb_rollback (QofBook* book)
{
    auto backend = sql_backend (book);
    auto conn = guard (backend);
    if (!conn) return false;
    auto ok = conn->rollback_transaction ();
    if (conn->depth > 1)
        conn->fail ();
    else  // a failure may have left some of the engine's own levels open
        while (conn->real->rollback_transaction ());
    leave (backend, conn);
    return ok;
}

/* How many times the open operation has written, or tried to. -1 if anything failed: the
 * engine does not pass on every error that it meets while loading. */
int gncweb_writes (QofBook* book)
{
    auto conn = guard (sql_backend (book));
    return !conn ? 0 : conn->failed () ? -1 : conn->writes;
}

/* The type of some object still open for editing, or changed but not saved, or null. The
 * engine marks accounts, currencies and the book as changed when only their contents or use
 * did, so for those a mark means nothing. */
const char* gncweb_unsaved (QofBook* book)
{
    struct Search { QofBook* book; const char* found; } search {book, nullptr};
    qof_object_foreach_type ([] (QofObject* type, gpointer data)
    {
        auto search = static_cast<Search*> (data);
        if (search->found) return;
        qof_collection_foreach (qof_book_get_collection (search->book, type->e_type),
                                [] (QofInstance* inst, gpointer data)
        {
            auto type = std::string_view {inst->e_type};
            auto marks = type != GNC_ID_ACCOUNT && type != GNC_ID_COMMODITY
                && type != GNC_ID_BOOK;
            if ((marks && qof_instance_get_dirty_flag (inst))
                || qof_instance_get_editlevel (inst) > 0)
                static_cast<Search*> (data)->found = inst->e_type;
        }, search);
    }, &search);
    return search.found;
}

/* Loading leaves every line of an invoice open for editing. A later change to it would then
 * close only its own edit, never save, and report nothing. */
bool gncweb_loaded (QofBook* book)
{
    qof_object_foreach_type ([] (QofObject* type, gpointer book)
    {
        auto all = qof_book_get_collection (static_cast<QofBook*> (book), type->e_type);
        qof_collection_foreach (all, [] (QofInstance* inst, gpointer)
        {
            qof_instance_reset_editlevel (inst);
        }, nullptr);
    }, book);
    // Wait up to 2 seconds for another program's write. The database layer prints a complaint
    // on standard output about any statement that names no table, so the comment names one.
    auto backend = sql_backend (book);
    return backend && run (backend->*Reach::member, "PRAGMA busy_timeout = 2000 /* FROM gnclock */");
}
}
