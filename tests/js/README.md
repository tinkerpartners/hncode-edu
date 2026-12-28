# Kiểm thử điều hướng bất đồng bộ

Chạy từ root repository bằng Node.js có `node:test`:

```sh
node --test "tests/js/**/*.test.cjs" "judge/tests/**/*.test.cjs"
```

Không cần npm package. Test chạy các hàm thật từ `resources/common.js` và
`templates/contest/media-js.html` trong VM với transport/DOM fake tối thiểu.
Chuỗi dịch `{{ _('...') }}` trong mẫu được thay bằng msgid tiếng Anh; hàm có thẻ
Jinja khác thì test báo lỗi rõ thay vì chạy mã chưa dựng.
Các callback được chủ động trả sai thứ tự hoặc sau abort để kiểm tra chống
ghi đè, giữ draft trước điều hướng, polling, lỗi mạng và dọn trạng thái busy.
IDE tests chạy các hàm thật trong `resources/ide.js`: tạo Run/poll/JSON đến trễ
khi chuyển bài, hủy timer cũ, DOM bị thay, nhiều lần chuyển bài đồng thời và
khóa test case/I/O theo người dùng/ngữ cảnh.

`mobile-navigation.test.cjs` kiểm tra mở/đóng submenu mà không điều hướng,
bind lại sau AJAX, đặt lại trạng thái ARIA/focus khi đóng drawer và giữ hành vi
desktop. Các test này không giả lập Safari hay bàn phím iPhone.

Đây là kiểm thử logic điều phối request, không thay thế browser QA, xác nhận
layout, sự kiện click thực, tải static hoặc tích hợp máy chấm. Browser evidence
và checklist đi kèm bản bàn giao ghi riêng các kết quả đó.
