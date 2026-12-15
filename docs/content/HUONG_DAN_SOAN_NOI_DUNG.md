# Hướng dẫn soạn nội dung (V1)

Tài liệu cho giáo viên, quản trị viên và AI soạn nội dung trên HNCode. Chỉ mô tả
những gì **đã triển khai và đã kiểm thử** ở V1. Cú pháp như `:::array`,
`:::simulation` trong đặc tả dài hạn **chưa có**, đừng dùng.

Mọi nơi trên website dùng chung một trình soạn thảo (khung Markdown có nút xem
trước) và một bộ hiển thị. Bản xem trước đi qua đúng bộ lọc của bản xuất bản,
nên thứ gì hiện trong xem trước cũng là thứ người đọc thấy.

## 1. Chọn cách viết

| Nhu cầu | Cách viết |
|---|---|
| Đề bài, lời giải, bài viết thông thường | Markdown như hiện tại |
| Hình minh họa tĩnh (sơ đồ, mảng, đồ thị nhỏ) | Ảnh tải lên, hoặc khối ` ```svg ` |
| Trang trình bày tự do (giới thiệu, thông báo nhiều khối) | Chế độ HTML: dòng đầu `<!-- format: html -->` |
| Hình tương tác (bấm, kéo, chạy từng bước) | Widget HTML/CSS/JS đã duyệt, nhúng bằng khối ` ```widget ` |

**Nơi dùng được cú pháp mới (profile `rich`):** lời giải (editorial), bài viết
blog/tin tức/feed, bài học, giới thiệu khóa học, flatpage Markdown. Ở **mọi nơi
khác** (đề bài, contest, bình luận, chat, ticket, hồ sơ, quiz, tổ chức, trang
duyệt bài chờ của tổ chức) nội dung hiển thị y như trước V1: ` ```svg ` và
` ```widget ` chỉ là khối code, dòng `<!-- format: html -->` bị bỏ qua, CSS
flex/grid bị lọc.

Không cần viết lại cả bài bằng HTML chỉ để thêm một hình tương tác: viết bài
bằng Markdown và nhúng widget.

## 2. Markdown (mặc định)

Giữ nguyên toàn bộ cú pháp đang dùng:

- Công thức: `$a_i$`, `$$ ... $$`, hoặc khối ` ```math `.
- Bảng, danh sách, chú thích cuối trang, danh sách định nghĩa.
- Khung ghi chú: `!!! note "Tiêu đề"`, `!!! question`, `!!! warning`...
- Khối thu gọn: `??? note "Tiêu đề"` (đóng sẵn), `???+ note` (mở sẵn).
- Tab: `=== "C++"` / `=== "Python"`.
- Code có tô màu: ` ```cpp `, ` ```python `...; ví dụ vào/ra: ` ```sample `.
- Ảnh: `![mô tả](đường-dẫn)`; ảnh tự có phóng to khi bấm.
- YouTube, Google Docs/Drive/Maps nhúng qua `<iframe>` (chỉ các host trong
  `IFRAME_ALLOWED_HOSTS`).
- HTML đơn giản xen trong Markdown vẫn được (`<sub>`, `<center>`, `<div style="...">`).

Bị lọc bỏ ở mọi nơi: `<script>`, `<style>`, `<form>`, `<object>`, thuộc tính
`on...=`, liên kết `javascript:`, `url(...)` trong CSS, và các thuộc tính CSS
định vị (`position`, `z-index`, `transform`...).

## 3. Hình SVG tĩnh: khối ` ```svg `

````markdown
```svg
<svg viewBox="0 0 300 60" width="300" height="60">
  <title>Mô tả ngắn cho người đọc màn hình</title>
  <rect x="5" y="15" width="80" height="30" fill="#e7f5ff" stroke="#1971c2"/>
  <text x="45" y="35" text-anchor="middle">Học</text>
</svg>
```
````

