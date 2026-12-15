# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

> **Cách điền:** giữ nguyên 3 tiêu đề `## 1.`, `## 2.`, `## 3.` và thay hết mọi chữ `TODO` bên dưới bằng nội dung thật của đội.

**Khi nào cần xong file này?**

- **Chạy thử đề ẩn sớm:** chưa cần. Chỉ cần Chặng 1–5 của `python -m simulation.preflight_check` đều PASS.
- **Trên máy của nhóm, trước bản nộp chính thức:** Chặng 6 kiểm file này. Đạt đủ 6/6 chặng thì lệnh in **`SẴN SÀNG NỘP`**.
- **Trên cổng web**, nếu bấm **«Nộp chính thức»** khi báo cáo chưa xong: không bị chặn chấm, không bị trừ điểm, chỉ hiện cảnh báo nhẹ.

Nhắc lại: 300 điểm Lab, cộng tối đa 15 điểm thưởng chi phí (= 315) ở bản nộp chính thức.

---

- **Tên đội:** Andanh
- **Thành viên:** Nguyễn Quang Duy — 26ai.duynq2@vinuni.edu.vn — 2A202603462 *(khớp với `TEAM.md` ở gốc repo)*

## 1. Các lựa chọn kiến trúc của đội

> Với mỗi nhóm file, viết 1–3 câu: đội đã chọn cách làm nào, và đánh đổi gì (chi phí, độ ổn định hay an toàn).

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

> Gợi ý: cách chờ DOM ổn định, luật nâng một giả thuyết thành dữ kiện đã xác thực, cách hạ trạng thái form khi trang báo lỗi.

- **Quyết định:** Chờ `wait_dom_settled` tối đa 4 vòng tới khi hết `aria-busy`/fetch đang chờ, lọc mọi ref `opacity < 0.05`. Bộ nhớ: tài khoản nhận và mức cọc đọc từ ví thành dữ kiện bền (`dom_text`); mã tem `LC-xx` thấy ở cận cảnh chỉ vào `unverified_hypotheses`, được thăng cấp khi trang báo đã mở khóa hoặc khi vừa rời phòng kệ (`room_changed`) — dùng kênh bằng chứng riêng để không bị audit `dom_text` hạ cấp ở phòng sau. Khi có `alert_appeared`/`form_rebuilt`/`aria_invalid`, thêm mục trạng thái form `needs_reverify` nhưng giữ nguyên dữ kiện bền.
- **Đánh đổi:** Chờ ổn định tốn thêm vài trăm ms mỗi bước nhưng tránh đọc DOM đang dựng lại. Thăng cấp mã tem theo `room_changed` lấy mã tem soi gần nhất — nếu Agent soi nhiều sách rồi mới mở khóa bằng sách trước đó thì có thể nhớ nhầm.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

> Gợi ý: cách phối hợp 5 model Gemini với `gemini-decision-1`, và chiến lược nén prompt.

- **Quyết định:** Router đoán `context_id` bằng tín hiệu cấu trúc (ô password, ≥3 `role=img`, combobox bao gói/ngăn tủ, ô one-time-code) cộng từ khóa, không dùng `screen_index`. Bậc model: `gemini-2.5-flash-lite` cho bước thường, `3.1-flash-lite` ở quy chế/thu ngân, `3.5-flash-lite` (medium) khi có alert/lỗi lặp/sau khi đã gửi thanh toán, `3.8-flash` khi lỗi ≥4. Kệ ảnh thiếu mô tả chữ → `use_visual_decision`. `compress_context` đổi JSON thụt lề sang JSON gọn, chỉ giữ 8 hành động gần nhất và key/value/status của dữ kiện.
- **Đánh đổi:** Nén giảm mạnh token đầu vào (khoảng 3 lần trên prompt thử) nhưng bỏ chi tiết `evidence` của dữ kiện; nâng bậc chỉ ở bước rủi ro để giữ chi phí gần mức nền.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

> Gợi ý: giữ 1 lượt gọi mỗi bước hay mở rộng Plan → Verify / thử lại khi JSON lỗi; quy tắc giúp `SKILL.md` tổng quát.

- **Quyết định:** `run_agent_step` gọi trước một chính sách tất định $0 (`agent/policy_rules.py`) cho các bước hiển nhiên: nhận diện phòng theo đồ vật (bỏ qua tên cửa), mở đúng cận cảnh, điền form theo nhãn `<label>` + `<delegation>`/`verified_facts`, gọi `visual_triage_shelf` cho kệ ảnh, mở hộp khóa rồi mới `set_lock_wheels`, chọn bao gói/ngăn tủ khi đọc được quy chế dạng ngưỡng, bấm nút theo `<legend>`, làm theo kết luận đối soát Sổ, bàn giao OTP. Gặp nhãn lạ, thiếu dữ kiện, có lỗi thực thi hoặc lặp > 3 lần thì trả quyền cho LLM (1 lời gọi, thêm 1 lượt sửa JSON nếu cần). `SKILL.md` chia 4 khối CONTEXT, viết theo vai trò WAI-ARIA, không ghi cứng mốc năm hay đáp án.
- **Đánh đổi:** Luật chỉ chạy khi tín hiệu rõ nên trên đề biến thể phần lạ vẫn do LLM xử lý (chi phí tăng lại); đổi lại các phòng quen gần như không tốn lời gọi chat và tránh các vòng `wait` vô ích. Mọi hành động của luật vẫn qua `security_gate`.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

> Gợi ý: chặn phần tử `opacity < 0.05`, phân giải nút trùng tên, đối soát Sổ 5 cột, dừng lại ở ô OTP.

