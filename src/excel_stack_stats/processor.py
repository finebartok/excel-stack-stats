from __future__ import annotations

import logging
import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import polars as pl
import pyarrow as pa
import pyarrow.parquet as pq

from excel_stack_stats.models import AggregationReport, ColumnStats

logger = logging.getLogger(__name__)


def _extract_numeric_series(
    series: pl.Series,
    coerce_strings: bool,
) -> tuple[pl.Series | None, bool, bool]:
    """
    Validate and convert a Series to Float64 if it represents numerical data.

    Returns:
        (float_series_or_none, is_native_numeric, is_coerced_numeric)
    """
    dtype = series.dtype

    # Native numeric columns (Int, UInt, Float, Decimal) - excludes Bool & Dates
    if dtype.is_numeric():
        return series.cast(pl.Float64), True, False

    # All-null column in this sheet: do not disqualify, just report nulls later
    if dtype == pl.Null:
        return None, False, False

    # Optional dirty-string coercion (e.g., numeric column containing stray "N/A")
    if coerce_strings and dtype == pl.String:
        non_null_count = series.len() - series.null_count()
        if non_null_count == 0:
            return None, False, False

        casted = series.str.strip_chars().cast(pl.Float64, strict=False)
        parsed_count = casted.len() - casted.null_count()

        # Require at least 50% of non-null strings to parse as numbers
        if parsed_count > 0 and (parsed_count / non_null_count) >= 0.5:
            return casted, False, True

    return None, False, False


def _process_single_workbook(
    file_path: Path,
    sheet_names: list[str],
    mutual_columns: list[str],
    coerce_strings: bool,
) -> tuple[dict[str, ColumnStats], int, int]:
    """Worker routine: process all sheets in one workbook sequentially."""
    local_stats = {col: ColumnStats(column=col) for col in mutual_columns}
    sheets_done = 0
    rows_done = 0

    for sheet_name in sheet_names:
        source_label = f"{file_path.name}::{sheet_name}"
        df = pl.read_excel(
            source=file_path,
            sheet_name=sheet_name,
            columns=mutual_columns,
            engine="calamine",
            raise_if_empty=False,
        )
        sheet_rows = df.height
        sheets_done += 1
        rows_done += sheet_rows

        if sheet_rows == 0:
            continue

        for col in mutual_columns:
            series = df[col]
            float_series, is_native, is_coerced = _extract_numeric_series(
                series, coerce_strings=coerce_strings
            )

            col_stat = local_stats[col]
            if float_series is None:
                if series.dtype == pl.Null:
                    col_stat.null_count += sheet_rows
                continue

            valid = float_series.filter(
                float_series.is_not_null() & float_series.is_finite()
            )
            valid_count = valid.len()
            null_or_invalid = sheet_rows - valid_count

            sheet_stat = ColumnStats(
                column=col,
                min_val=float(valid.min()) if valid_count > 0 else None,
                max_val=float(valid.max()) if valid_count > 0 else None,
                valid_count=valid_count,
                null_count=null_or_invalid,
                min_source=source_label if valid_count > 0 else None,
                max_source=source_label if valid_count > 0 else None,
                seen_native_numeric=is_native,
                seen_coerced_numeric=is_coerced,
            )
            col_stat.merge(sheet_stat)

        del df

    return local_stats, sheets_done, rows_done


def aggregate_workbooks(
    file_sheets: dict[Path, list[str]],
    mutual_columns: list[str],
    workers: int | None = None,
    coerce_strings: bool = False,
) -> AggregationReport:
    """Run parallel streaming aggregation across all discovered workbooks."""
    max_workers = workers or min(os.cpu_count() or 1, 8, max(len(file_sheets), 1))
    merged_stats = {col: ColumnStats(column=col) for col in mutual_columns}
    total_sheets = 0
    total_rows = 0

    if max_workers == 1 or len(file_sheets) == 1:
        for file_path, sheet_names in file_sheets.items():
            file_stats, sheets_done, rows_done = _process_single_workbook(
                file_path, sheet_names, mutual_columns, coerce_strings
            )
            total_sheets += sheets_done
            total_rows += rows_done
            for col, stat in file_stats.items():
                merged_stats[col].merge(stat)
    else:
        with ProcessPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(
                    _process_single_workbook,
                    file_path,
                    sheet_names,
                    mutual_columns,
                    coerce_strings,
                ): file_path
                for file_path, sheet_names in file_sheets.items()
            }
            for future in as_completed(futures):
                file_path = futures[future]
                try:
                    file_stats, sheets_done, rows_done = future.result()
                except Exception as exc:
                    raise RuntimeError(
                        f"Failed processing workbook {file_path}: {exc}"
                    ) from exc

                total_sheets += sheets_done
                total_rows += rows_done
                for col, stat in file_stats.items():
                    merged_stats[col].merge(stat)

    # Keep only confirmed numerical mutual columns
    numeric_stats = {
        col: stat for col, stat in merged_stats.items() if stat.is_numeric_column
    }

    return AggregationReport(
        files_processed=len(file_sheets),
        sheets_processed=total_sheets,
        total_rows_scanned=total_rows,
        mutual_columns=mutual_columns,
        stats=numeric_stats,
    )


def export_stacked_dataset(
    file_sheets: dict[Path, list[str]],
    numeric_columns: list[str],
    output_path: Path,
) -> None:
    """
    Stream-stack confirmed numerical mutual columns across all sheets into
    a single Parquet or CSV file with constant memory usage.
    """
    ext = output_path.suffix.lower()
    if ext not in {".parquet", ".csv"}:
        raise ValueError("Stacked export supports .parquet or .csv output only.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    parquet_writer: pq.ParquetWriter | None = None
    wrote_csv_header = False

    arrow_schema = pa.schema(
        [
            pa.field("_source_file", pa.string()),
            pa.field("_source_sheet", pa.string()),
            *[pa.field(col, pa.float64()) for col in numeric_columns],
        ]
    )

    try:
        for file_path, sheet_names in file_sheets.items():
            for sheet_name in sheet_names:
                df = pl.read_excel(
                    source=file_path,
                    sheet_name=sheet_name,
                    columns=numeric_columns,
                    engine="calamine",
                    raise_if_empty=False,
                )
                if df.height == 0:
                    continue

                cast_exprs = [
                    pl.lit(file_path.name).alias("_source_file"),
                    pl.lit(sheet_name).alias("_source_sheet"),
                    *[
                        pl.col(c).cast(pl.Float64, strict=False).alias(c)
                        for c in numeric_columns
                    ],
                ]
                chunk = df.select(cast_exprs)

                if ext == ".parquet":
                    table = chunk.to_arrow().cast(arrow_schema)
                    if parquet_writer is None:
                        parquet_writer = pq.ParquetWriter(
                            output_path, arrow_schema, compression="zstd"
                        )
                    parquet_writer.write_table(table)
                else:
                    mode = "wb" if not wrote_csv_header else "ab"
                    with output_path.open(mode) as fh:
                        chunk.write_csv(fh, include_header=not wrote_csv_header)
                    wrote_csv_header = True

                del df, chunk
    finally:
        if parquet_writer is not None:
            parquet_writer.close()
