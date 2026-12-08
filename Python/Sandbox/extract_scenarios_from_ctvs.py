"""Extract test summaries from the ATS system validation Word document."""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from docx import Document
from docx.document import Document as DocumentType
from docx.table import Table
from docx.text.paragraph import Paragraph
from docx.oxml.text.paragraph import CT_P
from docx.oxml.table import CT_Tbl
from docx.oxml.ns import qn


FIELD_LABELS = {
    "nom_du_test": ("nom du test",),
    "objectifs": ("objectifs", "objectif"),
    "exigences": ("exigences", "exigence"),
    "etat_initial": ("etat initial",),
}
CHAPTER_PATTERN = re.compile(r"^\s*(\d+(?:\.\d+)*)(?:[.)]|\s|$)\s*(.*?)\s*$")


def normalize_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    without_accents = "".join(
        character
        for character in decomposed
        if not unicodedata.combining(character)
    )
    return " ".join(re.sub(r"[^a-z0-9]+", " ", without_accents.lower()).split())


def label_in_cell(value: str) -> tuple[str | None, str]:
    """Return a recognized field and any value written after its label."""
    lines = value.splitlines() or [value]
    for line_index, line in enumerate(lines):
        normalized_line = normalize_text(line)
        for field, labels in FIELD_LABELS.items():
            for label in labels:
                if normalized_line == label:
                    return field, "\n".join(lines[line_index + 1 :]).strip()
                if normalized_line.startswith(label + " "):
                    return field, line.strip()[len(label) :].lstrip(" :\t-")
    return None, ""


def extract_table_fields(table: Table) -> dict[str, str] | None:
    fields: dict[str, str] = {}
    rows = table.rows

    for row_index, row in enumerate(rows):
        cells = row.cells
        recognized = [
            (column_index, *label_in_cell(cell.text))
            for column_index, cell in enumerate(cells)
        ]
        label_count = sum(field is not None for _, field, _ in recognized)

        for column_index, field, inline_value in recognized:
            if field is None or fields.get(field):
                continue
            value = inline_value

            if not value and label_count > 1 and row_index + 1 < len(rows):
                next_cells = rows[row_index + 1].cells
                if column_index < len(next_cells):
                    candidate = next_cells[column_index].text.strip()
                    if label_in_cell(candidate)[0] is None:
                        value = candidate

            if not value:
                for candidate_cell in cells[column_index + 1 :]:
                    candidate = candidate_cell.text.strip()
                    if candidate and label_in_cell(candidate)[0] is None:
                        value = candidate
                        break

            if not value and row_index + 1 < len(rows):
                next_cells = rows[row_index + 1].cells
                if column_index < len(next_cells):
                    candidate = next_cells[column_index].text.strip()
                    if label_in_cell(candidate)[0] is None:
                        value = candidate

            fields[field] = value.strip()

    if all(field in fields for field in FIELD_LABELS):
        return fields
    return None


def iter_document_blocks(document: DocumentType) -> Iterator[Paragraph | Table]:
    for child in document.element.body.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, document)
        elif isinstance(child, CT_Tbl):
            yield Table(child, document)


def is_heading(paragraph: Paragraph) -> bool:
    style_name = paragraph.style.name.lower() if paragraph.style else ""
    paragraph_properties = paragraph._p.pPr
    has_outline_level = (
        paragraph_properties is not None
        and paragraph_properties.find(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}outlineLvl"
        )
        is not None
    )
    return (
        style_name.startswith(("heading", "titre"))
        or style_name == "title"
        or has_outline_level
    )


