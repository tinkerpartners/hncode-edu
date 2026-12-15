# Chuẩn hoá tự vận hành: tự chạy, tự sửa theo góp ý, tự rút kinh nghiệm

Ngày: 02/12/2026. Nhánh: `codex/mrtee-hncode-standardization-v4`, dựa trên `main` tại `a6a2821`. Không có migration mới. Mọi cờ mới **mặc định tắt**: deploy code không làm thay đổi bài nào.

## 1. Hiện trạng trước thay đổi (production ngày 02/12/2026)

- 55 bài đã chạy guided (lượt cuối 21/11), 267 đề xuất: 196 chờ duyệt, 67 cần làm rõ, 4 thiếu nguồn, **0 đã áp dụng**.
- Luồng chỉ chạy khi có người nhập mã bài (tối đa 25 bài/lần) hoặc chạy CLI. Không có lịch tự lấy bài tiếp theo.
- "Yêu cầu làm lại" chỉ đổi trạng thái; góp ý của người duyệt không bao giờ đến model.
- Không có số liệu tổng hợp nào cho biết model/bước nào hiệu quả, Sol có đáng tiền không, nhóm nào đã đủ tin cậy để mở policy.
- Hai lỗi hiển thị: đề đã chứng minh bảo toàn (`STRICT_OK`) vẫn bị ghi "chưa chứng minh được bảo toàn"; danh sách "Bài để riêng gần đây" hiện lý do rỗng `()`.

## 2. Thay đổi

### 2.1 Nhãn phân luồng trung thực (`routing.py`)

Khi chưa có policy nào xét một đề xuất (tự áp dụng đang tắt hoặc ngoài phạm vi), lý do mới là `policy_not_evaluated`, thuộc danh sách **"Chờ policy hoặc đến lượt xử lý"**. Lý do cụ thể theo nhóm chỉ còn dùng khi chính bằng chứng ghi nhận vướng mắc:

| Nhóm | Vướng mắc được ghi nhận |
|---|---|
| Đề | `deferred_reason`, validation khác `STRICT_OK`, còn cảnh báo hoặc đoạn chưa xác minh |
| Hướng dẫn | lỗi chất lượng, chưa AC đủ test trên đúng phiên bản hiện tại |
| Tag | tag chưa ánh xạ, không có tag nào |
| Độ khó | `insufficient_evidence`, ngoài khoảng hợp lệ |
| Mọi nhóm | trạng thái không còn áp dụng được (cần làm rõ, thiếu nguồn, lỗi…), `needs_clarification` |

Đã có kết quả xét policy thì vẫn dùng điều kiện thực sự trượt như trước. Danh sách bài để riêng hiện "Phần cần xem: Đề, Tag…" thay cho `()`.

### 2.2 Tự sửa theo góp ý người duyệt

- Khi bấm **Yêu cầu làm lại** có ghi chú trên Hướng dẫn/Tag/Độ khó, ghi chú được đưa vào lượt chạy kế tiếp dưới mục `REVIEWER FEEDBACK`, kể cả ở các lượt sửa sau khi chấm sai. Prompt yêu cầu không làm trái đề và quy tắc chấm.
- Chỉ ghi chú trên Hướng dẫn/Tag/Độ khó được dùng. Mỗi ghi chú được **tiếp nhận một lần**: khi một lượt chạy được xếp cho nó (đánh dấu `feedback_run`), nó không kích hoạt thêm lượt nào, dù lượt đó kết thúc thế nào. Bài đang có lượt chạy thì ghi chú được giữ cho lượt kế tiếp: bản nháp do chính lượt đang chạy đó viết ra (lượt chưa thấy ghi chú) không làm ghi chú hết hiệu lực, trừ khi bản đó đã được duyệt/áp dụng. Ghi chú trên Đề/Cấu hình, hoặc yêu cầu làm lại không kèm ghi chú, được báo rõ là không gửi cho model.
- `STANDARDIZATION_REWORK_AUTORUN = True`: bấm Yêu cầu làm lại sẽ tự tạo **một** lượt chạy mới (giữ nguyên tùy chọn Sol và trần ngân sách của lượt cũ; không đụng đề/cấu hình). Bấm lại khi lượt đang chạy không tạo lượt trùng. Cùng công tắc này quyết định autopilot có nhận các góp ý còn chờ hay không: **tắt** (mặc định) thì không lượt nào được tạo chỉ vì góp ý, kể cả khi autopilot bật; một lượt chạy vì lý do khác (dữ liệu đổi, thử lại, chạy tay) vẫn mang góp ý đang chờ tới model.
- Bản nháp mới vẫn đi qua chấm thật và mọi cửa kiểm tra như cũ.

### 2.3 Tự chạy theo lịch (`autopilot.py`)

Beat 5 phút gọi `autopilot_tick`. Mỗi lượt xếp tối đa `per_tick` bài, không vượt `max_active` lượt đang chạy, dừng khi chạm bất kỳ trần ngân sách nào hoặc có reservation vượt trần. Thứ tự ưu tiên:

1. `rework`: bài có góp ý làm lại chưa được trả lời.
2. `changed`: bài đang để riêng nhưng đề/test/giới hạn **đã thay đổi** từ lúc để riêng (giáo viên đã bổ sung). Bài không đổi dữ liệu thì không bao giờ chạy lại.
3. `retry`: lỗi máy chấm/dịch vụ, sau thời gian chờ `retry_after_seconds`.
4. `new`: bài chưa từng chạy guided, ID tăng dần trong phạm vi.

