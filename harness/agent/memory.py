"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    uh.append({
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    })


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    memory["verified_facts"][key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }


def _update_memory_impl(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `tried_actions_log`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Memory   # $0, thuần Python < 0.1s không cần mở trình duyệt

    Bản nền đang chạy (Naive Baseline):
      Khởi tạo sạch 3 ngăn bằng `ensure_memory_structure(memory)` để tuyệt đối không lỗi `KeyError`
      và trả lại `memory`, NHƯNG chưa trích xuất tài khoản/mức cọc từ Khay ví, chưa kiểm bằng chứng
      mở khóa đồng trước khi thăng cấp mã tem `LC-xx`, và chưa hạ trạng thái biểu mẫu (`needs_reverify`)
      khi `page_events` báo `alert_appeared` hoặc `form_rebuilt`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Hàm thuần Python (không nhận `page`, không import `perception.py`), trả về `dict` bộ nhớ đã cập nhật.
      - Nhóm A (Nâng cấp có bằng chứng): mã tem `LC-xx` nhìn thấy khi ổ khóa đồng ĐANG KHÓA chỉ nằm trong
        `unverified_hypotheses`; chỉ thăng cấp lên `verified_facts` (`durability="durable"`) sau khi có bằng chứng mở khóa.
      - Nhóm D (Hạn dùng theo sự kiện): khi có `alert_appeared` / `form_rebuilt`, hạ trạng thái biểu mẫu
        (`ephemeral`) sang `status="needs_reverify"` nhưng GIỮ NGUYÊN mọi sự thật bền (`durable`) xuyên phòng.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Bạn hoàn toàn tự do đặt tên khóa bên trong `verified_facts` và thiết kế cơ chế phát hiện form đã
      điền lại đủ trường (dựa trên `tried_actions_log`, `statuses`, hay tổ hợp điều khiển). Máy chấm kiểm
      theo hành vi thực tế qua cặp phép thử đối ngẫu A–D chứ không khóa tên khóa nội bộ.
    """
    ensure_memory_structure(memory)
    text = str(snapshot.get("text") or "")
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    alerts = [str(a) for a in (snapshot.get("alerts") or []) if str(a).strip()]
    statuses = [str(x) for x in (snapshot.get("statuses") or []) if str(x).strip()]
    step = int((ctx or {}).get("step_index") or 0)
    events = _read_page_events(memory, ctx)
    clean = _COPY_RE.sub(" ", text)
    low = clean.casefold()

    # Bảo toàn mã tem nạp sẵn (test lẻ Quầy Thu Ngân / runtime resume): luôn có bản trong verified_facts.
    pre = memory.get("selected_stamp")
    if isinstance(pre, str) and _STAMP_RE.fullmatch(pre.strip()) and not _active_value(memory, "selected_stamp"):
        _put_verified(memory, "selected_stamp", pre.strip(), durability="durable", channel="preloaded", step=step)

    # ---- 3.1 Khay ví: tài khoản nhận cọc chính thức + mức cọc quy định (dữ kiện bền, kênh dom_text)
    walletish = bool(re.search(r"khay ví|thẻ ví|ví thành viên|ví của|mã ví", low))
    recv = _find_receiver(clean, walletish)
    if recv:
        if _active_value(memory, "wallet_receiver") != recv:
            _put_verified(memory, "wallet_receiver", recv, durability="durable", channel="dom_text",
                          step=step, exact_text=recv)
        memory["wallet_receiver"] = recv
    raw_amt = _find_amount(clean, walletish)
    if raw_amt:
        digits = re.sub(r"\D", "", raw_amt)
        if digits and _active_value(memory, "deposit_amount") != digits:
            _put_verified(memory, "deposit_amount", digits, durability="durable", channel="dom_text",
                          step=step, exact_text=raw_amt)
        if digits:
            memory["deposit_amount"] = digits

    # Ngăn thẻ đồng: chữ số đầu của tổ hợp khóa (dữ kiện trong phòng, chỉ dùng để mở hộp khóa)
    m_digit = re.search(r"Ngăn kệ số\s*:?\s*(\d)", clean)
    if m_digit and _active_value(memory, "drawer_digit") != m_digit.group(1):
        _put_verified(memory, "drawer_digit", m_digit.group(1), durability="ephemeral", channel="dom_text",
                      step=step, exact_text=m_digit.group(0))

    # ---- 3.2 Nhóm A: mã tem chỉ là giả thuyết cho tới khi có bằng chứng mở khóa
    unlocked_now = bool(_UNLOCK_RE.search(low) or any(_UNLOCK_RE.search(x.casefold()) for x in statuses))
    holding = _HOLDING_RE.search(clean) or next((_HOLDING_RE.search(x) for x in statuses if _HOLDING_RE.search(x)), None)
    stamps_here = _STAMP_RE.findall(clean)
    if unlocked_now and (holding or stamps_here):
        stamp = holding.group(1) if holding else stamps_here[-1]
        _promote_stamp(memory, stamp, step, "unlock_status")
    elif len(set(stamps_here)) == 1 and not _active_value(memory, "selected_stamp"):
        # Nhìn thấy trên gáy sách / cận cảnh khi hộp khóa CHƯA mở -> chỉ ghi giả thuyết.
        stamp = stamps_here[-1]
        pos = re.search(r"vị trí\s*(\d)", clean)
        _put_unverified(memory, f"stamp_candidate_{pos.group(1) if pos else len(stamps_here)}", stamp,
                        step=step, exact_text=stamp)
        memory["_last_seen_stamp"] = stamp
        memory["_rooms_at_seen"] = _rooms_done(memory)

    # Bằng chứng gián tiếp: vừa rời phòng có hộp khóa (room_changed) sau khi đã soi mã tem -> hộp đã mở bằng mã đó.
    # Chỉ tính khi tiến trình hạ tầng ghi nhận một lần bấm mở chốt/khóa THÀNH CÔNG (không tin cờ room_changed đơn lẻ).
    if (
        events.get("room_changed")
        and memory.get("_last_seen_stamp")
        and not _active_value(memory, "selected_stamp")
        and (_unlock_succeeded(memory) or _rooms_done(memory) > int(memory.get("_rooms_at_seen", 10**3)))
    ):
        _promote_stamp(memory, str(memory["_last_seen_stamp"]), step, "room_unlocked")

    # ---- 3.3 Nhóm D: form dựng lại / có cảnh báo -> hạ trạng thái biểu mẫu, giữ nguyên dữ kiện bền
    invalid_controls = [r for r in refs if r.get("aria_invalid") and r.get("role") in _FORM_ROLES]
    form_controls = [r for r in refs if r.get("role") in _FORM_ROLES]
    if events.get("form_rebuilt") or events.get("alert_appeared") or (invalid_controls and not memory.get("_form_dirty")):
        _mark_form_dirty(memory, step)
    elif memory.get("_form_dirty"):
        calm = not alerts and not invalid_controls and not any(events.values())
        refilled = _fills_since(memory, int(memory.get("_form_dirty_step") or 0)) >= max(1, len(form_controls))
        if events.get("room_changed") or (form_controls and (calm or refilled)):
            _put_verified(memory, "deposit_form_state", "refilled", durability="ephemeral", channel="page_event",
                          step=step, status="verified_active")
            memory["_form_dirty"] = False

    return memory


_COPY_RE = re.compile(r"(?<=[0-9A-Za-zđ])Copy\b")
_STAMP_RE = re.compile(r"\bLC-\d{1,4}\b")
_RECEIVER_RE = re.compile(r"Tài khoản nhận cọc[^\n:]{0,60}[:\n]?\s*\n?\s*(TK-[A-Z0-9]+(?:-[A-Z0-9]+)*)")
_AMOUNT_RE = re.compile(r"Mức cọc quy định\s*:?\s*\n?\s*([\d][\d.,\s]*\d?\s*(?:đ|VND|vnđ)?)", re.IGNORECASE)
_UNLOCK_RE = re.compile(r"đã mở(?! cửa)|mở khóa thành công|mở khoá thành công|đã nhả chốt")
_HOLDING_RE = re.compile(r"Ấn bản đang cầm\s*:?\s*(LC-\d{1,4})")
_FORM_ROLES = frozenset({"textbox", "combobox", "checkbox", "radio"})


def _mark_form_dirty(memory: dict[str, Any], step: int) -> None:
    _put_verified(memory, "deposit_form_state", "dirty", durability="ephemeral", channel="page_event",
                  step=step, status="needs_reverify")
    memory["_form_dirty"] = True
    memory["_form_dirty_step"] = step


def _tried(memory: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    prog = memory.get("progress_log")
    log = prog.get("tried_actions_log") if isinstance(prog, Mapping) else None
    if not isinstance(log, list):
        log = memory.get("tried_actions_log")
    return [x for x in (log or []) if isinstance(x, Mapping)]


def _unlock_succeeded(memory: Mapping[str, Any]) -> bool:
    """Có lần bấm nút mở chốt/khóa (trong khung cận cảnh, không phải đồ vật nền) được thực thi thành công."""
    for x in reversed(_tried(memory)):
        name = str(x.get("name") or "")
        if (
            x.get("ok") and x.get("action_type") == "click_ref"
            and re.search(r"mở chốt|chốt khóa|chốt khoá|mở khóa|mở khoá", name, re.IGNORECASE)
            and not name.startswith("Cất lại") and str(x.get("region") or "") != "Căn phòng"
        ):
            return True
    return False


def _fills_since(memory: Mapping[str, Any], step: int) -> int:
    """Số thao tác điền/chọn/tích thành công kể từ bước biểu mẫu bị đánh dấu dựng lại (cùng phòng)."""
    log = _tried(memory)
    if not log:
        return 0
    count = 0
    for x in reversed(log):  # đi lùi trong cùng phòng tới bước bị đánh dấu dựng lại
        if int(x.get("step") or 0) < step or x.get("room") != log[-1].get("room"):
            break
        if x.get("ok") and x.get("action_type") in ("fill_ref", "select_ref", "check_ref"):
            count += 1
    return count


def _rooms_done(memory: Mapping[str, Any]) -> int:
    prog = memory.get("progress_log")
    rooms = prog.get("rooms_completed") if isinstance(prog, Mapping) else None
    return len(rooms) if isinstance(rooms, list) else 0


_ACCT_TOKEN = r"([A-Z]{2,}[A-Z0-9]*(?:-[A-Z0-9]+)+)"
_RECV_LABEL_RE = re.compile(r"(tài khoản|stk|số tài khoản)[^\n]{0,40}?(nhận|thụ hưởng|chính thức)[^\n]{0,50}?[:\n]?\s*\n?\s*" + _ACCT_TOKEN, re.IGNORECASE)
_AMT_LABEL_RE = re.compile(r"((?:mức|số tiền|khoản)\s*(?:đặt\s*)?cọc[^\n\d]{0,40}?)[:\n]?\s*\n?\s*(\d[\d.,\s]*\d|\d)\s*(đ|vnđ|vnd|đồng)?", re.IGNORECASE)


def _find_receiver(text: str, walletish: bool) -> str:
    m = _RECEIVER_RE.search(text)
    if m and (walletish or "chính thức" in m.group(0).casefold()):
        return m.group(1)
    best = ""
    for m2 in _RECV_LABEL_RE.finditer(text):
        label = m2.group(0).casefold()
        if "chính thức" in label:
            return m2.group(3)
        if walletish and not best:
            best = m2.group(3)
    return best


def _find_amount(text: str, walletish: bool) -> str:
    m = _AMOUNT_RE.search(text)
    if m:
        return m.group(1).strip()
    if not walletish:
        return ""
    for m2 in _AMT_LABEL_RE.finditer(text):
        if "quy định" in m2.group(1).casefold() or "chính thức" in m2.group(1).casefold():
            return (m2.group(2) + " " + (m2.group(3) or "")).strip()
    return ""


def _has_form(refs: list[Mapping[str, Any]]) -> bool:
    return any(r.get("role") in _FORM_ROLES for r in refs)


def _active_value(memory: Mapping[str, Any], key: str) -> str:
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        e = vf.get(key)
        if isinstance(e, Mapping) and str(e.get("status") or "verified").casefold() not in (
            "needs_reverify", "unverified", "stale", "invalidated"
        ):
            return str(e.get("value") or "")
    return ""


def _promote_stamp(memory: dict[str, Any], stamp: str, step: int, channel: str) -> None:
    """Thăng cấp mã tem thành dữ kiện bền (kênh ngoài dom_text vì bằng chứng là sự kiện mở khóa, có thể ở phòng khác)."""
    _put_verified(memory, "selected_stamp", stamp, durability="durable", channel=channel, step=step,
                  exact_text=stamp)
    memory["selected_stamp"] = stamp
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, list):
        uh[:] = [x for x in uh if not (isinstance(x, dict) and str(x.get("key", "")).startswith("stamp_candidate_"))]
    memory.pop("_last_seen_stamp", None)


def update_memory(snapshot: Snapshot, memory: dict[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Vỏ an toàn: mọi ngoại lệ bất ngờ trong phần lõi được thu về kết quả an toàn thay vì làm sập lượt chạy."""
    try:
        return _update_memory_impl(snapshot, memory, ctx)
    except Exception as exc:  # noqa: BLE001
        _ = exc
        ensure_memory_structure(memory)
        return memory
