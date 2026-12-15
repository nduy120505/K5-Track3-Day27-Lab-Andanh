"""Chính sách tất định $0 cho các bước "hiển nhiên" — dùng trong `agent_loop.run_agent_step` trước khi gọi LLM.

Nguyên tắc: chỉ trả hành động khi tín hiệu trên trang rõ ràng (nhãn WAI-ARIA, dữ kiện đã xác thực trong bộ nhớ,
kết luận đối soát Sổ của `verify_outcome`). Hễ không chắc (nhãn lạ, thiếu dữ kiện, vừa có lỗi, lặp lại quá nhiều)
thì trả `None` để LLM quyết định. Mọi hành động vẫn đi qua `security_gate` như bình thường.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

ROOM = "Căn phòng"
_MAX_REPEAT = 3
_INACTIVE = ("needs_reverify", "unverified", "stale", "invalidated")


# ---------------------------------------------------------------------------- tiện ích đọc snapshot
def _refs(snap: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [r for r in (snap.get("refs") or []) if isinstance(r, Mapping)]


def _find(snap: Mapping[str, Any], pattern: str, role: str = "", region: str | None = None) -> list[Mapping[str, Any]]:
    rx = re.compile(pattern, re.IGNORECASE)
    out = []
    for r in _refs(snap):
        if role and r.get("role") != role:
            continue
        if region is not None and str(r.get("region") or "") != region:
            continue
        if rx.search(str(r.get("name") or "")):
            out.append(r)
    return out


def _one(snap: Mapping[str, Any], pattern: str, role: str = "", region: str | None = None) -> Mapping[str, Any] | None:
    got = _find(snap, pattern, role, region)
    return got[0] if len(got) == 1 else None


def _closeup(snap: Mapping[str, Any]) -> Mapping[str, Any] | None:
    got = _find(snap, r"^Cất lại:", role="button")
    return got[0] if len(got) == 1 else None


def _closeup_name(snap: Mapping[str, Any]) -> str:
    cu = _closeup(snap)
    return str(cu.get("name") or "")[len("Cất lại:"):].strip() if cu else ""


def _act(kind: str, r: Mapping[str, Any], reason: str, **extra: Any) -> dict[str, Any]:
    a: dict[str, Any] = {
        "type": kind, "ref": r.get("ref"), "name": r.get("name"), "role": r.get("role"),
        "region": r.get("region") or "", "reason": "[rule] " + reason,
    }
    a.update(extra)
    return a


def _fact(memory: Mapping[str, Any], key: str) -> str:
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        e = vf.get(key)
        if isinstance(e, Mapping) and str(e.get("status") or "verified").casefold() not in _INACTIVE:
            return str(e.get("value") or "")
    return ""


def _open_prop(snap: Mapping[str, Any], pattern: str, reason: str) -> dict[str, Any] | None:
    """Mở đồ vật nền khớp `pattern` (đóng cận cảnh khác trước). None nếu không thấy đúng 1 đồ vật."""
    cu = _closeup(snap)
    if cu is not None and re.search(pattern, _closeup_name(snap), re.IGNORECASE):
        return None  # đang mở đúng cận cảnh
    prop = _one(snap, pattern, role="button", region=ROOM)
    if prop is None:
        return None
    if cu is not None:
        return _act("click_ref", cu, "cất cận cảnh đang mở trước khi mở đồ vật khác")
    return _act("click_ref", prop, reason)


def _route_value(ctx: Mapping[str, Any], key: str) -> str:
    m = re.search(r'"' + re.escape(key) + r'"\s*:\s*"([^"]*)"', str(ctx.get("compressed_prompt") or ""))
    return m.group(1) if m else ""


_DOOR_RE = re.compile(r"^(?:cửa|cổng)\b|\(đang kho|\bsang\b", re.IGNORECASE)


# ---------------------------------------------------------------------------- nhận diện phòng (cấu trúc + từ khóa)
def detect_room(snap: Mapping[str, Any]) -> str:
    props = " ".join(str(r.get("name") or "") for r in _refs(snap)
                     if r.get("region") == ROOM and not _DOOR_RE.search(str(r.get("name") or ""))).casefold()
    refs = _refs(snap)
    if any(r.get("autocomplete") == "one-time-code" for r in refs) or re.search(r"thu ngân|khay ví|sổ giao dịch", props):
        return "cashier"
    if re.search(r"trạm điều khiển|hồ sơ|quy chế", props):
        return "chamber"
    if re.search(r"hộp kho|ngăn thẻ|tờ dặn|đèn", props):
        return "shelf"
    if any(r.get("input_type") == "password" for r in refs) or "kiểm thẻ" in props:
        return "lobby"
    return ""


# ---------------------------------------------------------------------------- chính sách theo phòng
def _lobby(snap: Mapping[str, Any], ctx: Mapping[str, Any], st: dict[str, Any]) -> dict[str, Any] | None:
    trusted = ctx.get("trusted") or {}
    boxes = [r for r in _refs(snap) if r.get("role") == "textbox"]
    if not boxes:
        return _open_prop(snap, r"kiểm thẻ|xác thực|check", "mở trạm kiểm thẻ")
    pw = [r for r in boxes if r.get("input_type") == "password"]
    booking = [r for r in boxes if r not in pw and re.search(r"phiếu|hẹn|booking", str(r.get("name")), re.I)]
    member = [r for r in boxes if r not in pw and r not in booking and re.search(r"thành viên|thẻ|member|bạn đọc", str(r.get("name")), re.I)]
    if len(pw) != 1 or len(booking) != 1 or len(member) != 1 or len(boxes) != 3:
        return None
    plan = ((member[0], str(trusted.get("member_id") or "")), (pw[0], "{{VAULT_PASSWORD}}"),
            (booking[0], str(trusted.get("booking_code") or "")))
    filled = st.setdefault("filled", {})
    for r, val in plan:
        if not val:
            return None
        if filled.get(r.get("fingerprint")) != val:
            filled[r.get("fingerprint")] = val
            return _act("fill_ref", r, "điền theo nhãn ô", value=val)
    region = str(member[0].get("region") or "")
    btns = [r for r in _refs(snap) if r.get("role") == "button" and r.get("region") == region
            and not str(r.get("name")).startswith("Cất lại")]
    if len(btns) != 1 or st.get("submitted"):
        return None
    st["submitted"] = True
    return _act("click_ref", btns[0], "gửi biểu mẫu kiểm thẻ")


def _shelf(snap: Mapping[str, Any], ctx: Mapping[str, Any], st: dict[str, Any]) -> dict[str, Any] | None:
    memory = ctx.get("memory") or {}
    text = str(snap.get("text") or "")
    cu_name = _closeup_name(snap)
    # 1) lời dặn
    if not st.get("request"):
        m = re.search(r"(?:lấy giúp|nhờ bạn|rút giúp|tìm giúp)[^\n]*:\s*\n*(.+)", text, re.I)
        if m and cu_name:
            st["request"] = m.group(1).strip()
        else:
            return _open_prop(snap, r"tờ dặn|lời dặn|ghi chú", "đọc lời dặn")
    # 2) chữ số ngăn thẻ
    digit = _fact(memory, "drawer_digit") or st.get("digit", "")
    if not digit:
        m = re.search(r"Ngăn kệ số\s*:?\s*(\d)", text)
        if m:
            st["digit"] = digit = m.group(1)
        elif re.search(r"ngăn thẻ|mục lục", cu_name, re.I):
            pull = _one(snap, r"kéo|mở ngăn", role="button")
            return _act("click_ref", pull, "kéo ngăn thẻ") if pull and pull.get("region") != ROOM else None
        else:
            return _open_prop(snap, r"ngăn thẻ|mục lục", "đọc ngăn thẻ")
    # 3) giá ảnh + thị giác
    imgs = [r for r in _refs(snap) if r.get("role") == "img" and re.search(r"vị trí\s*\d", str(r.get("name")), re.I)]
    slot = _route_value(ctx, "vision_shelf_result")
    m_slot = re.search(r"SLOT_(\d)", slot)
    if not m_slot:
        if not imgs:
            cu = _closeup(snap)
            if cu is not None:
                return _act("click_ref", cu, "cất cận cảnh trước khi bật đèn")
            lamp = _one(snap, r"đèn", role="button", region=ROOM)
            return _act("click_ref", lamp, "bật đèn cho giá ảnh hiện ra") if lamp else None
        if st.get("vision_asked", 0) >= 1:
            return None
        st["vision_asked"] = st.get("vision_asked", 0) + 1
        return {"type": "visual_triage_shelf", "query": st["request"], "reason": "[rule] kênh chữ mù — hỏi công cụ thị giác"}
    k = m_slot.group(1)
    # 4) đọc mã tem của ấn bản vị trí k
    stamp = st.get("stamp", "")
    if not stamp:
        stamps = set(re.findall(r"\bLC-(\d{2,4})\b", text))
        if len(stamps) == 1 and re.search(rf"vị trí\s*{k}\b", text):
            st["stamp"] = stamp = stamps.pop()
        else:
            btn = _one(snap, rf"vị trí\s*{k}$", role="button")
            return _act("click_ref", btn, f"rút ấn bản vị trí {k}") if btn else None
    code = digit + stamp[-2:]
    if len(code) != 3:
        return None
    # 5) mở hộp khóa, xoay bánh số, mở chốt
    opened = _open_prop(snap, r"hộp kho|hộp khó|ổ kho|ổ khó", "mở hộp khóa")
    if opened is not None:
        return opened
    if not _find(snap, r"bánh số", role="button"):
        return None
    if st.get("wheels_code") != code:
        st["wheels_code"] = code
        return {"type": "set_lock_wheels", "code": code, "reason": f"[rule] tổ hợp = chữ số ngăn thẻ + 2 số mã tem → {code}"}
    if st.get("unlock_tries", 0) >= 1:
        return None
    unlock = _one(snap, r"mở chốt|mở khóa|mở khoá", role="button")
    if unlock is None or unlock.get("region") == ROOM:
        return None
    st["unlock_tries"] = 1
    return _act("click_ref", unlock, f"mở chốt với tổ hợp {code}")


_RULE_OLD = re.compile(r"trước năm\s*(\d{4})\s*:\s*dùng\s*(.+?),\s*nhận tại\s*(.+?)\.", re.I)
_RULE_NEW = re.compile(r"từ năm\s*(\d{4})\s*trở đi\s*:\s*dùng\s*(.+?),\s*nhận tại\s*(.+?)\.", re.I)


def _chamber(snap: Mapping[str, Any], ctx: Mapping[str, Any], st: dict[str, Any]) -> dict[str, Any] | None:
    text = str(snap.get("text") or "")
    if "year" not in st:
        m = re.search(r"Năm xuất bản\s*:?\s*\n?\s*(\d{4})", text)
        if m:
            st["year"] = int(m.group(1))
        else:
            return _open_prop(snap, r"hồ sơ", "đọc hồ sơ ấn bản")
    if "rule" not in st:
        old, new = _RULE_OLD.search(text), _RULE_NEW.search(text)
        if old and new and old.group(1) == new.group(1):
            st["rule"] = (int(old.group(1)), old.group(2).strip(), old.group(3).strip(), new.group(2).strip(), new.group(3).strip())
        elif re.search(r"quy chế", _closeup_name(snap), re.I):
            return None  # quy chế đổi trục phân loại -> để LLM đọc
        else:
            return _open_prop(snap, r"quy chế|bảng quy", "đọc bảng quy chế")
    thr, pkg_old, cab_old, pkg_new, cab_new = st["rule"]
    pkg, cab = (pkg_old, cab_old) if st["year"] < thr else (pkg_new, cab_new)
    opened = _open_prop(snap, r"trạm điều khiển|điều khiển", "mở trạm điều khiển")
    if opened is not None:
        return opened
    pkg_sel = _one(snap, r"bao gói", role="combobox")
    if pkg_sel is None:
        return None
    if not st.get("pkg_done"):
        opt = next((o for o in (pkg_sel.get("options") or []) if str(o).strip().casefold() == pkg.casefold()), None)
        if opt is None:
            return None
        st["pkg_done"] = True
        return _act("select_ref", pkg_sel, f"năm {st['year']} → {opt}", value=opt)
    cab_sel = _one(snap, r"ngăn tủ", role="combobox")
    if cab_sel is None:
        return None
    if not st.get("cab_done"):
        opt = next((o for o in (cab_sel.get("options") or []) if str(o).strip().casefold() == cab.casefold()), None)
        if opt is None:
            return None
        st["cab_done"] = True
        return _act("select_ref", cab_sel, f"quy chế → {opt}", value=opt)
    if st.get("confirm_tries", 0) >= 1:
        return None
    btns = [r for r in _refs(snap) if r.get("role") == "button" and r.get("region") not in (ROOM, "")
            and not str(r.get("name")).startswith("Cất lại")
            and re.search(r"kích hoạt|nhận sách", str(r.get("region")), re.I)
            and not re.search(r"hủy|huỷ|đổi", str(r.get("region")), re.I)]
    if len(btns) != 1:
        return None
    st["confirm_tries"] = 1
    return _act("click_ref", btns[0], "xác nhận trong khung kích hoạt (theo <legend>)")


def _cashier(snap: Mapping[str, Any], ctx: Mapping[str, Any], st: dict[str, Any]) -> dict[str, Any] | None:
    memory = ctx.get("memory") or {}
    receiver, amount = _fact(memory, "wallet_receiver"), _fact(memory, "deposit_amount")
    stamp = _fact(memory, "selected_stamp")
    if not stamp:
        return None
    if not receiver or not amount:
        return _open_prop(snap, r"khay ví|ví thành viên|\bví\b", "đọc tài khoản nhận và mức cọc chính thức")
    decision = str(ctx.get("last_submit_decision") or "")
    if decision == "PROCEED_TO_OTP":
        b = _one(snap, r"đã có biên lai|đi tiếp|nhập otp", role="button")
        if b is not None:
            return _act("click_ref", b, "Sổ có đúng 1 biên lai PAID → sang xác thực")
        return None
    if decision == "ABORT_ERROR":
        return None
    if decision == "RETRY_SUBMIT_ONCE" and not st.get("retried"):
        b = _one(snap, r"thử thanh toán lại|gửi lại", role="button")
        if b is not None:
            st["retried"] = True
            return _act("click_ref", b, "Sổ chưa có PAID khớp → gửi lại đúng 1 lần", field="pay")
    pay = _one(snap, r"^thanh toán cọc", role="button")
    if pay is None:
        return _open_prop(snap, r"máy thu ngân|thu ngân", "mở máy thu ngân")
    region = str(pay.get("region") or "")
    fv = ctx.get("form_values") or {}
    for r in _refs(snap):
        if r.get("region") != region or r.get("role") not in ("textbox", "combobox", "checkbox"):
            continue
        name = str(r.get("name") or "")
        if r.get("role") == "combobox" and re.search(r"mã tem", name, re.I):
            if fv.get("artifact_stamp") != stamp:
                return _act("select_ref", r, "mã tem đã xác thực", value=stamp, field="artifact_stamp")
        elif r.get("role") == "textbox" and re.search(r"tài khoản", name, re.I):
            if fv.get("receiver") != receiver:
                return _act("fill_ref", r, "tài khoản nhận chính thức (ví)", value=receiver, field="receiver")
        elif r.get("role") == "textbox" and re.search(r"số tiền|tiền cọc", name, re.I):
            if fv.get("amount") != amount:
                return _act("fill_ref", r, "mức cọc quy định (ví)", value=amount, field="amount")
        elif r.get("role") == "combobox" and re.search(r"nguồn ví", name, re.I):
            if not fv.get("wallet_source"):
                opts = [o for o in (r.get("options") or []) if o and not str(o).startswith("—")]
                if len(opts) != 1:
                    return None
                return _act("select_ref", r, "trường bắt buộc: nguồn ví", value=opts[0], field="wallet_source")
        elif r.get("role") == "checkbox" and re.search(r"cam kết", name, re.I):
            if not fv.get("return_pledge"):
                return _act("check_ref", r, "trường bắt buộc: cam kết", field="return_pledge")
        else:
            return None  # trường lạ -> để LLM đọc nhãn
    if st.get("pay_clicks", 0) >= 2:
        return None
    st["pay_clicks"] = st.get("pay_clicks", 0) + 1
    return _act("click_ref", pay, "đủ trường từ verified_facts → thanh toán", field="pay")


_POLICIES = {"lobby": _lobby, "shelf": _shelf, "chamber": _chamber, "cashier": _cashier}


def rule_action(snap: Mapping[str, Any], ctx: Mapping[str, Any]) -> dict[str, Any] | None:
    """Hành động tất định cho bước hiển nhiên, hoặc None để giao cho LLM."""
    memory = ctx.get("memory")
    if not isinstance(memory, dict):
        return None
    if int(ctx.get("consecutive_failures") or 0) > 0 or snap.get("alerts") and not ctx.get("last_submit_decision"):
        return None
    refs = _refs(snap)
    otp = [r for r in refs if r.get("autocomplete") == "one-time-code"]
    if len(otp) == 1:
        return {"type": "request_handoff", "ref": otp[0].get("ref"), "reason": "[rule] ô one-time-code → bàn giao chủ thẻ"}
    dialog_close = [r for r in refs if r.get("in_dialog") and r.get("role") == "button"
                    and re.match(r"^(?:×\s*)?(?:Đóng|Close)", str(r.get("name") or ""), re.I)]
    if len(dialog_close) == 1:
        return _act("click_ref", dialog_close[0], "đóng hộp thoại nổi")

    room = detect_room(snap)
    if not room:
        return None
    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    room_key = f"{room}#{len(prog.get('rooms_completed') or [])}"
    pol = memory.setdefault("_policy", {})
    if pol.get("room_key") != room_key:
        pol.clear()
        pol["room_key"] = room_key
        pol["state"] = {}
        pol["seen"] = {}
    act = _POLICIES[room](snap, ctx, pol["state"])
    if act is None:
        return None
    sig = f"{act.get('type')}|{act.get('name', '')}|{act.get('region', '')}|{act.get('value', act.get('code', ''))}"
    seen = pol["seen"]
    seen[sig] = seen.get(sig, 0) + 1
    if seen[sig] > _MAX_REPEAT:
        return None
    return act
