(() => {
    'use strict';
    const review = document.getElementById('quiz-import-review');
    const rows = [...(review?.querySelectorAll('[data-import-row]') || [])];
    if (!rows.length) return;

    const search = document.getElementById('quiz-import-search');
    const status = document.getElementById('quiz-import-status');
    const part = document.getElementById('quiz-import-part');
    const count = document.getElementById('quiz-import-count');
    const empty = document.getElementById('quiz-import-empty');
    const apply = document.getElementById('quiz-bank-apply');
    const dialog = document.getElementById('quiz-import-detail');
    const content = document.getElementById('quiz-import-detail-content');
    const checks = [...review.querySelectorAll('input[form=quiz-bank-apply]:not([disabled])')];
    const folded = value => value.trim().normalize('NFC').toLocaleLowerCase('vi');
    const terms = new Map(rows.map(row => [row, folded(row.dataset.search)]));
    const reviewStateKey = 'quiz-review-return:' + location.pathname;
    let returnState;
    try {
        returnState = JSON.parse(sessionStorage.getItem(reviewStateKey) || 'null');
        sessionStorage.removeItem(reviewStateKey);
        if (returnState) {
            search.value = returnState.search || '';
            status.value = returnState.status || '';
            part.value = returnState.part || '';
        }
    } catch (_) { /* Filtering remains available when browser storage is disabled. */ }

    function refresh() {
        const query = folded(search.value);
        let shown = 0;
        for (const row of rows) {
            row.hidden = !terms.get(row).includes(query) || (status.value && row.dataset.state !== status.value) || (part.value && row.dataset.part !== part.value);
            if (!row.hidden) shown++;
        }
        const selected = checks.filter(box => box.checked).length;
        count.textContent = 'Đang hiện ' + shown + ' / ' + rows.length + ' mục' + (apply ? ' · Đã chọn ' + selected : '');
        empty.hidden = shown > 0;
        if (apply) apply.querySelector('button').disabled = !selected;
    }

    search.addEventListener('input', refresh);
    status.addEventListener('change', refresh);
    part.addEventListener('change', refresh);
    checks.forEach(box => box.addEventListener('change', refresh));
    document.getElementById('quiz-import-select-visible')?.addEventListener('click', () => {
        checks.forEach(box => { if (!box.closest('tr').hidden) box.checked = true; });
        refresh();
    });
    document.getElementById('quiz-import-clear')?.addEventListener('click', () => {
        checks.forEach(box => { box.checked = false; });
        refresh();
    });

    review.addEventListener('submit', event => {
        const form = event.target;
        if (!form.matches('[data-import-update]')) return;
        try {
            sessionStorage.setItem(reviewStateKey, JSON.stringify({
                search:search.value, status:status.value, part:part.value,
                row:dialog.dataset.currentRow || '',
            }));
        } catch (_) { /* Saving answers does not depend on browser storage. */ }
        if (!apply) return;
        const fields = [['has_selection', '1'], ...checks.filter(box => box.checked).map(box => ['selected', box.value])];
        for (const [name, value] of fields) {
            const field = document.createElement('input');
            field.type = 'hidden';
            field.name = name;
            field.value = value;
            form.append(field);
        }
    });

    review.addEventListener('click', event => {
        const trigger = event.target.closest('[data-import-open]');
        if (!trigger) return;
        const template = document.getElementById('quiz-import-item-' + trigger.dataset.importOpen);
        dialog.dataset.currentRow = trigger.dataset.importOpen;
        content.replaceChildren(template.content.cloneNode(true));
        for (const form of content.querySelectorAll('[data-import-update]')) {
            const kind = form.elements.namedItem('kind');
            const answer = form.elements.namedItem('answer');
            const hints = {
                MC:'Một mã lựa chọn: a', MA:'Các mã đúng: a, c',
                TF:'Đúng hoặc Sai', TG:'Theo từng ý: a=Đ, b=S',
                SA:'Đáp án tương đương: Hà Nội / Hanoi',
                FB:'Mỗi ô cách bởi ; ví dụ Hà Nội / Hanoi ; 2026',
                NU:'Đáp số, ví dụ 0.5', MT:'Các cặp: a=x, b=y',
                OR:'Thứ tự đúng: b, a, c',
            };
            const displayAnswer = () => {
                answer.closest('label').hidden = kind.value === 'ES';
                form.querySelector('[data-answer-help]').textContent = hints[kind.value] || '';
            };
            kind.addEventListener('change', displayAnswer);
            displayAnswer();
        }
        dialog.showModal();
    });
    refresh();
    if (returnState?.row) {
        const trigger = [...review.querySelectorAll('[data-import-open]')].find(
            button => button.dataset.importOpen === returnState.row
        );
        if (trigger && !trigger.closest('tr').hidden) {
            trigger.focus({preventScroll:true});
            trigger.scrollIntoView({block:'center'});
        }
    }
})();

document.querySelectorAll('[data-project-manifest]').forEach(input => {
    let sequence = 0;
    input.addEventListener('change', async () => {
        const requestId = ++sequence;
        const form = input.closest('form');
        const label = form.querySelector('.quiz-project-main');
        const status = form.querySelector('.quiz-project-status');
        const select = label.querySelector('select');
        select.replaceChildren();
        label.hidden = true;
        status.textContent = '';
        const file = input.files[0];
        if (!file || !/\.(tex|zip)$/i.test(file.name)) return;
        const body = new FormData();
        body.set('source', file);
        status.textContent = 'Đang đọc danh sách file…';
        try {
            const response = await fetch(input.dataset.projectManifest, {
                method:'POST', body, credentials:'same-origin',
                headers:{'X-CSRFToken':form.querySelector('[name=csrfmiddlewaretoken]').value},
            });
            const result = await response.json();
            if (requestId !== sequence) return;
            if (!response.ok) throw new Error(result.error || 'Chưa đọc được project.');
            for (const name of result.files) {
                const option = document.createElement('option');
                option.value = name;
                option.textContent = name;
                select.append(option);
            }
            if (result.candidates.length) select.value = result.candidates[0];
            label.hidden = result.files.length < 2;
            status.textContent = result.files.length + ' file LaTeX. ' +
                (result.candidates.length > 1 ? 'Chọn file chính cần nhập.' : '');
        } catch (err) { if (requestId === sequence) status.textContent = err.message; }
    });
});
