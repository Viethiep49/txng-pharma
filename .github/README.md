# ThuốcThật

Bản chạy thử hệ thống truy xuất nguồn gốc thuốc đến từng hộp, kết hợp blockchain, AI và AIoT.

> Toàn bộ thuốc, lô, cơ sở và thiết bị trong repo là **dữ liệu mô phỏng**. Blockchain chạy trên mạng Anvil cục bộ. Hệ thống chưa kết nối nền tảng truy xuất quốc gia.

## Chức năng

- **Ghi sự kiện theo chuẩn GS1 EPCIS 2.0**: in mã, đóng thùng, xuất, nhận, bán.
- **Thiết bị ký số**: mỗi gói MQTT có chữ ký Ed25519 và số thứ tự chống phát lại; thiết bị chưa đăng ký bị từ chối.
- **Chống sửa lén**: sự kiện được băm và gom vào cây Merkle, gốc cây ghi lên hợp đồng Solidity. Trình duyệt tự tính lại và đối chiếu.
- **Phát hiện bất thường**: EWMA và Isolation Forest cho dây chuyền và lượt quét, kèm lý do đọc được. Chạy tại chỗ, không gọi API AI bên ngoài.
- **Thu hồi theo lô**, truy vết xuyên thùng/pallet, chatbot tra cứu, cảnh báo Telegram (tuỳ chọn).

## Công nghệ

Python 3.12, FastAPI, SQLite/PostgreSQL, Mosquitto, scikit-learn · Solidity, Foundry · Next.js, TypeScript, Leaflet

## Cấu trúc

| Thư mục | Nội dung |
|---|---|
| `core/` | Nghiệp vụ, API, Merkle, AI, chatbot, Telegram |
| `iot/` | Thiết bị ảo và cầu nối MQTT |
| `contracts/` | Hợp đồng thông minh và test |
| `web/` | Giao diện Next.js |
| `scripts/` | Dựng hệ thống, demo, sinh dữ liệu, đo tải |
| `data/` | Dữ liệu mẫu |
| `tests/` | Test Python |

## Chạy thử

Cần Python 3.12, Node.js 22, [Foundry](https://getfoundry.sh) và Mosquitto. `Makefile` đang viết cho macOS (Homebrew).

```bash
make venv
make model              # train model lượt quét từ dữ liệu mô phỏng
make stack              # API ở http://localhost:8765
```

Mở terminal khác:

```bash
cd web
npm ci
npm run build && npm start   # giao diện ở http://localhost:3000
```

Các lệnh khác: `make demo` (kịch bản từng bước), `make reset` (xoá dữ liệu chạy), `make test`.

Muốn đổi cấu hình thì chép `.env.example` thành `.env`. Không commit file `.env`.

## Thành phần mã nguồn mở

Dự án có dùng dịch vụ băm sự kiện và sinh dữ liệu của [OpenEPCIS](https://github.com/openepcis) (Apache 2.0), cùng Foundry, Mosquitto, scikit-learn, FastAPI, Next.js và Leaflet. Bản đồ © OpenStreetMap contributors.
