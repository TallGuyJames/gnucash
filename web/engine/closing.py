"""Closed periods: a finished year in which nothing can be entered or changed."""
import datetime

from gnucash import gnucash_core_c as c

from . import native
from .errors import conflict

CLOSED_THROUGH = "gncweb-closed-through"  # where the book keeps the date


def closed_through(book):
    """The last closed day, or None: our own setting, or GnuCash's "Day Threshold for
    Read-Only Transactions", which moves along with today. The later one counts."""
    own = native.get_book_text(book.qof, CLOSED_THROUGH)
    days = c.qof_book_get_num_days_autoreadonly(book.qof.instance)
    ends = [datetime.date.fromisoformat(own)] if own else []
    if days > 0:
        ends.append(datetime.date.today() - datetime.timedelta(days + 1))
    return max(ends, default=None)


def check_open(book, date, field="date", advice="Use a later date."):
    """Refuse to enter anything on a day in a closed period."""
    last = closed_through(book)
    if last and date <= last:
        raise conflict(f"The book is closed through {last}. {advice}", field)


def check_not_closed(book, transaction):
    """Refuse to change what is in a closed period."""
    last = closed_through(book)
    if last and transaction.GetDate().date() <= last:
        raise conflict(f"This cannot be changed. The book is closed through {last}.")


def any_closed(book, splits):
    """Whether any of these is dated in a closed period."""
    last = closed_through(book)
    return bool(last) and any(s.GetParent().GetDate().date() <= last for s in splits)
