"""Explicit synthetic source files for SQL tests; never presented as real reports."""
import hashlib
from app.config import DATA_DIR
from docx import Document

def write_source(report_id,text):
    folder=DATA_DIR/'synthetic-test-sources';folder.mkdir(parents=True,exist_ok=True)
    path=folder/(report_id+'.docx');doc=Document()
    for paragraph in text if isinstance(text,list) else [text]:doc.add_paragraph(paragraph)
    doc.save(path)
    return str(path),hashlib.sha256(path.read_bytes()).hexdigest()
