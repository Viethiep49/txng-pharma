import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

const SHOTS = path.join(process.cwd(), "..", "artifacts", "screenshots");
const BASE_LINK = "https://id.gs1.org/01/08938505012346/21/";
const SN1002 = BASE_LINK + "SN1002/10/LOT2611B";
const SN1001 = BASE_LINK + "SN1001/10/LOT2611B";

// 1x1 transparent PNG so map tiles never hit the network during tests.
const PIXEL = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
  "base64",
);

function trackErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (msg) => { if (msg.type() === "error") errors.push("console: " + msg.text()); });
  page.on("pageerror", (err) => errors.push("pageerror: " + err.message));
  return errors;
}

async function prepare(page: Page) {
  fs.mkdirSync(SHOTS, { recursive: true });
  await page.route("https://tile.openstreetmap.org/**", (route) =>
    route.fulfill({ status: 200, contentType: "image/png", body: PIXEL }),
  );
}

async function shot(page: Page, name: string) {
  await page.screenshot({ path: path.join(SHOTS, name), fullPage: true });
}

test.describe.configure({ mode: "serial" });

test.beforeEach(async ({ page }) => {
  await prepare(page);
});

test("scan: VALID (SN1002) và SUSPECT (SN1001) từ API thật", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/scan");
  await expect(page.getByRole("heading", { name: "Quét mã hộp thuốc" })).toBeVisible();

  await page.getByRole("button", { name: "SN1002 · hộp chưa bán" }).click();
  await expect(page.getByTestId("scan-status")).toHaveAttribute("data-result", "VALID");
  await expect(page.getByTestId("scan-status")).toContainText("Hợp lệ");
  await expect(page.getByText("LOT2611B").first()).toBeVisible();
  await shot(page, "01-scan-valid.png");

  await page.getByRole("button", { name: "SN1001 · đã bán 2 lần" }).click();
  await expect(page.getByTestId("scan-status")).toHaveAttribute("data-result", "SUSPECT");
  await expect(page.getByTestId("scan-status")).toContainText("xác minh");

  // Cùng một hộp được quét ở Hà Nội rồi TP.HCM trong vài giây → AI gắn cờ CLONE_GEO.
  await page.goto("/scan?lat=21.0278&lon=105.8342&province=" + encodeURIComponent("Hà Nội"));
  await page.getByRole("button", { name: "SN1002 · hộp chưa bán" }).click();
  await expect(page.getByTestId("scan-status")).toHaveAttribute("data-result", "VALID");
  await page.goto("/scan?lat=10.8231&lon=106.6297&province=" + encodeURIComponent("TP. Hồ Chí Minh"));
  await page.getByRole("button", { name: "SN1002 · hộp chưa bán" }).click();
  await expect(page.getByTestId("scan-status")).toHaveAttribute("data-result", "VALID");
  await expect(page.getByTestId("risk-box")).toBeVisible();
  await expect(page.getByTestId("risk-box")).toContainText("SUSPECT_SCAN");
  await shot(page, "02-scan-risk.png");

  expect(errors, "lỗi console trên /scan").toEqual([]);
});

test("verify: trình duyệt tự kiểm 3 bước và khớp blockchain", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/verify?code=" + encodeURIComponent(SN1002));
  const status = page.getByTestId("verify-status");
  await expect(status).toContainText("Đã đối chiếu blockchain", { timeout: 20_000 });
  await expect(page.getByText(/WebCrypto SHA-256/).first()).toBeVisible();
  await expect(page.getByText(/eth_call anchoredAt/)).toBeVisible();
  await expect(page.getByRole("link", { name: /Xem giao dịch trên chain/ })).toBeVisible();
  await shot(page, "03-verify.png");
  expect(errors, "lỗi console trên /verify").toEqual([]);
});

