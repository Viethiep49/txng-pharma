"""Chatbot A4 chạy tại chỗ: TF-IDF ký tự n-gram + Logistic Regression.

Khoảng 200 câu hỏi mẫu tự viết (20 ý định × 10 cách hỏi). Tập kiểm là cách hỏi
cuối cùng của mỗi ý định (20 câu giữ lại khỏi train) — báo độ chính xác thật khi
chạy. Không gọi LLM; trả lời câu có mã hàng bằng dữ liệu `/api/verify` và
`/api/trace` của lõi.
"""
from __future__ import annotations

import re
from functools import lru_cache

from . import gs1

INTENT_PHRASES: dict[str, list[str]] = {
    "valid_check": [
        "Hộp thuốc này có phải hàng thật không?",
        "Làm sao biết thuốc này thật hay giả?",
        "Kiểm tra mã hộp thuốc này giúp tôi",
        "Thuốc này có hợp lệ không?",
        "Mã này quét ra VALID nghĩa là gì?",
        "Tôi muốn biết hộp thuốc có thật không",
        "Quét mã sản phẩm này là thật phải không?",
        "Làm thế nào để xác thực một hộp thuốc?",
        "Thuốc này đã được xác thực chưa?",
        "Hộp thuốc có nguồn gốc hợp lệ không?",
    ],
    "recalled_check": [
        "Lô thuốc này có bị thu hồi không?",
        "Thuốc này có nằm trong diện thu hồi không?",
        "Tôi quét ra RECALLED thì nghĩa là gì?",
        "Kiểm tra xem lô này có bị cảnh báo thu hồi không",
        "Thuốc bị thu hồi thì hiển thị thế nào?",
        "Mã thuốc này có bị thu hồi không?",
        "Lô này có lệnh thu hồi chưa?",
        "Quét thấy màu đỏ thu hồi là sao?",
        "Làm sao biết thuốc đã bị thu hồi?",
        "Thuốc này có bị cấm bán không?",
    ],
    "suspect_expired": [
        "Thuốc này có bị nghi ngờ không?",
        "Quét ra SUSPECT nghĩa là gì?",
        "Thuốc hết hạn thì kết quả là gì?",
        "Hộp thuốc này hết hạn chưa?",
        "Cảnh báo SUSPECT là bị làm sao?",
        "Thuốc quá hạn thì có nên dùng không?",
        "Quét ra EXPIRED thì xử lý thế nào?",
        "Vì sao thuốc bị đánh dấu đang xác minh?",
        "Thuốc hết hạn có bị cảnh báo không?",
        "Kết quả nghi vấn nghĩa là sao?",
    ],
    "trace_origin": [
        "Thuốc này được sản xuất ở đâu?",
        "Xem nguồn gốc hộp thuốc này",
        "Hộp thuốc này từ nhà máy nào?",
        "Nhà sản xuất của hộp thuốc này là ai?",
        "Tôi muốn xem xuất xứ thuốc",
        "Hãy kể hành trình của hộp thuốc này",
        "Thuốc này có nguồn gốc từ đâu?",
        "Cho tôi xem thông tin nhà sản xuất",
        "Hộp thuốc này thuộc lô nào?",
        "Xem số lô và hạn dùng của hộp thuốc",
    ],
    "trace_events": [
        "Hộp thuốc này đã đi qua những đâu?",
        "Xem lịch sử di chuyển của hộp thuốc",
        "Hộp thuốc đã được đóng gói và vận chuyển thế nào?",
        "Cho tôi xem hành trình từ nhà máy đến nhà thuốc",
        "Lịch sử quét của hộp thuốc này ra sao?",
        "Hộp thuốc đã đến nhà phân phối chưa?",
        "Các sự kiện của hộp thuốc này là gì?",
        "Hộp thuốc đã được bán chưa?",
        "Xem chuỗi cung ứng của hộp thuốc này",
        "Hộp thuốc này đã đi qua nhà thuốc nào?",
    ],
    "how_to_verify": [
        "Cách kiểm chứng một hộp thuốc trên trang web",
        "Tôi phải làm gì để kiểm chứng mã thuốc?",
        "Trang verify dùng như thế nào?",
        "Làm sao để kiểm chứng thuốc bằng mã QR?",
        "Hướng dẫn kiểm tra thuốc trên hệ thống",
        "Cần thao tác gì ở trang kiểm chứng?",
        "Mở trang nào để kiểm chứng thuốc?",
        "Kiểm chứng gồm những bước nào?",
        "Tôi muốn tự kiểm chứng dữ liệu thuốc",
        "Quy trình kiểm chứng thuốc ra sao?",
    ],
    "chain_explain": [
        "Blockchain trong hệ thống này dùng để làm gì?",
        "Vì sao cần ghi bằng chứng lên blockchain?",
        "Dữ liệu nào được đưa lên chain?",
        "Merkle root trên chain có ý nghĩa gì?",
        "Hệ thống lưu gì trên blockchain?",
        "Chain cục bộ hoạt động thế nào?",
        "Tại sao không lưu toàn bộ dữ liệu thuốc lên chain?",
        "Blockchain giúp chống sửa dữ liệu ra sao?",
        "Trang chain hiển thị những gì?",
        "Dữ liệu trên chain có phải dữ liệu cá nhân không?",
    ],
    "tamper_demo": [
        "Làm sao chứng minh dữ liệu đã bị sửa sẽ bị phát hiện?",
        "Có script demo sửa dữ liệu không?",
        "Muốn thử sửa hạn dùng trong DB thì làm sao?",
        "Demo phát hiện sửa dữ liệu chạy thế nào?",
        "Sửa raw_json thì trang verify báo gì?",
        "Làm sao để chứng minh hệ thống chống gian lận?",
        "Tôi muốn xem demo dữ liệu bị thay đổi",
        "Có cách nào phát hiện ai đó sửa database không?",
        "Script demo_gia_mao dùng ra sao?",
        "Sau khi sửa dữ liệu, kiểm chứng hiển thị thế nào?",
    ],
    "qr_scan": [
        "Tôi nên quét mã QR ở đâu?",
        "Trang quét mã nằm ở đường dẫn nào?",
        "Quét mã bằng điện thoại như thế nào?",
        "Mã QR trên hộp thuốc dùng để làm gì?",
        "Tôi muốn quét mã hộp thuốc",
        "Trang scan có những chức năng gì?",
        "Quét thùng thuốc có xem được các hộp bên trong không?",
        "Làm sao quét mã GS1 trên hộp thuốc?",
        "Cần nhập mã gì vào ô quét?",
        "Quét mã bị lỗi thì làm sao?",
    ],
    "recall_publish": [
        "Làm sao để phát lệnh thu hồi một lô thuốc?",
        "Ai có thể tạo thu hồi lô?",
        "Trang thu hồi dùng như thế nào?",
        "Muốn thu hồi lô LOT2611B thì làm gì?",
        "Phát thu hồi cần nhập những thông tin gì?",
        "Mức độ thu hồi 1, 2, 3 khác nhau thế nào?",
        "Thu hồi lô có ảnh hưởng đến hộp đã bán không?",
        "Cách tạo lệnh thu hồi trên giao diện",
        "Lệnh thu hồi lưu ở đâu?",
        "Có API phát thu hồi lô không?",
    ],
    "report_side_effect": [
        "Có báo cáo tác dụng phụ không?",
        "Tôi muốn báo cáo thuốc có vấn đề",
        "Báo cáo phản ứng có hại của thuốc ở đâu?",
        "Có nút báo cáo sự cố thuốc không?",
        "Làm sao báo cho cơ quan quản lý về thuốc nghi ngờ?",
        "Báo cáo thuốc gặp sự cố như thế nào?",
        "Hệ thống có ghi nhận báo cáo tác dụng phụ không?",
        "Tôi cần báo cáo một hộp thuốc có vấn đề",
        "Chức năng báo cáo sự cố nằm ở đâu?",
        "Có biểu mẫu báo cáo tác dụng phụ không?",
    ],
    "suspicious_drug": [
        "Tôi nghi thuốc này là hàng giả thì phải làm gì?",
        "Phát hiện thuốc giả thì báo ở đâu?",
        "Quét mã thấy nghi ngờ thì nên làm gì?",
        "Thuốc này trông khả nghi, tôi nên kiểm tra thế nào?",
        "Có dấu hiệu thuốc giả không?",
        "Tôi nên làm gì khi gặp thuốc không rõ nguồn gốc?",
        "Ai xử lý cảnh báo thuốc giả?",
        "Thuốc bị nhân bản mã thì sao?",
        "Cùng một mã được quét nhiều lần có sao không?",
        "Khi nghi ngờ thuốc giả cần liên hệ ai?",
    ],
    "contact": [
        "Liên hệ ai để được hỗ trợ?",
        "Số điện thoại hỗ trợ là gì?",
        "Tôi cần giúp đỡ thì liên hệ ở đâu?",
        "Có đường dây nóng phản ánh thuốc giả không?",
        "Ai chịu trách nhiệm vận hành hệ thống?",
        "Liên hệ cơ quan quản lý dược thế nào?",
        "Tôi muốn góp ý về hệ thống",
        "Cần hỗ trợ kỹ thuật thì liên hệ ai?",
        "Địa chỉ email hỗ trợ là gì?",
        "Trang liên hệ nằm ở đâu?",
    ],
    "privacy": [
        "Hệ thống có lưu vị trí người quét không?",
        "Quét mã có bị lộ thông tin cá nhân không?",
        "Dữ liệu quét được lưu như thế nào?",
        "Tôi quét mã thuốc có bị theo dõi không?",
        "Thông tin nào được lưu khi quét?",
        "Có lưu IP và vị trí không?",
        "Hệ thống có bán dữ liệu người dùng không?",
        "Quét thuốc có cần đăng ký tài khoản không?",
        "Quyền riêng tư của người dân được bảo đảm ra sao?",
        "Làm sao xoá dữ liệu quét của tôi?",
    ],
    "offline": [
        "Hệ thống có chạy offline được không?",
        "Mạng hội trường hỏng thì có demo được không?",
        "Có cần internet để kiểm chứng thuốc không?",
        "Docker Compose chạy cục bộ thế nào?",
        "Event hash service có chạy tại chỗ không?",
        "Làm sao chạy toàn bộ hệ thống trên một máy?",
        "Chain cục bộ có cần mạng không?",
        "Demo không có internet thì dùng gì?",
        "Làm sao khởi động stack bằng Docker?",
        "Hệ thống có phụ thuộc dịch vụ đám mây không?",
    ],
    "hash_cbv": [
        "Mã băm sự kiện theo CBV 2.0 là gì?",
        "Prehash dùng để làm gì?",
        "Vì sao dùng hash CBV thay vì hash thường?",
        "OpenEPCIS event hash generator là gì?",
        "Trang verify hiển thị prehash thế nào?",
        "Mã băm CBV được tính ra sao?",
        "Hash sự kiện có kiểm được bằng trình duyệt không?",
        "Dịch vụ băm sự kiện chạy ở đâu?",
        "Phân biệt hash internal và hash CBV thế nào?",
        "Mã hash CBV lưu ở đâu trong DB?",
    ],
    "merkle": [
        "Merkle tree dùng để làm gì?",
        "Merkle root được tính như thế nào?",
        "Vì sao gom nhiều sự kiện vào một lần neo?",
        "Cách kiểm một sự kiện thuộc Merkle root",
        "Merkle proof là gì?",
        "Mỗi lần neo bao nhiêu sự kiện?",
        "Neo định kỳ hoạt động thế nào?",
        "Merkle root có bị sửa được không?",
        "Trang verify kiểm Merkle root ra sao?",
        "Một root đại diện cho bao nhiêu sự kiện?",
    ],
    "run_demo": [
        "Chạy demo như thế nào?",
        "Lệnh make demo dùng để làm gì?",
        "Kịch bản demo gồm những bước nào?",
        "Tôi muốn chạy demo từng bước",
        "Script demo nằm ở đâu?",
        "Làm sao khởi động stack local?",
        "Lệnh make stack làm gì?",
        "Chạy make reset khi nào?",
        "Kịch bản demo mất bao lâu?",
        "Tôi muốn xem hướng dẫn demo",
    ],
    "docker": [
        "Docker Compose gồm những service nào?",
        "Làm sao chạy hệ thống bằng Docker?",
        "Service eventhash dùng để làm gì?",
        "Service testdata-generator dùng để làm gì?",
        "Docker dùng PostgreSQL hay SQLite?",
        "Làm sao reset dữ liệu Docker?",
        "Cổng web của hệ thống là bao nhiêu?",
        "Container bridge làm nhiệm vụ gì?",
        "Tôi cần cài Docker không?",
        "Làm sao build image API?",
    ],
    "expired_drug": [
        "Thuốc quá hạn dùng thì có bị cảnh báo không?",
        "Hạn dùng của thuốc được kiểm tra thế nào?",
        "Quét thuốc hết hạn hiển thị gì?",
        "Tôi có nên dùng thuốc đã hết hạn không?",
        "Hạn dùng được lưu ở đâu?",
        "Làm sao biết thuốc còn hạn sử dụng?",
        "Thuốc hết hạn có bị thu hồi không?",
        "Quét ra EXPIRED thì có nên báo không?",
        "Hệ thống kiểm tra expiry_date ra sao?",
        "Thuốc gần hết hạn có cảnh báo không?",
    ],
}

