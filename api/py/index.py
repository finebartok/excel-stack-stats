from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Iterator, Literal
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

# Ensure Turn 1's src/excel_stack_stats package is importable in both local & Vercel runtimes
ROOT_DIR = Path(__file__).resolve().parents[2]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from excel_stack_stats.discovery import SUPPORTED_EXTENSIONS, discover_mutual_columns
from excel_stack_stats.processor import aggregate_workbooks, export_stacked_dataset

# Stay safely under serverless 512 MB /tmp cap
MAX_BATCH_TMP_BYTES = 450 * 1024 * 1024
ALLOWED_BLOB_SUFFIX = ".blob.vercel-storage.com"

app = FastAPI(title="Excel Stack Stats API", version="0.1.0")


class BlobInput(BaseModel):
    url: str
    filename: str


class AnalyzeRequest(BaseModel):
    blobs: list[BlobInput] = Field(..., min_length=1, max_length=100)
    sheet: str | None = None
    coerce_strings: bool = False


class ExportRequest(BaseModel):
    blobs: list[BlobInput] = Field(..., min_length=1, max_length=100)
    numeric_columns: list[str] = Field(..., min_length=1)
    sheet: str | None = None
    format: Literal["parquet", "csv"] = "parquet"


def _validate_blob_url(url: str) -> None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host.endswith(ALLOWED_BLOB_SUFFIX):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid Blob URL host: {host or 'unknown'}",
        )


def _download_blobs_to_dir(blobs: list[BlobInput], dest_dir: Path) -> list[Path]:
    """Stream Excel files from Vercel Blob to /tmp with SSRF and byte-cap checks."""
    downloaded: list[Path] = []
    total_bytes = 0
    headers: dict[str, str] = {}

    blob_token = os.environ.get("BLOB_READ_WRITE_TOKEN")
    if blob_token:
        headers["Authorization"] = f"Bearer {blob_token}"

    with httpx.Client(timeout=120.0, follow_redirects=True) as client:
        for idx, item in enumerate(blobs):
            _validate_blob_url(item.url)
            safe_name = Path(item.filename).name
            suffix = Path(safe_name).suffix.lower()
            if suffix not in SUPPORTED_EXTENSIONS:
                raise HTTPException(
                    status_code=400,
                    detail=f"Unsupported extension '{suffix}' on file '{safe_name}'.",
                )

            local_path = dest_dir / f"{idx:03d}_{safe_name}"
            with client.stream("GET", item.url, headers=headers) as resp:
                if resp.status_code != 200:
                    raise HTTPException(
                        status_code=502,
                        detail=f"Failed to download '{safe_name}' from Blob (HTTP {resp.status_code}).",
                    )
                with local_path.open("wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=1024 * 1024):
                        total_bytes += len(chunk)
                        if total_bytes > MAX_BATCH_TMP_BYTES:
                            raise HTTPException(
                                status_code=413,
                                detail="Batch exceeds serverless /tmp storage limit (450 MB). Split into smaller batches.",
                            )
                        fh.write(chunk)

            downloaded.append(local_path)

    return downloaded


@app.get("/api/py/health")
def health() -> dict[str, str]:
    return {"status": "ok", "engine": "polars+calamine"}


@app.post("/api/py/analyze")
def analyze_workbooks(payload: AnalyzeRequest) -> dict:
    t0 = time.perf_counter()
    tmp_dir = Path(tempfile.mkdtemp(prefix=f"excel_stats_{uuid.uuid4().hex[:8]}_"))

    try:
        files = _download_blobs_to_dir(payload.blobs, tmp_dir)
        target_sheet = payload.sheet.strip() if payload.sheet else None

        file_sheets, mutual_columns = discover_mutual_columns(
            files, target_sheet=target_sheet
        )
        if not mutual_columns:
            raise HTTPException(
                status_code=422,
                detail="No mutual columns found across the uploaded sheets.",
            )

        # workers=1 is required in serverless runtimes lacking /dev/shm semaphores
        report = aggregate_workbooks(
            file_sheets=file_sheets,
            mutual_columns=mutual_columns,
            workers=1,
            coerce_strings=payload.coerce_strings,
        )
        if not report.stats:
            raise HTTPException(
                status_code=422,
                detail="Mutual columns were found, but none contained numerical values.",
            )

        def clean_source(src: str | None) -> str | None:
            if not src or "_" not in src:
                return src
            # Strip the 000_ collision prefix added during /tmp download
            return src.split("_", 1)[1]

        return {
            "elapsed_seconds": round(time.perf_counter() - t0, 3),
            "files_processed": report.files_processed,
            "sheets_processed": report.sheets_processed,
            "total_rows_scanned": report.total_rows_scanned,
            "mutual_columns": report.mutual_columns,
            "numeric_columns": list(report.stats.keys()),
            "stats": [
                {
                    "column": s.column,
                    "min": s.min_val,
                    "max": s.max_val,
                    "valid_count": s.valid_count,
                    "null_or_invalid_count": s.null_count,
                    "min_source": clean_source(s.min_source),
                    "max_source": clean_source(s.max_source),
                }
                for s in report.stats.values()
            ],
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


@app.post("/api/py/export")
def export_stacked(payload: ExportRequest) -> StreamingResponse:
    tmp_dir = Path(tempfile.mkdtemp(prefix=f"excel_export_{uuid.uuid4().hex[:8]}_"))
    try:
        files = _download_blobs_to_dir(payload.blobs, tmp_dir)
        target_sheet = payload.sheet.strip() if payload.sheet else None
        file_sheets, mutual_columns = discover_mutual_columns(
            files, target_sheet=target_sheet
        )

        valid_cols = [c for c in payload.numeric_columns if c in mutual_columns]
        if not valid_cols:
            raise HTTPException(
                status_code=422,
                detail="Requested numeric columns are not present as mutual columns.",
            )

        out_name = f"stacked_numeric.{payload.format}"
        out_path = tmp_dir / out_name
        export_stacked_dataset(
            file_sheets=file_sheets,
            numeric_columns=valid_cols,
            output_path=out_path,
        )
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise

    media_type = (
        "application/octet-stream" if payload.format == "parquet" else "text/csv"
    )

    def file_iterator() -> Iterator[bytes]:
        try:
            with out_path.open("rb") as fh:
                while chunk := fh.read(1024 * 1024):
                    yield chunk
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    return StreamingResponse(
        file_iterator(),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{out_name}"'},
    )
