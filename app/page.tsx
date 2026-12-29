"use client";

import { upload } from "@vercel/blob/client";
import {
  Download,
  FileSpreadsheet,
  Loader2,
  Play,
  Trash2,
  UploadCloud,
} from "lucide-react";
import { useRef, useState } from "react";

interface ColumnStatRow {
  column: string;
  min: number | null;
  max: number | null;
  valid_count: number;
  null_or_invalid_count: number;
  min_source: string | null;
  max_source: string | null;
}

interface AnalysisResult {
  elapsed_seconds: number;
  files_processed: number;
  sheets_processed: number;
  total_rows_scanned: number;
  mutual_columns: string[];
  numeric_columns: string[];
  stats: ColumnStatRow[];
}

interface UploadedBlob {
  url: string;
  filename: string;
}

const VALID_EXT = /\.(xlsx|xls|xlsb|ods)$/i;

export default function HomePage() {
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [files, setFiles] = useState<File[]>([]);
  const [uploadProgress, setUploadProgress] = useState<Record<string, number>>({});
  const [uploadedBlobs, setUploadedBlobs] = useState<UploadedBlob[]>([]);

  const [sheetFilter, setSheetFilter] = useState("");
  const [coerceStrings, setCoerceStrings] = useState(false);
  const [passcode, setPasscode] = useState("");

  const [stage, setStage] = useState<
    "idle" | "uploading" | "analyzing" | "exporting" | "done"
  >("idle");
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<AnalysisResult | null>(null);

  const addFiles = (incoming: FileList | null) => {
    if (!incoming) return;
    const accepted = Array.from(incoming).filter((f) => VALID_EXT.test(f.name));
    if (accepted.length === 0) {
      setError("Please select Excel files (.xlsx, .xls, .xlsb, .ods).");
      return;
    }
    setError(null);
    setFiles((prev) => {
      const existing = new Set(prev.map((f) => `${f.name}-${f.size}`));
      const unique = accepted.filter((f) => !existing.has(`${f.name}-${f.size}`));
      return [...prev, ...unique];
    });
  };

  const cleanupBlobs = async (blobsToDelete: UploadedBlob[]) => {
    if (blobsToDelete.length === 0) return;
    await fetch("/api/blob/cleanup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ urls: blobsToDelete.map((b) => b.url) }),
    }).catch(() => {});
  };

  const handleReset = async () => {
    await cleanupBlobs(uploadedBlobs);
    setUploadedBlobs([]);
    setFiles([]);
    setUploadProgress({});
    setResult(null);
    setError(null);
    setStage("idle");
  };

  const handleRun = async () => {
    if (files.length === 0) return;
    setError(null);
    setResult(null);

    // Clean any previous run's temp blobs before starting a new batch
    if (uploadedBlobs.length > 0) {
      await cleanupBlobs(uploadedBlobs);
      setUploadedBlobs([]);
    }

    const freshlyUploaded: UploadedBlob[] = [];
    try {
      setStage("uploading");
      for (const file of files) {
        const key = `${file.name}-${file.size}`;
        const blob = await upload(`excel-uploads/${file.name}`, file, {
          access: "public",
          handleUploadUrl: "/api/blob/upload",
          multipart: true,
          clientPayload: passcode ? JSON.stringify({ passcode }) : undefined,
          onUploadProgress: ({ percentage }) => {
            setUploadProgress((prev) => ({ ...prev, [key]: Math.round(percentage) }));
          },
        });
        freshlyUploaded.push({ url: blob.url, filename: file.name });
      }
      setUploadedBlobs(freshlyUploaded);

      setStage("analyzing");
      const res = await fetch("/api/py/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          blobs: freshlyUploaded,
          sheet: sheetFilter.trim() || null,
          coerce_strings: coerceStrings,
        }),
      });

      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || data.error || "Analysis failed.");
      }

      setResult(data as AnalysisResult);
      setStage("done");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unexpected error.");
      setStage("idle");
      await cleanupBlobs(freshlyUploaded);
      setUploadedBlobs([]);
    }
  };

  const downloadSummaryCsv = () => {
    if (!result) return;
    const headers = [
      "column",
      "min",
      "max",
      "valid_count",
      "null_or_invalid_count",
      "min_source",
      "max_source",
    ];
    const escape = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const lines = [
      headers.join(","),
      ...result.stats.map((row) =>
        [
          row.column,
          row.min,
          row.max,
          row.valid_count,
          row.null_or_invalid_count,
          row.min_source,
          row.max_source,
        ]
          .map(escape)
          .join(",")
      ),
    ];
    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "summary_stats.csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  const downloadStacked = async (format: "parquet" | "csv") => {
    if (!result || uploadedBlobs.length === 0) return;
    setError(null);
    setStage("exporting");
    try {
      const res = await fetch("/api/py/export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          blobs: uploadedBlobs,
          numeric_columns: result.numeric_columns,
          sheet: sheetFilter.trim() || null,
          format,
        }),
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || "Stacked export failed.");
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `stacked_numeric.${format}`;
      a.click();
      URL.revokeObjectURL(url);
      setStage("done");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Export failed.");
      setStage("done");
    }
  };

  const totalSizeMb = (
    files.reduce((acc, f) => acc + f.size, 0) /
    (1024 * 1024)
  ).toFixed(2);
  const busy =
    stage === "uploading" || stage === "analyzing" || stage === "exporting";

  return (
    <main className="mx-auto max-w-6xl px-4 py-10">
      <header className="mb-8 flex flex-col gap-2 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-3xl font-semibold tracking-tight text-white">
            Excel Stack Stats
          </h1>
          <h1 className="mt-2 text-2xl font-semibold tracking-tight text-amber-300">
            صباح المرار الطافح يا رنا
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Direct-to-Blob upload + Rust-accelerated Polars streaming min/max across
            mutual numerical columns.
          </p>
        </div>
        {(files.length > 0 || result) && (
          <button
            onClick={handleReset}
            disabled={busy}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-700 px-3 py-2 text-xs font-medium text-slate-300 hover:bg-slate-800 disabled:opacity-50"
          >
            <Trash2 className="h-4 w-4" />
            Clear &amp; Purge Blobs
          </button>
        )}
      </header>

      {/* Dropzone */}
      <section
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          addFiles(e.dataTransfer.files);
        }}
        onClick={() => !busy && fileInputRef.current?.click()}
        className="mb-6 flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed border-slate-700 bg-slate-900/60 p-10 text-center transition hover:border-indigo-500 hover:bg-slate-900"
      >
        <UploadCloud className="mb-3 h-10 w-10 text-indigo-400" />
        <p className="text-sm font-medium text-slate-200">
          Drag &amp; drop large Excel workbooks here, or click to browse
        </p>
        <p className="mt-1 text-xs text-slate-400">
          Supports .xlsx, .xls, .xlsb, .ods - multipart Blob upload bypasses the 4.5
          MB Vercel payload cap
        </p>
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept=".xlsx,.xls,.xlsb,.ods"
          className="hidden"
          onChange={(e) => addFiles(e.target.files)}
        />
      </section>

      {/* Options */}
      <section className="mb-6 grid gap-4 rounded-xl border border-slate-800 bg-slate-900/60 p-4 sm:grid-cols-3">
        <label className="flex flex-col gap-1 text-xs text-slate-300">
          <span>Target Sheet Name (optional - blank = all sheets)</span>
          <input
            type="text"
            value={sheetFilter}
            onChange={(e) => setSheetFilter(e.target.value)}
            placeholder="e.g. Batch_1"
            disabled={busy}
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-500 focus:border-indigo-500 focus:outline-none"
          />
        </label>

        <label className="flex flex-col gap-1 text-xs text-slate-300">
          <span>Upload Passcode (only if configured)</span>
          <input
            type="password"
            value={passcode}
            onChange={(e) => setPasscode(e.target.value)}
            placeholder="Optional"
            disabled={busy}
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-500 focus:border-indigo-500 focus:outline-none"
          />
        </label>

        <label className="flex items-center gap-3 self-end py-2 text-sm text-slate-200">
          <input
            type="checkbox"
            checked={coerceStrings}
            onChange={(e) => setCoerceStrings(e.target.checked)}
            disabled={busy}
            className="h-4 w-4 rounded border-slate-600 bg-slate-950 accent-indigo-500"
          />
          <span>Coerce dirty numeric strings (e.g. &quot;N/A&quot;)</span>
        </label>
      </section>

      {/* File Queue */}
      {files.length > 0 && (
        <section className="mb-6 rounded-xl border border-slate-800 bg-slate-900/60 p-4">
          <div className="mb-3 flex items-center justify-between">
            <span className="text-sm font-medium text-slate-200">
              {files.length} workbook(s) selected ({totalSizeMb} MB total)
            </span>
            <button
              onClick={handleRun}
              disabled={busy}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              {busy ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Play className="h-4 w-4" />
              )}
              {stage === "uploading"
                ? "Uploading to Blob..."
                : stage === "analyzing"
                  ? "Stacking & Aggregating..."
                  : stage === "exporting"
                    ? "Streaming Export..."
                    : "Run Min/Max Stack"}
            </button>
          </div>

          <ul className="space-y-2">
            {files.map((file) => {
              const key = `${file.name}-${file.size}`;
              const pct = uploadProgress[key] ?? 0;
              return (
                <li
                  key={key}
                  className="flex items-center justify-between gap-4 rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-2 text-xs"
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <FileSpreadsheet className="h-4 w-4 shrink-0 text-emerald-400" />
                    <span className="truncate font-medium text-slate-200">
                      {file.name}
                    </span>
                    <span className="shrink-0 text-slate-500">
                      {(file.size / (1024 * 1024)).toFixed(2)} MB
                    </span>
                  </div>
                  <div className="flex items-center gap-3">
                    {pct > 0 && (
                      <div className="flex items-center gap-2">
                        <div className="h-1.5 w-24 overflow-hidden rounded-full bg-slate-800">
                          <div
                            className="h-full bg-indigo-500 transition-all"
                            style={{ width: `${pct}%` }}
                          />
                        </div>
                        <span className="w-8 text-right text-slate-400">{pct}%</span>
                      </div>
                    )}
                    {!busy && (
                      <button
                        onClick={() =>
                          setFiles((prev) =>
                            prev.filter((f) => `${f.name}-${f.size}` !== key)
                          )
                        }
                        className="text-slate-500 hover:text-rose-400"
                        aria-label={`Remove ${file.name}`}
                      >
                        ×
                      </button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      {error && (
        <div className="mb-6 rounded-xl border border-rose-500/40 bg-rose-950/40 p-4 text-sm text-rose-200">
          {error}
        </div>
      )}

      {/* Results Dashboard */}
      {result && (
        <section className="space-y-6">
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
            <StatCard label="Files Processed" value={String(result.files_processed)} />
            <StatCard label="Sheets Scanned" value={String(result.sheets_processed)} />
            <StatCard
              label="Total Rows Stacked"
              value={result.total_rows_scanned.toLocaleString()}
            />
            <StatCard
              label="Compute Time"
              value={`${result.elapsed_seconds.toFixed(2)}s`}
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-medium text-slate-400">
                Mutual Columns ({result.mutual_columns.length}):
              </span>
              {result.mutual_columns.map((col) => (
                <span
                  key={col}
                  className={`rounded-full px-2.5 py-0.5 text-xs ${
                    result.numeric_columns.includes(col)
                      ? "bg-indigo-500/20 text-indigo-300 ring-1 ring-indigo-500/40"
                      : "bg-slate-800 text-slate-400"
                  }`}
                >
                  {col}
                </span>
              ))}
            </div>

            <div className="flex flex-wrap gap-2">
              <button
                onClick={downloadSummaryCsv}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
              >
                <Download className="h-3.5 w-3.5" />
                Summary CSV
              </button>
              <button
                onClick={() => downloadStacked("parquet")}
                disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
              >
                <Download className="h-3.5 w-3.5" />
                Stacked Parquet
              </button>
              <button
                onClick={() => downloadStacked("csv")}
                disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-600/50 bg-emerald-950/50 px-3 py-1.5 text-xs font-medium text-emerald-300 hover:bg-emerald-900/50 disabled:opacity-50"
              >
                <Download className="h-3.5 w-3.5" />
                Stacked CSV
              </button>
            </div>
          </div>

          <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/60">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-800 bg-slate-900 text-xs uppercase text-slate-400">
                <tr>
                  <th className="px-4 py-3">Column</th>
                  <th className="px-4 py-3 text-right">Min</th>
                  <th className="px-4 py-3 text-right">Max</th>
                  <th className="px-4 py-3 text-right">Valid Rows</th>
                  <th className="px-4 py-3 text-right">Null / Invalid</th>
                  <th className="px-4 py-3">Min Source</th>
                  <th className="px-4 py-3">Max Source</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80">
                {result.stats.map((row) => (
                  <tr key={row.column} className="hover:bg-slate-800/40">
                    <td className="px-4 py-3 font-medium text-white">{row.column}</td>
                    <td className="px-4 py-3 text-right font-mono text-sky-300">
                      {row.min !== null ? row.min.toLocaleString() : "-"}
                    </td>
                    <td className="px-4 py-3 text-right font-mono text-emerald-300">
                      {row.max !== null ? row.max.toLocaleString() : "-"}
                    </td>
                    <td className="px-4 py-3 text-right font-mono text-slate-300">
                      {row.valid_count.toLocaleString()}
                    </td>
                    <td className="px-4 py-3 text-right font-mono text-slate-400">
                      {row.null_or_invalid_count.toLocaleString()}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-400">
                      {row.min_source ?? "-"}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-400">
                      {row.max_source ?? "-"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </main>
  );
}

function StatCard({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
      <div className="text-xs text-slate-400">{label}</div>
      <div className="mt-1 text-2xl font-semibold text-white">{value}</div>
    </div>
  );
}
