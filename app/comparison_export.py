"""Write the displayed sample comparison as a single, offline Excel worksheet."""
import io
import re
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

# Includes the label/unit columns and heading row. Reject over-budget requests
# before building many Python cell objects or silently omitting report values.
MAX_CELLS = 1_000_000
MAX_BODY_BYTES = 32 * 1024 * 1024
TOO_LARGE = "对比请求超过 32 MiB，请减少样品数或只导出共有指标。"


class ComparisonLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope["type"] != "http" or scope.get("method") != "POST" or
                scope["path"] != "/api/export/comparison"):
            return await self.app(scope, receive, send)
        length = dict(scope.get("headers", ())).get(b"content-length")
        if length is not None and (not length.isdigit() or len(length) > 16 or int(length) > MAX_BODY_BYTES):
            return await JSONResponse({"detail": TOO_LARGE}, status_code=413)(scope, receive, send)

        size = 0

        async def limited_receive():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > MAX_BODY_BYTES:
                raise HTTPException(413, TOO_LARGE)
            return message

        return await self.app(scope, limited_receive, send)


class ComparisonCell(BaseModel):
    text: str
    numeric: bool


class ComparisonRow(BaseModel):
    label: str
    unit: str
    cells: list[ComparisonCell | None]


class ComparisonExport(BaseModel):
    # Excel allows 16,384 columns and 1,048,576 rows, including headings.
    headings: list[str] = Field(min_length=2, max_length=16382)
    rows: list[ComparisonRow] = Field(max_length=1048575)

    @model_validator(mode="before")
    @classmethod
    def check_budget(cls, value):
        if not isinstance(value, dict):
            return value
        rows, headings = value.get("rows"), value.get("headings")
        if isinstance(rows, list) and isinstance(headings, list):
            if (len(rows) + 1) * (len(headings) + 2) > MAX_CELLS:
                raise ValueError("对比表超过 100 万格，请减少样品数或只导出共有指标。")
            for row in rows:
                if isinstance(row, dict) and isinstance(row.get("cells"), list) and len(row["cells"]) != len(headings):
                    raise ValueError("对比表各行的样品数必须与列标题一致。")
        return value

    @model_validator(mode="after")
    def check_width(self):
        if any(len(row.cells) != len(self.headings) for row in self.rows):
            raise ValueError("对比表各行的样品数必须与列标题一致。")
        return self


_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006"
_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml"
WORKBOOK_MIME = _MIME + ".sheet"
_FIXED_DECIMAL = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.([0-9]+))?\Z")
_ESCAPES = re.compile(r"_(?=[xX][0-9a-fA-F]{4}_)|[\x00-\x08\x0b-\x1f\ud800-\udfff\ufffe\uffff]")


def _number_places(text):
    """Use native numbers only when a fixed Excel format represents the shown text."""
    match = _FIXED_DECIMAL.fullmatch(text)
    if not match:
        return None
    digits = text.lstrip("-").replace(".", "").lstrip("0")
    places = len(match[1] or "")
    if len(digits) > 15 or places > 15 or (not digits and text.startswith("-")):
        return None
    return places


def _column_name(number):
    name = ""
    while number:
        number, digit = divmod(number - 1, 26)
        name = chr(65 + digit) + name
    return name


def _text_cell(row, address, text, style=0):
    if len(text.encode("utf-16-le", errors="surrogatepass")) // 2 > 32767:
        raise ValueError(f"对比表 {address} 单元格超过 Excel 的 32767 字符限制，无法完整导出。")
    cell = ET.SubElement(row, "c", r=address, t="inlineStr", s=str(style))
    value = ET.SubElement(ET.SubElement(cell, "is"), "t", {"xml:space": "preserve"})
    value.text = _ESCAPES.sub(lambda m: f"_x{ord(m[0]):04X}_", text)


def _xml(root):
    return ET.tostring(root, encoding="utf-8")


