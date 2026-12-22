import json
import re
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook

from logger import logger_config


def _display_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _normalized(value: str) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", value).casefold()


def _contains_requirement_id(requirement_id: str, text: str) -> bool:
    if not requirement_id or not text:
        return False

    requirement_normalized = _normalized(requirement_id)
    text_normalized = _normalized(text)
    return bool(requirement_normalized) and requirement_normalized in text_normalized


def _find_header_row(worksheet: Any, required_headers: set[str]) -> tuple[int, dict[str, int]] | None:
    headers_found: dict[str, int] = {}
    for row_number in range(1, worksheet.max_row + 1):
        for column_number in range(1, worksheet.max_column + 1):
            value = _display_value(worksheet.cell(row_number, column_number).value)
            if value:
                headers_found[value] = column_number

        if all(header in headers_found for header in required_headers):
            return row_number, headers_found
    return None


def get_all_requirements(sysver_path: str) -> set[str]:

    with logger_config.stopwatch_with_label(f"Load {sysver_path}", inform_beginning=True):
        sysver_workbook = load_workbook(sysver_path, read_only=True, data_only=True)
    worksheet = sysver_workbook["Sheet1"]

    column_requirements_contents = [str(row[0]) for row in worksheet.iter_rows(min_col=2, max_col=2, values_only=True) if row[0]]
    requirements_list = [requirement for requirement in column_requirements_contents if requirement.upper().startswith(("NEXTEO_ATC", "NEXTEO_ISEPC"))]
    requirements_set = {requirement for requirement in requirements_list}

    logger_config.print_and_log_info(f"{len(column_requirements_contents)} items in column 2")
    logger_config.print_and_log_info(f"{len(requirements_list)} requirements found")
    logger_config.print_and_log_info(f"{len(requirements_set)} unique requirements found")

    assert requirements_set
    return requirements_set


def get_all_anomalies(cmc_path: str) -> set[str]:

    cmc_workbook = load_workbook(cmc_path, read_only=True, data_only=True)
    anomalies: list[dict[str, str]] = []
    for worksheet in cmc_workbook.worksheets:
        header_location = _find_header_row(worksheet, {"CFXID", "Headline", "Description"})
        if header_location is None:
            logger_config.print_and_log_error(f"Header line not found in {worksheet}")
            continue

        header_row, headers = header_location
        cfxid_column = headers[_normalized("CFXID")]
        headline_column = headers[_normalized("Headline")]
        description_column = headers[_normalized("Description")]

        for row_number in range(header_row + 1, worksheet.max_row + 1):
            cfxid = _display_value(worksheet.cell(row_number, cfxid_column).value)
            headline = _display_value(worksheet.cell(row_number, headline_column).value)
            description = _display_value(worksheet.cell(row_number, description_column).value)
            if cfxid or headline or description:
                anomalies.append(
                    {
                        "CFXID": cfxid,
                        "Headline": headline,
                        "Description": description,
                    }
                )
    cmc_workbook.close()

    assert anomalies
    logger_config.print_and_log_info(f"{len(anomalies)} anomalies found")
    return anomalies


def link_csv_and_sysver_requirements(sysver_excel_file_path: str, cmc_excel_file_path: str) -> None:
    sysver_path = Path(sysver_excel_file_path)
    cmc_path = Path(cmc_excel_file_path)

    if not sysver_path.is_file():
        raise FileNotFoundError(sysver_path)
    if not cmc_path.is_file():
        raise FileNotFoundError(cmc_path)

    anomalies = get_all_anomalies(cmc_path)
    requirements_set = get_all_requirements(sysver_path)

    report: list[dict[str, Any]] = []
    excel_rows: list[tuple[str, str, str, str]] = []
    for requirement_id in requirements_set:
        if not isinstance(requirement_id, str):
            continue
        matches = [anomaly for anomaly in anomalies if _contains_requirement_id(requirement_id, anomaly["CFXID"]) or _contains_requirement_id(requirement_id, anomaly["Headline"])]
        report.append(
            {
                "requirement_id": requirement_id,
                "anomalies": matches,
            }
        )
        if matches:
            for anomaly in matches:
                logger_config.print_and_log_info(f"{requirement_id} found in {anomaly.keys()}")
                excel_rows.append(
                    (
                        requirement_id,
                        anomaly["CFXID"],
                        anomaly["Headline"],
                        anomaly["Description"],
                    )
                )
        else:
            excel_rows.append((requirement_id, "", "", ""))

    output_directory = sysver_path.parent
    output_stem = f"{sysver_path.stem}_linked_cfx"
    excel_output_path = output_directory / f"{output_stem}.xlsx"
    json_output_path = output_directory / f"{output_stem}.json"

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Report"
    worksheet.append(["Requirement ID", "CFXID", "Headline", "Description"])
    for excel_row in excel_rows:
        worksheet.append(excel_row)
    workbook.save(excel_output_path)

    with json_output_path.open("w", encoding="utf-8") as json_file:
        json.dump(report, json_file, ensure_ascii=False, indent=2)


def main() -> None:
    with logger_config.application_logger():
        link_csv_and_sysver_requirements(
            sysver_excel_file_path=r"C:\Users\fr232487\Downloads\SYSVER_2.3_Ateliers.xlsx",
            cmc_excel_file_path=r"D:\Github\yanndanielou-programmation\Python\GenerateCFXHistory\Input_Downloaded\nextatsp_CMC.xlsx",
        )


if __name__ == "__main__":
    main()
