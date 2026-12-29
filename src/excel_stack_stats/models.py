from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class SheetTarget:
    """Identifies a single worksheet inside an Excel workbook."""

    file_path: Path
    sheet_name: str

    @property
    def label(self) -> str:
        return f"{self.file_path.name}::{self.sheet_name}"


@dataclass
class ColumnStats:
    """Running stacked statistics for a single numerical column."""

    column: str
    min_val: float | None = None
    max_val: float | None = None
    valid_count: int = 0
    null_count: int = 0
    min_source: str | None = None
    max_source: str | None = None
    seen_native_numeric: bool = False
    seen_coerced_numeric: bool = False

    def merge(self, other: ColumnStats) -> None:
        """Combine another sheet's or worker's stats into this accumulator."""
        self.valid_count += other.valid_count
        self.null_count += other.null_count
        self.seen_native_numeric = self.seen_native_numeric or other.seen_native_numeric
        self.seen_coerced_numeric = self.seen_coerced_numeric or other.seen_coerced_numeric

        if other.min_val is not None and (
            self.min_val is None or other.min_val < self.min_val
        ):
            self.min_val = other.min_val
            self.min_source = other.min_source

        if other.max_val is not None and (
            self.max_val is None or other.max_val > self.max_val
        ):
            self.max_val = other.max_val
            self.max_source = other.max_source

    @property
    def is_numeric_column(self) -> bool:
        return self.seen_native_numeric or self.seen_coerced_numeric


@dataclass
class AggregationReport:
    """Final output of a full run across all workbooks."""

    files_processed: int
    sheets_processed: int
    total_rows_scanned: int
    mutual_columns: list[str]
    stats: dict[str, ColumnStats]
