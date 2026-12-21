"""Extract test cases from NExTEO PAGS_AS functional test Word documents."""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from docx import Document
from docx.document import Document as DocumentType
from docx.table import Table
from docx.text.paragraph import Paragraph
from docx.oxml.text.paragraph import CT_P
from docx.oxml.table import CT_Tbl

FIELD_LABELS = {
    "cas_de_test": ("cas de test",),
    "famille_d_essais": ("famille d essais", "famille des essais"),
    "titre": ("titre",),
    "environnement_de_test": ("environnement de test",),
    "auteur": ("auteur",),
    "exigences": ("exigences", "exigence"),
    "type_de_test": ("type de test",),
    "description": ("description",),
}

CHAPTER_HEADINGS = {
    "description des cas de test": 7,
    "repartition des cas de test sur la ligne de validation": 8,
    "justification de la repartition entre hote et cible": 9,
    "tracabilite des exigences de la specification": 10,
    "bilan de l activite de test": 11,
    "annexe": 12,
}


def normalize_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    without_accents = "".join(character for character in decomposed if not unicodedata.combining(character))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", without_accents.lower()).split())


def recognized_field(value: str) -> str | None:
    normalized = normalize_text(value)
    for field, labels in FIELD_LABELS.items():
        if normalized in labels:
            return field
    return None


def extract_table_fields(table: Table) -> dict[str, str] | None:
    fields: dict[str, str] = {}
    known_labels = {normalize_text(label) for labels in FIELD_LABELS.values() for label in labels}

    for row in table.rows:
        cells = list(row.cells)
        label_index: int | None = None
        field: str | None = None
        for index, cell in enumerate(cells):
            candidate_field = recognized_field(cell.text.strip())
            if candidate_field is not None:
                label_index = index
                field = candidate_field
                break

        if field is None or label_index is None or field in fields:
            continue

        value = ""
        for cell in cells[label_index + 1 :]:
            candidate = cell.text.strip()
            if not candidate:
                continue
            candidate_normalized = normalize_text(candidate)
            if candidate_normalized in known_labels:
                continue
            value = candidate
            break
        if value:
            fields[field] = value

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
    has_outline_level = paragraph_properties is not None and paragraph_properties.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}outlineLvl") is not None
    return style_name.startswith(("heading", "titre")) or style_name == "title" or has_outline_level


def chapter_from_heading(paragraph: Paragraph) -> tuple[int | None, str]:
    heading_text = paragraph.text.strip()
    normalized = normalize_text(heading_text)
    for heading, chapter in CHAPTER_HEADINGS.items():
        if normalized == heading:
            return chapter, heading_text

    match = re.match(r"^(\d+)(?:[.\s]|$)", heading_text)
    if match:
        return int(match.group(1)), heading_text
    return None, heading_text


def chapter_index(document: DocumentType) -> dict[str, tuple[str, str]]:
    index: dict[str, tuple[str, str]] = {}
    for paragraph in document.paragraphs:
        parts = [part.strip() for part in paragraph.text.split("\t")]
        if len(parts) < 2:
            continue
        number = parts[0].rstrip(".")
        title = parts[1].strip()
        if re.fullmatch(r"\d+(?:\.\d+)+", number):
            index[normalize_text(title)] = (number, title)
    return index


def parse_document(document_path: Path, first_chapter: int = 7) -> list[dict[str, str]]:
    document = Document(str(document_path))
    tests: list[dict[str, str]] = []
    current_root_chapter_number: int | None = None
    current_root_chapter_name = ""
    chapter_details = ("", "")
    chapter_index_by_title = chapter_index(document)

    for block in iter_document_blocks(document):
        if isinstance(block, Paragraph):
            if not is_heading(block):
                continue
            heading_chapter, heading_name = chapter_from_heading(block)
            if heading_chapter is not None:
                current_root_chapter_number = heading_chapter
                current_root_chapter_name = heading_name
                chapter_details = ("", "")
            else:
                normalized_heading = normalize_text(block.text)
                exact_chapter = chapter_index_by_title.get(normalized_heading)
                if exact_chapter is not None:
                    chapter_details = exact_chapter
            continue

        if current_root_chapter_number is None or current_root_chapter_number < first_chapter:
            continue
        fields = extract_table_fields(block)
        if fields is not None:
            exact_number, exact_title = chapter_details
            tests.append(
                {
                    "numero_chapitre_parent": str(current_root_chapter_number),
                    "nom_chapitre_parent": current_root_chapter_name,
                    "numero_chapitre_exact": exact_number,
                    "titre_chapitre": exact_title,
                    **fields,
                }
            )

    if not tests:
        raise ValueError("Aucun cas de test trouve a partir du chapitre " f"{first_chapter}. Verifiez le format du document Word.")
    return tests


