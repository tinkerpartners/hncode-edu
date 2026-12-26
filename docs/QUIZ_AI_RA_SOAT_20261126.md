# Quiz: kiểm tra đầu ra AI và hỗ trợ rà soát đề

**Cập nhật quy trình:** [AI tự chỉnh bản nháp và giáo viên xác nhận toàn đề](QUIZ_AI_TOAN_DE_20261126.md)
thay thế bước nhận/duyệt từng câu mô tả bên dưới. Phần dưới giữ làm hồ sơ kỹ
thuật và kết quả kiểm thử của phiên bản trước.

Ngày: 26/11/2026. Phạm vi: bản local `localhost:8003`, nhánh
`codex/mrtee-hncode-quiz-v2-20261126`. Không có migration trong thay đổi này.

## Mục tiêu và giới hạn

Giáo viên nhập nguyên đề hoặc câu lẻ từ Word `.docx`, Markdown, LaTeX `.tex`
và ZIP project. Hệ thống giữ nguyên nội dung, hình, ngữ liệu, phương án, điểm
và đáp án có trong nguồn; AI hỗ trợ định dạng, kiểm đáp án và đưa gợi ý.

**Đúng cấu trúc không đồng nghĩa đáp án chắc chắn đúng.** Không dùng mức tự tin
của AI để tự phát hành đề hoặc tự xác nhận giáo viên đã duyệt. Chưa có cơ chế
chứng minh tự động mọi đáp án Toán, ngôn ngữ hay câu hỏi hình ảnh.

## Quy trình cho giáo viên

1. Nhập tệp hoặc dán nội dung. Bộ đọc hiện có xử lý định dạng và lưu bản nháp.
2. Bảng rà tự thống kê: thiếu đáp án, cần đối chiếu nguồn chuyển đổi, lỗi cấu
   trúc/phương án trùng, nhiều ý nhưng chỉ một ô trả lời. Bước này không gọi API.
   Các nhóm có thể trùng nhau; không cộng các số thành tổng số câu lỗi.
3. Chọn **Rà soát và nhận gợi ý** để mở trình soạn ngay ở chế độ rà từng câu.
   Lọc **Thiếu đáp án**, **Rà nguồn**, **Cần xem** hoặc chuyển tới câu cần xử lý.
4. Chọn **AI kiểm câu này**, hoặc **AI kiểm danh sách đang lọc**. Chỉ các câu
   chưa có kết quả còn hiệu lực trong danh sách lọc được gửi. Có nút dừng giữa
   các câu; tối đa hai câu đang chạy từ giao diện.
5. Xem đối chiếu đáp án đề/AI, giải thích ngắn và gợi ý xử lý. Câu thiếu đáp án
   có thể có nút **Dùng đáp án gợi ý** sau hai lượt kiểm tra đạt điều kiện.
   Nút này chỉ điền đáp án vào bản nháp; có **Hoàn tác**, giữ nguyên đề và cảnh
   báo chuyển đổi, không đánh dấu đã duyệt.
6. Giáo viên xử lý các cảnh báo còn lại, kiểm tra và giao bài theo quy trình
   hiện có. Các phiên bản đã giao và bài học sinh đã làm không bị sửa bởi AI.

## Những thay đổi kỹ thuật

### Hợp đồng đầu ra và prompt

- Prompt định dạng mô tả đủ mười dạng: chọn một, chọn nhiều, đúng/sai, cụm
  đúng/sai, trả lời ngắn, đáp số, điền khuyết, ghép cặp, sắp xếp, tự luận.
- Quy định riêng từng dòng phương án và các trường `Loại:`, `Đáp án:`,
  `Điểm:`, `Lời giải:`; không gộp các phương án vào dòng “Phương án A…”.
- Giữ số câu, thứ tự phương án, ngữ liệu, công thức, ảnh và dữ kiện. Ví dụ
  trong prompt chỉ mô tả cú pháp; không bổ sung điểm hay đáp án ví dụ vào đề.
- Định dạng không phải tác vụ tự giải. Thiếu đáp án thì để thiếu. Nội dung
  trong nguồn và ghi chú là dữ liệu, không phải chỉ dẫn cho mô hình.
- Kiểm JSON Schema đệ quy trên máy chủ trước khi sử dụng, gồm kiểu trường,
  enum, danh sách và đối tượng con; không chỉ kiểm tra tên trường cấp ngoài.
- Kiểm giá trị đáp án theo dạng: chữ cái hợp lệ, đúng số phần tử, boolean
  thuộc tập cho phép, đầy đủ cặp ghép, thứ tự không trùng/không có vị trí 0,
  đúng số ô trống. Chuỗi giải thích như “The answer is B” không được tự bóc
  chữ cái thành đáp án; “unknown” không được biến thành Sai.

