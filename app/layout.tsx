import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Excel Stack Stats — Multi-Workbook Min/Max Aggregator",
  description:
    "Upload large Excel workbooks, detect mutual columns, stack numerical columns, and compute global min/max.",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-slate-950 text-slate-100 antialiased">
        {children}
      </body>
    </html>
  );
}
