import json
import re
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl import Workbook, load_workbook

from logger import logger_config


def _display_value(value: Any) -> str:
    if value is None or bool(pd.isna(value)):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _contains_requirement_id(requirement_id: str, text: str) -> bool:
    if not requirement_id or not text:
        return False

    return re.search(rf"(?<!\w){re.escape(requirement_id)}(?!\w)", text) is not None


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


def get_all_anomalies(cmc_path: str) -> list[dict[str, str]]:
    sheets = pd.read_excel(cmc_path, sheet_name=None, header=None)
    anomalies: list[dict[str, str]] = []
    required_headers = {"CFXID", "Headline", "Description"}

    for sheet_name, frame in sheets.items():
        header_location = None
        for row_number in range(min(frame.shape[0], 20)):
            headers = {_display_value(value): column_number for column_number, value in enumerate(frame.iloc[row_number].tolist()) if _display_value(value)}
            if required_headers.issubset(headers):
                header_location = row_number, headers
                break

        if header_location is None:
            logger_config.print_and_log_error(f"Header line not found in sheet {sheet_name}")
            continue

        header_row, headers = header_location
        for _, row in frame.iloc[header_row + 1 :].iterrows():
            cfxid = _display_value(row.iloc[headers["CFXID"]])
            headline = _display_value(row.iloc[headers["Headline"]])
            description = _display_value(row.iloc[headers["Description"]])
            if cfxid or headline or description:
                anomalies.append(
                    {
                        "CFXID": cfxid,
                        "Headline": headline,
                        "Description": description,
                    }
                )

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

    anomalies_requirments_match = 0

    report_for_json: list[dict[str, Any]] = []
    excel_rows: list[tuple[str, str, str, str]] = []
    for requirement_id in requirements_set:
        if not isinstance(requirement_id, str):
            continue
        matches = [anomaly for anomaly in anomalies if _contains_requirement_id(requirement_id, anomaly["CFXID"]) or _contains_requirement_id(requirement_id, anomaly["Headline"])]

        if matches:
            report_for_json.append(
                {
                    "requirement_id": requirement_id,
                    "anomalies": matches,
                }
            )
            all_anomalies_of_requirement_full_text_description_cell = "\n".join([f"{anomaly["CFXID"]} {anomaly["Headline"]} {anomaly["Description"]}" for anomaly in matches])
            all_anomalies_cfxid_and_headline = "\n".join([f"{anomaly["CFXID"]} {anomaly["Headline"]}" for anomaly in matches])
            excel_rows.append(
                (
                    requirement_id,
                    all_anomalies_cfxid_and_headline,
                    f"{len(matches)}",
                    all_anomalies_of_requirement_full_text_description_cell,
                )
            )
            for anomaly in matches:
                anomalies_requirments_match += 1
                logger_config.print_and_log_info(f"{requirement_id} found in {anomaly["CFXID"]}", do_not_print=True)

    logger_config.print_and_log_info(f"{anomalies_requirments_match} anomalies_requirments_match found")

    output_directory = sysver_path.parent
    output_stem = "Lien entre CFX et anomalies Sysver"
    excel_output_path = output_directory / f"{output_stem}.xlsx"
    json_output_path = output_directory / f"{output_stem}.json"

    with logger_config.stopwatch_with_label(f"Create {excel_output_path}"):
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = "Report"
        worksheet.append(["Requirement ID", "All anomalies (CFX id et titre)", "Nombre anomalies", "All anomalies (y compris texte)"])
        for excel_row in excel_rows:
            worksheet.append(excel_row)
        workbook.save(excel_output_path)

    with logger_config.stopwatch_with_label(f"Create {json_output_path}"):
        with json_output_path.open("w", encoding="utf-8") as json_file:
            json.dump(report_for_json, json_file, ensure_ascii=False, indent=2)


def main() -> None:
    with logger_config.application_logger():
        link_csv_and_sysver_requirements(
            sysver_excel_file_path=r"C:\Users\fr232487\Downloads\SYSVER_2.3_Ateliers.xlsx",
            cmc_excel_file_path=r"D:\Github\yanndanielou-programmation\Python\GenerateCFXHistory\Input_Downloaded\nextatsp_CMC.xlsx",
        )


if __name__ == "__main__":
    main()