Mỗi bài tối đa `max_retries_per_day` lượt/ngày cho nhóm 1–3, chặn vòng lặp. Danh sách bài để riêng được quét xoay vòng bằng con trỏ (`recheck_parked` bài mỗi lượt), nên sửa ở bài nào cũng được nhận ra. Việc quét tính vào thời hạn của lượt tick, và trước hết so revision của tệp test (kích thước, thời gian, inode; không đọc nội dung) cùng cấu hình chấm với lần quét trước: không đổi thì không băm lại bộ test.

Lượt chạm trần ngân sách (của lượt, của bài, của ngày, tổng) **kết thúc** (FAILED, lý do `budget:<phạm vi>`), không nằm ở trạng thái tạm dừng chiếm slot autopilot: trần ngày được thử lại sau thời gian chờ (`RETRY_INFRA`), các trần khác hiện trên trang theo dõi để người quản trị nâng trần hoặc chạy tay. Lượt tạm dừng do mã cũ để lại được vòng quét nền đóng cùng cách. Bài có phân luồng READY từ kiểm tra cũ nhưng chưa từng chạy guided vẫn được coi là bài mới. Autopilot **chỉ tạo bản nháp và chấm**; ghi vào bài vẫn cần `STANDARDIZATION_GUIDED_AUTO_APPLY = True` cộng policy đã bật và có phạm vi.

```python
STANDARDIZATION_AUTOPILOT = {
    "enabled": True,
    "actor": "MrTee",            # cần quyền review_standardization và xem nguồn
    "from_id": 1, "through_id": 2000,   # 0 = không giới hạn trên
    "per_tick": 5, "max_active": 3,
    "budget_per_problem": "0.10",
    "allow_sol": "auto",         # True / False / "auto" theo số liệu thực tế
    "include_public": True,
    "retry_after_seconds": 3600, "max_retries_per_day": 3,
}
```

```sh
python manage.py standardize_autopilot status
python manage.py standardize_autopilot tick              # chỉ liệt kê, không ghi
python manage.py standardize_autopilot tick --execute    # xếp thật (cần enabled hoặc --force)
```

### 2.4 Rút kinh nghiệm từ kết quả đo được (`lessons.py`)

Chỉ đọc dữ liệu bền: lượt chạy, đề xuất, kết quả chấm, quyết định của người duyệt, mẫu hậu kiểm, sổ chi phí. Không dùng độ tự tin của model.

- **Phễu lời giải**: đạt ngay, dùng code tác giả, cứu bởi lượt sửa, cứu bởi Sol, chưa đạt; tỷ lệ đạt theo bước/model; lỗi chấm thường gặp; chi phí theo model và chi phí cho mỗi lời giải đạt.
- **Người duyệt**: tỷ lệ chấp nhận theo nhóm, góp ý làm lại/từ chối gần đây.
- **Khuyến nghị** có nêu căn cứ: Sol hiệu quả thấp; nhóm đủ điều kiện mở policy (≥30 lượt duyệt, ≥90% chấp nhận); nhóm cần sửa prompt (<60% chấp nhận); máy chấm lỗi nhiều; số bài thiếu nguồn; hậu kiểm phát hiện sai.
- **Tự điều chỉnh có giới hạn**: với `allow_sol: "auto"`, khi Sol đã thử ≥10 lượt trong 30 ngày mà cứu <10%, autopilot tạm không gọi Sol. Tick chỉ đọc báo cáo đã lưu cache; khi cache trống, tick xếp lệnh làm mới (một lần) và tạm tắt Sol cho tới khi có báo cáo. Đây là điều chỉnh duy nhất được tự động hoá vì nó chỉ giảm chi phí, không nới cửa kiểm tra.
- **Không tự sửa prompt**: prompt đổi phải tăng `PROMPT_VERSION` để hiệu chuẩn, chống trùng và policy còn ý nghĩa. Báo cáo chỉ ra chỗ cần sửa; người quyết định phiên bản mới.

Xem trên trang `/internal/standardization/` (mục "Tự vận hành và kinh nghiệm rút ra", cache 10 phút) hoặc:

```sh
python manage.py standardize_lessons --days 30
```

### 2.5 Để riêng đề không đọc được và giữ nguyên phần giáo viên đã làm

**Đề cần nguồn** (không gọi AI, không tạo lượt chạy khi qua autopilot, vào danh sách "Đề bài, PDF/ảnh…"):

| Lý do | Khi nào |
|---|---|
| `statement_missing` | Đề trống, chỉ tiêu đề (kể cả tiêu đề kẹp giữa các đường kẻ `---`, xuống dòng `

`), chỉ có ví dụ |
| `pdf_statement_only` | Đề chỉ nằm trong PDF dạng chữ. Đặt `STANDARDIZATION_PDF_TEXT_SOURCE = True` để cho AI đọc chữ trích từ PDF |
| `ocr_uncertain`, `unreadable` | PDF scan, PDF lỗi |
| `statement_needs_image` | Đề nằm trong ảnh; hoặc có ảnh mà phần chữ < 300 ký tự hay câu chữ trỏ tới hình ("như hình", "xem hình 2", "hình vẽ bên", "figure 1"…; không tính "trong hình chữ nhật") |
| `statement_unreadable` | Chữ lỗi mã hoá (≥5 cụm kiểu `Ã£`, `á»`, `�`) |

Lý do cụ thể được xếp trước "thiếu đề" để người xử lý biết cần làm gì. Bài để riêng tự được xét lại khi đề/test đổi.

