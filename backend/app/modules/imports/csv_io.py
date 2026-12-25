"""Reading the uploaded CSV and writing the export. Pure: bytes in, rows out."""

import csv
import io
from dataclasses import dataclass

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ROWS = 50_000
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


class CsvFileError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class CsvFile:
    headers: list[str]
    rows: list[list[str]]  # one list of cells per data row, in file order
    had_bom: bool
    blank_rows: int  # completely empty lines that were skipped


def read_csv(data: bytes) -> CsvFile:
    if len(data) > MAX_FILE_BYTES:
        raise CsvFileError("IMPORT_TOO_LARGE", "file is larger than 5 MB")
    had_bom = data.startswith(b"\xef\xbb\xbf")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CsvFileError("IMPORT_ENCODING", "file is not UTF-8 text") from exc
    try:
        records = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error as exc:
        raise CsvFileError("IMPORT_FILE_INVALID", f"not a readable CSV file: {exc}") from exc
    if not records:
        raise CsvFileError("IMPORT_FILE_INVALID", "file is empty")
    headers = [h.strip() for h in records[0]]
    if not any(headers):
        raise CsvFileError("IMPORT_FILE_INVALID", "the first line has no column names")
    lowered = [h.lower() for h in headers if h]
    if len(set(lowered)) != len(lowered):
        raise CsvFileError("IMPORT_FILE_INVALID", "column names must be unique")
    rows, blank = [], 0
    for record in records[1:]:
        if not any(cell.strip() for cell in record):
            blank += 1
            continue
        rows.append(record)
    if not rows:
        raise CsvFileError("IMPORT_FILE_INVALID", "file has a header but no rows")
    if len(rows) > MAX_ROWS:
        raise CsvFileError("IMPORT_TOO_LARGE", f"file has more than {MAX_ROWS} rows")
    return CsvFile(headers, rows, had_bom, blank)


def read_category_names(data: bytes) -> list[str]:
    """The Notion Category table export: only `Name` is used. `Total Expenses` is ignored
    because totals are always computed from transactions."""
    parsed = read_csv(data)
    lowered = [h.lower() for h in parsed.headers]
    if "name" not in lowered:
        raise CsvFileError("IMPORT_FILE_INVALID", "the categories file needs a 'Name' column")
    index = lowered.index("name")
    names: list[str] = []
    seen: set[str] = set()
    for row in parsed.rows:
        name = row[index].strip() if index < len(row) else ""
        if name and name.lower() not in seen:
            seen.add(name.lower())
            names.append(name)
    return names


def escape_cell(value: str) -> str:
    """Stop spreadsheets from treating a cell as a formula (CSV injection)."""
    return f"'{value}" if value.startswith(_FORMULA_PREFIXES) else value


def write_csv(headers: list[str], rows: list[list[str]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(headers)
    for row in rows:
        writer.writerow([escape_cell(cell) for cell in row])
    return out.getvalue()
