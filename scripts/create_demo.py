"""Build local, synthetic parser fixtures without using the site or a database."""
from __future__ import annotations

import argparse
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pymupdf
from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


DEFAULT_DIR = Path(__file__).resolve().parents[1] / "data" / "demo"
TITLE = "合成岩心物性检测报告"
NOTICE = "井号、样品与测量值均为合成数据，仅供软件测试，禁止用于实际分析。"
DENSITY = [
    ["样品编号", "井号", "真密度(g/cm3)", "视密度(g/cm3)"],
    ["QA-A", "QA井", "1.25", "1.15"],
    ["QA-B", "QA井", "1.52", "1.32"],
]
POROSITY = [
    ["样品编号", "井号", "孔隙度(%)", "渗透率(mD)"],
    ["QA-C", "QA井", "16.70", "8.40"],
    ["QA-D", "QA井", "0.00", "2.10"],
]


def _add_table(doc, rows):
    table = doc.add_table(rows=0, cols=4)
    table.autofit = False
    for column, width in zip(table.columns, (1.4, 1.1, 2, 2)):
        column.width = Inches(width)
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        border = OxmlElement(f"w:{edge}")
        border.set(qn("w:val"), "single")
        border.set(qn("w:sz"), "5")
        border.set(qn("w:color"), "C8D5E1")
        borders.append(border)
    table._tbl.tblPr.append(borders)
    for values in rows:
        header = values[0] == "样品编号"
        row = table.add_row()
        row.height = Pt(34)
        for j, (cell, text) in enumerate(zip(row.cells, values)):
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if j >= 2 else WD_ALIGN_PARAGRAPH.LEFT
            p.add_run(text).bold = header
            if header:
                shading = OxmlElement("w:shd")
                shading.set(qn("w:fill"), "DFEBF4")
                cell._tc.get_or_add_tcPr().append(shading)
                p.paragraph_format.keep_with_next = True


def _docx(*, mixed):
    doc = Document()
    metadata = doc.core_properties
    metadata.author = metadata.last_modified_by = metadata.comments = ""
    metadata.title = TITLE
    metadata.subject = NOTICE
    section = doc.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.left_margin = section.right_margin = Inches(1)
    section.top_margin = section.bottom_margin = Inches(1)
    for name, size in (("Normal", 12), ("Title", 19)):
        style = doc.styles[name]
        style.font.name = "Times New Roman"
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(0, 0, 0)
        fonts = style.element.rPr.rFonts
        for attr in list(fonts.attrib):
            if attr.lower().endswith("theme"):
                del fonts.attrib[attr]
        fonts.set(qn("w:eastAsia"), "宋体")
        style.paragraph_format.line_spacing = 1.1
        style.paragraph_format.space_after = Pt(10)
    for border in doc.styles["Title"].element.xpath("./w:pPr/w:pBdr/w:bottom"):
        border.set(qn("w:val"), "nil")
    doc.add_paragraph(TITLE, style="Title").runs[0].bold = True
    warning = doc.add_paragraph().add_run(NOTICE)
    warning.bold = True
    warning.font.color.rgb = RGBColor.from_string("91491F")
    if mixed:
        doc.add_paragraph("本表从第四行更换表头。前两份样品测量密度，后两份样品测量孔隙度和渗透率。")
        _add_table(doc, DENSITY + POROSITY)
    else:
        doc.add_paragraph("两张表分别列出密度和孔隙度、渗透率数据。可与同表样例逐项对照。")
        _add_table(doc, DENSITY)
        doc.add_paragraph()
        _add_table(doc, POROSITY)
    # The same content must keep the same hash for upload deduplication.
    raw, result = BytesIO(), BytesIO()
    doc.save(raw)
    with ZipFile(raw) as source, ZipFile(result, "w") as out:
        for name in sorted(source.namelist()):
            out.writestr(ZipInfo(name), source.read(name), compress_type=ZIP_DEFLATED)
    return result.getvalue()


def _pdf():
    with pymupdf.open() as doc:
        doc.set_metadata({
            "title": TITLE,
            "subject": NOTICE,
            "producer": (f"PyMuPDF {pymupdf.VersionBind} / MuPDF {pymupdf.VersionFitz} "
                         "(AGPLv3) - Copyright Artifex Software, Inc."),
        })
        page = doc.new_page(width=612, height=396)
        page.insert_text((54, 62), TITLE, fontname="china-s", fontsize=21)
        page.insert_text((54, 98), NOTICE, fontname="china-s", fontsize=12, color=(0.57, 0.29, 0.12))
        page.insert_text((54, 128), "本页列出两份样品的密度数据，可与同表和分表样例逐项核对。",
                         fontname="china-s", fontsize=12)
        x = (54, 164, 248, 403, 558)
        for i, row in enumerate(DENSITY):
            top = 164 + 43 * i
            for j, value in enumerate(row):
                box = pymupdf.Rect(x[j], top, x[j+1], top + 43)
                page.draw_rect(box, color=(0.72, 0.79, 0.86), width=0.7,
                               fill=(0.88, 0.92, 0.96) if not i else None)
                font = "helv" if value.isascii() else "china-s"
                width = pymupdf.get_text_length(value, fontname=font, fontsize=12)
                left = box.x0 + 11 if j < 2 else box.x1 - 11 - width
                page.insert_text((left, top + 26), value, fontname=font, fontsize=12)
        return doc.tobytes(garbage=4, deflate=True, no_new_id=True)


def create_demo(output_dir=DEFAULT_DIR):
    """Create missing files only. Reject a conflict before writing any samples."""
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    files = {directory / "01-mixed.docx": _docx(mixed=True),
             directory / "02-separate.docx": _docx(mixed=False),
             directory / "03-density.pdf": _pdf()}
    for path, content in files.items():
        if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_size != len(content)
                                                    or path.read_bytes() != content)):
            raise FileExistsError(f"已保留原文件 {path.name}。请用 --output-dir 指定另一个目录。")
    for path, content in files.items():
        if not path.exists():
            with path.open("xb") as out:
                out.write(content)
    return list(files)


def main():
    parser = argparse.ArgumentParser(description=NOTICE)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_DIR, help="样例目录，默认为项目中的 data/demo")
    try:
        paths = create_demo(parser.parse_args().output_dir)
    except OSError as exc:
        parser.error(str(exc))
    print(NOTICE)
    for path in paths:
        print(path)


if __name__ == "__main__":
    main()