**Phần giáo viên đã làm** (`existing.py`, `STANDARDIZATION_KEEP_HUMAN_WORK = True` mặc định):

- Hướng dẫn: có mục thuật toán và độ phức tạp, kèm code, chấp nhận tiêu đề đánh số kiểu "3. Thuật toán", "4. Độ phức tạp", "5. Code mẫu". Bộ nhận diện cũ đòi đúng tên mục và mục "Tính đúng" nên không nhận ra hướng dẫn giáo viên viết.
- Tag: có tag thật (không phải `chuaphanloai`).
- Độ khó: 800–3500, bội của 100.
- Giá trị do chính tự động hoá ghi (khớp đề xuất đã áp dụng) không tính là của người.

Đủ cả ba → không gọi AI (lý do `human_standardized`), dashboard hiện các phần này "Đã được giáo viên chuẩn hoá". Nếu giáo viên làm sau khi AI đã có bản nháp Hướng dẫn/Độ khó còn mở, bản nháp đó không bị ẩn: phần này hiện "Giáo viên đã làm; bản nháp AI còn mở" (`human_work_open_draft`) để người duyệt áp dụng hoặc bỏ. Thiếu một phần → vẫn tạo bản nháp, nhưng policy **không được ghi đè** hướng dẫn hay độ khó của giáo viên; tag vẫn chỉ bổ sung như thiết kế cũ. Người duyệt vẫn có thể áp dụng tay.

**Khảo sát trước khi chạy** (chỉ đọc, không ghi, không gọi AI):

```sh
# Trên máy production đang phục vụ: chỉ kiểm tra đề, không đọc dữ liệu test
python manage.py standardize_autopilot survey --no-storage --limit 25000 --rows /tmp/survey.jsonl
# Bản đầy đủ (đọc init.yml/ZIP): chạy trên bản sao hoặc ngoài giờ
python manage.py standardize_autopilot survey --limit 25000 --rows /tmp/survey-full.jsonl
```

Trên 255 bài QA: 119 để riêng (68 thiếu bộ test, 16 thiếu đề, 11 chỉ PDF, 7 mâu thuẫn hợp đồng chấm, 6 đề ảnh, 6 cần luồng chuyên biệt, 3 PDF scan, 2 PDF lỗi), 136 cần AI. Đối chiếu lịch sử: 9 bài đề chỉ ở PDF và 1 bài có hình từng được AI giải AC; với mặc định mới chúng được để riêng.

### 2.6 Hướng dẫn theo mẫu của chủ dự án (Hướng dẫn: `std_prompts_v7`)

Luồng guided dùng mẫu 4 phần: **1. Tóm tắt đề bài** (toán học hoá + bảng subtask), **2. Đánh giá độ khó** (nhận xét kỹ thuật quyết định độ khó; con số chỉ in khi là độ khó giáo viên đã đặt), **3. Phân tích thuật toán** (nhận xét, từng subtask từ đơn giản đến đầy đủ, rồi lời giải đầy đủ có Thuật toán / Tính đúng / Độ phức tạp / Trường hợp biên), **4. Mã nguồn C++** (code subtask đã chấm đạt, rồi code đầy đủ). Bước `draft_solution_v1` cũ giữ prompt cũ.

Điều chỉnh so với mẫu gốc, có lý do:

| Mẫu gốc | Cách làm | Lý do |
|---|---|---|
| Dựa vào code AC của admin / tài khoản khác | Code tác giả (`Solution Codes`), rồi, nếu bật `STANDARDIZATION_STAFF_SUBMISSION_REFERENCES` (mặc định tắt), bài nộp AC đủ điểm của tác giả/curator/admin mà actor xem được; **không** dùng bài của học sinh | Code tham chiếu được gắn nguyên văn vào hướng dẫn; bài học sinh không viết để chia sẻ. Mọi tham chiếu đều được chấm lại trên bộ test hiện hành, nhãn AC cũ không đủ |
| Code cho **từng** subtask | Chỉ viết khi thuật toán khác subtask trước và khác lời giải đầy đủ; subtask cuối dùng code đầy đủ | Tránh nhân đôi token và code trùng lặp |
| (không có) | Mỗi code subtask được **chấm thật** sau khi code đầy đủ đạt (tác vụ riêng, thời hạn `STANDARDIZATION_SUBTASK_JUDGE_TIMEOUT` = 600 s). Nhóm test khớp 1–1 với subtask: phải qua trọn nhóm của subtask đó; không khớp: phải đạt tổng % của subtask đó cộng các subtask nó bao hàm (model khai `includes`; subtask lồng nhau bao hàm các subtask nhỏ hơn, subtask độc lập như "mọi $a_i$ bằng nhau" chỉ cần % của chính nó). CE / lỗi máy chấm không tính. Bản nháp không bao giờ chứa code subtask chưa chấm | Không đăng code chưa kiểm chứng cho học sinh |
| (không có mục tính đúng) | Thêm "Tính đúng" ngắn | Là căn cứ người duyệt và phản biện độc lập dùng; AC chỉ chứng minh code |
| Bảng subtask | Chép nguyên ràng buộc và % từ đề; không có subtask thì không bịa | Đề không có subtask: trình bày ngây thơ → tối ưu trong phần thuật toán |
| Độ khó | Giữ nhận xét về độ khó; không in con số ước lượng của AI (con số đi vào bản nháp Độ khó). Bài có độ khó giáo viên đặt thì in con số đó | Người duyệt có thể giữ độ khó khác; in con số AI sẽ mâu thuẫn với trang bài (quyết định của chủ dự án, review lần 7) |
| Tối ưu I/O | Giữ, cộng thêm hợp đồng I/O từ máy chấm (tên tệp chính xác) | Bài nhập xuất tệp |

