"""Text-layer PDF regressions with synthetic tables and an in-memory read adapter."""
from types import SimpleNamespace as Row

import pymupdf
import pytest

from app import field_quality
from app.field_evidence import read_original, verify_source
from app.numeric_quality import eligible
from app.parsing import ReportParser
from app.parsing.readers import file_hash


HEADER = ["样品编号", "井号", "真密度(g/cm3)", "视密度(g/cm3)"]


def write_pdf(path, *pages):
    with pymupdf.open() as document:
        for rows in pages:
            page = document.new_page()
            if rows is None:
                continue
            page.insert_text((40, 40), "合成验证：岩心物性检测报告", fontname="china-s", fontsize=12)
            for i, row in enumerate(rows):
                for j, text in enumerate(row):
                    x, y = 40 + 125 * j, 70 + 35 * i
                    page.draw_rect(pymupdf.Rect(x, y, x + 125, y + 35))
                    page.insert_text((x + 4, y + 20), text, fontname="china-s", fontsize=10)
        document.save(path)
    return path


@pytest.fixture
def report(tmp_path):
    return write_pdf(tmp_path / "two-pages.pdf",
                     [HEADER, ["QA-A", "QA井", "1.25", "1.15"]],
                     [HEADER, ["QA-B", "QA井", "1.52", "0.00"]])


def mapped(**values):
    return Row(**values, _mapping=values)


def project(path, mutate=None):
    parsed = ReportParser().parse(path, path.parent / "out")
    report = mapped(id="report", stored_path=str(path), file_hash=file_hash(path),
                    file_name=path.name, report_type="合成报告", conversion=None)
    records, values, definitions = [], [], {}
    for sample in parsed["records"]:
        records.append(mapped(**sample, report_id=report.id))
        for field in sample["fields"]:
            if field["value_type"] != "number":
                continue
            key = field["key"]
            definitions[key] = mapped(key=key, label=field["label"])
            values.append(dict(field, field_key=key, id=len(values) + 1, record_id=sample["id"]))
    sources = [Row(report_id=report.id, id=b["id"], text=b["text"], location=b["location"])
               for b in parsed["document"]["blocks"]]
    if mutate:
        source = next(s for s in sources if values[0]["source_id"] == s.id)
        mutate(report._mapping, records[0]._mapping, values[0], source)
    results = iter([records, [report], definitions.values(), Row(mappings=lambda: values), sources])
    session = Row(execute=lambda statement: next(results))
    return field_quality.build_projection(field_quality.current_inputs(session))


def test_page_local_grid_and_zero(report):
    before = file_hash(report)
    rows = project(report)
    assert len(rows) == 4
    for row in rows:
        loc = row["evidence"]["location"]
        assert loc["table"] == 1 and loc["row"] == 2
        assert len(loc["bbox"]) == 4
        assert row["evidence"]["source_status"] == "original_cell_match"
        assert row["unit"] == "g/cm³" and eligible(Row(**row))
    assert {(r["evidence"]["location"]["page"], r["label"]): r["numeric_value"] for r in rows} == {
        (1, "真密度"): 1.25, (1, "视密度"): 1.15, (2, "真密度"): 1.52, (2, "视密度"): 0.0}
    original = read_original(report)
    loc = rows[0]["evidence"]["location"]
    assert verify_source(original, loc, "1.25") == "original_cell_match"
    assert verify_source(original, loc, "1.52") == "original_cell_mismatch"
    assert verify_source(original, dict(loc, page=2), "1.25") == "original_cell_mismatch"
    assert file_hash(report) == before


@pytest.mark.parametrize("change", [
    lambda p, r, v, s: p.update(file_hash="0" * 64),
    lambda p, r, v, s: r.update(sample_no="QA-B"),
    lambda p, r, v, s: r.update(well="别井"),
    lambda p, r, v, s: v.update(raw_name="视密度(g/cm3)"),
    lambda p, r, v, s: v.update(unit="kg/m³"),
    lambda p, r, v, s: v.update(raw_value="2.50"),
    lambda p, r, v, s: setattr(s, "text", "1.2 5"),
    lambda p, r, v, s: s.location.update(page=2),
    lambda p, r, v, s: s.location.update(table=2),
    lambda p, r, v, s: s.location.update(row=-1),
    lambda p, r, v, s: s.location.update(column=4),
    lambda p, r, v, s: s.location.update(bbox=[0, 0, 1, 1]),
    lambda p, r, v, s: s.location.pop("bbox"),
])
def test_mismatch_never_qualifies(report, change):
    row = project(report, change)[0]
    assert not eligible(Row(**row))
    assert row["value_status"] == "interpretation_unresolved"
    assert any("PDF" in reason for reason in row["evidence"]["reasons"])


def test_duplicate_heading_and_missing_unit_are_not_comparable(tmp_path):
    path = write_pdf(tmp_path / "uncertain.pdf",
                     [[*HEADER[:3], HEADER[2]], ["QA-A", "QA井", "1.25", "1.15"]],
                     [[*HEADER[:2], "真密度", "视密度"], ["QA-B", "QA井", "1.52", "0.00"]])
    rows = project(path)
    assert rows and not any(eligible(Row(**r)) for r in rows)


def test_new_header_cannot_inherit_prior_metrics(tmp_path):
    path = write_pdf(tmp_path / "section.pdf",
                     [HEADER, ["QA-A", "QA井", "1.25", "1.15"],
                      ["样品编号", "井号", "孔隙度(%)", "渗透率(mD)"], ["QA-B", "QA井", "16.70", "8.40"]])
    rows = project(path)
    assert sum(eligible(Row(**r)) for r in rows if r["evidence"]["location"]["row"] == 2) == 2
    for r in rows:
        if r["evidence"]["location"]["row"] == 4 and eligible(Row(**r)):
            assert (r["label"], r["unit"]) in {("孔隙度", "%"), ("渗透率", "mD")}


def test_page_without_text_layer_does_not_supply_evidence(tmp_path):
    path = write_pdf(tmp_path / "blank.pdf", None)
    original = read_original(path)
    assert not original["cells"] and not original["tables"]
    with pytest.raises(ValueError, match="OCR"):
        ReportParser().parse(path, tmp_path / "out")
