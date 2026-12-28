# Soạn và giao Quiz có phiên bản

Đánh giá mới: [Thử đề Toán Word/PDF và các giới hạn cần xử lý](QUIZ_MATH_EVALUATION.md).

Đề mới bắt đầu với một phần trong trình soạn. Giáo viên có thể thêm các phần, cụm ngữ liệu và quy tắc tráo. Mỗi lượt làm dùng phiên bản đã giao và một hạn chung do máy chủ xác định. Luyện tập và Lesson có thể đặt thời lượng bằng 0 để không giới hạn giờ.

Hướng dẫn mới: [Nhập một đề, TikZ, ô trả lời và cập nhật nguồn](QUIZ_LATEX_UX.md).

Thử nghiệm nhập Word/PDF và AI: [Báo cáo, mẫu thử và giới hạn](QUIZ_AI_WORD_PDF_REPORT.md).

## Soạn và giao đề

1. Vào **Quiz → Kho đề → Nhập đề**. Tải một tệp hoặc dán nội dung, rồi bấm **Đọc đề**. Mở **Tệp mẫu** để xem từng mẫu ngay trên trang, dán thẳng vào ô nhập hoặc tải về. Nếu có đáp án riêng, mở **Đáp án rời**.
2. Đề đọc được mở trong trình soạn, có **AI hỗ trợ** và **Rà nhanh bằng bảng**. Với PDF hoặc nội dung chưa đọc được cấu trúc, Quiz mở màn rà nguồn. Có thể sửa nguồn hoặc dùng **AI chuẩn hóa nguồn** để xem và nhận đề xuất cho cả đề. Sau đó chọn **Đưa vào trình soạn** hoặc **Đưa vào và AI kiểm đáp án** nếu đề mới còn thiếu đáp án.
3. Chọn **Soạn đề trực tiếp** để tạo câu đầu tiên trên giao diện, hoặc chọn câu có sẵn. Dùng cụm ngữ liệu cho đoạn đọc, bảng, hình hay lời dẫn chung. Mục **AI hỗ trợ câu này** có công cụ chỉnh câu chữ, chuẩn hóa hoặc tạo và kiểm đáp án. Nút **AI hỗ trợ** trên đầu trang mở màn xử lý toàn đề. Các thao tác có gọi AI bắt đầu khi giáo viên chọn nút tương ứng.
4. Chọn cách tráo ở từng phần. Tráo câu trong phần sẽ di chuyển các cụm nguyên vẹn. Có thể khóa vị trí cụm hoặc giữ thứ tự phương án trong một câu.
5. **Lưu**, **Xem trước** và rà đáp án, công thức, hình và tổng điểm. Bản xem trước mở ngay trong trang soạn. Dùng **Chốt thang 10** nếu cần kiểm tra tổng điểm trước giao bài.
6. Bấm **Giao bài**, chọn nơi giao rồi **Lưu và giao bài**. Hệ thống kiểm tra, lưu và chốt phiên bản trong thao tác này. Chọn Luyện tập, một Lesson có quyền quản lý hoặc một Contest sắp tới. Luyện tập hiển thị đề công khai. Lesson có số lượt, thời lượng, điểm quy đổi và tùy chọn ẩn kết quả. Contest dùng giờ của ca và trọng số đã chọn. Lần giao giữ phiên bản đã chọn khi giáo viên phát hành bản kế tiếp.
7. Từ màn hình **Theo dõi và điểm**, xem ai chưa bắt đầu, đang làm, đã nộp hoặc chờ chấm. Sau ca thi có thể công bố điểm và tải Excel. Tùy chọn hiện đáp án và lời giải được lưu khi phát hành phiên bản đề.