Bước chấm được móc vào `record_candidate`, nên chạy cho mọi đường kiểm chứng (trong lượt, nút "Kiểm chứng", kết quả về muộn, policy), mỗi hướng dẫn một lần. Mỗi tác vụ Celery chấm tối đa `STANDARDIZATION_SUBTASK_PROGRAMS_PER_TASK` (mặc định 1) code rồi xếp tác vụ tiếp theo, nên một hướng dẫn giữ worker dùng chung tối đa khoảng một thời hạn chấm. **Duyệt** và **xác nhận nội dung** một hướng dẫn có code subtask đều chờ chấm xong; khi đó danh sách code subtask đang hiện được chốt lại, nên kết quả về sau (thử lại sau khi bỏ cuộc, chấm lại) chỉ có thể bớt code khỏi bản đăng, không thêm code chưa ai duyệt, và chứng nhận không bị mất hiệu lực vì kết quả về muộn. Policy chờ có kết quả chấm; tắt `STANDARDIZATION_VERIFY_SUBTASK_CODE` thì code subtask bị bỏ khỏi hướng dẫn và policy không phải chờ. Hướng dẫn không in tag, cũng không in con số độ khó AI ước lượng; khi Points của bài là độ khó giáo viên đặt, hướng dẫn ghi "độ khó hiện tại của bài". Phiên bản prompt tính **theo nhóm**: chỉ bản nháp **Hướng dẫn** của luồng guided mang `std_prompts_v7` (v6 thêm mẫu 4 phần, v7 thêm `is_full`/`includes`); Đề, Tag, Độ khó, Cấu hình và các bước cũ giữ `std_prompts_v5` như `main`, nên policy hiện có của các nhóm đó không bị ảnh hưởng và hiệu chuẩn không bị đếm lại. Policy có nhóm Hướng dẫn cần thêm `std_prompts_v7` vào `prompt_versions_json`; nếu thiếu, trang theo dõi và `standardize_autopilot status` hiện cảnh báo (không còn tắt ngầm).

Chạy thật trên `qa50_pfsqpairs` (Luna, 0,002 USD): bản nháp đúng 4 phần, bảng subtask 30%/70%, độ khó 1300 (1200–1400); code đầy đủ AC 50/50; code subtask 1 (duyệt cặp) đạt 15/50 = 30% (TLE phần lớn) nên được giữ.

## 3. Lộ trình bật trên production (mỗi bước cần quyết định của quản trị)

1. Deploy, khởi động lại web/worker/beat. Không đổi hành vi. Policy đang bật có nhóm Hướng dẫn: thêm `std_prompts_v7` vào `prompt_versions_json` (xem cảnh báo trên trang theo dõi).
2. Duyệt tay các bản nháp hiện có trên dashboard; dùng "Yêu cầu làm lại" có ghi chú cho bản chưa đạt. Bật `STANDARDIZATION_REWORK_AUTORUN` nếu muốn hệ thống tự làm lại.
3. Bật autopilot với phạm vi ID nhỏ (ví dụ 200 bài), `per_tick` 3–5, ngân sách ngày thấp. Theo dõi mục kinh nghiệm.
4. Khi khuyến nghị `policy_candidate` xuất hiện cho một nhóm, tạo policy có phạm vi, cap và hậu kiểm theo [STANDARDIZATION_PRODUCTION_WORKFLOW.md](STANDARDIZATION_PRODUCTION_WORKFLOW.md), rồi mới bật `STANDARDIZATION_GUIDED_AUTO_APPLY`.
5. Mở rộng phạm vi ID theo số liệu; policy tự dừng khi hậu kiểm vượt ngưỡng sai.

Phần không thể tự động: bài thiếu đề/PDF scan/ảnh, mâu thuẫn hợp đồng chấm, bài tương tác/hàm/output-only. Chúng nằm ở danh sách "Đề bài…" và "Bộ test…" chờ người bổ sung dữ liệu; autopilot tự chạy lại ngay khi dữ liệu đổi.

### Hàng đợi riêng

Một lượt guided giữ một slot worker trong suốt lời gọi model (tới `STANDARDIZATION_LLM_TIMEOUT` = 300 s) và thời gian chờ chấm (tới `STANDARDIZATION_JUDGE_TIMEOUT` = 90 s). Trước đây chỉ rescore đi theo `STANDARDIZATION_CELERY_QUEUE`; mọi tác vụ guided vào hàng đợi mặc định dùng chung với site. Nay khi đặt setting này, **mọi** task `judge.tasks.standardization.*` được định tuyến sang hàng đợi đó (gộp với `CELERY_TASK_ROUTES` sẵn có). Không đặt thì hành vi giữ nguyên.

```python
STANDARDIZATION_CELERY_QUEUE = "standardization"
STANDARDIZATION_JUDGE_ID = <id judge dành riêng>   # không chiếm judge của học sinh
```

```sh
celery -A dmoj_celery worker -Q standardization --concurrency=3 -n std@%h
```

`max_active` của autopilot nên bằng `--concurrency` của worker này.

### Checklist trước khi chạy hàng loạt chính thức