test("dashboard: KPI, biểu đồ AI, bảng sẵn sàng và sự kiện thật", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { name: /Dây chuyền, chuỗi cung ứng/ })).toBeVisible();
  await expect(page.getByTestId("k-events")).not.toHaveText("—");
  await expect(page.getByText("Bảng mức sẵn sàng tuân thủ")).toBeVisible();
  await expect(page.getByText(/Tín hiệu dây chuyền đóng gói/)).toBeVisible();
  await expect(page.locator("svg").first()).toBeVisible();
  await expect(page.getByText(/Cập nhật /)).toBeVisible();
  await shot(page, "04-dashboard.png");
  expect(errors, "lỗi console trên /dashboard").toEqual([]);
});

test("telegram: outbox dry-run và sự cố leo thang", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/telegram");
  await expect(page.getByRole("heading", { name: /Tin cảnh báo Telegram/ })).toBeVisible();
  await expect(page.getByText(/DRY-RUN ·/).first()).toBeVisible();
  await expect(page.getByTestId("k-entries")).not.toHaveText("—");
  await expect(page.getByText(/LEO THANG|CẢNH BÁO/).first()).toBeVisible();
  await expect(page.getByText(/Xác nhận|Đã xử lý|Sự cố/).first()).toBeVisible();
  await shot(page, "05-telegram.png");
  expect(errors, "lỗi console trên /telegram").toEqual([]);
});

test("recalls: phát hành thu hồi qua UI rồi /scan báo RECALLED", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/recalls");
  await expect(page.getByRole("heading", { name: /Thu hồi lô thuốc/ })).toBeVisible();
  await expect(page.locator("select").first()).toHaveValue("LOT2611B");

  // Chỉ tạo nếu lô chưa bị thu hồi (DB e2e có thể được reset trước khi chạy).
  const existing = await page.request.get("/api/recalls");
  const list = await existing.json();
  if (!list.some((r: { lot_number: string }) => r.lot_number === "LOT2611B")) {
    await page.getByRole("button", { name: "Phát hành thu hồi" }).click();
    await expect(page.getByText(/Đã phát hành thu hồi đợt/)).toBeVisible({ timeout: 20_000 });
  } else {
    await expect(page.locator("table tbody tr").first()).toBeVisible();
  }
  await expect(page.getByText(/Tổng hợp theo cơ sở/).or(page.getByText(/Theo cơ sở/)).first()).toBeVisible();
  await page.getByRole("button", { name: "Xem báo cáo" }).first().click();
  await shot(page, "06-recalls.png");
  expect(errors, "lỗi console trên /recalls").toEqual([]);

  await page.goto("/scan");
  await page.getByRole("button", { name: "SN1002 · hộp chưa bán" }).click();
  await expect(page.getByTestId("scan-status")).toHaveAttribute("data-result", "RECALLED");
  await expect(page.getByTestId("scan-status")).toContainText("THU HỒI");
  await shot(page, "07-scan-recalled.png");
  expect(errors, "lỗi console sau thu hồi").toEqual([]);
});

test("chain: trang chain đọc block và log từ Anvil", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/chain");
  await expect(page.getByRole("heading", { name: /Chain mô phỏng cục bộ/ })).toBeVisible();
  await expect(page.getByText(/block gần nhất · #\d+/)).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText(/\d+ giao dịch/).first()).toBeVisible();
  await expect(page.locator("table tbody tr").first()).not.toContainText("Chưa có block.");
  await shot(page, "08-chain.png");
  expect(errors, "lỗi console trên /chain").toEqual([]);

  const txHref = await page.locator("a[href^='/chain/tx/']").first().getAttribute("href");
  expect(txHref).toBeTruthy();
  await page.goto(txHref!);
  await expect(page.getByText(/Chi tiết giao dịch|RootAnchored|RecallPublished/).first()).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText(/Thành công|Thất bại/).first()).toBeVisible();
  expect(errors, "lỗi console trang chi tiết tx").toEqual([]);
});
