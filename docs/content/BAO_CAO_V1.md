# Báo cáo bàn giao: Hệ thống nội dung V1

Nhánh `codex/mrtee-hncode-content-v1`, tách từ `origin/main` a6a2821.
Phạm vi: Phần 0 của `CONTENT_SYSTEM_SPEC_V1_V2_V3.md`. V2/V3 chưa làm.

Hướng dẫn cho người soạn: [HUONG_DAN_SOAN_NOI_DUNG.md](HUONG_DAN_SOAN_NOI_DUNG.md).

## 1. Trạng thái

| Hạng mục | Trạng thái |
|---|---|
| Markdown hiện có (dialect, LaTeX, sample, admonition, details, tab...) | **Hoàn thành**, giữ nguyên; 391 nội dung thật render giống hệt trước |
| Editor dùng chung + xem trước cùng chính sách | **Hoàn thành** (dùng lại `HeavyPreviewPageDownWidget`; xem trước blog tổ chức chuyển sang `blog_preview` để khớp profile) |
| Profile theo loại nội dung (`basic` / `rich`) | **Hoàn thành**; sau review #209, `basic` chính là renderer trước V1 (mọi cú pháp mới chỉ có ở `rich`) |
| SVG tĩnh (khối ` ```svg `, `<svg>` trong chế độ HTML) | **Hoàn thành** |
| Chế độ HTML tĩnh (`<!-- format: html -->`) + CSS bố cục flex/grid | **Hoàn thành** |
| Widget HTML/CSS/JS trong sandbox: model, duyệt, endpoint, loader | **Đã cài đặt, đã kiểm thử bảo mật, đang TẮT** (`CONTENT_WIDGETS_ENABLED = False`) chờ chạy checklist mục 6 trên môi trường thật |
| Mermaid | **Hoãn** (theo thống nhất): thư viện ~2–3 MB; SVG do AI sinh thay thế |
| Domain riêng cho widget | **Chưa làm** (theo thống nhất): dùng cùng host + CSP `sandbox`; xem mục 8 |
| Markdown Enhanced, Visualization/Simulation Engine, Visual Builder | Ngoài phạm vi V1 |

## 2. Kiến trúc

### Hiện trạng (trước V1)

Website đã có sẵn phần lõi dùng chung:

- **Một renderer**: `judge/markdown.py` (Python-Markdown + pymdownx → bleach
  allowlist + lọc CSS tinycss2 → hậu xử lý BeautifulSoup: lazy-load, phóng to ảnh,
  link ngoài, allowlist iframe, chặn `url()` trong CSS). Filter Jinja `markdown`
  dùng ở ~75 chỗ: đề, lời giải, blog, bài học, khóa học, contest, quiz,
  flatpage, bình luận, chat, ticket, hồ sơ...
- **Một editor**: `HeavyPreviewPageDownWidget`; xem trước gọi server và render
  bằng chính filter trên.
- KaTeX chỉ tải khi trang có công thức; CSP trang chính chỉ có `frame-src`.

### Sau V1

```text
Nội dung (Problem / Solution / BlogPost / Lesson / Course / FlatPage ...)
        │  trường text sẵn có, không đổi schema
        ▼
markdown(value, lazy_load, profile="basic" | "rich")      judge/markdown.py
        │
        ├─ basic: instance Markdown cấu hình gốc → bleach + CSS allowlist gốc
        │         → hậu xử lý như cũ  (y hệt trước V1, dừng ở đây)
        │
        └─ rich:
           ├─ dòng đầu "<!-- format: html -->" và ≤ 512 KB ? ── bỏ qua Markdown
           │                         <svg> → placeholder (quét tuyến tính, ≤ 50)
           └─ instance Markdown có thêm fence ```svg / ```widget → placeholder
        ▼
bleach (allowlist như cũ; CSS thêm flex/grid) → hậu xử lý như cũ
        ▼
thay placeholder (id có nonce ngẫu nhiên mỗi lần render) bằng markup tin cậy:
   svg    → <figure><img src="data:image/svg+xml;base64,..."></figure>
   widget → bản tĩnh (Markdown rich, không lồng widget); nếu cờ bật + widget bật:
            thêm nút "Chạy" + <script src=content-widget.js> (1 lần/văn bản)
        ▼
Người đọc bấm "Chạy" → <iframe sandbox="allow-scripts"
                          src="/content-widget/<slug>/<rev-đã-duyệt>/">
                       → judge/views/content_widget.py trả HTML widget với
                         CSP "sandbox allow-scripts; default-src 'none'; ..."
```

Điểm tái sử dụng: parser, bleach allowlist, bộ lọc CSS, hậu xử lý, editor,
endpoint xem trước, django-reversion và nhật ký admin cho audit, hệ quyền Django,
cách tải-khi-cần của KaTeX, `content-description.scss`.

Không thêm dependency. Một migration additive (`0307_content_widget`: tạo bảng
`judge_contentwidget`).

## 3. File thay đổi

| File | Thay đổi |
|---|---|
| `judge/markdown.py` | profile, chế độ HTML, fence `svg`/`widget`, placeholder có nonce, thuộc tính CSS flex/grid; `render_content_html()` dùng chung |
| `judge/jinja2/markdown/__init__.py` | filter nhận `profile` |
| `judge/models/content_widget.py`, `judge/models/__init__.py` | model `ContentWidget` (+ reversion) |
| `judge/migrations/0307_content_widget.py` | tạo bảng |
| `judge/admin/content_widget.py`, `judge/admin/__init__.py` | admin: soạn, xem thử sandbox, duyệt, tắt/bật |
| `judge/views/content_widget.py`, `dmoj/urls.py` | endpoint `/content-widget/<slug>/<rev>/` |
| `resources/content-widget.js` | loader click-to-run, nhận `resize` có kiểm tra |
| `resources/content-description.scss` | style hình SVG, khung widget, bản in |
| `dmoj/settings.py` | `CONTENT_WIDGETS_ENABLED=False`, các giới hạn |
| `judge/forms.py` | xem trước blog tổ chức dùng `blog_preview` |
| 11 template | bật `profile="rich"` cho lời giải, blog, feed, bài học, khóa học, flatpage, bookmark, xem trước blog/lời giải |
| `locale/vi/LC_MESSAGES/django.po` | 34 chuỗi mới |
| `judge/tests/test_content_system.py` | 44 test |
| `docs/content/` | báo cáo, hướng dẫn, ví dụ |

## 4. Chính sách

### Profile

| Profile | Nơi dùng | Khối ` ```widget ` |
|---|---|---|
| `basic` (mặc định) | đề bài, contest, bình luận, chat, ticket, hồ sơ, quiz, tổ chức, trang duyệt bài chờ của tổ chức | không có gì mới: ` ```svg `/` ```widget ` là khối code, không chế độ HTML, CSS allowlist gốc, không truy vấn DB |
| `rich` | lời giải (cả bản in), blog/feed, bài học, khóa học, flatpage Markdown, bookmark, xem trước blog/lời giải | SVG, chế độ HTML, CSS flex/grid; widget: bản tĩnh + nút chạy (nếu cờ bật) |

Hai profile dùng **cùng** allowlist thẻ/thuộc tính. `basic` không đổi một byte
so với trước V1, nên nội dung cũ, bình luận và chat không bị ảnh hưởng, và các
endpoint xem trước không đăng nhập (`comment_preview`...) không tiếp cận được
phần xử lý mới.

Bài blog của tổ chức do thành viên (kể cả học sinh) viết được render `rich` khi
đã xuất bản: chấp nhận có chủ đích, vì tác giả chỉ *tham chiếu* được widget đã
duyệt chạy trong sandbox. Trang duyệt bài chờ (`organization/blog/pending.html`)
dùng `basic`.

### Widget

- Chỉ phục vụ **revision đã duyệt**; sửa HTML → revision tăng → hết duyệt.
- Quyền: `judge.change_contentwidget` (soạn, xem thử bản hiện tại, tắt),
  `judge.approve_contentwidget` (duyệt, bật lại). Gán cho nhóm admin/giáo viên
  tin cậy; không gán cho người dùng thường.
- **Duyệt gắn với nội dung.** Nút duyệt trên trang sửa mang số revision và
  SHA-256 của HTML đang hiển thị (`/admin/judge/contentwidget/<id>/approve/<rev>/<sha256>/`,
  chỉ POST). View khóa dòng (`select_for_update`) và chỉ duyệt khi cả hai còn
  khớp; lưu `approved_sha256`. `is_approved` đòi revision **và** hash HTML hiện
  tại khớp bản đã duyệt, nên mọi cách đổi HTML (kể cả ghi thẳng DB) đều làm mất
  duyệt. Số revision chỉ còn là tên gọi và để làm mới cache. Không có duyệt
  hàng loạt.
- Lưu cả form chạy trong transaction có khóa dòng: số revision tăng tuần tự,
  và các cột duyệt luôn lấy lại từ DB (chỉ view duyệt ghi chúng).
- **Không revert/recover từ Lịch sử.** django-reversion ghi thẳng snapshot (bỏ
  qua `save()`), khôi phục cả revision, trạng thái duyệt và `is_enabled`. Các
  view `revision`/`recover`/`recoverlist` trả 403; lịch sử vẫn xem được, muốn
  quay lại bản cũ thì chép HTML vào form và lưu (thành revision mới, phải duyệt).
- Ai có thể *tham chiếu* widget trong bài? Mọi tác giả nội dung `rich`. Widget
  là mã đã duyệt, không gắn với bài/đề nào, không chứa dữ liệu riêng tư; tham
  chiếu nó tương đương đặt một liên kết. Quyền xem bài vẫn theo bài.
- Kill switch: toàn cục `CONTENT_WIDGETS_ENABLED`; từng widget `is_enabled`. Cả
  hai đều giữ bản tĩnh, endpoint trả 404.
- Giới hạn: HTML ≤ 512 KB; ≤ 10 widget được phân giải mỗi văn bản; ≤ 3 iframe
  chạy cùng lúc mỗi trang; chiều cao 80–2000 px; ≤ 10 tin `resize`/giây/iframe.

### Header endpoint widget

```text
Content-Security-Policy: sandbox allow-scripts; default-src 'none';
  script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:;
  font-src data:; media-src data: blob:; worker-src blob:; connect-src 'none';
  frame-src 'none'; child-src blob:; manifest-src 'none'; form-action 'none';
  base-uri 'none'; frame-ancestors 'self'
Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), ...
X-Content-Type-Options: nosniff
Referrer-Policy: no-referrer
Cross-Origin-Resource-Policy: same-origin
Cache-Control: private, max-age=300   (bản xem thử của người duyệt: no-store)
```

`unsafe-inline` chỉ nằm trong CSP của tài liệu widget (origin opaque), **không**
đụng tới CSP trang chính.

## 5. Kiểm thử

| Bộ | Kết quả |
|---|---|
| `judge.tests.test_content_system` (mới, 44 test: legacy, 9 vector XSS × 2 chế độ, SVG, chế độ HTML, widget, endpoint, admin, file ví dụ) | **44/44 đạt** |
| Test Markdown sẵn có (iframe, inline style, caption, flatpage, AI) | 64/64 đạt (trước và sau) |
| Toàn bộ `judge.tests` | 1982/1987 đạt; **5 lỗi có sẵn trên `origin/main`** (`test_exam_library_navigation`, `test_grades_live_refresh` ×3, `test_lesson_problem_page`): chạy lại trên `origin/main` sạch cho đúng 5 lỗi đó |
| Regression nội dung thật: render bằng renderer cũ (origin/main) và mới, profile `basic` và `rich` | DB local: 102 nội dung (đề, lời giải, blog, contest, bài học, flatpage); DB QA: 289 (đề, lời giải). **0 khác biệt** |
| Sandbox trên trình duyệt thật (Edge/Chromium headless, header lấy từ chính code, loader thật, 3 widget trên một trang) | xem bảng dưới |
| `ruff` 0.9.4, `black` 26.3.1 | sạch |

Kết quả widget tấn công chạy trong sandbox (cả 3 instance giống nhau):

| Thử | Kết quả |
|---|---|
| `self.origin` | `null` (opaque) |
| `document.cookie`, `localStorage`, `sessionStorage`, `indexedDB`, `serviceWorker` | chặn (SecurityError) |
| `parent.document`, `parent.location` | chặn |
| `top.location = ...` | chặn (không có allow-top-navigation) |
| `window.open` | chặn (trả `null`) |
| `eval` | chặn (EvalError) |
| `fetch('/')`, `fetch` ngoài, `fetch` kèm credentials | chặn bởi `connect-src 'none'`; không request `fetch` nào tới server |
| ảnh ngoài | chặn bởi `img-src` |
| submit form | chặn (không có allow-forms); không request tới server |
| 50 tin `resize` 100000 px + tin giả `navigate` | chiều cao bị kẹp ở 2000 px; tin lạ bị bỏ qua |
| DOM trang cha sau khi chạy | nguyên vẹn |
| Nút Dừng | gỡ iframe (3 → 2) |
| Trước khi bấm | 0 iframe trên trang |

Widget ví dụ `tram-k-nhom` đã đối chiếu với brute-force: ví dụ đề bài (chi phí 6,
đoạn [4, 8, 9]), tọa độ trùng, tọa độ âm, k = 0, mảng rỗng, ±10^9.

Chưa kiểm tra: Firefox/Safari (CSP `sandbox` và iframe sandbox là chuẩn chung,
nhưng chưa chạy thực tế); trình duyệt di động thật; toàn bộ trang Django thật
có widget chạy (môi trường local không tạo được DB demo riêng; phần HTML render
và header đã có unit test, phần trình duyệt chạy trên harness dùng đúng header
và loader).

### Hiệu năng

- Trang Markdown thường: **không tải thêm JS**. `content-widget.js` (~4 KB) chỉ
  được chèn khi văn bản có widget chạy được. SVG là ảnh `data:` nên không thêm
  request. CSS thêm ~90 dòng SCSS vào `content-description.css` sẵn có.
- Thời gian render (289 văn bản QA × 5 vòng, xen kẽ thứ tự, trung vị): cũ 5,36 s;
  mới `basic` 5,51 s; mới `rich` 5,38 s. Chênh lệch trong biên nhiễu (~±3%).
- Widget không tạo iframe trước khi người đọc bấm; dừng = gỡ iframe; `pagehide`
  gỡ toàn bộ.

## 6. Security gate: checklist trước khi bật `CONTENT_WIDGETS_ENABLED`

1. Deploy nhánh lên staging, chạy `migrate` (0307).
2. Xác nhận reverse proxy **không** ghi đè/bỏ header `Content-Security-Policy`
   của `/content-widget/...` và không cache chung route này
   (`curl -I https://<host>/content-widget/<slug>/<rev>/`).
3. Tạo widget ví dụ `tram-k-nhom` (HTML: `examples/tram-k-nhom.html`, bản tĩnh:
   `examples/tram-k-nhom.fallback.md`), duyệt, bật cờ trên staging.
4. Nhúng vào một lời giải; kiểm tra trên Chrome, Firefox, Safari/iOS: chạy,
   dừng, nhiều widget, chế độ tối, điện thoại, bản in.
5. Thử một widget tự điều hướng (`location = 'https://example.com/'`) và xác nhận
   khung bị gỡ, trang bài viết không hiển thị trang ngoài.
6. Tạo thêm một widget kiểm thử từ `examples/kiem-thu-sandbox.html` (nó thử đọc
   cookie/localStorage/trang cha, gọi fetch, mở popup, submit form và tự liệt kê
   kết quả trong khung), duyệt **chỉ trên staging**, chạy và xác nhận mọi dòng là
   `blocked` (riêng `origin` là `null`, `window.open` trả `null`) trên **cả ba**
   trình duyệt. Xóa widget này sau khi kiểm tra.
7. Chỉ gán `approve_contentwidget` cho người được tin cậy.
8. Bật `CONTENT_WIDGETS_ENABLED = True` trong `local_settings.py` production.

Đến khi xong 1–7: giữ cờ tắt. Markdown, SVG, chế độ HTML và bản tĩnh của widget
vẫn hoạt động bình thường khi cờ tắt.

## 7. Rollout / rollback

- Rollout: deploy code + `migrate`; không cần build thêm ngoài quy trình
  SCSS/collectstatic sẵn có; không cần backfill. Cờ widget mặc định tắt.
- Tắt nhanh widget: `CONTENT_WIDGETS_ENABLED = False` (toàn cục) hoặc bỏ chọn
  "bật" ở từng widget (không cần deploy).
- Rollback code: revert nhánh. Nội dung có ` ```svg `/` ```widget ` khi đó hiển
  thị thành khối code; nội dung có `<!-- format: html -->` quay lại render như
  Markdown có HTML. Không mất dữ liệu nguồn.
- Rollback DB: `python manage.py migrate judge 0306` (xóa bảng widget; sao lưu
  trước nếu đã có widget thật).

## 8. Hạn chế, rủi ro và việc còn lại

- **Cùng host thay vì domain riêng.** Request tải tài liệu widget là điều hướng
  cùng site nên trình duyệt *gửi* cookie phiên kèm theo; server không dùng chúng
  và tài liệu (origin opaque) không đọc được chúng. Nếu sau này cần thêm một lớp,
  đặt endpoint trên domain riêng không chung cookie: chỉ cần đổi URL trong
  `ContentWidget.frame_url` và regex kiểm tra trong `content-widget.js`, thêm
  host vào `frame-src`.
- **Widget tự điều hướng.** CSP không chặn được việc khung tự chuyển trang
  (`location = ...`, `<meta http-equiv=refresh>`, bấm `<a href>`): dữ liệu người
  đọc nhập trong widget có thể bị gửi đi theo URL. Loader gỡ iframe ngay khi có
  sự kiện `load` thứ hai, nên trang ngoài không hiện trong bài, nhưng request đã
  đi. Lớp bảo vệ chính là duyệt mã (checklist trong HUONG_DAN mục 5.2). Nhận
  định "không request nào từ widget tới server" ở bản trước chỉ đúng với
  `fetch`, ảnh ngoài và form.
- Sandbox không giới hạn CPU/RAM: widget vòng lặp vô hạn vẫn có thể làm chậm
  tab; nút Dừng gỡ iframe nhưng không đảm bảo cứu được tab đang treo. Click-to-run
  và duyệt mã là biện pháp chính.
- SVG hiển thị dạng ảnh: không chọn được chữ, không đổi màu theo chế độ tối (đã
  đặt nền trắng).
- **Rủi ro có từ trước (ngoài V1):** bleach cho phép thuộc tính `id`/`name` ở mọi
  nơi, kể cả bình luận, nên có thể bị DOM clobbering. Đề xuất xử lý riêng (thêm
  tiền tố cho `id` do người dùng viết, bỏ `name` ngoài `input`).
- `msgfmt --check` báo lỗi plural ở dòng 7992 của `django.po`: có sẵn trên
  `origin/main`, không do V1; biên dịch thường vẫn đạt.
- **Migration `0307`** trùng số với PR #207 (`0307_profile_lock_display_name`).
  PR nào merge sau phải đổi migration của mình thành `0308` phụ thuộc vào
  `0307` kia (chưa áp dụng ở đâu ngoài DB test).
- Các endpoint xem trước (`judge/views/preview.py`) không yêu cầu đăng nhập: có
  từ trước, ngoài phạm vi; profile `basic` của xem trước bình luận không chạy
  phần xử lý mới.
- Mermaid: hoãn. Nếu cần, tải lazy theo trang như KaTeX, `securityLevel: 'strict'`.

## 9. Sửa theo review PR #209 (anhcx0209, 14/12/2026)

| Mức | Vấn đề | Sửa |
|---|---|---|
| High | Tách `<svg>` ở chế độ HTML là O(n²), chạy ở mọi profile, tới được qua xem trước không đăng nhập | Quét một lượt (`re.finditer`, tuyến tính); chế độ HTML chỉ ở `rich` và chỉ khi ≤ 512 KB; tối đa 50 `<svg>`; test 200 000 thẻ lồng nhau < 2 s |
| Medium | Duyệt hàng loạt duyệt mã đang có trong DB, không phải bản đã xem | Bỏ duyệt hàng loạt; nút duyệt trên trang sửa mang số revision; `UPDATE` có điều kiện; log SHA-256; revision tính từ DB, lưu form không ghi đè cột duyệt |
| Low | `basic` không còn y hệt (fence `svg`/`widget`) | `basic` dùng instance Markdown cấu hình gốc; fence là khối code, 0 truy vấn DB |
| Low | CSS flex/grid áp dụng cả `basic` | Hai CSS sanitizer; flex/grid chỉ ở `rich` |
| Low | SVG thành `og:image` dạng `data:` | `generate_opengraph` bỏ qua `src` bắt đầu bằng `data:` (và `basic`, profile mà og dùng, không còn sinh SVG) |
| Low | Người chỉ có quyền sửa bật lại được widget đã tắt | Bật lại (False → True) cần quyền duyệt; tắt vẫn ai sửa được cũng làm được |
| Low | Widget tự điều hướng khung | Loader gỡ iframe ở `load` thứ hai; checklist duyệt mã; sửa nhận định trong báo cáo |
| Low | `rich` ở trang duyệt bài chờ | `pending.html` dùng `basic`; `rich` cho blog tổ chức đã xuất bản là chấp nhận có chủ đích (mục 4) |
| Low | Migration `0307` trùng #207 | Ghi lại quy tắc ở mục 8; đổi số khi PR kia merge trước |

Re-review (`76a2e2e0` → commit kế tiếp):

| Mức | Vấn đề | Sửa |
|---|---|---|
| Medium | Số revision có thể bị dùng lại (revert ghi thẳng, lưu đồng thời) nên duyệt theo số có thể duyệt mã chưa ai xem | Duyệt theo SHA-256: URL mang hash, view khóa dòng và so hash, `is_approved` so `approved_sha256` với hash HTML hiện tại; `save()` khóa dòng |
| Low | Revert từ Lịch sử bật lại kill switch | Tắt revert/recover cho widget (403) |
| Low | Cắt `html` bằng vị trí lấy từ `html.lower()` (`İ` dài ra) | Regex `IGNORECASE | ASCII` chạy thẳng trên `html` |
| Low | Migration `0307` trùng #207 | Như trên, đổi số khi một PR merge |