| # | Điều kiện | Ai quyết định |
|---|---|---|
| 1 | Nhánh này được review, merge, deploy; web/worker/beat khởi động lại | dev lead |
| 2 | Worker riêng `-Q standardization` đang chạy; `STANDARDIZATION_CELERY_QUEUE` đã đặt | vận hành |
| 3 | Judge dành riêng (`STANDARDIZATION_JUDGE_ID`) hoặc chỉ chạy giờ thấp điểm | vận hành |
| 4 | `OPENROUTER_API_KEY` trên web + worker; `standardize_llm_probe --provider openrouter` đạt | vận hành |
| 5 | Trần ngân sách ngày/tổng; nếu chạy nhiều worker: `STANDARDIZATION_RESERVATIONS_ENABLED` + `REQUEST_USD_CEILINGS` | chủ dự án |
| 6 | `standardize_autopilot survey` trên production (chỉ đọc); chọn `STANDARDIZATION_PDF_TEXT_SOURCE`; rồi lô thí điểm 200–500 bài qua autopilot | chủ dự án |
| 7 | Duyệt tay ≥30 đề xuất mỗi nhóm để hiệu chuẩn; tạo policy có phạm vi; bật `GUIDED_AUTO_APPLY` | chủ dự án |
| 8 | Trước đợt Points: thông báo người dùng, chụp bảng xếp hạng (`standardize_points_wave`) | chủ dự án |
| 9 | Sau đợt cấu hình làm Solution riêng tư: `recompute_contributions`; theo dõi hàng rescore | vận hành |

Ước lượng từ dữ liệu QA (lời gọi guided Luna trung bình ~3,8k token vào / 2,4k token ra, 0,0017 USD; Sol phản biện 0,012 USD; ~0,011 USD cho mỗi lời giải đạt kể cả lượt sửa): bản nháp cho ~20.000 bài khoảng 100–250 USD; bật phản biện độc lập cho mọi bài cộng thêm tới ~250 USD. Số liệu QA thiên về ca khó nên chỉ là cận trên thô; lô thí điểm production sẽ cho số chính xác.

## 4. Chạy thử với AI và máy chấm thật (local QA, 02/12/2026)

Chỉ trên cụm QA local (`hncode_openrouter_pilot`, judge `qa-standardization-judge`), không chạm production. Tác vụ chạy trong tiến trình (broker `memory://`), không đẩy việc sang worker dùng chung. Trần thử: 0,05 USD/bài, 0,15 USD/ngày.

| Bước | Kết quả |
|---|---|
| Đánh dấu "Yêu cầu làm lại" trên lời giải `qa50_sobenhat` với ghi chú cụ thể | `review_feedback` nhận ghi chú |
| `autopilot.tick()` dry-run rồi chạy thật | Chọn đúng bài, lý do `rework`, tạo lượt #233 |
| Prompt gửi Luna | Có mục `REVIEWER FEEDBACK` chứa ghi chú |
| Bản hướng dẫn mới | Có mục "Tính đúng" và nêu dùng `long long` đúng như ghi chú |
| Chấm code mới trên judge QA | AC, 1.0/1.0 điểm (`current_tests_passed`) |
| Sau lượt chạy | Ghi chú tự hết hiệu lực, không gửi lại |
| Chi phí | 0,000944 USD |

Lưu ý môi trường: DB QA đang ở migration 0287 nên đường nộp bài của `main` (cần cột `library_deadline` của migration 0289) báo `judge_error` khi chạy code nhánh này trực tiếp. Bước chấm vì vậy được chạy bằng worker QA hiện có; đây là giới hạn của DB QA, không liên quan thay đổi trong nhánh.

`standardize_lessons --days 60` trên lịch sử thật của cụm QA (183 lượt):

| Chỉ số | Giá trị |
|---|---|
| Lượt sinh lời giải | 152 |
| Đạt ngay (Luna) / dùng code tác giả | 98 / 23 |
| Lượt sửa Luna cứu | 5/16 (31%) |
| Sol cứu | 6/9 (67%) → chế độ `auto` **giữ** Sol |
| Chưa đạt | 20 |
| Tỷ lệ đạt theo bước | Luna 75,8%; sửa Luna 43,8%; code tác giả 95,8%; Sol 77,8% |
| Lỗi chấm | WA 8, CE 6 |
| Chi phí | 1,43 USD, ~0,011 USD cho mỗi lời giải đạt |
| Khuyến nghị | 42 bài thiếu đề/căn cứ cần giáo viên bổ sung |

Lần chạy đầu phát hiện báo cáo đếm nhầm bản ghi phản biện và lịch sử production là "lỗi chấm"; đã sửa để chỉ đếm kết quả máy chấm thật và có test hồi quy.

## 5. Xử lý review PR #206

10 góp ý của review tự động đều đúng và đã sửa: vòng rework tự lặp (ghi chú tiếp nhận một lần + giới hạn ngày + chỉ 3 nhóm), ngưỡng code subtask (theo nhóm test, nếu không thì cộng dồn), thời hạn chấm subtask và tách tác vụ, tắt chấm subtask, kết quả về muộn (móc vào `record_candidate`), bài READY cũ, quét xoay vòng bài để riêng, tag/độ khó in cứng, ghi chú bị mất khi đang có lượt chạy, mẫu "trong hình". Mỗi lỗi có test hồi quy; hai lỗi High đã kiểm tra chéo bằng cách khôi phục lỗi cũ.

Review lần 2 (10 góp ý trên `e52949c`, đều đúng) đã sửa:

