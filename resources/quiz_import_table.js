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
    let changed=false;
    let submitting=false;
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
        for (const heading of review.querySelectorAll('.quiz-import-section')) {
            let row = heading.nextElementSibling;
            let visible = false;
            while (row && !row.classList.contains('quiz-import-section')) {
                visible ||= !row.hidden;
                row = row.nextElementSibling;
            }
            heading.hidden = !visible;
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
        submitting=true;changed=false;
        const next=rows.filter(row=>!row.hidden).find(row=>Number(row.querySelector('[data-import-open]')?.dataset.importOpen)>Number(dialog.dataset.currentRow));
        try {
            sessionStorage.setItem(reviewStateKey, JSON.stringify({
                search:search.value, status:status.value, part:part.value,
                row:event.submitter?.value==='next' && next ? next.querySelector('[data-import-open]').dataset.importOpen : dialog.dataset.currentRow || '',
                open:event.submitter?.value==='next' && Boolean(next),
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
        if(changed && !window.confirm('Bỏ thay đổi chưa lưu của mục đang sửa?')) return;
        changed=false;
        const template = document.getElementById('quiz-import-item-' + trigger.dataset.importOpen);
        dialog.dataset.currentRow = trigger.dataset.importOpen;
        content.replaceChildren(template.content.cloneNode(true));
        for(const row of rows) row.classList.toggle('is-current',row.querySelector('[data-import-open]')?.dataset.importOpen===dialog.dataset.currentRow);
        const visible=rows.filter(row=>!row.hidden).map(row=>row.querySelector('[data-import-open]').dataset.importOpen);
        const at=visible.indexOf(dialog.dataset.currentRow);
        document.getElementById('quiz-import-prev').disabled=at<=0;
        document.getElementById('quiz-import-next').disabled=at===visible.length-1;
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
        if(!dialog.open) dialog.showModal();
    });
    content.addEventListener('input',()=>{changed=true;});
    for(const [id,direction] of [['quiz-import-prev',-1],['quiz-import-next',1]]) document.getElementById(id).addEventListener('click',()=>{
        const visible=rows.filter(row=>!row.hidden).map(row=>row.querySelector('[data-import-open]'));
        const at=visible.findIndex(button=>button.dataset.importOpen===dialog.dataset.currentRow);
        visible[at+direction]?.click();
    });
    dialog.addEventListener('cancel',event=>{if(changed && !window.confirm('Đóng mà không lưu thay đổi?')) event.preventDefault();else changed=false;});
    dialog.querySelector('form[method=dialog]').addEventListener('submit',event=>{
        if(changed && !window.confirm('Đóng mà không lưu thay đổi?')) event.preventDefault();else changed=false;
    });
    window.addEventListener('beforeunload',event=>{if(changed && !submitting){event.preventDefault();event.returnValue='';}});
    refresh();
    if (returnState?.row) {
        const trigger = [...review.querySelectorAll('[data-import-open]')].find(
            button => button.dataset.importOpen === returnState.row
        );
        if (trigger && !trigger.closest('tr').hidden) {
            trigger.focus({preventScroll:true});
            trigger.scrollIntoView({block:'center'});
            if(returnState.open) trigger.click();
        }
    }
})();
