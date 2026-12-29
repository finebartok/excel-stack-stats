from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

import polars as pl

from excel_stack_stats.discovery import discover_mutual_columns, find_excel_files
from excel_stack_stats.models import AggregationReport
from excel_stack_stats.processor import aggregate_workbooks, export_stacked_dataset


def build_summary_dataframe(report: AggregationReport) -> pl.DataFrame:
    rows = [
        {
            "column": stat.column,
            "min": stat.min_val,
            "max": stat.max_val,
            "valid_count": stat.valid_count,
            "null_or_invalid_count": stat.null_count,
            "min_source": stat.min_source,
            "max_source": stat.max_source,
        }
        for stat in report.stats.values()
    ]
    return pl.DataFrame(rows)


def save_summary(df: pl.DataFrame, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    ext = output_path.suffix.lower()
    if ext == ".xlsx":
        df.write_excel(output_path)
    elif ext == ".csv":
        df.write_csv(output_path)
    else:
        raise ValueError("Summary output must end in .csv or .xlsx")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="excel-stack-stats",
        description="Stack mutual numerical columns across large Excel files and calculate global min/max.",
    )
    parser.add_argument(
        "input_path",
        type=Path,
        help="Directory of Excel files (or a single multi-sheet workbook).",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("summary_stats.csv"),
        help="Summary output file (.csv or .xlsx). Default: summary_stats.csv",
    )
    parser.add_argument(
        "-r",
        "--recursive",
        action="store_true",
        help="Recursively scan subdirectories for Excel files.",
    )
    parser.add_argument(
        "--sheet",
        type=str,
        default=None,
        help="Only process a specific sheet name in every workbook (default: all sheets).",
    )
    parser.add_argument(
        "-w",
        "--workers",
        type=int,
        default=None,
        help="Number of parallel worker processes (default: up to 8 CPU cores).",
    )
    parser.add_argument(
        "--coerce-strings",
        action="store_true",
        help="Coerce string columns that mostly contain numeric values (e.g., mixed with 'N/A').",
    )
    parser.add_argument(
        "--export-stacked",
        type=Path,
        default=None,
        help="Optional path (.parquet or .csv) to write the full stacked numerical dataset.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = parse_args(argv)
    t0 = time.perf_counter()

    files = find_excel_files(args.input_path, recursive=args.recursive)
    print(f"Found {len(files)} workbook(s). Scanning headers for mutual columns...")

    file_sheets, mutual_columns = discover_mutual_columns(files, target_sheet=args.sheet)
    if not mutual_columns:
        print("No mutual columns found across the selected sheets.", file=sys.stderr)
        sys.exit(1)

    print(
        f"Mutual columns ({len(mutual_columns)}): {', '.join(mutual_columns)}\n"
        f"Aggregating across {sum(len(s) for s in file_sheets.values())} sheet(s)..."
    )

    report = aggregate_workbooks(
        file_sheets=file_sheets,
        mutual_columns=mutual_columns,
        workers=args.workers,
        coerce_strings=args.coerce_strings,
    )

    if not report.stats:
        print("No numerical columns found among the mutual columns.", file=sys.stderr)
        sys.exit(1)

    summary_df = build_summary_dataframe(report)
    save_summary(summary_df, args.output)

    if args.export_stacked is not None:
        print(f"Streaming stacked dataset to {args.export_stacked}...")
        export_stacked_dataset(
            file_sheets=file_sheets,
            numeric_columns=list(report.stats.keys()),
            output_path=args.export_stacked,
        )

    elapsed = time.perf_counter() - t0
    print(
        f"\nCompleted in {elapsed:.2f}s | "
        f"Files: {report.files_processed} | "
        f"Sheets: {report.sheets_processed} | "
        f"Rows scanned: {report.total_rows_scanned:,}"
    )
    print(summary_df)
    print(f"\nSaved summary report to: {args.output}")


if __name__ == "__main__":
    main()