- Kết quả chấm code subtask chỉ được ghi vào bản nháp còn chờ duyệt và chưa đổi nội dung, dưới khoá dòng, gộp với các khoá evidence ghi trong lúc chấm (không làm mất `feedback_run`, không sửa bản đã áp dụng).
- Bước "bài mới" của autopilot đi theo con trỏ, nên các bài bị bỏ qua mà không có phân luồng (ví dụ actor không có quyền xem nguồn) không chặn được các bài sau.
- Tác vụ nền `standardization_housekeeping` (10 phút) chạy lại bước chấm code subtask chưa có kết quả; lỗi được đếm, sau 3 lần thì bỏ code subtask để hướng dẫn không bị kẹt. Tác vụ này cũng tính báo cáo kinh nghiệm, trang dashboard chỉ đọc cache.
- Không rõ % của subtask và không khớp nhóm test → bỏ code subtask đó.
- Bài nộp chấm subtask bị timeout được huỷ và xoá.
- Khoá của tác vụ chấm sống lâu hơn lượt chấm chậm nhất.
- Phân luồng ghi rõ "Code subtask đang chờ chấm" thay vì "chờ policy".
- Mẫu "hình" không bắt "mô hình", "địa hình", "hình 3 chiều".
- Ghi chú làm lại bị bỏ qua vì lượt dừng trước khi gọi AI được ghi lại và hiện trên trang chi tiết.
- Báo cáo dùng `guided.VERSION` thay vì chuỗi cố định.

Review lần 3 (10 góp ý trên `fc97f02`) đã sửa:

- **Bản nháp không bao giờ bị viết lại sau khi chấm.** Kết quả chấm code subtask chỉ là bằng chứng; `steps.editorial_with_subtasks` dựng văn bản sẽ đăng (bản nháp + code subtask đạt) và được dùng chung cho trang duyệt, chứng nhận hướng dẫn và lúc áp dụng. Chứng nhận phải chờ chấm xong và ký trên đúng văn bản sẽ đăng.
- Kết quả vẫn được lưu khi bản nháp đã được duyệt (APPROVED/AUTO_ACCEPTED/BLOCKED_CONTEST); tác vụ và quét nền cũng xét các trạng thái này.
- Lỗi máy chấm (timeout, mất kết nối, test đổi) được ném ra để thử lại, không ghi thành "trượt"; chỉ kết quả chấm thật mới là cuối cùng.
- Lời giải tham chiếu Python được ghi đúng "Python 3"/"PyPy 3" với khối `python`.
- Phân luồng ghi "Hướng dẫn chưa đạt kiểm chứng" khi chưa có chứng nhận (và phản biện độc lập đang tắt), thay vì "chờ policy".
- Mẫu "hình" chỉ bắt khi sau từ trỏ là dấu câu, "vẽ", số, "bên/dưới/sau/trên/này/đây"; đề ngắn có ảnh nhưng đủ mục Input/Output không bị để riêng.
- `READINESS_VERSION` + cờ PDF được lưu trên phân luồng; đổi quy tắc hay bật đọc PDF thì bài đã để riêng được xét lại.
- Con trỏ "bài mới" chỉ tiến tới bài thực sự đã xét.
- Chống xếp trùng tác vụ chấm subtask; làm mới báo cáo kinh nghiệm một lần khi cache trống.
- Một bộ tách mục hướng dẫn dùng chung (`existing.editorial_sections`); hai ngưỡng cố ý khác nhau được ghi rõ (bảo vệ bài giáo viên: rộng; thay thế lượt AI: chặt); autopilot dùng chung `guided.pending_feedback_qs()`.

Review lần 4 (10 góp ý trên `dec03c2`) đã sửa:

- Kết quả chấm code subtask gắn với phiên bản bộ test (`subtask_checks_test_hash`); bộ test đổi thì kết quả coi như chưa có: không đăng code subtask, policy chờ, chấm lại tự kích hoạt.
- Deploy không làm autopilot chạy lại hàng loạt: phân luồng cũ (chưa có `readiness_version`) giữ nguyên kết luận; chỉ phiên bản quy tắc được ghi và khác mới mở lại, chỉ áp cho bài để riêng vì nguồn; bật đọc PDF chỉ mở lại bài để riêng vì `pdf_statement_only`.
- Góp ý làm lại: lượt chạy dừng vì lý do tạm thời trước khi gửi model (broker lỗi, hết ngân sách, máy chấm lỗi) thì trả góp ý lại; dừng vì lý do cố định thì ghi "chưa dùng". Lỗi broker chỉ hỏng một dòng, tick vẫn chạy tiếp.
- Khoá tick dùng token và thời hạn 900 s, tick tự dừng sau 240 s và tiếp tục theo con trỏ.
- Code subtask i được so với nhóm test số i+1, nhóm không có dòng kết quả coi là không đạt.
- Bộ tách mục hướng dẫn bỏ qua dòng `#` trong khối code.
- `sol_enabled` không tính báo cáo hai lần, chịu được `STANDARDIZATION_AUTOPILOT = None` (từ vòng 8: chỉ đọc cache).
- `standardize_autopilot survey --no-storage` chỉ kiểm tra đề (không đọc test); bản đầy đủ nên chạy trên bản sao hoặc ngoài giờ.
- Tham chiếu từ bài nộp của admin/tác giả: **mặc định tắt** (chủ dự án chốt ngày 02/12/2026), khi bật thì đi qua cùng kiểm tra quyền `is_accessible_by` như bài nộp nhập tay.
- Hướng dẫn ghi "độ khó hiện tại của bài" thay vì khẳng định giáo viên đã đặt.