- Hình hiển thị như một ảnh: không chạy script, không tải tài nguyên ngoài.
- Chỉ dùng được ở nội dung `rich` (mục 1); ở đề bài, muốn có hình thì tải ảnh
  (PNG/SVG) lên và chèn bằng `![...](...)`.
- `<title>` trong SVG trở thành văn bản thay thế (alt). Nên luôn có.
- Tối đa 200 KB mỗi hình (`CONTENT_SVG_MAX_BYTES`). Không dùng `<!DOCTYPE>` hay
  `<!ENTITY>`.
- Ảnh nằm trên nền trắng (kể cả chế độ tối): vẽ chữ/nét màu đậm.
- Không dùng phông ngoài, ảnh ngoài hay `<foreignObject>`: chúng không hiển thị.
- Vì là ảnh nên chữ trong SVG không chọn/tìm kiếm được; nội dung quan trọng hãy
  viết thêm thành văn bản.

## 4. Chế độ HTML

Đặt **đúng ở dòng đầu tiên** của nội dung:

```html
<!-- format: html -->
<div class="html-verbatim" style="display: flex; flex-wrap: wrap; gap: 12px;">
  <div style="flex: 1 1 220px; border: 1px solid #cbd2d9; padding: 12px;">...</div>
</div>
```

- Nội dung không qua Markdown nữa: không tự xuống dòng thành `<br>`, thụt lề
  không thành khối code, `*` không thành in nghiêng.
- Vẫn qua cùng bộ lọc an toàn như Markdown. Chế độ HTML **không** cho chạy
  JavaScript và không cấp thêm quyền nào.
- CSS chỉ viết trong thuộc tính `style`. Được dùng: màu, chữ, nền màu, viền,
  khoảng cách, kích thước, `display`, flex/grid (`flex`, `flex-wrap`, `gap`,
  `grid-template-columns`, `justify-content`, `align-items`...). Không có
  `<style>`, không có `position`.
- Nội dung dài quá 512 KB ký tự (`CONTENT_HTML_MODE_MAX_CHARS`) không dùng chế
  độ HTML mà render như Markdown.