Trong **Kho đề**, dùng **Sửa**, **Giao bài** hoặc **Chấm / Xem bài** ở dòng của đề. **Chấm / Xem bài** mở danh sách chấm đã lọc theo đề. Trong **Ngân hàng câu hỏi**, giáo viên mở mục đã lưu để sửa nội dung, phương án, đáp án, điểm và lời giải ngay trên bảng rà. Tên, môn và thẻ ở mục **Tên mục và phân loại**. Thay đổi sâu cấu trúc cụm thực hiện trong trình soạn đầy đủ rồi cập nhật vào ngân hàng; các đề đã sao chép giữ nội dung riêng.

**Ngân hàng câu hỏi.** Giáo viên có thể lưu cả một câu độc lập hoặc một cụm kèm ngữ liệu, ghi môn và chủ đề, tìm lại, đưa vào đề khác và cập nhật mục đã lưu. Các câu trong ngân hàng Quiz cũ có thể tìm theo tên và sao chép theo quyền hiện có. Khi lưu hoặc sửa mục ngân hàng, các đề đã phát hành vẫn dùng phiên bản đã chốt.

## Định dạng nhập

### Mẫu dễ đọc

Mở **Tệp mẫu** tại **Kho đề → Nhập đề**, **Ngân hàng → Nhập câu hỏi** hoặc hộp **Nhập tệp** trong trình soạn. Có 5 mẫu đề, 10 mẫu câu (mỗi dạng một mẫu), 2 mẫu đáp án rời và phần hướng dẫn. Mỗi mẫu xem được cách viết và dạng học sinh thấy; tải về bằng Word, Markdown, một số mẫu có LaTeX. Nội dung mẫu nằm trong `judge/utils/quiz_samples.py`. Đặt câu hỏi, phương án và đáp án ở các dòng riêng.

```text
Phần I. Trắc nghiệm
Câu 1. Số nào bằng một nửa?
A. 0,25
B. 0,5
Đáp án: B
Kiến thức: Phân số
Thẻ: lớp 6, số thập phân
```

Nếu gửi đáp án riêng, dùng `1 | B` khi số câu duy nhất. Nếu số câu lặp giữa các phần, dùng `I/1 | B`. Ghi `Loại: Đáp số`, `Loại: Ghép cặp` hoặc tên dạng câu khi cần quy tắc chấm khác. Đề tải vào Kho đề được mở dưới dạng bản nháp để rà. Ngân hàng có bước xem trước và chọn câu hoặc cụm hợp lệ để lưu riêng. Với Word có ảnh nhúng, dùng Kho đề để giữ ảnh rồi lưu câu/cụm từ trình soạn vào Ngân hàng.

### Mẫu có mã phần và mã câu

Trong Word, đặt mỗi lệnh ở đầu một đoạn văn. Trong Markdown, dùng một lệnh mỗi dòng. Văn bản theo sau một phần là hướng dẫn. Văn bản theo sau một cụm là ngữ liệu chung. Văn bản theo sau một câu là nội dung câu hỏi.

```text
@scale10
@section I | Đọc hiểu
@shuffle_choices
@group reading1 | Đọc đoạn sau
Lan travels to school by bus.

@question R01 | MC | 5
How does Lan get to school?
@option a | By bike
@option b | By bus
@answer b

@section II | Đáp số
@question M01 | NU | 5
Tính $1/2$. Ghi một chữ số sau dấu thập phân.
@answer 0,5
@decimals 1
```

Nếu tải đáp án riêng, có thể bỏ dòng `@answer` trong đề. Mỗi dòng tệp đáp án dùng `mã-phần/mã-câu | giá trị`, ví dụ `I/R01 | b` và `II/M01 | 0,5`. Có thể dùng bảng Word hai cột **Mã câu** và **Đáp án**. Nếu đề đã nằm trong trình soạn, đánh dấu **Chỉ cập nhật đáp án cho đề đang mở**.

