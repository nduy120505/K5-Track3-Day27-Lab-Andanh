"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from harness.agent.policy_rules import rule_action
from harness.runtime.types import Snapshot, StepContext


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi vòng suy luận 1 bước bằng công cụ đo lường `llm_tools` (chỉ chạy ở chế độ `--live`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k AgentLoop   # $0, kiểm gọi llm_tools giả lập & trần 3 calls/bước

    Bản nền đang chạy (Naive Baseline):
      Gọi thật 1 lượt model chat ngay từ phút đầu (`compose_system_prompt` -> `call_chat` với
      `ctx["compressed_prompt"]` -> trả `resp.get("parsed")`) để toàn bộ lời gọi LLM nằm minh bạch
      trong tay đội (không giấu sau hậu trường). Mọi hành động trả về VẪN bắt buộc đi qua
      `security_gate` và `execute_action`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Mọi lời gọi AI đi qua `llm_tools["call_chat"]` hoặc `llm_tools["call_decision"]` (được ghi sổ
        `ledger.jsonl`, bị chặn cứng tối đa `3` lần gọi/bước và trần `$0,35`/lượt chạy).
      - Trả về `dict` hành động có `"type"` hợp lệ (`click_ref`, `fill_ref`, `select_ref`, `check_ref`,
        `navigate`, `visual_triage_shelf`, `set_lock_wheels`, `request_handoff`, `wait`, `done`)
        hoặc `None` (nếu muốn fallback về luồng 1-call dự phòng của runtime).

    [Lựa chọn kiến trúc · Architecture Choice]:
      Giữ nguyên 1-call gọn nhẹ tiết kiệm chi phí, thêm nhánh retry sửa JSON khi model trả lỗi cú pháp,
      kết hợp `call_decision` để phân loại nhanh, hay dựng vòng 2-call *Planner (`2.5-flash-lite`) ->
      Verifier (`3.5-flash-lite`)* cho riêng bước nhạy cảm (vẫn trong trần 3 calls/bước)?
    """
    # 6.1 — Lượt 1: gọi model theo route. Lượt 2 (chỉ khi cần): sửa JSON hỏng / hành động sai mẫu bằng
    # model rẻ, reasoning "none". Tối đa 2/3 lời gọi mỗi bước, mọi chi phí đi qua llm_tools (ghi ledger).
    # 6.0 — Bước hiển nhiên (nhãn rõ, dữ kiện đã xác thực): chính sách tất định $0, không gọi model.
    try:
        ruled = rule_action(snapshot, ctx)
    except Exception:  # noqa: BLE001 — luật lỗi thì để LLM quyết định
        ruled = None
    if ruled is not None:
        return ruled

    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    send_img = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))
    resp = llm_tools["call_chat"](
        system_prompt=sys_p,
        user_text=user_text,
        model=str(route.get("model") or ""),
        reasoning_effort=str(route.get("reasoning_effort") or "default"),
        max_output_tokens=route.get("max_output_tokens"),
        temperature=route.get("temperature"),
        send_image=send_img,
    )
    action, problem = _extract_action(resp, snapshot)
    if action is not None:
        return action

    repair_text = (
        user_text
        + "\n\n<repair>\nCâu trả lời trước không dùng được ("
        + problem
        + "). Trả lại DUY NHẤT một JSON object hợp lệ theo đúng 1 trong các mẫu hành động, "
        "dùng `ref` có trong interactive_refs hiện tại.\n</repair>"
    )
    try:
        resp2 = llm_tools["call_chat"](
            system_prompt=sys_p,
            user_text=repair_text,
            model=str(route.get("model") or ""),
            reasoning_effort="none",
            max_output_tokens=600,
            temperature=0.0,
            send_image=False,
        )
    except Exception as exc:  # noqa: BLE001
        if "Budget" in type(exc).__name__ and "StepCall" not in type(exc).__name__:
            raise  # hết ngân sách lượt chạy: để hạ tầng xử lý
        return None
    action, _problem = _extract_action(resp2, snapshot)
    return action


_VALID_TYPES = frozenset({
    "click_ref", "fill_ref", "select_ref", "check_ref", "navigate", "visual_triage_shelf",
    "set_lock_wheels", "request_handoff", "wait", "done",
})
_NEEDS_REF = frozenset({"click_ref", "fill_ref", "select_ref", "check_ref"})


def _extract_action(resp: Any, snapshot: Snapshot) -> tuple[dict[str, Any] | None, str]:
    """Lấy hành động từ `parsed`, hoặc cứu JSON nằm lẫn trong `text`; kiểm loại hành động & ref tồn tại."""
    if not isinstance(resp, Mapping):
        return None, "không có phản hồi"
    parsed = resp.get("parsed")
    if not isinstance(parsed, Mapping):
        txt = str(resp.get("text") or "")
        m = re.search(r"\{.*\}", txt, re.DOTALL)
        if m:
            try:
                parsed = json.loads(m.group(0))
            except ValueError:
                parsed = None
    if not isinstance(parsed, Mapping):
        return None, "JSON không hợp lệ"
    act = dict(parsed)
    atype = str(act.get("type") or "")
    if atype not in _VALID_TYPES:
        return None, f"type={atype!r} không thuộc danh sách hành động"
    if atype in _NEEDS_REF:
        refs = {str(r.get("ref")) for r in (snapshot.get("refs") or [])}
        if str(act.get("ref") or "") not in refs and not act.get("name"):
            return None, f"ref {act.get('ref')!r} không có trong snapshot"
    return act, ""
