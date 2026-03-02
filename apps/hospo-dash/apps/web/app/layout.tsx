import type { ReactNode } from "react";

import "./globals.css";

export const metadata = {
  title: "HospoDash",
  description: "HospoDash web shell",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <div className="shell">
          <aside className="sidebar">
            <div className="brand">HospoDash</div>
            <nav className="nav">
              <a href="/dashboard">Dashboard</a>
              <a href="/pubs">Pubs</a>
              <a href="/pubs/research">Research Queue</a>
              <a href="/">Home</a>
            </nav>
            <p className="muted" style={{ marginTop: 16 }}>
              Placeholder shell
            </p>
          </aside>
          <main className="content">{children}</main>
        </div>
      </body>
    </html>
  );
}
