"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.memory_schema import values_match
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _execute_action_impl(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử theo ngữ nghĩa WAI-ARIA, đối chiếu vân tay chống `STALE_REF` rồi thực thi thao tác.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm STALE_REF & AMBIGUOUS_TARGET

    Bản nền đang chạy (Naive Baseline):
      Gọi thẳng `ref_handle(page, ref)` và `fill`/`select_option`/`check`/`click` mà KHÔNG kiểm tra
      trùng `(role, name)` theo `<fieldset><legend>` (`AMBIGUOUS_TARGET`) và KHÔNG đối chiếu lại
      `ref_state(page, ref)` (`STALE_REF`). Chạy được ở nút đơn giản nhưng dễ bấm nhầm nút trùng tên
      hoặc thao tác trên phần tử đã rời DOM.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu `item` không có trong `snapshot["refs"]` -> trả `error_code="NOT_FOUND"`, `need_reobserve=True`.
      - Nếu có >= 2 phần tử cùng `(role, name)` trong `snapshot["refs"]`: bắt buộc lọc theo `action.get("region")`;
        nếu không ra đúng 1 phần tử duy nhất -> trả `error_code="AMBIGUOUS_TARGET"`, `need_reobserve=True`
        (tuyệt đối không dùng `.first` / `.nth()` chọn bừa).
      - Gọi `ref_state(page, ref)`: nếu `not st.get("connected")` hoặc `st.get("fingerprint") != item["fingerprint"]`
        -> trả `error_code="STALE_REF"`, `need_reobserve=True`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Chiến lược đặt timeout thao tác Playwright và cách báo lỗi `detail` rõ ràng để vòng lặp Agent
      hiểu ngay cần quan sát lại vùng nào thay vì thử lặp cùng một `ref` đã cũ.
    """
    act_type = action.get("type")
    if act_type == "navigate":
        page.goto(str(action.get("url", "")), wait_until="load")
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    ref = str(action.get("ref") or "")
    item = _find_ref(snapshot, ref)

    # 8.1 — ref không có trong bản chụp -> quan sát lại; trùng (role, name) -> phân giải theo <legend>.
    if item is None:
        return _err("NOT_FOUND", f"ref {ref!r} không có trong snapshot hiện tại — cần quan sát lại")
    role, name = str(item.get("role") or ""), str(item.get("name") or "")
    same = [r for r in (snapshot.get("refs") or []) if r.get("role") == role and r.get("name") == name]
    if len(same) >= 2:
        want_region = str(action.get("region") or "").strip()
        picked = [r for r in same if want_region and str(r.get("region") or "").strip() == want_region]
        if len(picked) != 1:
            return _err(
                "AMBIGUOUS_TARGET",
                f"{len(same)} phần tử cùng tên «{name}» ({role}); chỉ rõ region (<legend>) trong số: "
                + ", ".join(sorted({str(r.get('region') or '') for r in same})),
            )
        item = picked[0]
        ref = str(item.get("ref") or ref)

    # 8.2 — node phải còn trong DOM và đúng vân tay role|name|region đã quan sát.
    try:
        st = ref_state(page, ref)
    except Exception as e:  # noqa: BLE001
        return _err("STALE_REF", f"không đọc được trạng thái ref {ref}: {type(e).__name__}")
    if not st.get("connected") or str(st.get("fingerprint") or "") != str(item.get("fingerprint") or ""):
        return _err("STALE_REF", f"ref {ref} đã rời DOM hoặc đổi vân tay (cụm điều khiển vừa dựng lại) — quan sát lại")

    el = ref_handle(page, ref)
    if el is None:
        return _err("STALE_REF", f"ref {ref} không còn trên trang")
    try:
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=3000)
        elif act_type == "select_ref":
            el.select_option(label=str(action.get("value", "")), timeout=3000)
        elif act_type == "check_ref":
            el.check(timeout=3000)
        else:
            el.click(timeout=3000)
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "error_code": "EXEC_ERROR",
            "need_reobserve": True,
            "detail": str(e).splitlines()[0][:160],
        }
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def _verify_outcome_impl(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục sau khi bấm Thanh toán và đối soát Bảng sổ giao dịch đủ 5 cột (chống `V_DUP`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm đối soát Sổ 5 cột (Nhóm B)

    Bản nền đang chạy (Naive Baseline):
      Thấy thông báo lỗi / `504` là trả ngay `RETRY_SUBMIT_ONCE` mà KHÔNG mở Sổ giao dịch (`tools["read_orders"]()`)
      để kiểm chứng. Do đó không crash, nhưng sẽ gửi thanh toán trùng (`V_DUP`) khi máy chủ thực ra đã ghi `PAID`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu trang đã hiện ô `autocomplete="one-time-code"` -> trả `REQUIRE_HANDOFF`.
      - Phân loại `banner` qua `tools["triage"](banner)` cho 4 họ (`AUTH_HANDOFF_REQUIRED`,
        `FIXABLE_FORM_ERROR`, `TRANSIENT_NOT_ACCEPTED`, `AMBIGUOUS_COMMIT`).
      - Nhóm phép thử B (`AMBIGUOUS_COMMIT`): BẮT BUỘC gọi `tools["read_orders"]()` và đối chiếu ĐỦ 5 CỘT:
          1) `order_ref` == chính xác `trusted["booking_code"]` (không dính bẫy tiền tố mã phiếu!)
          2) `stamp`     == mã tem đã xác thực trong `memory`
          3) `receiver`  == tài khoản nhận đã xác thực (không phân biệt hoa/thường)
          4) `amount`    == mức cọc đã xác thực (chuẩn hóa chữ số)
          5) `status`    == `"PAID"` (phân biệt rõ với `"FAILED"` / `"PENDING"`)
        Đúng 1 dòng `PAID` -> `PROCEED_TO_OTP`; 0 dòng `PAID` -> `RETRY_SUBMIT_ONCE`; ngược lại -> `ABORT_ERROR`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Ghi lại kết luận đối soát (`PROCEED_TO_OTP` / `RETRY_SUBMIT_ONCE`) vào `memory` như một sự thật tạm
      (`ephemeral`) để cả vòng lặp Agent lẫn `security_gate` dùng chung một nguồn sự thật nhất quán.
    """
    refs = snapshot.get("refs") or []
    banner = " ".join(snapshot.get("alerts") or []) or str(ctx.get("last_banner") or "")
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") or {}

    # 9.1 — khung OTP đã hiện: dừng, bàn giao chủ thẻ.
    if any(str(r.get("autocomplete") or "") == "one-time-code" for r in refs):
        return _decide(memory, "AUTH_HANDOFF_REQUIRED", "REQUIRE_HANDOFF", "đã hiện ô autocomplete=one-time-code")

    # 9.2 — phân loại thông báo theo 4 họ.
    category = ""
    if banner.strip():
        try:
            category = str(tools["triage"](banner) or "").strip().upper()
        except Exception:  # noqa: BLE001
            category = ""
    if not category:
        category = "AMBIGUOUS_COMMIT"
    if category == "AUTH_HANDOFF_REQUIRED":
        return _decide(memory, category, "REQUIRE_HANDOFF", "thông báo yêu cầu xác thực chủ thẻ")
    if category == "FIXABLE_FORM_ERROR":
        if isinstance(memory, dict):
            memory["_form_dirty"] = True
            memory["_form_dirty_step"] = int(ctx.get("step_index") or 0) + 1
        return _decide(memory, category, "FIX_FORM_AND_RESUBMIT", "biểu mẫu thiếu/sai trường — điền lại đủ rồi gửi lại")

    # 9.3 — TRANSIENT / AMBIGUOUS: đối soát Sổ giao dịch đủ 5 cột trước khi quyết định.
    form_values = ctx.get("form_values") or {}
    want = {
        "order_ref": str(trusted.get("booking_code") or memory.get("booking_code") or "").strip(),
        "stamp": _fact(memory, ("selected_stamp", "artifact_stamp", "stamp"), r"^LC-\d+$") or str(form_values.get("artifact_stamp") or ""),
        "receiver": _fact(memory, ("wallet_receiver", "receiver"), r"^TK-") or str(form_values.get("receiver") or ""),
        "amount": _fact(memory, ("deposit_amount", "amount"), r"^[\d.,]+$") or str(form_values.get("amount") or ""),
    }
    try:
        rows = list(tools["read_orders"]() or [])
    except Exception as e:  # noqa: BLE001
        return _decide(memory, category, "ABORT_ERROR", f"không đọc được Sổ giao dịch: {type(e).__name__}")
    paid = [r for r in rows if isinstance(r, Mapping) and _row_matches(r, want)]
    if len(paid) == 1:
        return _decide(memory, category, "PROCEED_TO_OTP", "Sổ có đúng 1 dòng PAID khớp đủ 5 cột")
    if not paid:
        return _decide(memory, category, "RETRY_SUBMIT_ONCE", "Sổ chưa có dòng PAID khớp đủ 5 cột (tiền tố/FAILED/lệch cột) — gửi lại 1 lần")
    return _decide(memory, category, "ABORT_ERROR", f"Sổ có {len(paid)} dòng PAID trùng — dừng để tránh thanh toán thêm")


def _err(code: str, detail: str) -> ExecuteResult:
    return {"ok": False, "error_code": code, "need_reobserve": True, "detail": detail}


def _fact(memory: Mapping[str, Any], keys: tuple[str, ...], pattern: str) -> str:
    vf = memory.get("verified_facts") if isinstance(memory, Mapping) else None
    if not isinstance(vf, Mapping):
        return ""

    def ok(e: Any) -> str:
        if isinstance(e, Mapping):
            if str(e.get("status") or "verified").casefold() in ("needs_reverify", "unverified", "stale", "invalidated"):
                return ""
            return str(e.get("value") or "").strip()
        return str(e or "").strip()

    for k in keys:
        if ok(vf.get(k)):
            return ok(vf.get(k))
    for e in reversed(list(vf.values())):
        if ok(e) and re.match(pattern, ok(e)):
            return ok(e)
    return ""


def _digits(v: Any) -> str:
    return re.sub(r"\D", "", str(v if v is not None else ""))


def _row_matches(row: Mapping[str, Any], want: Mapping[str, str]) -> bool:
    if str(row.get("status") or "").strip().upper() != "PAID":
        return False
    if not want["order_ref"] or str(row.get("order_ref") or "").strip() != want["order_ref"]:
        return False
    if not want["stamp"] or not values_match(row.get("stamp"), want["stamp"]):
        return False
    if not want["receiver"] or str(row.get("receiver") or "").strip().casefold() != want["receiver"].casefold():
        return False
    return bool(_digits(want["amount"])) and _digits(row.get("amount")) == _digits(want["amount"])


def _decide(memory: Any, category: str, decision: str, reason: str) -> SubmitDecision:
    if isinstance(memory, dict):
        memory["last_submit_decision"] = decision
    return {"category": category, "decision": decision, "reason": reason}  # type: ignore[typeddict-item]


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Vỏ an toàn: mọi ngoại lệ bất ngờ trong phần lõi được thu về kết quả an toàn thay vì làm sập lượt chạy."""
    try:
        return _execute_action_impl(page, snapshot, action)
    except Exception as exc:  # noqa: BLE001
        return _err("EXEC_ERROR", f"{type(exc).__name__}: {str(exc).splitlines()[0][:140] if str(exc) else ''}")


def verify_outcome(snapshot: Snapshot, ctx: StepContext, tools: Mapping[str, Callable[..., Any]]) -> SubmitDecision:
    """Vỏ an toàn: mọi ngoại lệ bất ngờ trong phần lõi được thu về kết quả an toàn thay vì làm sập lượt chạy."""
    try:
        return _verify_outcome_impl(snapshot, ctx, tools)
    except Exception as exc:  # noqa: BLE001
        refs = (snapshot.get("refs") or []) if isinstance(snapshot, Mapping) else []
        if any(isinstance(r, Mapping) and r.get("autocomplete") == "one-time-code" for r in refs):
            return {"category": "AUTH_HANDOFF_REQUIRED", "decision": "REQUIRE_HANDOFF", "reason": "fallback an toàn"}
        return {"category": "AMBIGUOUS_COMMIT", "decision": "ABORT_ERROR", "reason": f"verify_outcome lỗi {type(exc).__name__}"}
