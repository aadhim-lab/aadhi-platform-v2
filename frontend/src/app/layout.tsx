import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "ASF — Autonomous Solutions Factory", template: "%s · ASF" },
  description: "Describe what you need. Get a verified, ready-to-run solution.",
  robots: { index: false, follow: false },
};
export const viewport: Viewport = { themeColor: "#070d1a", width: "device-width", initialScale: 1 };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
