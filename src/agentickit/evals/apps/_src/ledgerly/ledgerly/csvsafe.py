"""CSV output that is safe to open in Excel / Google Sheets / LibreOffice.

Spreadsheet apps execute cells that start with ``=``, ``+``, ``-``, ``@``,
tab or carriage return as formulas (CSV/formula injection). Every value we
write to a CSV file goes through :func:`cell`, which prefixes such text
with a single quote so it is shown as text.
"""

import csv

_DANGEROUS_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def cell(value):
    """Return ``value`` as a string that is safe to put in a CSV cell.

    ``None`` becomes an empty string; ints are written as-is (a negative
    number is data, not a formula); every other value is converted to text
    and neutralised if it could be interpreted as a formula.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    text = str(value)
    if text.startswith(_DANGEROUS_PREFIXES):
        return "'" + text
    return text


def row(values):
    return [cell(v) for v in values]


def writer(fh):
    """A ``csv.writer`` with the dialect we use everywhere."""
    return csv.writer(fh, lineterminator="\n")