@contextmanager
def readable_document_path(source_path: Path) -> Iterator[Path]:
    suffix = source_path.suffix.lower()
    if suffix == ".docx":
        yield source_path
        return
    if suffix != ".doc":
        raise ValueError("Le fichier d'entree doit etre au format .doc ou .docx.")

    try:
        import win32com.client
    except ImportError as error:
        raise RuntimeError(
            "La lecture d'un fichier .doc necessite Microsoft Word et pywin32. " "Installez pywin32 (pip install pywin32), ou convertissez le fichier " "en .docx puis relancez le script."
        ) from error

    with tempfile.TemporaryDirectory(prefix="nexteo_ctf_") as temporary_directory:
        converted_path = Path(temporary_directory) / f"{source_path.stem}.docx"
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        document = None
        try:
            document = word.Documents.Open(str(source_path.resolve()), ReadOnly=True, AddToRecentFiles=False)
            document.SaveAs2(str(converted_path), FileFormat=16)
        finally:
            if document is not None:
                document.Close(False)
            word.Quit()
        yield converted_path


def write_xlsx(tests: list[dict[str, str]], output_path: Path) -> None:
    columns = [
        "numero_chapitre_parent",
        "nom_chapitre_parent",
        "numero_chapitre_exact",
        "titre_chapitre",
        "cas_de_test",
        "famille_d_essais",
        "titre",
        "environnement_de_test",
        "auteur",
        "exigences",
        "type_de_test",
        "description",
    ]

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Cas de test"
    worksheet.append(columns)

    header_fill = PatternFill("solid", fgColor="D9EAF7")
    for cell in worksheet[1]:
        cell.font = Font(bold=True)
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for test in tests:
        worksheet.append([test.get(column, "") for column in columns])

    worksheet.freeze_panes = "A2"
    worksheet.auto_filter.ref = worksheet.dimensions
    for column_index, column in enumerate(columns, start=1):
        values = [column] + [test.get(column, "") for test in tests]
        max_length = max(len(value) for value in values)
        worksheet.column_dimensions[get_column_letter(column_index)].width = min(max(max_length + 2, 12), 60)
    for row in worksheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)

    workbook.save(output_path)


def main() -> None:
    argument_parser = argparse.ArgumentParser(description="Extrait les cas de test NExTEO PAGS_AS d'un document Word.")
    argument_parser.add_argument("document", type=Path, help="Fichier source .doc ou .docx")
    argument_parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="Fichier JSON de sortie (par defaut : meme nom que la source)",
    )
    argument_parser.add_argument(
        "--from-chapter",
        type=int,
        default=7,
        help="Premier chapitre a traiter (7 par defaut)",
    )
    arguments = argument_parser.parse_args()

    source_path = arguments.document
    if not source_path.is_file():
        argument_parser.error(f"Fichier introuvable : {source_path}")
    output_path = arguments.output or source_path.with_suffix(".json")
    if output_path.suffix.lower() != ".json":
        output_path = output_path.with_suffix(".json")
    xlsx_output_path = output_path.with_suffix(".xlsx")

    with readable_document_path(source_path) as document_path:
        tests = parse_document(document_path, arguments.from_chapter)

    output_path.write_text(
        json.dumps(tests, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    write_xlsx(tests, xlsx_output_path)
    print(f"{len(tests)} cas de test exportes dans {output_path} " f"et {xlsx_output_path}")


if __name__ == "__main__":
    main()
