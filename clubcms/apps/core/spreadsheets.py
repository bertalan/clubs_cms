"""The spreadsheets that staff download from the admin."""

from decimal import Decimal
from io import BytesIO

from django.http import FileResponse
from django.utils.cache import patch_cache_control
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE


def download(name, title, headings, rows):
    """The answer with the file. It holds personal data: nothing on the way keeps a copy."""
    response = FileResponse(
        spreadsheet(title, headings, rows),
        as_attachment=True,
        filename=f"{name}.xlsx",
    )
    patch_cache_control(response, private=True, no_store=True)
    return response


def spreadsheet(title, headings, rows):
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet(title=title[:31])
    sheet.freeze_panes = "A2"
    for row in [headings, *rows]:
        sheet.append([_cell(sheet, value) for value in row])
    file = BytesIO()
    workbook.save(file)
    file.seek(0)
    return file


def _cell(sheet, value):
    """
    People write most of these texts, and one that starts with "=", "+", "-" or "@" could be
    a formula. Here it is a text, also after somebody edits the cell.
    """
    if isinstance(value, str):
        cell = WriteOnlyCell(sheet, ILLEGAL_CHARACTERS_RE.sub("", value))
        cell.data_type = "s"
        cell.number_format = "@"
        return cell
    cell = WriteOnlyCell(sheet, value)
    if isinstance(value, Decimal):
        cell.number_format = "0.00"
    return cell