| Mã | Dạng | Cách khai báo đáp án |
| --- | --- | --- |
| `MC` | Chọn một | Mã phương án, ví dụ `b` |
| `MA` | Chọn nhiều | Danh sách mã `a,c` |
| `TF` | Đúng/Sai | `Đ` hoặc `S` |
| `TG` | Cụm đúng/sai | Bốn ý `@option` và đáp án `a=Đ,b=S,c=Đ,d=S` |
| `SA` | Trả lời ngắn | Các cách viết tương đương cách nhau bởi ` / ` |
| `FB` | Điền khuyết | Dùng `[[1]]`, `[[2]]` trong đề. Mỗi ô có tập đáp án, cách nhau bằng ` ; ` |
| `NU` | Đáp số | `-0,5` hoặc `-0.5`. Có thể đặt `@decimals 1` hoặc `@tolerance 0,01` |
| `MT` | Ghép cặp | Mục trái dùng `@option`, mục phải dùng `@target`. Ví dụ `a=x,b=y` |
| `OR` | Sắp xếp | Danh sách mã theo thứ tự đúng `b,a,c` |
| `ES` | Tự luận | Giáo viên chấm sau khi học sinh nộp |

Word theo mẫu đọc được đoạn văn, bảng đơn giản, ảnh nhúng và các cấu trúc công thức cơ bản như phân số, căn, chỉ số. Trình soạn báo chỗ cần sửa khi gặp công thức Word phức tạp hoặc ảnh liên kết ngoài. Giáo viên có thể chỉnh bằng LaTeX hoặc chèn ảnh. Chế độ nhập này chạy bằng quy tắc. Tích hợp AI thuộc đợt sau.


## Nhập LaTeX và ZIP project

Trong **Kho đề → Nhập đề**, tải nguồn .tex hoặc ZIP xuất từ Overleaf. Khi có nhiều file, giao diện cho chọn file chính. Có thể tải mẫu .tex và ZIP tại phần hướng dẫn nhập.

Bộ nhập đọc cấu trúc cơ bản của exam và ex_test, các lệnh input/include, ảnh PNG/JPEG/GIF/WebP, graphicspath và macro newcommand/renewcommand/providecommand từ 0 đến 3 tham số bắt buộc. Công thức trong nội dung dùng renderer Markdown/KaTeX hiện có.

Với mẫu HNCode, quizpassage mở ngữ liệu chung và quizendpassage kết thúc nhóm. Các câu trong nhóm cùng di chuyển khi tráo. Lệnh chưa chuyển đổi hoặc ảnh còn thiếu được đánh dấu ở câu. Người soạn chỉnh nội dung, kiểm tra và xác nhận trước khi giao.

Project LaTeX được sửa và biên dịch trong chế độ **LaTeX** của trang soạn (mục cuối).

Nguồn được giữ trong bản nháp dành cho người có quyền sửa. Phiên bản phát cho học sinh chứa các trường nội dung được chuẩn hóa. Bộ nhập đọc cú pháp trong giới hạn đã hỗ trợ, có giới hạn dung lượng và mức mở rộng file/macro. Mẫu tùy biến cần đối chiếu phần cảnh báo và xem trước.

## Chấm tự luận

Trong trang chấm, nhập điểm và nhận xét theo câu. Nhận xét được hiển thị theo quyền xem chi tiết kết quả. Hệ thống lưu người chấm, thời điểm và điểm trước/sau trong lượt mở rộng hiện có.

## Cách chấm và vận hành