- `<svg>` viết trực tiếp trong chế độ HTML (tối đa 50 hình,
  `CONTENT_SVG_MAX_PER_PAGE`) được tự đổi thành ảnh như khối
  ` ```svg `.
- Bọc trong `<div class="html-verbatim" style="...">` nếu muốn phông/cỡ chữ của
  khối ngoài áp dụng cho cả tiêu đề bên trong.
- Công thức trong chế độ HTML: `<span class="arithmatex">\(x^2\)</span>`.
- Khối ` ```svg `, ` ```widget ` **không** dùng được trong chế độ HTML (đó là cú
  pháp Markdown). Muốn nhúng widget, viết bài bằng Markdown.

Flatpage còn có định dạng riêng "HTML / Django template" (không lọc, chỉ quản
trị viên dùng); V1 không thay đổi định dạng đó.

## 5. Hình tương tác (widget)

### 5.1. Widget là gì

Một tài liệu HTML **tự chứa** (HTML + `<style>` + `<script>` viết trực tiếp,
không tải gì từ ngoài), được quản trị viên duyệt, rồi nhúng vào bài bằng tên
(slug). Widget chạy trong khung cách ly:

- không đọc được cookie, phiên đăng nhập, localStorage của website;
- không đọc/sửa được trang chứa nó;
- không gọi mạng (`fetch`, ảnh ngoài, phông ngoài, form đều bị chặn);
- không mở cửa sổ mới, không chuyển trang;
- chỉ được báo chiều cao cho trang cha (tối đa 2000 px).

Người đọc thấy bản tĩnh trước, bấm **"Chạy minh họa tương tác"** thì widget mới
chạy; bấm **"Dừng"** để tắt (gỡ hẳn khung). Một trang chạy tối đa 3 widget cùng
lúc; chạy cái thứ tư thì cái chạy sớm nhất tự dừng.

### 5.2. Tạo và duyệt (quản trị viên)

1. Admin → **Minh họa tương tác** → Thêm.
2. Điền: slug (chữ thường, số, `-`, `_`), tiêu đề, **tài liệu HTML**, **bản tĩnh
   thay thế** (Markdown; nên có số liệu/hình tĩnh tương đương), chiều cao ban đầu.
3. Lưu. Khung "xem thử trong sandbox" ở trang sửa chạy đúng phiên bản vừa lưu,
   trong cùng sandbox như người đọc.
4. Người có quyền **"Approve interactive figures"** mở trang sửa của widget,
   chạy thử trong khung sandbox, đối chiếu mã, rồi bấm nút **"Approve revision N
   as previewed above"** ngay dưới khung đó (kèm 16 ký tự đầu mã SHA-256 của
   tài liệu). Nút gắn với đúng phiên bản N và đúng nội dung (SHA-256) đang hiển
   thị: nếu mã khác đi sau khi trang được mở, việc duyệt bị từ chối và phải xem
   lại. Không có duyệt
   hàng loạt.
5. Mỗi lần sửa tài liệu HTML, số phiên bản tăng và widget **tự hết duyệt**:
   người đọc thấy thông báo "không khả dụng" cho tới khi duyệt lại. Sửa tiêu đề,
   bản tĩnh hoặc chiều cao không cần duyệt lại.
6. Tắt khẩn cấp một widget: bỏ chọn **bật** (hoặc hành động "Tắt"): mọi trang
   chỉ còn bản tĩnh, không còn nút chạy, và địa chỉ sandbox trả 404. Ai được
   sửa widget cũng tắt được; **bật lại** chỉ người có quyền duyệt.

Lịch sử sửa và duyệt nằm ở nút "Lịch sử" của admin (django-reversion và nhật ký
admin). Không khôi phục (revert) được từ Lịch sử: muốn quay lại bản cũ, chép HTML
cũ vào form rồi lưu; đó là phiên bản mới và phải duyệt lại.

Khi duyệt, kiểm tra:

- không có dữ liệu đề thi/lời giải bị hạn chế trong mã;
- **widget không tự điều hướng**: tìm `location`, `href`, `<a `, `<meta`,
  `http-equiv`, `refresh`, `open(`, `submit`, `URL` trong mã. Sandbox chặn
  `fetch`, ảnh ngoài, form, popup và đổi trang cha, nhưng không chặn khung tự
  chuyển sang trang khác (`location = 'https://...?data=...'`), nên dữ liệu
  người đọc nhập có thể bị gửi đi theo URL. Trang sẽ gỡ khung khi phát hiện
  điều này, nhưng request đã đi rồi: duyệt mã là lớp bảo vệ chính;
- không giả giao diện đăng nhập hay điều hướng của website;
- có bản tĩnh dùng được, chạy được trên điện thoại.

Nội dung do AI sinh **không** được duyệt tự động.

### 5.3. Nhúng vào bài

````markdown
Minh họa:

```widget
tram-k-nhom
```
````

Nơi widget được phép chạy (profile `rich`): **lời giải (editorial), bài viết
blog/tin tức, bài học, giới thiệu khóa học, flatpage Markdown**.

Các nơi khác (profile `basic`): **đề bài, contest, bình luận, chat, ticket, hồ
sơ, quiz, giới thiệu tổ chức, trang duyệt bài chờ của tổ chức**. Ở đó khối
` ```widget ` chỉ là một khối code. Bản in lời giải in bản tĩnh của widget.

Bài blog của tổ chức (thành viên, kể cả học sinh, có thể viết) dùng `rich` khi
đã xuất bản: tác giả chỉ tham chiếu được widget **đã duyệt**, chạy trong
sandbox, nên việc này tương đương đặt một liên kết tới hình đã duyệt. Trang
duyệt bài chờ dùng `basic`.

Toàn website chỉ chạy widget khi `CONTENT_WIDGETS_ENABLED = True` trong cấu hình.
Khi tắt, mọi widget hiện bản tĩnh.

### 5.4. Viết widget

- Một file HTML hoàn chỉnh, không `<script src>`, `<link>` hay ảnh/phông từ URL.
  Ảnh nhỏ nhúng bằng `data:`; thư viện cần dùng phải chép thẳng vào file (tối
  đa 512 KB cả file).
- Không dùng `eval`, `new Function` (bị chặn). Web Worker tạo từ `Blob` được phép.
- Không cần (và không thể) dùng cookie, localStorage, `fetch`, `alert`, `window.open`, form.
- Tự kiểm tra dữ liệu nhập (số nguyên, giới hạn kích thước) và báo lỗi rõ ràng.
- Số lớn vượt $2^{53}$: dùng `BigInt`.
- Nền trắng, chữ đậm (khung widget luôn nền trắng). Bố cục co theo chiều rộng
  (điện thoại ~360 px). Có `aria-label`/`aria-live` cho nút và trạng thái;
  tôn trọng `prefers-reduced-motion`; dừng hoạt ảnh khi `document.hidden`.
- Chiều cao được báo tự động khi nội dung lớn lên; không cần tự `postMessage`.

Ví dụ đầy đủ: [examples/tram-k-nhom.html](examples/tram-k-nhom.html) (bản tĩnh:
[examples/tram-k-nhom.fallback.md](examples/tram-k-nhom.fallback.md)).

## 6. Ví dụ có sẵn

| File | Nội dung |
|---|---|
| [examples/sol-hai-con-tro.md](examples/sol-hai-con-tro.md) | Lời giải: công thức, SVG hai con trỏ, code C++, nhúng widget |
| [examples/bai-viet-mau.md](examples/bai-viet-mau.md) | Bài viết: ảnh, bảng, khối thu gọn, khung lưu ý |
| [examples/trang-html-tinh.html](examples/trang-html-tinh.html) | Trang HTML tĩnh responsive (flex) có SVG |
| [examples/tram-k-nhom.html](examples/tram-k-nhom.html) | Widget: đoạn k nhóm gần trạm, nhập dữ liệu, chạy từng bước |
| [examples/kiem-thu-sandbox.html](examples/kiem-thu-sandbox.html) | Widget kiểm thử bảo mật (chỉ dùng trên staging, xem BAO_CAO_V1 mục 6) |

Các ví dụ này được render trong test tự động (`judge/tests/test_content_system.py`).

## 7. Prompt mẫu cho AI soạn nội dung (V1)

```text
Bạn soạn nội dung cho website HNCode. Trả về Markdown theo quy ước sau:
- Công thức LaTeX trong $...$ hoặc $$...$$. Code trong ```cpp / ```python;
  ví dụ vào/ra trong ```sample. Ghi chú dùng !!! note / ??? note "Tiêu đề".
- Hình minh họa tĩnh: một khối ```svg chứa <svg viewBox=... width=... height=...>
  có <title> mô tả; chỉ dùng hình cơ bản, chữ màu đậm trên nền trắng; không ảnh
  hay phông ngoài, không <script>, không <foreignObject>, dưới 200 KB.
- Không dùng <script>, <style>, sự kiện on..., position/z-index, và không dùng
  cú pháp :::component (chưa được hỗ trợ).
- Nếu cần hình tương tác: viết RIÊNG một file HTML tự chứa (CSS/JS inline, không
  tải tài nguyên ngoài, không fetch/cookie/localStorage/eval, kiểm tra dữ liệu
  nhập, nền trắng, co giãn theo chiều rộng, có aria-label) cùng một bản tĩnh
  Markdown tương đương; trong bài chỉ đặt
  ```widget
  <slug-đề-xuất>
  ```
  Widget sẽ được người duyệt kiểm tra trước khi bật.
- Không đưa lời giải, test ẩn hay dữ liệu đề thi chưa công bố vào widget.
```