INTENTS = list(INTENT_PHRASES)

ANSWER_TEXT = {
    "valid_check": "Bạn mở /scan, nhập mã trên hộp hoặc quét QR; hệ thống trả VALID khi hộp có trong danh mục, chưa bị thu hồi/nghi ngờ và còn hạn dùng.",
    "recalled_check": "Kết quả RECALLED nghĩa là lô/hộp đã bị phát lệnh thu hồi trên hệ thống; không nên bán hoặc sử dụng, hãy báo cho nhà thuốc/cơ quan quản lý.",
    "suspect_expired": "SUSPECT nghĩa là hộp đang bị xác minh (ví dụ bán lặp mã); EXPIRED nghĩa là hộp đã quá hạn dùng. Cả hai đều cần kiểm tra kỹ trước khi dùng.",
    "trace_origin": "Trang /scan hoặc /trace hiển thị nhà sản xuất, số lô, hạn dùng và các điểm trong hành trình từ nhà máy đến nhà thuốc; bạn có thể nhập mã hộp để xem.",
    "trace_events": "Hệ thống ghi từng sự kiện EPCIS (sản xuất, đóng gói, vận chuyển, nhận hàng, mở thùng, bán) và dựng lại hành trình của hộp theo thời gian bằng chứng đã neo.",
    "how_to_verify": "Mở /verify?code=<mã hộp>: trình duyệt tự tính sha256(prehash) so với mã CBV 2.0, tính lại Merkle root, rồi hỏi anchoredAt(root) trên chain; cả 3 bước phải khớp.",
    "chain_explain": "Blockchain chỉ lưu Merkle root 32 byte và số sự kiện mỗi đợt neo, không lưu dữ liệu kinh doanh hay dữ liệu cá nhân; nhờ vậy kiểm được toàn bộ lịch sử mà vẫn tiết kiệm và bảo mật.",
    "tamper_demo": "Chạy scripts/demo_gia_mao.py để sửa trực tiếp raw_json trong DB; /verify sẽ báo ❌ 'Dữ liệu đã bị sửa sau khi neo' và chỉ rõ bước không khớp. Chạy lại với --undo để phục hồi.",
    "qr_scan": "Mở /scan, bật camera hoặc nhập mã GS1/EPC; trang gọi /api/verify và hiển thị kết quả VALID / RECALLED / SUSPECT / EXPIRED kèm lý do.",
    "recall_publish": "Vào /recalls (hoặc POST /api/recalls kèm X-Api-Key) nhập số lô, mức 1–3, lý do và số quyết định; lệnh thu hồi cập nhật ngay các hộp trong lô và ghi bằng chứng lên chain khi cấu hình.",
    "report_side_effect": "Dùng nút báo cáo sự cố ở trang kết quả quét / liên hệ cơ sở y tế và cơ quan quản lý dược; hệ thống ghi nhận cảnh báo và bằng chứng để phục vụ điều tra.",
    "suspicious_drug": "Nếu nghi thuốc giả, hãy giữ lại hộp và hoá đơn, chụp mã, thử /verify; nếu SUSPECT/RECALLED hoặc mã không tra được, báo ngay nhà thuốc và cơ quan quản lý dược.",
    "contact": "Bạn liên hệ cơ quan quản lý dược địa phương hoặc đường dây nóng phản ánh thuốc giả; với lỗi kỹ thuật, gửi thông tin qua kênh hỗ trợ của đội demo.",
    "privacy": "Hệ thống lưu bản ghi quét phục vụ chống gian lận (mã, thời điểm, vị trí nếu được cung cấp); không hiển thị thông tin cá nhân công khai và dữ liệu trên chain chỉ là Merkle root đã băm.",
    "offline": "Có: Docker Compose chạy Anvil (chain cục bộ), Mosquitto, event-hash-generator, testdata-generator, PostgreSQL và API trên một máy; không cần internet khi demo.",
    "hash_cbv": "CBV 2.0 (OpenEPCIS event-hash-generator) tạo prehash đọc được và mã 'ni:///sha-256;...?ver=CBV2.0'; dịch vụ được gọi theo lô, kết quả lưu ở cột prehash/event_hash với hash_kind='cbv'.",
    "merkle": "Mỗi đợt neo tính Merkle root từ các event_hash; chỉ root và số sự kiện được đưa lên chain. Merkle proof cho phép trình duyệt kiểm một sự kiện thuộc đúng root đó.",
    "run_demo": "Chạy make up (hoặc make stack) rồi make demo / scripts/demo_flow.py; kịch bản 6 bước mất khoảng 5–7 phút, có đo thời lượng từng bước và bản dự phòng video.",
    "docker": "Compose gồm api, bridge, mosquitto, anvil, eventhash, testdata-generator và postgres; make up khởi động, make reset/docker-reset xoá dữ liệu và deploy lại.",
    "expired_drug": "Hạn dùng nằm trong ILMD (cbvmda:itemExpirationDate) và bảng units; /api/verify trả EXPIRED khi ngày hiện tại vượt hạn dùng, kèm cảnh báo trên giao diện.",
}