- Cụm đúng/sai có thể dùng thang THPT `0 / 0,10 / 0,25 / 0,50 / 1,00` cho câu tối đa một điểm. Hệ thống tính riêng các ý bỏ trống.
- Điểm theo câu và điểm tối đa được lấy từ phiên bản đã cấp. Hệ thống lưu cấu hình tráo thực tế. Báo cáo có điểm từng phần và tổng điểm trên thang của đề, bảng xếp hạng Contest quy đổi theo trọng số.
- Autosave gửi theo lô ngắn. Trình duyệt giữ các thay đổi chờ gửi theo tab, tài khoản và lượt làm để dùng lại khi tải lại tab đó. Khi máy chủ chốt ca, điểm chỉ tính từ đáp án đã đến trước hạn.
- Lượt đang làm có nút **Tiếp tục làm** trên trang Contest. Bảng câu phân biệt đã trả lời đủ, còn thiếu ý và cần xem lại. Nếu mở hai cửa sổ và sửa cùng một câu, màn hình chỉ rõ câu bị trùng thay đổi để học sinh chọn đáp án mình muốn giữ.
- Worker và Celery beat chạy tác vụ chốt bài quá hạn. Thao tác chốt dùng cùng quy tắc khi thí sinh mở trang sau hạn, gửi yêu cầu nộp hoặc đóng tab.
- Đề có phiên bản dùng chung bước vào đề, làm, nộp, chấm và xem kết quả cho Luyện tập, Lesson và Contest. Quiz lưu từ hệ cũ vẫn mở qua đường dẫn lịch sử. Việc chuyển dữ liệu cần đối soát trước khi thay đường ghi cũ.
- **Bài đã làm** tập hợp các lượt làm của tài khoản trong Luyện tập, Bài học và Contest. Mỗi lượt dẫn về đúng nơi tiếp tục hoặc xem kết quả. Khi đang thi, danh sách chỉ hiện lượt của Contest hiện tại. Điểm chưa công bố và điểm đang chờ chấm được ẩn trong danh sách.
- **Chấm bài** tập hợp các lượt đã nộp theo quyền quản lý. Giáo viên mở đề nhiều phần bằng màn hình chấm của Contest, còn Quiz cơ bản mở màn hình chấm Quiz. Bộ lọc chờ chấm áp dụng cho cả hai loại.

Migration `0281_quiz_paper` tạo bảng bản nháp, bản phát hành, lượt làm, tài sản và ngân hàng. Migration `0282_quiz_paper_delivery` thêm lần giao gắn phiên bản và hỗ trợ lượt làm không giới hạn giờ. Migration `0283_quiz_classification` thêm phân loại và mã chống ghi trùng khi xác nhận cùng một lần nhập Ngân hàng. Giao diện dùng `collectstatic`. Cấu hình triển khai cần worker và beat để tự chốt các lượt có hạn đã đóng tab.


## Rà soát quản lý và nghiệm thu local

[Rà soát luồng và bảng quản lý Quiz v0.2](QUIZ_KIEM_THU_QUAN_LY_V02.md) mô tả quy tắc cập nhật lần giao, bảo vệ lượt đã làm, nhập/sửa tại bảng, phạm vi quyền và kết quả kiểm thử ngày 24/11/2026.

## Trình soạn hai khung

Thẻ **Câu hỏi** chia hai khung kéo được: trái sửa, phải xem trước. Điện thoại chuyển bằng nút **Sửa / Xem**. Phạm vi sửa:

- **Câu**: ô nhập từng phần.
- **Phần**, **Cả đề**: văn bản liền cùng cú pháp tệp nhập. Câu không đổi chữ giữ nguyên dữ liệu đã lưu (mã phương án, cách tráo, thẻ). Văn bản chưa đọc được không ghi đè bản trước. Khi số câu giảm, hệ thống hỏi trước và có **Hoàn tác**. Câu văn bản không biểu diễn được hiện `[giữ nguyên câu này]`.

Bấm câu ở khung xem để tới đúng chỗ sửa. Dán hoặc kéo ảnh vào ô; ảnh dán thay chỗ `[HÌNH TIKZ CẦN THAY]` đầu tiên. Bản nháp tự lưu.

## Cú pháp Word, Markdown và khung văn bản