Review lần 5 (9 góp ý trên `22c93b9`) đã sửa:

- Phiên bản bộ test cho code subtask được cache 2 phút mỗi bài (đỡ phải duyệt cây test ở mỗi lần hiển thị/xét policy); đọc lỗi (đang tải test) thì coi là "chưa rõ": không đăng code subtask, không xếp chấm lại, không lỗi 500.
- Code subtask chạy quá thời gian chờ là "không đạt" cho riêng chương trình đó, không còn bị coi là sự cố máy chấm. Khi máy chấm sự cố, kết quả các chương trình đã chấm trong lượt được giữ và lượt thử lại chỉ chấm phần còn thiếu.
- Sau 3 lần sự cố, trạng thái là "tạm bỏ cuộc" (không phải kết quả hiện hành): hướng dẫn có thể áp dụng không kèm code subtask, và vòng quét nền thử lại sau 1 ngày.
- Bấm "Yêu cầu làm lại" khi bật tự chạy: kiểm tra quyền, ngân sách, giới hạn lượt/ngày như autopilot; lỗi hàng đợi không còn thành lỗi 500, góp ý được giữ.
- Chỉ góp ý tạo sau khi có tính năng này (`feedback_eligible`) và nằm trên bản nháp mới nhất của nhóm mới thành việc tự chạy; góp ý cũ trước deploy không tốn tiền.
- Bảo vệ hướng dẫn giáo viên rộng hơn: nhận tiêu đề in đậm, `<hN>` HTML (kể cả nhiều tiêu đề trên một dòng), khối `~~~`, code mọi ngôn ngữ, và mọi hướng dẫn dài từ 400 ký tự hiển thị không do tự động hoá viết.
- `survey --no-storage` không còn tính fingerprint (không đọc cây test).
- Subtask giới hạn đầy đủ được đánh dấu `is_full` trong schema (không còn mặc định là subtask cuối); prompt lên **`std_prompts_v7`** — policy cần thêm phiên bản này vào `prompt_versions_json`.
- Vòng quét nền đi theo con trỏ qua mọi bản nháp, không chỉ 200 bản mới nhất.

Review lần 6 (9 góp ý + 1 ngoài dòng trên `d0a23a8`) đã sửa:

- Kết quả chấm code subtask được gắn đúng phiên bản bộ test **đã dùng để chấm** (đọc mới, không qua cache, trước khi chấm); bộ test bị thay trong lúc chấm thì bỏ kết quả và vòng quét nền chấm lại trên bộ test mới.
- Lỗi broker khi gửi lượt chạy: lượt được đánh dấu thất bại và ghi phân luồng `RETRY_INFRA` (`dispatch_failed`), nên autopilot thử lại sau thời gian chờ thay vì bỏ quên bài.
- Phiên bản prompt theo nhóm (chỉ Hướng dẫn lên v7) và cảnh báo policy thiếu phiên bản; mô tả PR đã cập nhật.
- Lỗi broker khi xếp hàng chấm code subtask chỉ ghi log (vòng quét nền xếp lại), không làm hỏng kết quả kiểm chứng đã đạt.
- Autopilot chỉ nhận góp ý "Yêu cầu làm lại" khi bật `STANDARDIZATION_REWORK_AUTORUN`.
- Ngưỡng điểm code subtask theo quan hệ bao hàm (`includes`) thay vì luôn cộng dồn.
- Đề đã đúng chuẩn không còn bị chặn bởi bản nháp đề đã bị từ chối/trả lại/hết hạn; chỉ bản nháp còn mở (hoặc báo đề thiếu/mơ hồ) mới chặn.
- Nhóm Cấu hình có nhánh riêng: bản nháp còn khớp hồ sơ cấu hình là "chờ policy", hồ sơ không xác định được hoặc kế hoạch đã đổi là "Cấu hình chưa xác định".
- Báo cáo kinh nghiệm phân loại theo loại lượt (bản nháp đầu / sửa / Sol), không theo vị trí.
- Lượt sửa tiếp tục sau khi chấm muộn, và lượt sửa JSON lỗi, vẫn mang góp ý của người duyệt.
- Tự rà soát thêm trước khi gửi: lượt chạy bị bỏ dở (worker bị kill, mất tác vụ) quá `STANDARDIZATION_STALE_RUN_SECONDS` (mặc định 2 giờ; lượt chưa được worker nhận: `STANDARDIZATION_STALE_QUEUED_SECONDS`, mặc định 1 ngày) được vòng quét nền đóng lại và chuyển sang thử lại, không còn chiếm slot autopilot mãi; lượt sửa tiếp tục sau chấm muộn gặp lỗi broker được đóng thay vì treo ở hàng đợi; lượt chỉ trả lời góp ý gửi hỏng thì trả góp ý lại cho bước rework, không biến thành lượt chạy đầy đủ.

Review lần 7 (10 góp ý trên `8af4418`) đã sửa:

