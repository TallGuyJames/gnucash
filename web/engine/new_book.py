"""Create a book with a starter chart. Run through web/deploy/new_book.sh."""
import argparse
import os
import sys
import tempfile

from . import registry
from .book import Book
from .errors import OpError


def create(path, chart, currency="USD", company=None, fiscal_year_start=None):
    """Build the book beside its final place, then give it its name in one step."""
    path = os.path.abspath(path)
    if os.path.lexists(path):
        raise FileExistsError(path)
    registry.load_ops()
    old_mask = os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory(dir=os.path.dirname(path), prefix=".new-book-") as folder:
            draft = os.path.join(folder, "book.gnucash")
            with Book.create(draft) as book:
                registry.call(book, "setup.apply_chart", {"chart": chart, "currency": currency})
                changes = {}
                if company is not None:
                    changes["company"] = {"name": company}
                if fiscal_year_start is not None:
                    changes["fiscal_year_start"] = fiscal_year_start
                if changes:
                    version = registry.call(book, "book.settings", {})["version"]
                    registry.call(book, "book.update_settings", {"version": version} | changes)
            os.link(draft, path)  # unlike a rename, this fails if the name has been taken
    finally:
        os.umask(old_mask)


def main():
    parser = argparse.ArgumentParser(prog="new_book.sh", description=__doc__.split(". ")[0] + ".")
    parser.add_argument("path", nargs="?", help="the new file; it must not exist yet")
    parser.add_argument("--chart", help="a chart id shown by --list")
    parser.add_argument("--currency", default="USD")
    parser.add_argument("--company", help="company name")
    parser.add_argument("--fiscal-year-start", metavar="MM-DD")
    parser.add_argument("--list", action="store_true", help="show the starter charts")
    args = parser.parse_args()
    if args.list:
        from . import charts
        for _, chart in charts.available().values():
            print(f"{chart['id']:<22}{chart['title']}: {chart['short_description']}")
        return
    if not args.path or not args.chart:
        parser.error("give a path and --chart, or --list")
    try:
        create(args.path, args.chart, args.currency, args.company, args.fiscal_year_start)
    except FileExistsError:
        sys.exit(f"{args.path} already exists. Nothing was changed.")
    except OpError as error:
        sys.exit(f"{error.message} Nothing was created.")
    except OSError as error:
        sys.exit(f"Could not create the book: {error}")
    print(f"Created {args.path}")


if __name__ == "__main__":
    main()
