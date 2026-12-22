"""Exercise the offline comparison download through the HTTP entry point."""
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest

from app.api import app


CLIENT = TestClient(app)
NS = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def test_export_preserves_precision_source_order_and_literal_text():
    def row(label, unit, *cells):
        return {"label": label, "unit": unit, "cells": [
            {"text": text, "numeric": numeric} if text is not None else None for text, numeric in cells]}

    response = CLIENT.post("/api/export/comparison", json={
        "headings": ["00037", "样品 乙", "样品 甲"],
        "rows": [
            row("来源报告", "", ("=SUM(1,2)", False), ("@123", False), ("三号.docx", False)),
            row("视密度", "g/cm³", ("1.30", True), ("0.00", True), (None, False)),
            row("原文", "", ("0.00000000000000000031", True), ("12345678901234567", True), ("-0.0", True)),
            row("测量", "m", ("1.500e-8", True), ("-1.50", True), ("1.0 ～ 2.3", True))
        ]
    })
    assert response.status_code == 200
    assert response.headers["content-type"].endswith("spreadsheetml.sheet")
    with ZipFile(BytesIO(response.content)) as archive:
        assert archive.testzip() is None
        sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
        styles = ET.fromstring(archive.read("xl/styles.xml"))
        cells = {cell.attrib["r"]: cell for cell in sheet.findall(".//x:c", NS)}
        assert sheet.find(".//x:f", NS) is None
        for address, text in {"C1": "00037", "D1": "样品 乙", "E1": "样品 甲", "C2": "=SUM(1,2)",
                              "D2": "@123", "B3": "g/cm³", "E3": "—", "C4": "0.00000000000000000031",
                              "D4": "12345678901234567", "E4": "-0.0", "C5": "1.500e-8", "E5": "1.0 ～ 2.3"}.items():
            assert cells[address].attrib["t"] == "inlineStr"
            assert cells[address].findtext("x:is/x:t", namespaces=NS) == text
        for address, number in [("C3", "1.30"), ("D3", "0.00"), ("D5", "-1.50")]:
            cell = cells[address]
            assert cell.attrib["t"] == "n" and cell.findtext("x:v", namespaces=NS) == number
            xf = styles.find("x:cellXfs", NS)[int(cell.attrib["s"])]
            fmt_id = xf.attrib["numFmtId"]
            assert styles.find(f"x:numFmts/x:numFmt[@numFmtId='{fmt_id}']", NS).attrib["formatCode"] == "0.00"


@pytest.mark.parametrize("headings, cells", [
    (["A"], [None]), (["A", "B"], [None]), (["A", "B"], [{"text": "长" * 32768, "numeric": False}, None])
])
def test_refuses_incomplete_or_unrepresentable_table(headings, cells):
    response = CLIENT.post("/api/export/comparison", json={
        "headings": headings, "rows": [{"label": "说明", "unit": "", "cells": cells}]})
    assert response.status_code == 422
