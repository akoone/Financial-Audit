"""Excel (.xlsx) workbooks for exports and backups: real numbers and dates, one sheet per table."""
import io
from datetime import date, datetime, time
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

HEADER_FONT = Font(bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="1F4E79")


def _value(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, datetime):
        return v.replace(tzinfo=None)  # Excel has no time zones
    if isinstance(v, (int, float, date, time)):
        return v
    return ILLEGAL_CHARACTERS_RE.sub("", str(v))


def _fmt(v) -> str | None:
    if isinstance(v, datetime):
        return "yyyy-mm-dd hh:mm"
    if isinstance(v, date):
        return "yyyy-mm-dd"
    if isinstance(v, time):
        return "hh:mm"
    if isinstance(v, Decimal):
        return "#,##0.00"
    return None


def workbook(sheets: list[tuple[str, list, list]]) -> bytes:
    """sheets: (sheet name, header row, data rows). Returns the .xlsx file bytes."""
    wb = Workbook()
    wb.remove(wb.active)
    for name, header, rows in sheets:
        ws = wb.create_sheet(name[:31])
        widths = [len(str(h)) for h in header]
        ws.append([str(h) for h in header])
        for c in ws[1]:
            c.font, c.fill = HEADER_FONT, HEADER_FILL
        for r_i, row in enumerate(rows, start=2):
            for c_i, raw in enumerate(row, start=1):
                v = _value(raw)
                cell = ws.cell(row=r_i, column=c_i)
                cell.value = v
                if isinstance(v, str):
                    cell.data_type = "s"  # never run text such as "=..." as a formula
                fmt = _fmt(raw)
                if fmt:
                    cell.number_format = fmt
                if c_i <= len(widths):
                    widths[c_i - 1] = max(widths[c_i - 1], min(len(str(v if v is not None else "")), 50))
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = max(8, w + 2)
        ws.freeze_panes = "A2"
        if rows and header:
            ws.auto_filter.ref = f"A1:{get_column_letter(len(header))}{len(rows) + 1}"
    if not wb.sheetnames:
        wb.create_sheet("Empty")
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
