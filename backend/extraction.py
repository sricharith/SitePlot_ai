"""Bounded document extraction with page, paragraph or table-row locators."""
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pymupdf
import openpyxl
import pandas as pd
from docx import Document


@dataclass
class Section:
    text: str
    locator: str
    page: int | None = None
    fields: dict = field(default_factory=dict)


def check_archive(path):
    with ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > 2500 or sum(item.file_size for item in entries) > 40_000_000:
            raise ValueError("Office document exceeds the extraction limit.")


def table_sections(rows, label):
    headers = next(rows, ())
    for number, row in enumerate(rows, 2):
        values = {str(key).strip(): str(value).strip() for key, value in zip(headers, row)
                  if key is not None and str(key).strip() and value is not None and str(value).strip()}
        if values:
            yield Section("\n".join(f"{k}: {v}" for k, v in values.items()), f"{label}, row {number}", fields=values)


def read_sections(path: Path, extension: str):
    if extension == ".pdf":
        with pymupdf.open(path) as doc:
            if doc.needs_pass or len(doc) > 200:
                raise ValueError("PDF is encrypted or exceeds 200 pages.")
            for page in doc:
                yield Section(page.get_text(), f"Page {page.number + 1}", page.number + 1)
    elif extension == ".docx":
        check_archive(path)
        doc = Document(path)
        for number, paragraph in enumerate(doc.paragraphs, 1):
            yield Section(paragraph.text, f"Paragraph {number}")
        for number, table in enumerate(doc.tables, 1):
            rows = ([cell.text for cell in row.cells] for row in table.rows)
            yield from table_sections(rows, f"Table {number}")
    elif extension == ".xlsx":
        check_archive(path)
        with path.open("rb") as source:
            book = openpyxl.load_workbook(source, read_only=True, data_only=True, keep_links=False)
            try:
                for sheet in book:
                    if (sheet.max_column or 0) > 100 or (sheet.max_row or 0) > 1001:
                        raise ValueError("Worksheet exceeds 100 columns or 1,000 data rows.")
                    yield from table_sections(sheet.values, sheet.title)
            finally:
                book.close()
    elif extension == ".csv":
        source = path.read_bytes()
        dialect = ";" if source.splitlines()[0].count(b";") > source.splitlines()[0].count(b",") else ","
        frame = pd.read_csv(BytesIO(source), dtype=str, encoding="utf-8-sig",
                            sep=dialect, keep_default_na=False, nrows=1001)
        if len(frame) > 1000 or len(frame.columns) > 100:
            raise ValueError("CSV exceeds 100 columns or 1,000 data rows.")
        yield from table_sections(iter([list(frame.columns), *frame.itertuples(index=False, name=None)]), "CSV")
    else:
        # Keep adjacent labelled fields together so a date stays attached to its activity.
        with path.open(encoding="utf-8-sig") as source:
            paragraph, start = [], 1
            for number, line in enumerate(source, 1):
                if "\x00" in line:
                    raise ValueError("Text file contains binary data.")
                if line.strip():
                    if not paragraph:
                        start = number
                    paragraph.append(line.rstrip())
                elif paragraph:
                    yield Section("\n".join(paragraph), f"Lines {start}–{number - 1}")
                    paragraph.clear()
            if paragraph:
                yield Section("\n".join(paragraph), f"Lines {start}–{start + len(paragraph) - 1}")


def extract(path, extension):
    result, characters = [], 0
    for section in read_sections(path, extension):
        section.text = section.text.strip()
        if not section.text:
            continue
        characters += len(section.text)
        if len(result) >= 1000 or len(section.text) > 40000 or characters > 500000:
            raise ValueError("Document exceeds the text extraction limit.")
        result.append(section)
    if not result:
        raise ValueError("No machine-readable text was found.")
    return result