_CODE_RE = re.compile(r"(https?://id\.gs1\.org/\S+|urn:epc:id:sgtin:\S+)", re.I)


@lru_cache(maxsize=1)
def _model():
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression

    train_x, train_y, test_x, test_y = [], [], [], []
    for intent in INTENTS:
        phrases = INTENT_PHRASES[intent]
        train_x.extend(phrases[:-1])
        train_y.extend([intent] * (len(phrases) - 1))
        test_x.append(phrases[-1])
        test_y.append(intent)
    vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), lowercase=True)
    x = vectorizer.fit_transform(train_x)
    clf = LogisticRegression(max_iter=3000, alpha=0.125)
    clf.fit(x, train_y)
    xt = vectorizer.transform(test_x)
    pred = clf.predict(xt)
    correct = sum(1 for p, y in zip(pred, test_y) if p == y)
    accuracy = correct / len(test_y)
    return vectorizer, clf, accuracy, len(train_x), len(test_y)


def metrics() -> dict:
    _, _, acc, n_train, n_test = _model()
    return {"train_samples": n_train, "test_samples": n_test,
            "accuracy": round(acc, 4), "intents": len(INTENTS),
            "note": "TF-IDF ký tự n-gram + Logistic Regression; tập kiểm giữ lại 1 cách hỏi/ý định"}


