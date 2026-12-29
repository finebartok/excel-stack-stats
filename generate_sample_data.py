from __future__ import annotations

import random
from pathlib import Path

import xlsxwriter


def generate_test_workbooks(
    output_dir: Path = Path("sample_excels"),
    num_files: int = 4,
    sheets_per_file: int = 2,
    rows_per_sheet: int = 60_000,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    regions = ("North", "South", "East", "West")

    for file_idx in range(1, num_files + 1):
        path = output_dir / f"dataset_{file_idx}.xlsx"
        # constant_memory=True streams XML rows directly to disk with minimal RAM
        wb = xlsxwriter.Workbook(str(path), {"constant_memory": True})

        for sheet_idx in range(1, sheets_per_file + 1):
            ws = wb.add_worksheet(f"Batch_{sheet_idx}")
            extra_col = f"file_{file_idx}_only_metric"
            ws.write_row(
                0,
                0,
                ["region", "temperature_c", "revenue_usd", "units_sold", extra_col],
            )

            for r in range(1, rows_per_sheet + 1):
                ws.write_row(
                    r,
                    0,
                    [
                        regions[r % 4],
                        round(random.uniform(-20.0, 55.0) + file_idx, 3),
                        round(random.uniform(10.0, 10_000.0) * sheet_idx, 2),
                        random.randint(1, 5000),
                        r * file_idx,
                    ],
                )

        wb.close()
        size_mb = path.stat().st_size / (1024 * 1024)
        print(f"Created {path} ({size_mb:.2f} MB)")


if __name__ == "__main__":
    generate_test_workbooks()
