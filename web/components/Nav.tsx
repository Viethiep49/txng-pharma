"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

const LINKS = [
  { href: "/dashboard", label: "Trung tâm điều hành" },
  { href: "/scan", label: "Quét người dân" },
  { href: "/recalls", label: "Thu hồi lô" },
  { href: "/chain", label: "Tra cứu giao dịch" },
  { href: "/telegram", label: "Telegram" },
  { href: "/verify", label: "Kiểm chứng on-chain" },
];

export default function Nav() {
  const pathname = usePathname();
  const [telegramReal, setTelegramReal] = useState(false);

  useEffect(() => {
    fetch("/api/telegram/status", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (d && d.mode === "telegram" && !d.dry_run) setTelegramReal(true);
      })
      .catch(() => {});
  }, []);

  return (
    <nav className="nav" aria-label="Điều hướng chính">
      <span className="brand">💊 ThuốcThật</span>
      {LINKS.map((l) => {
        const active = pathname === l.href || pathname.startsWith(l.href + "/") ||
          (l.href === "/chain" && pathname.startsWith("/chain"));
        const label = l.href === "/telegram"
          ? (telegramReal ? "Telegram (thật)" : "Telegram (dry-run)")
          : l.label;
        return (
          <Link key={l.href} href={l.href} className={active ? "active" : ""}>
            {label}
          </Link>
        );
      })}
    </nav>
  );
}
