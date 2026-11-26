(() => {
    'use strict';
    const form = document.getElementById('quiz-extension-form');
    if (form) {
        const mode = form.elements.mode;
        const note = document.getElementById('quiz-extension-note');
        const refresh = () => {
            const adding = mode.value === 'add';
            note.textContent = adding
                ? 'Các giá trị được cộng vào mức đã cấp. Để 0 để giữ nguyên số phút/lượt hiện có.'
                : 'Thay thế toàn bộ mức gia hạn của tài khoản này. Kiểm tra các giá trị hiện có trong bảng trước khi lưu. Bài đang làm giữ hạn đã cấp.';
            form.querySelector('[type=submit]').textContent = adding ? 'Cấp thêm' : 'Lưu tổng mức gia hạn';
        };
        mode.addEventListener('change', refresh);
        for (const button of document.querySelectorAll('[data-extension-user]')) {
            button.addEventListener('click', () => {
                form.elements.username.value = button.dataset.extensionUser;
                mode.value = 'set';
                for (const [name, attribute] of [['minutes','minutes'], ['attempts','attempts'], ['plays','plays'], ['close_at','close']]) {
                    if (form.elements[name]) form.elements[name].value = button.dataset[attribute];
                }
                refresh();
                form.scrollIntoView({block:'center', behavior:'smooth'});
                form.elements.username.focus({preventScroll:true});
            });
        }
        refresh();
    }
    document.addEventListener('submit', event => {
        const message = event.target.dataset.confirm;
        if (message && !window.confirm(message)) event.preventDefault();
    });
})();