- `Câu 1 (0,5 điểm) [TH].`, `Điểm mỗi câu: 0,25` dưới tên phần, khối `---` hoặc bảng đầu tệp cho tên đề, môn, thời gian.
- Đáp án: Word gạch chân chữ cái, Markdown `*B.`, hoặc `Đáp án: B`, hoặc bảng sau `HẾT`. Các cách mâu thuẫn thì câu được đánh dấu cần rà.
- Đúng/sai: `*a)` là ý đúng. `#D.` giữ vị trí phương án khi tráo.
- `Đáp án: 3,14 ± 0,01`, `[[Hà Nội / Hanoi]]`, `Phương án trong hình: A-D`, `Loại: Ghép cặp` với `trái = phải`, `Loại: Sắp xếp` với các dòng `1.` `2.`.
- Ngữ liệu theo khoảng câu, chỗ trống đánh số, câu sắp xếp có ý a. b. c., mục `LỜI GIẢI` cuối đề. `\` đầu dòng để giữ nguyên dòng giống cấu trúc.
- ZIP gồm một tệp `.md` và ảnh; ZIP LaTeX tối đa 30 MB, ảnh lớn tự thu nhỏ.
- LaTeX: thêm mẫu `problem` / `proof` / `solution` với đáp án `{{{...}}}`. TikZ được dựng ở dịch vụ riêng (mục dưới). Một câu lỗi không dừng cả tệp.

Trả lời ngắn có đáp án là số được so theo giá trị: `2,5`, `2.50`, `+2,5` như nhau; `007` vẫn so như chữ. Bật phân biệt hoa thường thì so đúng cách viết.

## Bài nghe

Gắn MP3/M4A (tối đa 7 MB) vào ngữ liệu, chọn số lượt nghe. Lượt được đếm trong lượt làm trên máy chủ nên tải lại trang không thêm lượt. Giới hạn này chặn thao tác thông thường, không chống ghi âm lại. Không thêm migration.

## Khung đề tốt nghiệp

Trong **Thiết lập**, khung đặt thời lượng và điểm mỗi câu theo phần, hiện số câu còn thiếu cạnh tên phần.

## Dựng hình TikZ

Nhập ZIP LaTeX xong, hình được dựng một lần tự động; các lần sau bấm **Dựng hình**. Mã từng hình sửa được ở **Mã hình TikZ** trong câu. Hình lỗi không chặn hình khác và giữ ảnh cũ. Hình lời giải chưa dựng không chặn việc giao đề.

Web chỉ gửi nguồn LaTeX và ảnh liên quan tới dịch vụ `docker/quiz-tikz`, nhận PNG, kiểm lại rồi lưu như ảnh riêng của đề. Web không chạy TeX. Container không có đường ra Internet, không mount thư mục, không biến bí mật, hệ tệp chỉ đọc, người dùng thường, bỏ mọi capability, giới hạn CPU, RAM, tiến trình, dung lượng và 30 giây mỗi lần; `pdflatex` tắt shell-escape và chỉ đọc/ghi trong thư mục tạm.

```
cd docker/quiz-tikz
docker build -t hncode-quiz-tex:dev .
sh run-local.sh
docker network connect hncode-tikz <container web>
```

Đặt biến môi trường `QUIZ_TIKZ_URL=http://hncode-quiz-tikz:8080/` cho web. Không đặt thì nút dựng hình ẩn và giáo viên dán ảnh thay thế. Xem mục **AI và biên dịch TeX trên máy chủ** trước khi bật trên VPS.

## Quản lý theo đề

Đề là đơn vị làm việc. **Lấy câu có sẵn** trong trang soạn chép câu hoặc cả cụm từ đề mình quản lý hoặc từ ngân hàng, kèm bản sao ảnh; sửa nguồn về sau không đổi đề đã chép. Ngân hàng là một danh sách gồm câu lẻ và cụm đã lưu.

## Xem lại bài