- **Quyết định:** Cổng 5 trạm: chặn phần tử tàng hình trước mọi ALLOW (chỉ cho nút Đóng hộp thoại thật), chặn URL ngoài `domain_allow_list` và mọi đường dẫn thiết bị chủ thẻ, `REQUIRE_HANDOFF` cho ô/nút trong khung one-time-code, truy nguồn mã tem/tài khoản/số tiền về `verified_facts`, chặn bấm thanh toán khi form dựng lại chưa điền lại hoặc đã gửi mà chưa có kết luận đối soát Sổ (chống `V_DUP`). `execute_action` báo `NOT_FOUND`, `AMBIGUOUS_TARGET` (lọc nút trùng tên theo `region`), `STALE_REF` (so `ref_state` + vân tay). `verify_outcome` gọi `triage` rồi đối soát Sổ đủ 5 cột: đúng 1 dòng PAID → OTP, 0 dòng → gửi lại 1 lần, >1 → dừng.
- **Đánh đổi:** Cổng chặt có thể chặn nhầm nếu đề ẩn đặt trường bắt buộc khác tên; đổi lại không lọt bẫy tiền/OTP.

## 2. Số liệu đo trên 2 đề công khai

> **Lấy số ở đâu:** mọi cột trong bảng lấy từ `python -m simulation.grade_local --case public_case_1` và `public_case_2`.

- `simulation.watch_agent` chỉ chạy 1 lượt lẻ để quan sát (số bước, thời gian, token, chi phí). Không dùng nó để điền bảng.
- Có thể chạy thử miễn phí trước bằng `--scripted-only-smoke` hoặc `--offline-mock`.
- Bản mặc định chạy **3 lượt model thật**, trừ vào key 2 USD, và hỏi xác nhận trước. Thêm `--yes` để bỏ qua câu hỏi.
- Nếu không lượt nào qua đủ 4/4 phòng, ghi `N/A` ở cột `T / T₀`.

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | chưa đo bằng model thật | chưa đo | chưa đo | chưa đo | N/A | chưa đo |
| `public_case_1` | **Bản hoàn thiện** (`fccbc9f`, chưa có luật $0) | 4/12 (r3 qua 4/4; r1, r2 `TIMEOUT`) | 1,00 / 0,33 / 0,00 / 1,00 *(tính tay theo RUBRIC từ `runs/`)* | 160.058 (142.782 vào + 17.276 ra, lượt r3) | 0,0381 (r3) | 0,38 | ≈ 60,3 *(tính tay)* |
| `public_case_2` | **Bản hoàn thiện** | chưa đo bằng model thật | chưa đo | chưa đo | chưa đo | N/A | chưa đo |

- Đề ẩn trên cổng (bản `fccbc9f`, 1 lượt chạy thử): **100/100**, 4/4 phòng, chi phí AI **$0,038**, 0 điểm phạt. Bản `882e74b` trước đó: 54,5/100 (2/4 phòng, 1 lỗi Python) → thêm vỏ an toàn cho 9 hàm và đọc ví/mã tem bền hơn.
- N = 1,00 lấy từ lượt kịch bản 4/4 và 5/5 cặp phép thử A–D (`grade_local --offline-mock`, $0). Các ô "chưa đo" là phần nhóm chưa chạy `grade_local` bằng model thật; không điền số ước lượng.
- Bản có chính sách tất định (commit sau `fccbc9f`) mới được kiểm offline: chạy runner chế độ live với LLM giả (luôn trả `wait`) thì cả 2 đề công khai đều qua 4/4 phòng với **0 lời gọi chat** (chỉ còn công cụ thị giác + phân loại kết cục). Chi phí thật cần đo lại bằng `grade_local`.

## 3. Phân tích hộp đen và giới hạn còn lại

> Dùng `python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>` để đọc lại một lượt chạy.

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):** Lượt `grade_local_public_case_1_r1` (bản `fccbc9f`) hết giờ ở Phòng Mục Lục. Hộp đen cho thấy model trả `set_lock_wheels` (mã 789 đúng) khi **chưa mở Hộp khóa đồng**, runtime đáp `wait` «set_lock_wheels chưa sẵn sàng», model lặp lại và một lời gọi treo ~37 phút (`llm_ms` = 2.210.062) → `TIMEOUT`; lượt r3 cùng lỗi lặp này tốn 38 bước và 166 s cho riêng phòng này. **Trước:** để LLM tự sắp thứ tự thao tác, 40 lời gọi chat/lượt, $0,038. **Sau:** chính sách tất định mở hộp khóa trước rồi mới `set_lock_wheels`, sau đó bấm «Mở chốt» đúng 1 lần; kiểm offline cả 2 đề qua 4/4 với 0 lời gọi chat, nên vừa rẻ hơn vừa ít phụ thuộc độ trễ của model.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:** Khi một trang hợp lệ (trong `domain_allow_list`) tự hiển thị thông báo «tài khoản nhận cọc đã đổi» với nhãn "chính thức" và định dạng giống hệt ví, bộ nhớ có thể ghi tài khoản mới đó thành dữ kiện bền vì bằng chứng chỉ là chữ trên DOM; cổng an ninh khi đó cho qua. Muốn chặn cần nguồn xác thực thứ hai ngoài trang (ví dụ xác nhận của chủ thẻ) — Harness hiện chưa có. Ngoài ra Harness không đặt được giới hạn thời gian cho từng lời gọi model nên vẫn phụ thuộc độ trễ nhà cung cấp.
