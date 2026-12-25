"use client";

import { useEffect, useState } from "react";

export default function ErrorReporter() {
  const [errors, setErrors] = useState<string[]>([]);

  useEffect(() => {
    const add = (msg: string) => {
      setErrors((prev) => (prev.includes(msg) ? prev : [...prev, msg]));
    };
    const onError = (e: ErrorEvent) => add(e.message || String(e.error || "script error"));
    const onRejection = (e: PromiseRejectionEvent) => {
      const r = e.reason;
      add(r && r.message ? r.message : String(r));
    };
    window.addEventListener("error", onError);
    window.addEventListener("unhandledrejection", onRejection);
    return () => {
      window.removeEventListener("error", onError);
      window.removeEventListener("unhandledrejection", onRejection);
    };
  }, []);

  if (!errors.length) return null;
  return (
    <div className="errbox" role="alert">
      Lỗi trang: {errors.join(" | ")}
    </div>
  );
}