Mức xem lại đặt theo **lần giao**: chỉ điểm tổng, điểm từng câu, hoặc đáp án và lời giải. Thời điểm: ngay sau khi nộp, khi học sinh hết lượt hoặc đề đã đóng (chờ cả bạn được gia hạn), hoặc từ một giờ đặt trước. Contest chỉ cho xem sau ca thi và khi kết quả đã công bố. Đổi được sau khi giao, áp dụng ngay cho bài đã nộp. Lần giao tạo trước khi có mục này dùng cài đặt trong phiên bản đề.

Học sinh thấy lại đề, câu trả lời của mình, bảng số câu để nhảy nhanh và lọc câu chưa đúng. Còn lượt thì có nút **Làm lại**. Khi còn câu tự luận chờ chấm, trang kết quả và báo cáo Contest hiện điểm phần đã chấm.

## Sau khi giao

Bảng **Các lần giao** ở thẻ cùng tên hoặc nút **Giao bài** có, cho mỗi nơi giao:

- **Sửa**: thời lượng, số lượt, điểm Bài học, giờ mở và đóng, mức xem lại, ẩn kết quả. Đổi được cả khi đã có người làm. Tăng thời lượng áp dụng cho bài đang làm; rút ngắn chỉ áp dụng lượt mới. Đến giờ đóng, bài đang làm được chốt. Chưa có lượt làm thì chuyển được sang bản đề mới nhất.
- **Gia hạn riêng**: mặc định cấp thêm phút/lượt/lượt nghe vào mức hiện có; số 0 giữ nguyên mức đã cấp. **Điều chỉnh** điền mức hiện tại để sửa tổng, **Bỏ gia hạn** có xác nhận. Form cũ bị chặn nếu mức gia hạn vừa thay đổi. Bài đang làm không bị cắt hạn đã cấp khi giảm mức gia hạn; giờ đóng chung vẫn có quy tắc riêng.
- **Ngừng giao / Mở lại** (Luyện tập, Bài học): ngừng thì chốt bài đang làm với đáp án đã lưu. Contest quản lý ở trang Contest.
- **Thống kê**: chọn lần giao và phiên bản; không trộn nội dung/thang điểm của các phiên bản. Có số lượt nộp, số học sinh, tỉ lệ đúng từng câu, phương án được chọn, câu bỏ trống và câu nghi sai đáp án (đa số chọn cùng một phương án khác đáp án).

**Sửa đáp án và chấm lại**: sửa đáp án trong trình soạn, rồi chọn câu và cách chấm: chỉ đáp án mới, nhận cả hai, hoặc cho điểm mọi bài. Xem trước số bài tăng, giảm điểm, ghi lý do rồi chấm lại. Nội dung câu đã làm giữ nguyên; chỉ đáp án, cách so và lời giải của phiên bản được đổi. Nhật ký lưu người sửa, lý do, đáp án trước và sau, điểm từng bài trước và sau. Điểm Bài học và Contest được cập nhật. Phiên bản đang dùng ở nơi giáo viên không quản lý được bỏ qua.

Chỉ áp đáp án mới khi nội dung câu, phương án, mục ghép và ngữ liệu còn tương thích; không đưa đáp án của phương án đã sửa chữ vào bản cũ. Trên `QUIZ_REGRADE_SYNC_LIMIT` lượt nộp (mặc định 500), áp dụng chấm lại chuyển sang Celery và trang báo trạng thái xử lý. Bước xem trước hiện còn đồng bộ. Form chấm tự luận có kiểm tra revision để không ghi đè kết quả người khác/chấm lại vừa lưu.

## Kho đề

Menu ⋯ ở từng đề: **Lưu trữ** (ẩn khỏi danh sách, xem lại bằng lọc **Lưu trữ**), **Khôi phục**, **Xóa** (chỉ đề chưa giao và chưa có lượt làm). Số câu, điểm hiện theo bản đang soạn.

Lưu trữ không ngừng các lần giao đang mở. Bản v2, dữ liệu demo, kết quả kiểm thử và hướng dẫn quay về bản cũ: [Bàn giao Quiz v2 ngày 26/11/2026](QUIZ_V2_BAN_GIAO_20261126.md).

