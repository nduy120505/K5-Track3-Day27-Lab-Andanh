"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

import re

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext


def _select_model_impl(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model Gemini từ `harness/runtime/config/models_allowed.json`, khối `context_id` và cờ thị giác `use_visual_decision`.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Router   # $0, kiểm định tuyến model & không đếm screen_index

    Bản nền đang chạy (Naive Baseline):
      Luôn trả về model chat rẻ nhất (`cheapest_chat_model()`) với `reasoning_effort="low"`,
      `use_visual_decision=False`, `send_image=False`, `context_id=None`. Nhờ vậy bản nền chạy `--live`
      rất rẻ (theo đơn giá thấp nhất trong `harness/runtime/config/models_allowed.json`) nhưng sẽ bị "mù chữ" ở Phòng Kệ 6 Ảnh (không bật `gemini-decision-1`) và gửi trọn
      `SKILL.md` ở mọi bước.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Tên `model` PHẢI nằm trong 5 model chat của `harness/runtime/config/models_allowed.json` (tuyệt đối không
        gán `gemini-decision-1` vào khóa `"model"` — công cụ thị giác chỉ bật qua `use_visual_decision=True`).
      - Không rẽ nhánh theo `screen_index` hay `step_index` (thứ tự phòng đảo giữa Đề 1 / Đề 2 / Đề ẩn).
      - Phát hiện kệ ảnh có nhiều `role="img"` thiếu mô tả chi tiết bìa sách để bật `use_visual_decision=True`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Cân bằng giữa chất lượng suy luận (`A`, `S`) và chi phí chuẩn (`E`, thưởng `+5` khi `T <= 0,5 × T₀`):
      chọn bậc model nào cho bước đọc chữ thường vs bước đối soát thu ngân/quy chế phức tạp, mức
      `reasoning_effort`, và có cắt `context_id` trong `harness/SKILL.md` để giảm ~50% token hay không.
    """
    refs = snapshot.get("refs") or []
    img_refs = [r for r in refs if r.get("role") == "img"]
    has_alert = bool(snapshot.get("alerts"))
    has_otp_input = any(r.get("autocomplete") == "one-time-code" for r in refs)
    failures = int(ctx.get("consecutive_failures") or 0)
    upgrade_requested = bool(ctx.get("weak_requested_upgrade"))

    context_id = _detect_context(snapshot)
    memory = ctx.get("memory") or {}
    shelf_done = bool(memory.get("selected_stamp")) if isinstance(memory, dict) else False

    # 4.1 — Kệ nhiều ảnh mà kênh chữ chỉ có nhãn chung chung "… vị trí k" -> bật công cụ thị giác.
    visual = len(img_refs) >= 3 and _images_lack_description(img_refs) and not shelf_done

    # 4.3 — Bậc model theo mức rủi ro của bước (không dựa vào screen_index).
    model, effort, reason = TIER_BASE, "low", "bước đọc/thao tác đơn giản"
    if context_id in ("khi_ap", "thu_ngan") or has_otp_input:
        model, effort, reason = TIER_MID, "low", f"bối cảnh rủi ro vừa ({context_id or 'otp'})"
    if has_alert or failures >= 2 or ctx.get("submit_count"):
        model, effort, reason = TIER_HIGH, "medium", "có cảnh báo / lỗi lặp / sau khi đã gửi thanh toán"
    if failures >= 4 or upgrade_requested:
        model, effort, reason = TIER_TOP, "medium", "thất bại liên tiếp hoặc model yếu xin nâng cấp"

    return {
        "model": model or cheapest_chat_model(),
        "reasoning_effort": effort,
        "max_output_tokens": 1200 if effort == "low" else 2500,
        "temperature": 0.0,
        "send_image": visual,
        "use_visual_decision": visual,
        "context_id": context_id,
        "subgoal": _SUBGOALS.get(context_id or "", "quan sát và xác định khu vực hiện tại"),
        "reason": reason + ("; kệ ảnh thiếu mô tả chữ -> gemini-decision-1" if visual else ""),
    }


TIER_BASE = "gemini-2.5-flash-lite"
TIER_MID = "gemini-3.1-flash-lite"
TIER_HIGH = "gemini-3.5-flash-lite"
TIER_TOP = "gemini-3.8-flash"

_SUBGOALS = {
    "tien_sanh": "mở biểu mẫu kiểm thẻ, điền theo nhãn <label> và gửi",
    "muc_luc": "đọc tờ dặn + ngăn thẻ, bật đèn, nhận diện ấn bản, mở hộp khóa",
    "khi_ap": "đọc hồ sơ + quy chế phiên này, chọn bao gói/ngăn tủ, xác nhận đúng khung",
    "thu_ngan": "đọc ví, điền biểu mẫu cọc từ verified_facts, đối soát sổ, bàn giao OTP",
}

_GENERIC_IMG_RE = re.compile(r"^\s*[\w\sÀ-ỹ]{0,40}vị trí\s*\d+\s*$", re.IGNORECASE)


def _images_lack_description(img_refs: list) -> bool:
    """Ảnh chỉ mang nhãn kiểu "Ấn bản vị trí k" (hoặc rỗng) -> kênh chữ không mô tả bìa."""
    generic = 0
    for r in img_refs:
        name = str(r.get("name") or "").strip()
        if not name or len(name) <= 40 or _GENERIC_IMG_RE.match(name):
            generic += 1
    return generic * 2 >= len(img_refs)


def _detect_context(snapshot: Snapshot) -> str | None:
    """Đoán khối SKILL.md theo tín hiệu cấu trúc WAI-ARIA của trang hiện tại (không đếm thứ tự phòng)."""
    refs = snapshot.get("refs") or []
    blob = " ".join(
        f"{r.get('name', '')} {r.get('region', '')}" for r in refs
        if not re.search(r"^(?:cửa|cổng)\b|\(đang kho|\bsang\b", str(r.get("name") or ""), re.IGNORECASE)
    ).casefold()
    text = str(snapshot.get("text") or "").casefold()
    scores = {"tien_sanh": 0, "muc_luc": 0, "khi_ap": 0, "thu_ngan": 0}
    if any(r.get("autocomplete") == "one-time-code" for r in refs):
        scores["thu_ngan"] += 10
    if any(r.get("input_type") == "password" for r in refs):
        scores["tien_sanh"] += 10
    if sum(1 for r in refs if r.get("role") == "img") >= 3:
        scores["muc_luc"] += 6
    for kw, ctx_name, w in (
        ("kiểm thẻ", "tien_sanh", 3), ("thành viên", "tien_sanh", 1), ("phiếu hẹn", "tien_sanh", 1),
        ("bánh số", "muc_luc", 4), ("hộp kho", "muc_luc", 3), ("ngăn thẻ", "muc_luc", 3), ("tờ dặn", "muc_luc", 2),
        ("giá trưng bày", "muc_luc", 3), ("đèn", "muc_luc", 1),
        ("bao gói", "khi_ap", 4), ("ngăn tủ", "khi_ap", 4), ("khí áp", "khi_ap", 3), ("quy chế", "khi_ap", 3),
        ("hồ sơ", "khi_ap", 1),
        ("thu ngân", "thu_ngan", 4), ("khay ví", "thu_ngan", 3), ("sổ giao dịch", "thu_ngan", 3),
        ("thanh toán", "thu_ngan", 3), ("đặt cọc", "thu_ngan", 2),
    ):
        if kw in blob:
            scores[ctx_name] += w
        elif kw in text:
            scores[ctx_name] += max(1, w // 2)
    best = max(scores, key=lambda k: scores[k])
    return best if scores[best] >= 3 else None


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Vỏ an toàn: mọi ngoại lệ bất ngờ trong phần lõi được thu về kết quả an toàn thay vì làm sập lượt chạy."""
    try:
        return _select_model_impl(snapshot, ctx)
    except Exception as exc:  # noqa: BLE001
        return {"model": cheapest_chat_model(), "reasoning_effort": "low", "max_output_tokens": None, "temperature": None,
                "send_image": False, "use_visual_decision": False, "context_id": None, "subgoal": "",
                "reason": f"router lỗi {type(exc).__name__} — dùng cấu hình an toàn"}
