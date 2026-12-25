export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

function headers(extra: Record<string, string> = {}): Record<string, string> {
  const h: Record<string, string> = { ...extra };
  const key = process.env.NEXT_PUBLIC_API_KEY;
  if (key) h["X-Api-Key"] = key;
  return h;
}

export async function apiGet<T = any>(url: string): Promise<T> {
  const r = await fetch(url, { headers: headers(), cache: "no-store" });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(data.detail || `HTTP ${r.status}`, r.status);
  return data as T;
}

export async function apiPost<T = any>(url: string, body: unknown): Promise<T> {
  const r = await fetch(url, {
    method: "POST",
    headers: headers({ "Content-Type": "application/json" }),
    body: JSON.stringify(body),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(data.detail || `HTTP ${r.status}`, r.status);
  return data as T;
}

export function errorMessage(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}