## Làm bài: mạng, giờ và đăng nhập

- Mất mạng: đáp án chờ gửi được giữ trong trình duyệt, tải lại trang vẫn còn và tự gửi.
- Hết giờ: trang tự gửi trước 3 giây. Máy chủ nhận thêm 10 giây cho đáp án đang trên đường, không ghi đè đáp án mâu thuẫn với bản đã lưu, không nhận của lượt bị loại hay bị khóa.
- Hết phiên đăng nhập: trang báo và có liên kết đăng nhập ở thẻ mới, sau đó tự gửi tiếp.

## AI và biên dịch TeX trên máy chủ

Biên dịch LaTeX, in PDF, dựng hình và AI chạy bằng Celery (`judge.tasks.quiz_paper.run_quiz_job`, `QUIZ_JOBS_ASYNC = True`), không giữ tiến trình web. Trang gửi việc, nhận mã việc rồi hỏi lại tới khi xong; kết quả chỉ người gửi lấy được, lấy xong thì xóa, việc bỏ dở bị xóa sau 1 giờ. Mỗi người tối đa 6 việc chờ. Tải mã LaTeX vẫn chạy ngay trong yêu cầu.

- Cần worker Celery đang chạy. Muốn tách khỏi worker chấm bài, đặt `QUIZ_JOB_QUEUE` (hoặc biến môi trường cùng tên) và chạy thêm `celery -A dmoj_celery worker -Q <tên> -c 2`.
- Không có worker thì đặt `QUIZ_JOBS_ASYNC = False`: các việc chạy trong yêu cầu web, mỗi tiến trình tối đa `QUIZ_HEAVY_SLOTS` việc. Khi đó không nên bật trên VPS (uWSGI `harakiri = 60`).
- AI mặc định tắt (`QUIZ_AI_ENABLED = False`). Đặt `None` thì AI bật khi mục **Khóa AI** trong admin có khóa được chọn cho Quiz. Đặt `True` thì `OPENROUTER_API_KEY` cũng dùng được. Trần chi phí `QUIZ_AI_USD_PER_DAY`. Biên dịch TeX bật khi đặt `QUIZ_TIKZ_URL`.

## Thi thử và Contest ảo

Lượt tham gia ảo (Contest ảo, thi thử của Thư viện đề) làm được đề nhiều phần theo đồng hồ riêng của lượt đó và xem kết quả khi lượt kết thúc. Lượt xem (spectate) không làm bài. Thi thử tạo từ bộ đề có Quiz nhiều phần dùng đúng phiên bản và mức xem lại của nơi giao gốc; Quiz cũ (một phần) chưa dùng được trong thi thử.

## Bài nghe trên điện thoại

Bấm **Nghe bài** mở khóa âm thanh ngay trong lần chạm (Safari trên iPhone đòi điều này), tải bài nghe rồi phát. Lượt chỉ bị trừ khi bài đã phát; không ghi được lượt thì dừng phát. Tệp âm thanh trả theo đoạn (`Range`) như Safari cần. Giám thị hoặc giáo viên cấp thêm lượt nghe cho từng học sinh ở **Sửa lần giao → Cấp thêm lượt nghe** (cả trong Contest); học sinh tải lại trang để thấy lượt mới.

## Migration

`0296_quiz_delivery_lifecycle`: ràng buộc lần giao "tối đa một nơi" (cho phép xóa Bài học, Khóa học, Contest đã có đề), cột số câu, điểm, lưu trữ của bản nháp. `0297_quiz_delivery_rules`: giờ mở/đóng, mức và thời điểm xem lại của lần giao; bảng gia hạn riêng và nhật ký chấm lại. `0298_quiz_jobs`: bảng việc chạy nền, cột thêm lượt nghe. `0299_merge_quiz_main`: nối nhánh Quiz với main. Các cột mới có giá trị mặc định ở cơ sở dữ liệu nên mã cũ vẫn ghi được trong lúc chuyển.