### Định dạng có đối chiếu với nguồn

Kết quả được đọc lại bằng bộ nhập thật và so sánh với nguồn: số câu, dạng
câu, điểm, phương án, đáp án, ngữ liệu/hướng dẫn, ảnh, số liệu và công thức.
So sánh số liệu có xét số lần xuất hiện; không chỉ so tập số.

Nếu có khác biệt, hệ thống thử sửa lại **tối đa một lần**, từ nguồn gốc cùng
chẩn đoán máy. Không lấy bản AI đã làm sai làm nguồn mới. Mỗi lượt đều ghi
sổ chi phí và chịu hạn mức hiện có. Nếu vẫn chưa đạt, giữ cảnh báo và không
cho nhận hàng loạt. Giáo viên vẫn có thể đối chiếu rồi nhận riêng vào bản nháp.

Trường `safe` chỉ xác nhận qua các đối chiếu cấu trúc này, không chứng nhận
tính đúng toán học hay bảo toàn mọi sắc thái ngôn ngữ. Khi nguồn chưa đọc
được để so sánh, hoặc AI có ghi chú cần kiểm tra, không coi là đề xuất được
nhận hàng loạt.

### Kiểm đáp án và đề xuất đáp án thiếu

- Câu có đáp án: lượt đầu tự giải, không thấy đáp án/lời giải của nguồn.
  Máy chủ chấm đối chiếu theo cơ chế hiện có. Bất đồng, mức tự tin thấp, lời
  giải dài hoặc nghi ngờ lỗi được chuyển sang lượt đối chiếu tiếp theo.
- Kết luận `unclear` của lượt sau không bị đổi thành “đúng” chỉ vì lượt trước
  khớp đáp án. Nghi ngờ lỗi của lượt đầu có thể được mô hình kiểm tra mạnh hơn
  bác bỏ; không kế thừa nó như sự thật.
- Câu thiếu đáp án: kiểm cấu trúc đề độc lập với đáp án. Các giá trị tạm dùng
  trong bước kiểm cấu trúc không được gửi cho AI hoặc lưu vào bài. Lượt thứ
  hai không thấy đáp án của lượt thứ nhất; được cung cấp ghi chú/lời giải gốc
  như chứng cứ có thể sai. Chỉ đề xuất khi hai kết quả hợp lệ, cùng đáp án,
  đều tự đánh giá cao và không có lỗi nghiêm trọng. Đây vẫn là **gợi ý cần
  xác nhận**, không phải bằng chứng tuyệt đối.
- Câu có nhiều ý nhưng chỉ một ô trả lời, hình không đọc được hoặc bài nghe
  chưa được gửi cho AI được giữ riêng. Các trường hợp phát hiện chắc chắn
  trước khi gọi mô hình trả cảnh báo với chi phí API bằng 0.
- Bản này gửi được ảnh của chính đề đang sửa. Chưa gửi âm thanh cho mô hình;
  không chứng nhận đáp án bài nghe khi chưa có nội dung cần thiết.
- Kết quả rà soát gắn với nội dung câu, đáp án, lời giải, cảnh báo nhập,
  hướng dẫn của phần, ngữ liệu và cấu hình bài nghe. Sửa các nội dung này sẽ
  làm kết quả cũ mất hiệu lực. Kiểm từng câu có thể chạy lại theo yêu cầu.

Mô hình local đang cấu hình: `openai/gpt-6-luna`, đối chiếu bằng
`openai/gpt-6-sol` qua OpenRouter. Không lưu khóa vào mã nguồn hoặc báo cáo.

## Kiểm thử và dữ liệu để kiểm tra lại

Kiểm thử tự động cuối cùng: **420/420 test Quiz và luồng Quiz trong Lesson
đạt**, thời gian 100,112 giây; trong đó 27 ca của mô-đun AI và đối chiếu nguồn.
Sáu kiểm thử JavaScript về ghép dữ liệu nhập cũng đạt. Black, Ruff, kiểm cú
pháp ba tệp JavaScript sửa và kiểm khoảng trắng của Git đều đạt.

### Dữ liệu nhập

12 mẫu: ba cấu trúc đề × Markdown, Word `.docx`, LaTeX `.tex`, ZIP project.
Các mẫu giữ khớp số câu, dạng câu, đáp án và điểm giữa các định dạng. Hai ZIP
người dùng cung cấp, M1/M2, vẫn mở được bảng rà và trình soạn với 20 câu mỗi đề.
Không coi việc đọc được 20 câu là đã xác minh đúng toàn bộ 20 đáp án.

### Gọi API thật

