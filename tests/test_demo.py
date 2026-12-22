"""The shareable report fixtures contain synthetic values only."""
import pymupdf
import pytest
from docx import Document

from app.field_evidence import read_original, verify_source
from app.parsing import ReportParser
from scripts.create_demo import NOTICE, create_demo


def test_reproducible_demo_no_overwrite(tmp_path):
    files = create_demo(tmp_path / "one")
    second = create_demo(tmp_path / "two")
    assert [p.name for p in files] == ["01-mixed.docx", "02-separate.docx", "03-density.pdf"]
    assert [p.read_bytes() for p in files] == [p.read_bytes() for p in second]
    times = [p.stat().st_mtime_ns for p in files]
    assert create_demo(tmp_path / "one") == files
    assert [p.stat().st_mtime_ns for p in files] == times
    existing = tmp_path / "03-density.pdf"
    existing.write_bytes(b"keep this unrelated file")
    with pytest.raises(FileExistsError):
        create_demo(tmp_path)
    assert existing.read_bytes() == b"keep this unrelated file"
    assert not (tmp_path / "01-mixed.docx").exists()


def test_demo_tables_have_real_text_and_no_personal_metadata(tmp_path):
    mixed, separate, pdf = create_demo(tmp_path)
    for path, table_count in ((mixed, 1), (separate, 2)):
        document = Document(path)
        assert len(document.tables) == table_count
        assert any(NOTICE in p.text for p in document.paragraphs)
        assert not document.core_properties.author and not document.core_properties.last_modified_by
    with pymupdf.open(pdf) as document:
        assert not document.metadata["author"]
        producer = document.metadata["producer"]
        assert f"PyMuPDF {pymupdf.VersionBind}" in producer
        assert f"MuPDF {pymupdf.VersionFitz}" in producer
        assert "Artifex" in producer and "AGPLv3" in producer
        assert NOTICE in document[0].get_text()


def test_demo_records_values_and_sources(tmp_path):
    expected = {
        "QA-A": [("真密度", "1.25", "g/cm³"), ("视密度", "1.15", "g/cm³")],
        "QA-B": [("真密度", "1.52", "g/cm³"), ("视密度", "1.32", "g/cm³")],
        "QA-C": [("孔隙度", "16.70", "%"), ("渗透率", "8.40", "mD")],
        "QA-D": [("孔隙度", "0.00", "%"), ("渗透率", "2.10", "mD")],
    }
    for path in create_demo(tmp_path):
        parsed = ReportParser().parse(path, tmp_path / path.stem)
        original = read_original(path)
        blocks = {b["id"]: b for b in parsed["document"]["blocks"]}
        samples = list(expected)[:2] if path.suffix == ".pdf" else list(expected)
        assert [r["sample_no"] for r in parsed["records"]] == samples
        for record in parsed["records"]:
            assert record["well"] == "QA井"
            fields = [f for f in record["fields"] if f["value_type"] == "number"]
            assert [(f["label"], f["raw_value"], f["unit"]) for f in fields] == expected[record["sample_no"]]
            for field in fields:
                location = blocks[field["source_id"]]["location"]
                assert verify_source(original, location, field["raw_value"]) == "original_cell_match"