def classify(question: str) -> dict:
    vectorizer, clf, accuracy, _, _ = _model()
    q = (question or "").strip()
    if not q:
        return {"intent": "unknown", "confidence": 0.0, "accuracy": accuracy}
    x = vectorizer.transform([q])
    probs = clf.predict_proba(x)[0]
    idx = probs.argmax()
    return {"intent": str(clf.classes_[idx]), "confidence": round(float(probs[idx]), 4),
            "accuracy": accuracy}


def answer(question: str, core=None) -> dict:
    q = (question or "").strip()
    if not q:
        return {"answer": "Vui lòng nhập câu hỏi.", "intent": "unknown", "confidence": 0.0,
                "accuracy": metrics()["accuracy"]}
    result = classify(q)
    intent = result["intent"]
    text = ANSWER_TEXT.get(intent, "Xin lỗi, tôi chưa có câu trả lời cho câu hỏi này.")
    m = _CODE_RE.search(q)
    if m and core is not None:
        code = m.group(1)
        try:
            ver = core.verify(code)
            text += f"\n\nKết quả kiểm tra mã hiện tại: {ver.get('result')} — {ver.get('message', '')}"
            if ver.get("product_name"):
                text += f" (Sản phẩm: {ver['product_name']}; lô {ver.get('lot_number')}; hạn {ver.get('expiry_date')})."
            trace = core.trace(code)
            if trace and trace.get("events"):
                steps = " → ".join(str(e.get("biz_step")) for e in trace["events"][:6])
                text += f" Hành trình gần đây: {steps}."
        except Exception as exc:
            text += f" (Không tra được mã: {exc})"
    return {"answer": text, "intent": intent, "confidence": result["confidence"],
            "accuracy": result["accuracy"]}