def heading_list_number(
    paragraph: Paragraph,
    document: DocumentType,
    counters: dict[tuple[str, int], int],
) -> str | None:
    paragraph_properties = paragraph._p.pPr
    numbering_properties = (
        paragraph_properties.find(qn("w:numPr"))
        if paragraph_properties is not None
        else None
    )
    style = paragraph.style
    while numbering_properties is None and style is not None:
        style_properties = style.element.find(qn("w:pPr"))
        if style_properties is not None:
            numbering_properties = style_properties.find(qn("w:numPr"))
        style = style.base_style
    if numbering_properties is None:
        return None

    number_id_element = numbering_properties.find(qn("w:numId"))
    if number_id_element is None:
        return None
    number_id = number_id_element.get(qn("w:val"))
    if number_id is None:
        return None

    level_element = numbering_properties.find(qn("w:ilvl"))
    level_index = int(level_element.get(qn("w:val"), "0")) if level_element is not None else 0
    numbering = document.part.numbering_part.element
    number_element = next(
        (
            element
            for element in numbering.findall(qn("w:num"))
            if element.get(qn("w:numId")) == number_id
        ),
        None,
    )
    if number_element is None:
        return None
    abstract_id_element = number_element.find(qn("w:abstractNumId"))
    if abstract_id_element is None:
        return None
    abstract_id = abstract_id_element.get(qn("w:val"))
    abstract_element = next(
        (
            element
            for element in numbering.findall(qn("w:abstractNum"))
            if element.get(qn("w:abstractNumId")) == abstract_id
        ),
        None,
    )
    if abstract_element is None:
        return None

    levels = {
        int(element.get(qn("w:ilvl"), "0")): element
        for element in abstract_element.findall(qn("w:lvl"))
    }
    current_level = levels.get(level_index)
    if current_level is None:
        return None
    level_text_element = current_level.find(qn("w:lvlText"))
    if level_text_element is None:
        return None
    level_text = level_text_element.get(qn("w:val"), "")

    start = current_level.find(qn("w:start"))
    initial_value = int(start.get(qn("w:val"), "1")) if start is not None else 1
    for override in number_element.findall(qn("w:lvlOverride")):
        if int(override.get(qn("w:ilvl"), "0")) == level_index:
            start_override = override.find(qn("w:startOverride"))
            if start_override is not None:
                initial_value = int(start_override.get(qn("w:val"), str(initial_value)))
            break

    counter_key = (number_id, level_index)
    counters[counter_key] = counters.get(counter_key, initial_value - 1) + 1
    for deeper_level in range(level_index + 1, 9):
        counters.pop((number_id, deeper_level), None)

    def replace_level(match: re.Match[str]) -> str:
        referenced_level = int(match.group(1)) - 1
        referenced_key = (number_id, referenced_level)
        value = counters.get(referenced_key)
        if value is None:
            referenced_element = levels.get(referenced_level)
            referenced_start = (
                referenced_element.find(qn("w:start"))
                if referenced_element is not None
                else None
            )
            value = (
                int(referenced_start.get(qn("w:val"), "1"))
                if referenced_start is not None
                else 1
            )
        return str(value)

    rendered = re.sub(r"%([1-9])", replace_level, level_text).rstrip(".")
    return rendered or None


def parse_document(document_path: Path) -> list[dict[str, str]]:
    document = Document(str(document_path))
    tests: list[dict[str, str]] = []
    current_chapter_number: str | None = None
    current_chapter_name = ""
    numbering_counters: dict[tuple[str, int], int] = {}

    for block in iter_document_blocks(document):
        if isinstance(block, Paragraph):
            if not is_heading(block):
                continue
            heading_text = block.text.strip()
            match = CHAPTER_PATTERN.match(heading_text)
            if match is None:
                list_number = heading_list_number(
                    block, document, numbering_counters
                )
                if list_number is not None:
                    match = CHAPTER_PATTERN.match(f"{list_number} {heading_text}")
            if match:
                chapter_number, chapter_name = match.groups()
                current_chapter_number = (
                    chapter_number if int(chapter_number.split(".", 1)[0]) >= 2 else None
                )
                current_chapter_name = chapter_name.strip()
        elif current_chapter_number is not None:
            fields = extract_table_fields(block)
            if fields is not None:
                tests.append(
                    {
                        "numero_chapitre": current_chapter_number,
                        "nom_chapitre": current_chapter_name,
                        **fields,
                    }
                )

    if not tests:
        raise ValueError(
            "Aucun test trouvé. Vérifiez que les chapitres sont des titres Word "
            "numérotés à partir de 2 et que leurs tableaux contiennent les champs "
            "Nom du test, Objectifs, Exigences et Etat initial."
        )
    return tests


@contextmanager
def readable_document_path(source_path: Path) -> Iterator[Path]:
    suffix = source_path.suffix.lower()
    if suffix == ".docx":
        yield source_path
        return
    if suffix != ".doc":
        raise ValueError("Le fichier d'entrée doit être au format .doc ou .docx.")

    try:
        import win32com.client
    except ImportError as error:
        raise RuntimeError(
            "La lecture d'un fichier .doc nécessite Microsoft Word et pywin32. "
            "Installez pywin32 (pip install pywin32), ou convertissez le fichier "
            "en .docx puis relancez le script."
        ) from error

    with tempfile.TemporaryDirectory(prefix="ats_doc_") as temporary_directory:
        converted_path = Path(temporary_directory) / f"{source_path.stem}.docx"
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        document = None
        try:
            document = word.Documents.Open(
                str(source_path.resolve()), ReadOnly=True, AddToRecentFiles=False
            )
            document.SaveAs2(str(converted_path), FileFormat=16)
        finally:
            if document is not None:
                document.Close(False)
            word.Quit()
        yield converted_path


def main() -> None:
    argument_parser = argparse.ArgumentParser(
        description="Extrait les tests d'un cahier ATS Word vers un fichier JSON."
    )
    argument_parser.add_argument("document", type=Path, help="Fichier source .doc ou .docx")
    argument_parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="Fichier JSON de sortie (par défaut : même nom que la source)",
    )
    arguments = argument_parser.parse_args()

    source_path = arguments.document
    if not source_path.is_file():
        argument_parser.error(f"Fichier introuvable : {source_path}")
    output_path = arguments.output or source_path.with_suffix(".json")

    with readable_document_path(source_path) as document_path:
        tests = parse_document(document_path)

    output_path.write_text(
        json.dumps(tests, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"{len(tests)} test(s) exporté(s) dans {output_path}")


if __name__ == "__main__":
    main()
