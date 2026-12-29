import { del } from "@vercel/blob";
import { NextResponse } from "next/server";

export async function POST(request: Request): Promise<NextResponse> {
  try {
    const { urls } = (await request.json()) as { urls?: unknown };
    if (!Array.isArray(urls) || urls.length === 0) {
      return NextResponse.json({ deleted: 0 });
    }

    const validUrls = urls.filter((u): u is string => {
      if (typeof u !== "string") return false;
      try {
        const parsed = new URL(u);
        return (
          parsed.protocol === "https:" &&
          parsed.hostname.endsWith(".blob.vercel-storage.com")
        );
      } catch {
        return false;
      }
    });

    if (validUrls.length > 0) {
      await del(validUrls);
    }
    return NextResponse.json({ deleted: validUrls.length });
  } catch (error) {
    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Cleanup failed." },
      { status: 500 }
    );
  }
}