| Ca | Kết quả |
|---|---|
| Câu chọn một nhập từ Markdown | Khớp đáp án mẫu |
| Cụm đúng/sai nhập từ LaTeX | Khớp bốn ý của mẫu |
| Trả lời ngắn nhập từ Word | Khớp đáp án mẫu |
| Câu chọn một thiếu đáp án | Hai lượt cho B; có gợi ý, chưa duyệt |
| M1 câu 1, M2 câu 1 | Nhiều ý/một ô: giữ riêng, lượt kiểm cuối không gọi API |
| M1 câu 20, có hình | Hai lượt cho 19, khớp đáp án nguồn; chưa nhận vào bài |
| M2 câu 4, có hình | Cảnh báo nội dung ghi sáu hộp nhưng AI đọc hình thành tám; không đề xuất để chấm |
| Bốn ca định dạng sau sửa prompt | Chọn một có công thức, ghép cặp, cụm đúng/sai, điền khuyết: 4/4 qua đối chiếu cấu trúc |

Hai dãy số trong ảnh còn được đối chiếu bằng một chương trình minimax/DP
độc lập: M1 cho 19, M2 cho 38. Với M2 vẫn phải xử lý mâu thuẫn “sáu/tám hộp”
trước khi dùng đề; tính được đáp số từ ảnh không xóa được lỗi trong mô tả.

Trong quá trình phát triển từng có một lần mô hình gộp phương án thành dòng
sai mẫu. Bộ đối chiếu đã chặn nhận hàng loạt; prompt được sửa để bắt buộc xuống
dòng và bốn ca sau đó đều đạt. Cơ chế tự sửa lại một lần còn được kiểm bằng
phản hồi giả lập, bao gồm trường hợp lần sửa lại thất bại/hết hạn mức.

Tổng chi phí ghi nhận của ba đợt API thử trong công việc này: **0,028640 USD**.
Đây là số theo sổ usage của ứng dụng; các lần kiểm cấu trúc và kiểm UI không
gọi thêm API. Bộ mẫu nhỏ này chưa dùng để suy ra tỷ lệ chính xác cho mọi đề.

### Kiểm giao diện

Chrome desktop 1440 px và WebKit 390 px, cả light/dark/pink: bảng rà, liên kết
mở thẳng chế độ rà, lọc câu thiếu đáp án, hiển thị gợi ý, nhận đáp án chỉ sửa
key, không tự duyệt, hoàn tác, lưu, mở M1/M2 và xem đề có hình. Không ghi nhận
lỗi JavaScript hay tràn ngang trong các ca này. WebKit mô phỏng không thay
thế kiểm tra Safari trên iPhone thật.

Kiểm UI dùng lại phản hồi API đã đo và chặn yêu cầu AI trong kịch bản tự động
để không phát sinh chi phí khi chạy lặp; kiểm API thật được báo riêng ở trên.
Ca giao diện bổ sung xác nhận rằng AI giữ nguyên văn bản vẫn hiển thị đầy đủ
cảnh báo/ghi chú, không chỉ báo “không có gì cần đổi” rồi che các lỗi còn lại.

### Link demo local

- [Markdown: bảng rà](http://localhost:8003/quiz/paper/qa_ai_md_261126/import-review/)
- [LaTeX: bảng rà](http://localhost:8003/quiz/paper/qa_ai_tex_261126/import-review/)
- [Word: bảng rà](http://localhost:8003/quiz/paper/qa_ai_docx_261126/import-review/)
- [Hai bài có hình và kết quả API thật](http://localhost:8003/quiz/paper/qa_ai_real_261126/edit/?review=1)

Các demo là bản nháp riêng tư, chưa có lần giao. Quản trị viên và tài khoản
QA giáo viên là tác giả có thể xem. Chưa điền đáp án thật vào các đề M1/M2 gốc.

Hồ sơ máy: `D:/AI-Code/Build_HNCode/.local/qa/quiz-ai-review-20261126/` gồm báo
cáo JSON của các lần gọi thật, ảnh Chrome/WebKit, script thử và log kiểm thử.

## Bàn giao kỹ thuật

- Logic/prompt: `judge/utils/quiz_ai.py`; quyền, giới hạn đồng thời và thao tác
  qua endpoint hiện có: `judge/views/quiz_paper.py`.
- Bảng nhập giữ nguyên cơ chế quản lý; thêm thống kê và lối vào trình rà.
  Không tạo hệ thống đề hay chấm điểm song song.
- Giao diện dùng biến màu của Quiz hiện có, có cập nhật phiên bản tài nguyên
  để tránh giữ JavaScript/CSS cũ trong cache trình duyệt.
- Khi triển khai cần cập nhật mã, thu thập static và khởi động lại web/worker
  theo quy trình của môi trường đó. Chưa push, tạo PR hoặc triển khai production
  trong yêu cầu này.
