(() => {
    'use strict';
    const form = document.getElementById('quiz-extension-form');
    if (form) {
        const mode = form.elements.mode;
        const note = document.getElementById('quiz-extension-note');
        const people = form.elements.username;
        const peopleError = document.createElement('p');
        peopleError.className = 'paper-field-error';
        peopleError.setAttribute('role', 'alert');
        people.closest('label')?.append(peopleError);
        const setPeopleError = msg => {
            peopleError.textContent = msg || '';
            people.parentElement?.querySelector('.select2-container')?.classList.toggle('is-invalid', Boolean(msg));
        };
        const picker = window.jQuery?.fn.select2 ? window.jQuery(people) : null;
        if (picker) form.noValidate = true;
        picker?.select2({
            width: '100%', placeholder: 'Tìm học sinh',
            tags: people.dataset.freeText === '1',
            ...(people.dataset.searchUrl && {ajax: {
                url: people.dataset.searchUrl, dataType: 'json', delay: 250,
                data: params => ({term: params.term || '', page: params.page || 1}),
            }}),
        });
        const validate = () => {
            const ok = people.selectedOptions.length > 0;
            people.setCustomValidity(ok ? '' : 'Chọn học sinh cần gia hạn.');
            if (ok) setPeopleError('');
        };
        if (picker) picker.on('change', validate); else people.addEventListener('change', validate);
        validate();
        form.addEventListener('submit', event => {
            if (!people.selectedOptions.length) {
                event.preventDefault();
                setPeopleError('Chọn học sinh cần gia hạn.');
                const box = people.parentElement?.querySelector('.select2-container');
                box?.scrollIntoView({block: 'center', behavior: 'smooth'});
                (box?.querySelector('.select2-search__field, .select2-selection') || people).focus({preventScroll: true});
                return;
            }
            if (!form.reportValidity()) event.preventDefault();
        });
        const choose = username => {
            if (![...people.options].some(option => option.value === username)) people.add(new Option(username, username));
            for (const option of people.options) option.selected = option.value === username;
            picker?.trigger('change');
            validate();
        };
        const refresh = () => {
            const adding = mode.value === 'add';
            note.textContent = adding
                ? 'Các giá trị được cộng vào mức đã cấp. Để 0 để giữ nguyên số phút/lượt hiện có.'
                : 'Thay thế toàn bộ mức gia hạn của người đã chọn. Kiểm tra các giá trị hiện có trong bảng trước khi lưu. Bài đang làm giữ hạn đã cấp.';
            form.querySelector('[type=submit]').textContent = adding ? 'Cấp thêm' : 'Lưu tổng mức gia hạn';
        };
        mode.addEventListener('change', refresh);
        for (const button of document.querySelectorAll('[data-extension-user]')) {
            button.addEventListener('click', () => {
                choose(button.dataset.extensionUser);
                mode.value = 'set';
                for (const [name, attribute] of [['minutes','minutes'], ['attempts','attempts'], ['plays','plays'], ['close_at','close']]) {
                    if (form.elements[name]) form.elements[name].value = button.dataset[attribute];
                }
                refresh();
                form.scrollIntoView({block:'center', behavior:'smooth'});
                (form.elements.minutes || form.elements.plays).focus({preventScroll:true});
            });
        }
        refresh();
    }
    document.addEventListener('submit', event => {
        const message = event.target.dataset.confirm;
        if (message && !window.confirm(message)) event.preventDefault();
    });
})();