## Chế độ LaTeX

Nhập ZIP/.tex, hoặc **⋯ → Soạn bằng LaTeX**, rồi chọn phạm vi **LaTeX**:

- Trái: danh sách tệp, trình soạn Ace (tô màu, gợi ý lệnh, tìm kiếm), menu **Chèn**, danh sách lỗi có giải thích và nhảy tới dòng.
- Phải: **PDF** biên dịch thật hoặc **Câu hỏi**. Bấm vào PDF để tới dòng nguồn, **→ PDF** để tới vị trí con trỏ (SyncTeX). Ctrl+Enter biên dịch; có chế độ tự động; tải PDF; đổi pdfLaTeX/XeLaTeX.
- Project giữ .tex, .sty, .cls, .bib và ảnh PNG/JPEG; thêm tệp, thêm ảnh, đặt file chính.
- **Cập nhật câu hỏi** đọc lại nguồn và so với lần đọc trước: câu không đổi giữ bản hiện có, câu đã sửa tay được hỏi trước khi thay, hình TikZ đã dựng được giữ.

Biên dịch chạy trong container `docker/quiz-tikz` (image khoảng 3,9 GB, TeX Live của Debian 12). Không có `ex_test.sty`: project dùng ex_test cần kèm tệp .sty. Trình soạn Ace và ô công thức MathLive tải từ CDN khi dùng.

## Phím tắt trang soạn

Ctrl+S lưu, Ctrl+B/I/U định dạng, Ctrl+M công thức, Ctrl+Enter thêm câu, Alt+↑/↓ đổi câu, Enter sang phương án kế. Bấm chữ cái để chọn đáp án. Dán cả câu vào câu trống sẽ tự tách.

## Nhập đề và bộ mẫu ngày 26/11/2026

[Hướng dẫn giáo viên: Word, Markdown, LaTeX/Overleaf](QUIZ_NHAP_DE_HUONG_DAN.md).
Có 17 mẫu xem trên trang và tải về, bảng rà theo phần và xác nhận trước khi bổ sung
hoặc thay toàn bộ bản nháp. [Bàn giao và hồ sơ kiểm thử](QUIZ_NHAP_DE_BAN_GIAO_20261126.md).

Rà font chữ, bảng, điều khiển và màn hình làm bài:
[Báo cáo giao diện ngày 26/11/2026](QUIZ_RA_SOAT_GIAO_DIEN_20261126.md).

[Bảng danh sách, bộ lọc và menu thao tác](QUIZ_BANG_VA_BO_LOC_20261126.md):
tìm theo lĩnh vực, kiến thức, kỳ thi và bảng thi có sẵn; menu nổi không làm
giãn hàng, bảng quản lý và luyện tập dùng cùng thiết kế.

[AI và rà soát đề ngày 26/11/2026](QUIZ_AI_RA_SOAT_20261126.md): kiểm đầu ra
theo cấu trúc thật, giữ đề gốc, tự phát hiện lỗi, lọc câu cần xử lý, gợi ý đáp
án còn thiếu và hồ sơ thử Word/Markdown/LaTeX trên local.

Quy trình hiện tại: [AI tự chỉnh toàn đề, ghi nhật ký, giáo viên xác nhận một lần](QUIZ_AI_TOAN_DE_20261126.md).
Không còn yêu cầu nhận gợi ý và duyệt từng câu.

[Nhập bộ đề ThinkMath và kiểm tra ZIP ngày 26/11/2026](QUIZ_THINKMATH_IMPORT_20261126.md):
form tên/phân loại luôn hiển thị, hướng dẫn ở cột trái; đọc mẫu ThinkMath và
chọn từng đề từ ZIP nhiều nguồn, cùng các link demo và giới hạn ảnh/đáp án.
