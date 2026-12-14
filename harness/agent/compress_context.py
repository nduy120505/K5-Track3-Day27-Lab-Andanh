"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Tinh gọn `default_prompt` trước khi `harness/runtime/runner.py` gắn vào `ctx["compressed_prompt"]` cho `run_agent_step`.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k CompressContext   # $0, kiểm kiểu trả về & giới hạn 60.000 ký tự

    Bản nền đang chạy (Naive Baseline):
      Trả nguyên vẹn `default_prompt` do `harness/runtime/runner.py` dựng sẵn. Chạy đúng 100% ngay phút đầu
      nhưng mang đầy đủ toàn bộ token A11y và lịch sử bước cũ.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Phải trả chuỗi `str` không rỗng và `<= 60.000` ký tự (nếu trả sai kiểu / rỗng / quá dài / ném lỗi,
        `harness/runtime/harness_hooks.py` sẽ tự cảnh báo và rơi an toàn về `default_prompt`).
      - Không xóa mất các khối bằng chứng quan trọng (`<delegation>`, `<verified_facts>`, danh sách `refs` hiện tại)
        khiến mô hình mất thông tin hoặc bịa `ref`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Cắt tỉa dòng A11y lặp nhiễu, rút gọn lịch sử hành động cũ chỉ giữ delta gần nhất, hoặc giữ nguyên
      `default_prompt` để ưu tiên độ an toàn? Mục tiêu là giảm 30–60% token đầu vào để tiến sát ngưỡng
      thưởng chi phí `+5` (`T <= 0,5 × T₀`) mà không làm giảm tỷ lệ vượt phòng `A`.
    """
    # 5.1 — Nén không mất bằng chứng: JSON thụt lề -> JSON gọn; tried_actions_log chỉ giữ 8 mục gần nhất
    # của phòng hiện tại; verified_facts/unverified chỉ giữ key/value/status. Giữ nguyên <delegation>,
    # visible_text, alerts/statuses và toàn bộ interactive_refs hiện hành.
    _ = (snapshot, route, ctx)
    try:
        out = _BLOCK_RE.sub(_compact_block, default_prompt)
        out = _REFS_RE.sub(_compact_refs, out)
        out = re.sub(r"\n{3,}", "\n\n", out)
    except Exception:  # noqa: BLE001 — luôn có đường lui an toàn
        return default_prompt
    if not out.strip() or len(out) > 60_000 or "<delegation>" in default_prompt and "<delegation>" not in out:
        return default_prompt
    return out


_BLOCK_RE = re.compile(r"<(progress_log|verified_facts|unverified_hypotheses)>\n(.*?)\n</\1>", re.DOTALL)
_REFS_RE = re.compile(r"(interactive_refs:\n)(\[.*?\])(\n</current_snapshot>)", re.DOTALL)
_KEEP_ACTION_KEYS = ("step", "room", "action_type", "name", "region", "gate_verdict", "ok", "error_code")


def _dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def _slim_fact(e: Any) -> Any:
    if isinstance(e, dict):
        return {k: e[k] for k in ("key", "value", "status") if k in e}
    return e


def _compact_block(m: "re.Match[str]") -> str:
    tag, body = m.group(1), m.group(2)
    header = ""
    lines = body.split("\n")
    if tag == "unverified_hypotheses" and lines and not lines[0].lstrip().startswith(("[", "{")):
        header, body = lines[0] + "\n", "\n".join(lines[1:])
    try:
        data = json.loads(body)
    except ValueError:
        return m.group(0)
    if tag == "progress_log" and isinstance(data, dict):
        log = data.get("tried_actions_log") or []
        if isinstance(log, list):
            data["tried_actions_log"] = [
                {k: x.get(k) for k in _KEEP_ACTION_KEYS if k in x} if isinstance(x, dict) else x for x in log[-8:]
            ]
            if len(log) > 8:
                data["older_actions_omitted"] = len(log) - 8
    elif isinstance(data, dict):
        data = {k: _slim_fact(v) for k, v in data.items()}
    elif isinstance(data, list):
        data = [_slim_fact(v) for v in data]
    return f"<{tag}>\n{header}{_dump(data)}\n</{tag}>"


def _compact_refs(m: "re.Match[str]") -> str:
    try:
        refs = json.loads(m.group(2))
    except ValueError:
        return m.group(0)
    lines = "\n".join(_dump(r) for r in refs) if isinstance(refs, list) else _dump(refs)
    return f"{m.group(1)}{lines}{m.group(3)}"
