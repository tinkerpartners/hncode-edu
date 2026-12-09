# Báo cáo bàn giao: Hệ thống nội dung V1

Nhánh `codex/mrtee-hncode-content-v1`, tách từ `origin/main` a6a2821.
Phạm vi: Phần 0 của `CONTENT_SYSTEM_SPEC_V1_V2_V3.md`. V2/V3 chưa làm.

Hướng dẫn cho người soạn: [HUONG_DAN_SOAN_NOI_DUNG.md](HUONG_DAN_SOAN_NOI_DUNG.md).

## 1. Trạng thái

| Hạng mục | Trạng thái |
|---|---|
| Markdown hiện có (dialect, LaTeX, sample, admonition, details, tab...) | **Hoàn thành**, giữ nguyên; 391 nội dung thật render giống hệt trước |
| Editor dùng chung + xem trước cùng chính sách | **Hoàn thành** (dùng lại `HeavyPreviewPageDownWidget`; xem trước blog tổ chức chuyển sang `blog_preview` để khớp profile) |
| Profile theo loại nội dung (`basic` / `rich`) | **Hoàn thành** |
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
        ├─ dòng đầu "<!-- format: html -->" ? ── bỏ qua Markdown
        │                                         <svg> → placeholder
        └─ Markdown (như cũ) + fence ```svg / ```widget → placeholder
        ▼
bleach (allowlist như cũ, + thuộc tính flex/grid) → hậu xử lý như cũ
        ▼
thay placeholder (id có nonce ngẫu nhiên mỗi lần render) bằng markup tin cậy:
   svg    → <figure><img src="data:image/svg+xml;base64,..."></figure>
   widget → bản tĩnh (Markdown basic); nếu profile rich + cờ bật + widget bật:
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
| `basic` (mặc định) | đề bài, contest, bình luận, chat, ticket, hồ sơ, quiz, tổ chức, bản in | chỉ bản tĩnh |
| `rich` | lời giải, blog/feed, bài học, khóa học, flatpage Markdown, bookmark, xem trước blog/lời giải | bản tĩnh + nút chạy (nếu cờ bật) |

Mọi profile dùng **cùng** bộ lọc. Profile chỉ quyết định có được *khởi chạy*
widget đã duyệt hay không. Chế độ HTML và SVG không cấp thêm quyền nào nên
dùng được ở mọi profile.

### Widget

- Chỉ phục vụ **revision đã duyệt**; sửa HTML → revision tăng → hết duyệt.
- Quyền: `judge.change_contentwidget` (soạn, xem thử bản hiện tại),
  `judge.approve_contentwidget` (duyệt, bật lại). Gán cho nhóm admin/giáo viên
  tin cậy; không gán cho người dùng thường.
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
| `fetch('/')`, `fetch` ngoài, `fetch` kèm credentials | chặn bởi `connect-src 'none'`; **không request nào tới server** |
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
5. Tạo thêm một widget kiểm thử từ `examples/kiem-thu-sandbox.html` (nó thử đọc
   cookie/localStorage/trang cha, gọi fetch, mở popup, submit form và tự liệt kê
   kết quả trong khung), duyệt **chỉ trên staging**, chạy và xác nhận mọi dòng là
   `blocked` (riêng `origin` là `null`, `window.open` trả `null`) trên **cả ba**
   trình duyệt. Xóa widget này sau khi kiểm tra.
6. Chỉ gán `approve_contentwidget` cho người được tin cậy.
7. Bật `CONTENT_WIDGETS_ENABLED = True` trong `local_settings.py` production.

Đến khi xong 1–6: giữ cờ tắt. Markdown, SVG, chế độ HTML và bản tĩnh của widget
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
- Mermaid: hoãn. Nếu cần, tải lazy theo trang như KaTeX, `securityLevel: 'strict'`.
