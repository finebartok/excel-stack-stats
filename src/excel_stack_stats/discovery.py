from __future__ import annotations

import logging
from pathlib import Path

import fastexcel
import polars as pl

logger = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {".xlsx", ".xls", ".xlsb", ".ods"}


def find_excel_files(input_path: Path, recursive: bool = False) -> list[Path]:
    """Locate Excel workbooks while ignoring temporary Excel lock files (~$)."""
    if input_path.is_file():
        if input_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            raise ValueError(f"Unsupported file extension: {input_path.suffix}")
        return [input_path]

    if not input_path.is_dir():
        raise FileNotFoundError(f"Input path does not exist: {input_path}")

    iterator = input_path.rglob("*") if recursive else input_path.glob("*")
    files = sorted(
        p
        for p in iterator
        if p.is_file()
        and p.suffix.lower() in SUPPORTED_EXTENSIONS
        and not p.name.startswith("~$")
    )
    if not files:
        raise FileNotFoundError(f"No Excel files found in {input_path}")
    return files


def discover_mutual_columns(
    files: list[Path],
    target_sheet: str | None = None,
) -> tuple[dict[Path, list[str]], list[str]]:
    """
    Scan headers across all target sheets and return:
      1. Mapping of each workbook path to its non-empty sheet names.
      2. Ordered list of mutual columns present in every non-empty sheet.
    """
    file_sheets: dict[Path, list[str]] = {}
    first_sheet_order: list[str] | None = None
    mutual_set: set[str] | None = None

    for file_path in files:
        reader = fastexcel.read_excel(str(file_path))
        available_sheets = reader.sheet_names

        if target_sheet is not None:
            if target_sheet not in available_sheets:
                logger.warning(
                    "Skipping %s: sheet '%s' not found", file_path.name, target_sheet
                )
                continue
            sheets_to_check = [target_sheet]
        else:
            sheets_to_check = list(available_sheets)

        valid_sheets: list[str] = []
        for sheet_name in sheets_to_check:
            header_df = pl.read_excel(
                source=file_path,
                sheet_name=sheet_name,
                engine="calamine",
                read_options={"n_rows": 0},
                raise_if_empty=False,
            )
            cols = header_df.columns
            if not cols:
                logger.warning(
                    "Skipping empty sheet: %s::%s", file_path.name, sheet_name
                )
                continue

            valid_sheets.append(sheet_name)
            if mutual_set is None:
                first_sheet_order = list(cols)
                mutual_set = set(cols)
            else:
                mutual_set &= set(cols)

        if valid_sheets:
            file_sheets[file_path] = valid_sheets

    if not file_sheets or mutual_set is None or first_sheet_order is None:
        return {}, []

    # Preserve the column ordering from the first scanned sheet
    ordered_mutual = [col for col in first_sheet_order if col in mutual_set]
    return file_sheets, ordered_mutual
