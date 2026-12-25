import type { Metadata, Viewport } from "next";
import "leaflet/dist/leaflet.css";
import "./globals.css";
import Nav from "@/components/Nav";
import ErrorReporter from "@/components/ErrorReporter";

export const metadata: Metadata = {
  title: "ThuốcThật",
  description: "Truy xuất nguồn gốc thuốc và kiểm chứng bằng chứng trên blockchain",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#18223f",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="vi">
      <body>
        <div className="wrap">
          <Nav />
          <ErrorReporter />
          {children}
        </div>
      </body>
    </html>
  );
}
