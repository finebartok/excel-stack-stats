import { handleUpload, type HandleUploadBody } from "@vercel/blob/client";
import { NextResponse } from "next/server";

const ALLOWED_EXTENSIONS = [".xlsx", ".xls", ".xlsb", ".ods"];
const ALLOWED_MIME_TYPES = [
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  "application/vnd.ms-excel",
  "application/vnd.ms-excel.sheet.binary.macroEnabled.12",
  "application/vnd.oasis.opendocument.spreadsheet",
  "application/octet-stream",
];

export async function POST(request: Request): Promise<NextResponse> {
  const body = (await request.json()) as HandleUploadBody;

  try {
    const jsonResponse = await handleUpload({
      body,
      request,
      onBeforeGenerateToken: async (pathname, clientPayload) => {
        // Optional shared passcode guard if APP_UPLOAD_PASSCODE is configured
        const expectedPasscode = process.env.APP_UPLOAD_PASSCODE;
        if (expectedPasscode) {
          let provided = "";
          try {
            provided = clientPayload ? JSON.parse(clientPayload).passcode ?? "" : "";
          } catch {
            provided = "";
          }
          if (provided !== expectedPasscode) {
            throw new Error("Invalid upload passcode.");
          }
        }

        const lower = pathname.toLowerCase();
        const hasValidExt = ALLOWED_EXTENSIONS.some((ext) => lower.endsWith(ext));
        if (!hasValidExt) {
          throw new Error(
            `Unsupported file type. Allowed: ${ALLOWED_EXTENSIONS.join(", ")}`
          );
        }

        return {
          allowedContentTypes: ALLOWED_MIME_TYPES,
          maximumSizeInBytes: 250 * 1024 * 1024, // 250 MB per workbook
          addRandomSuffix: true,
        };
      },
      onUploadCompleted: async () => {
        // Cleanup is explicitly triggered via /api/blob/cleanup after analysis
      },
    });

    return NextResponse.json(jsonResponse);
  } catch (error) {
    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Upload token failed." },
      { status: 400 }
    );
  }
}
