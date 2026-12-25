export function fmtTime(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleString("vi-VN", {
    hour12: false, day: "2-digit", month: "2-digit", year: "numeric",
    hour: "2-digit", minute: "2-digit",
  });
}

export function shortHash(h?: string | null): string {
  if (!h) return "—";
  const s = String(h);
  return s.length > 20 ? s.slice(0, 10) + "…" + s.slice(-6) : s;
}

export function bizStepLabel(s?: string | null): string {
  const map: Record<string, string> = {
    commissioning: "Đóng gói ban đầu", packing: "Đóng thùng", shipping: "Xuất kho",
    receiving: "Nhập kho", unpacking: "Mở thùng", dispensing: "Bán hàng",
    destroying: "Tiêu hủy", aggregation: "Gộp thùng", disaggregation: "Tách thùng",
  };
  return (s && map[s]) || s || "—";
}

export const RESULT_TITLES: Record<string, string> = {
  VALID: "✅ Hợp lệ — chưa bán, còn hạn",
  ALREADY_DISPENSED: "ℹ️ Đã được ghi nhận bán trước đó",
  NOT_FOUND: "❌ Không tìm thấy mã trong hệ thống",
  RECALLED: "⛔ Lô đang bị THU HỒI — không sử dụng",
  EXPIRED: "⛔ Thuốc đã quá hạn dùng",
  SUSPECT: "⚠️ Mã đang được xác minh",
  INACTIVE: "⛔ Mã đã bị hủy, không còn hiệu lực",
  INVALID_CODE: "❌ Mã không đúng định dạng GS1",
};

export const RESULT_CLASSES: Record<string, string> = {
  VALID: "ok", ALREADY_DISPENSED: "warn", SUSPECT: "warn",
};

export const RECALL_LEVELS: Record<number, string> = {
  1: "Tự nguyện", 2: "Theo quyết định", 3: "Khẩn cấp",
};