- **[High]** Lượt chạm trần ngân sách kết thúc thay vì tạm dừng vĩnh viễn (trước đây 3 lượt như vậy làm autopilot đứng hẳn); trần ngày được thử lại, trần khác hiện cho người quản trị; vòng quét nền đóng các lượt tạm dừng cũ.
- Ghi chú làm lại đưa ra khi bài đang có lượt chạy không còn bị bản nháp của chính lượt đó làm hết hiệu lực.
- Quét lại bài để riêng: tính vào thời hạn tick và chỉ băm bộ test khi revision tệp hoặc cấu hình chấm đổi.
- Chứng nhận nội dung và duyệt hướng dẫn chốt danh sách code subtask đã xem; duyệt chờ chấm xong như chứng nhận. Kết quả về sau không thể thêm code chưa ai duyệt, và không làm mất hiệu lực chứng nhận.
- Bản nháp AI còn mở cho Hướng dẫn/Độ khó không bị ẩn khi giáo viên đã làm phần đó.
- Hướng dẫn không in con số độ khó AI ước lượng (chủ dự án chọn: giữ nhận xét, bỏ con số).
- Phân loại nguồn ở bước triage chỉ chạy một lần cho mỗi bài bị để riêng.
- Chấm code subtask từng chương trình một tác vụ, không giữ worker dùng chung hàng chục phút.
- Ghi chú trên Đề/Cấu hình (hoặc không có ghi chú) không còn được báo là "giữ lại cho lượt sau".

Review lần 8 (13 góp ý trên `665f360`) đã sửa:

- **[High]** Kết quả của lượt chạy (máy chấm lỗi → thử lại; WA/TLE → chờ dữ liệu đổi) không còn bị bước cập nhật phân luồng ngay sau đó đổi thành "xong một phần" khi Đề/Cấu hình/phần của giáo viên đã xong. Kết quả được giữ cho tới lượt chạy kế tiếp hoặc tới khi mọi phần xong, kể cả qua thao tác của người duyệt.
- **[High]** Đếm số chương trình subtask đã chấm trong một tác vụ không còn bị ghi đè bằng cờ đạt/không đạt.
- **[High]** Ghi chú làm lại mà mô hình đã nhận không được trả lại khi lượt chạy chết, tạm dừng vì ngân sách hay bị huỷ, nên không mua thêm lượt cho cùng một ghi chú.
- **[High]** Nhận biết bản AI đã áp dụng theo mọi bản đã áp dụng (không chỉ bản tạo mới nhất), nên áp dụng lại bản cũ không biến Hướng dẫn/Độ khó thành "của giáo viên"; bản ghi Points không có giá trị dùng được thì bỏ qua thay vì làm lỗi.
- Dòng in đậm chỉ là tiêu đề với kiểm tra bảo vệ bài giáo viên; kiểm tra dùng lại Hướng dẫn máy viết chỉ đọc tiêu đề Markdown, nên dòng "**Bước 1:**" không cắt mục.
- Tick không tự tính báo cáo 30 ngày (xem mục Sol ở trên).
- Khoá tick chỉ được tick nhả khi chắc chắn khoá chưa hết hạn; tick chạy quá giờ để khoá tự hết hạn.
- `refresh_routes` phân loại nguồn và băm test trước khi lấy khoá dòng Problem; dưới khoá chỉ so revision tệp và cấu hình chấm.
- Gộp logic trùng: giới hạn ngày dùng `runs_today`, ba vòng con trỏ dùng `wrapped_window`; policy chỉ kiểm tra phần của chính bản nháp (`human_group`).
- Lượt chạy còn QUEUED (chưa worker nào nhận) chỉ bị đóng sau `STANDARDIZATION_STALE_QUEUED_SECONDS` (mặc định 1 ngày), lý do `queue_stale`, để hàng đợi dài không bị coi là worker chết.

Review lần 9 (4 góp ý trên `679b51a`) đã sửa:

- Áp dụng hoặc hoàn tác bản nháp của chính hệ thống (kể cả tự áp dụng trong `finalize_run`) không còn bị coi là "dữ liệu đã sửa", nên không mua thêm một lượt chạy trả tiền. Thay đổi do người khác làm (trước hoặc sau khi áp dụng) vẫn được nhận ra.
- Kết quả lượt chạy ghi khi lượt còn RUNNING không bị một lần cập nhật phân luồng chen vào làm mất; chỉ lượt mới hơn đã kết thúc mới thay nó.
- Lượt chỉ trả lời góp ý chết sau khi mô hình đã nhận góp ý được để riêng cho người xem (`rework_note_used`), không tự chạy lại và không biến mất khỏi bảng điều khiển.
- Sửa test khoá tick đọc đồng hồ giả hết giá trị (`test_time_budget_stops_examining`).

## 6. Kiểm thử

- `judge/tests/test_standardization_autonomy.py`: 37 test cho nhãn phân luồng, danh sách để riêng, vòng góp ý (prompt, hết hiệu lực sau khi trả lời, opt-in, nút trên giao diện), autopilot (tắt mặc định, dry-run, chống trùng, giới hạn đồng thời, ưu tiên, bài đổi dữ liệu, giới hạn ngày, ngân sách, quyền actor, lệnh CLI) và báo cáo kinh nghiệm (gồm chỉ đếm kết quả máy chấm thật).
- Toàn bộ `test_standardization*.py`: 519/519 đạt trên DB kiểm thử riêng (trước thay đổi: 320/320). Mỗi bản sửa của các vòng review được kiểm tra chéo bằng cách gỡ bản sửa: test tương ứng báo lỗi (vòng 7: 26/26; vòng 8: 21/21; vòng 9: 8/8). Hồi quy từng vòng nằm trong `test_standardization_review206*.py`.
- `judge/tests/test_standardization_editorial.py`: 15 test cho bố cục 4 phần, chấm code subtask, cổng policy, tham chiếu của admin/tác giả (không dùng bài học sinh).
- Black 26.3.1, Ruff 0.9.4, `git diff --check` đạt.

```sh
python manage.py test judge.tests --pattern='test_standardization*.py' --noinput
```
