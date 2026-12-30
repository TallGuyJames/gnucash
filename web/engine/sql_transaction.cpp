/* Lets one database transaction cover a whole web operation.
 *
 * The engine saves a transaction and each of its splits in separate database transactions,
 * so a crash in between would leave half an entry in the book. Its connection nests them
 * when one is already open, but offers no way to open one from outside. This adds that
 * without changing the engine. Built by web/deploy/install_engine.sh.
 */
#include <config.h>
#include <gnc-sql-backend.hpp>
#include <gnc-sql-connection.hpp>
#include <qofbook.h>

namespace
{
struct Reach : GncSqlBackend
{
    static constexpr auto member = &Reach::m_conn;
};

GncSqlConnection* connection (QofBook* book)
{
    auto backend = dynamic_cast<GncSqlBackend*> (qof_book_get_backend (book));
    return backend ? backend->*Reach::member : nullptr;
}
}

extern "C"
{
bool gncweb_begin (QofBook* book)
{
    auto conn = connection (book);
    return conn && conn->begin_transaction ();
}

bool gncweb_commit (QofBook* book)
{
    auto conn = connection (book);
    return conn && conn->commit_transaction ();
}

bool gncweb_rollback (QofBook* book)
{
    auto conn = connection (book);
    return conn && conn->rollback_transaction ();
}
}