def _styles(precisions):
    root = ET.Element("styleSheet", xmlns=_MAIN)
    formats = ET.SubElement(root, "numFmts", count=str(len(precisions)))
    for index, places in enumerate(precisions):
        fmt = "0." + "0" * places if places else "0"
        ET.SubElement(formats, "numFmt", numFmtId=str(164 + index), formatCode=fmt)
    fonts = ET.SubElement(root, "fonts", count="2")
    for heading in (False, True):
        font = ET.SubElement(fonts, "font")
        if heading:
            ET.SubElement(font, "b")
        ET.SubElement(font, "sz", val="11")
        ET.SubElement(font, "color", rgb="FFFFFFFF" if heading else "FF213547")
        ET.SubElement(font, "name", val="Calibri")
    fills = ET.SubElement(root, "fills", count="3")
    for fill in ("none", "gray125", "solid"):
        pattern = ET.SubElement(ET.SubElement(fills, "fill"), "patternFill", patternType=fill)
        if fill == "solid":
            ET.SubElement(pattern, "fgColor", rgb="FF284866")
    ET.SubElement(ET.SubElement(root, "borders", count="1"), "border")
    base_format = dict(numFmtId="0", fontId="0", fillId="0", borderId="0")
    ET.SubElement(ET.SubElement(root, "cellStyleXfs", count="1"), "xf", base_format)
    styles = ET.SubElement(root, "cellXfs", count=str(2 + len(precisions)))
    for idx in range(2 + len(precisions)):
        fmt = dict(base_format, xfId="0", applyAlignment="1")
        if idx == 1:
            fmt.update(fontId="1", fillId="2", applyFont="1", applyFill="1")
        if idx >= 2:
            fmt.update(numFmtId=str(164 + idx - 2), applyNumberFormat="1")
        ET.SubElement(ET.SubElement(styles, "xf", fmt), "alignment", vertical="center", wrapText="1")
    ET.SubElement(ET.SubElement(root, "cellStyles", count="1"), "cellStyle", name="Normal", xfId="0", builtinId="0")
    return _xml(root)


def _relationships(items):
    root = ET.Element("Relationships", xmlns=_PACKAGE + "/relationships")
    for idx, (kind, target) in enumerate(items, start=1):
        ET.SubElement(root, "Relationship", Id=f"rId{idx}", Type=_REL + "/" + kind, Target=target)
    return _xml(root)


def _workbook_parts():
    types = ET.Element("Types", xmlns=_PACKAGE + "/content-types")
    ET.SubElement(types, "Default", Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml")
    for part, kind in [("workbook", "sheet.main"), ("worksheets/sheet1", "worksheet"), ("styles", "styles")]:
        ET.SubElement(types, "Override", PartName=f"/xl/{part}.xml", ContentType=f"{_MIME}.{kind}+xml")
    book = ET.Element("workbook", {"xmlns": _MAIN, "xmlns:r": _REL})
    ET.SubElement(ET.SubElement(book, "sheets"), "sheet", {"name": "样品对比", "sheetId": "1", "r:id": "rId1"})
    return {
        "[Content_Types].xml": _xml(types),
        "_rels/.rels": _relationships([("officeDocument", "xl/workbook.xml")]),
        "xl/workbook.xml": _xml(book),
        "xl/_rels/workbook.xml.rels": _relationships([("worksheet", "worksheets/sheet1.xml"), ("styles", "styles.xml")]),
    }


def comparison_workbook(data: ComparisonExport) -> bytes:
    columns = [_column_name(i) for i in range(1, len(data.headings) + 3)]
    precision_styles = {}
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for path, content in _workbook_parts().items():
            archive.writestr(path, content)
        # Stream each worksheet row into the archive so a wide table needs only one XML row in memory.
        with archive.open("xl/worksheets/sheet1.xml", "w") as sheet:
            sheet.write((f'<worksheet xmlns="{_MAIN}"><dimension ref="A1:{columns[-1]}{len(data.rows) + 1}"/>'
                         '<sheetViews><sheetView workbookViewId="0"><pane xSplit="2" ySplit="1" topLeftCell="C2" '
                         'activePane="bottomRight" state="frozen"/></sheetView></sheetViews>'
                         '<sheetFormatPr defaultRowHeight="17"/><cols><col min="1" max="1" width="28" customWidth="1"/>'
                         '<col min="2" max="2" width="14" customWidth="1"/>'
                         f'<col min="3" max="{len(columns)}" width="32" customWidth="1"/></cols><sheetData>').encode())
            header = ET.Element("row", r="1")
            for column, heading in zip(columns, ["指标", "单位", *data.headings]):
                _text_cell(header, column + "1", heading, style=1)
            sheet.write(_xml(header))
            for index, item in enumerate(data.rows, start=2):
                row = ET.Element("row", r=str(index))
                _text_cell(row, f"A{index}", item.label)
                _text_cell(row, f"B{index}", item.unit)
                for column, cell in zip(columns[2:], item.cells):
                    address = f"{column}{index}"
                    places = _number_places(cell.text) if cell and cell.numeric else None
                    if places is None:
                        _text_cell(row, address, cell.text if cell else "—")
                    else:
                        style = precision_styles.setdefault(places, 2 + len(precision_styles))
                        value = ET.SubElement(row, "c", r=address, t="n", s=str(style))
                        ET.SubElement(value, "v").text = cell.text
                sheet.write(_xml(row))
            sheet.write(b"</sheetData></worksheet>")
        archive.writestr("xl/styles.xml", _styles(precision_styles))
    return output.getvalue()
