(() => {
    'use strict';
    const root = document.getElementById('paper-take');
    if (!root) return;

    const byId = id => document.getElementById(id);
    const sync = byId('paper-sync');
    const timer = byId('paper-timer');
    const submit = byId('paper-submit');
    const dialog = byId('paper-submit-dialog');
    const form = byId('paper-csrf');
    const confirm = byId('paper-confirm');
    const questions = [...root.querySelectorAll('.paper-question')];
    const mapButtons = new Map([...root.querySelectorAll('[data-jump]')].map(el => [el.dataset.jump, el]));
    const stages = [...root.querySelectorAll('[data-stage]')];
    const deadline = performance.now() + Number(root.dataset.seconds) * 1000;
    const storageKey = 'hncode-paper:' + root.dataset.user + ':' + root.dataset.session;
    let revision = Number(root.dataset.revision);
    let pending = {};
    let inflight = null;
    let saveTimer;
    let retryTimer;
    let closed = false;
    let expired = false;
    let blocked = false;
    let submitting = false;
    let current = '1';
    let flags = new Set();
    let savedDraft = null;

    function store() {
        try {
            localStorage.setItem(storageKey, JSON.stringify({revision, pending: {...(inflight?.answers || {}), ...pending}, flags: [...flags], section: current}));
        } catch { /* A blocked local store must not stop the server save. */ }
    }

    function read(question) {
        const kind = question.dataset.kind;
        if (['MC', 'MA', 'TF'].includes(kind)) return [...question.querySelectorAll('input:checked')].map(el => el.value);
        if (kind === 'TG') return Object.fromEntries([...question.querySelectorAll('fieldset[data-part]')].map(row => [row.dataset.part, row.querySelector('input:checked')]).filter(([, selection]) => selection).map(([key, selection]) => [key, selection.value === 'true']));
        if (kind === 'MT') return Object.fromEntries([...question.querySelectorAll('select[data-part]')].filter(el => el.value).map(el => [el.dataset.part, el.value]));
        if (kind === 'OR') {
            const list = question.querySelector('.paper-order');
            return list.dataset.accepted === '1' ? [...list.children].map(li => li.dataset.option) : [];
        }
        if (kind === 'FB') return [...question.querySelectorAll('[data-blank-index]')].sort((a, b) => a.dataset.blankIndex - b.dataset.blankIndex).map(el => el.value);
        return question.querySelector('input, textarea').value;
    }

    function apply(question, answer) {
        const kind = question.dataset.kind;
        if (['MC', 'MA', 'TF'].includes(kind)) {
            for (const el of question.querySelectorAll('input')) el.checked = answer.includes(el.value);
        } else if (kind === 'TG') {
            for (const row of question.querySelectorAll('fieldset')) {
                for (const el of row.querySelectorAll('input')) el.checked = answer[row.dataset.part] === (el.value === 'true');
            }
        } else if (kind === 'MT') {
            for (const el of question.querySelectorAll('select')) el.value = answer[el.dataset.part] || '';
        } else if (kind === 'OR') {
            const list = question.querySelector('.paper-order');
            list.dataset.accepted = answer.length ? '1' : '0';
            for (const id of answer) {
                const li = [...list.children].find(item => item.dataset.option === id);
                if (li) list.append(li);
            }
        } else if (kind === 'FB') {
            for (const el of question.querySelectorAll('[data-blank-index]')) el.value = answer[Number(el.dataset.blankIndex) - 1] || '';
        } else {
            question.querySelector('input, textarea').value = answer;
        }
    }

    function answered(value) {
        if (Array.isArray(value)) return value.some(v => v.trim() !== '');
        if (typeof value === 'object') return Object.keys(value).length > 0;
        return value.trim() !== '';
    }

    function progress() {
        let total = 0;
        for (const q of questions) {
            const value = read(q);
            const complete = answered(value);
            if (complete) total++;
            const button = mapButtons.get(q.dataset.number);
            const marked = flags.has(q.dataset.key);
            button.classList.toggle('has-answer', complete);
            button.classList.toggle('is-flagged', marked);
            button.setAttribute('aria-label', 'Câu ' + q.dataset.number + (complete ? ', đã nhập đáp án' : ', chưa trả lời') + (marked ? ', cần xem lại' : ''));
            q.querySelector('.paper-flag').setAttribute('aria-pressed', String(marked));
        }
        byId('paper-progress').textContent = total + '/' + questions.length;
        return total;
    }

    function showSection(id, focus) {
        if (!stages.some(el => el.dataset.stage === id)) id = '1';
        current = id;
        for (const stage of stages) stage.hidden = stage.dataset.stage !== id;
        for (const button of root.querySelectorAll('[data-section]')) button.setAttribute('aria-current', button.dataset.section === id ? 'true' : 'false');
        if (focus) root.querySelector('.paper-stage:not([hidden]) h2').scrollIntoView({block: 'start'});
        store();
    }

    function setStatus(message, error = false) {
        sync.textContent = message;
        sync.classList.toggle('paper-error', error);
    }

    function lockInputs() {
        for (const q of questions) for (const input of q.querySelectorAll('input, select, textarea, button')) input.disabled = expired || submitting || blocked;
        submit.disabled = expired || submitting || blocked;
        confirm.disabled = submitting;
    }

    function scheduleSave() {
        clearTimeout(saveTimer);
        saveTimer = setTimeout(() => send(false), 500);
    }

    function changed(q) {
        if (expired || blocked || submitting || closed) return;
        pending[q.dataset.key] = read(q);
        setStatus('Đang chờ lưu…');
        progress();
        store();
        scheduleSave();
    }

    async function send(finalize) {
        if (closed || blocked) return;
        if (inflight) {
            if (finalize || expired) {
                submitting = true;
                lockInputs();
            }
            return;
        }
        if (!finalize && !expired && !Object.keys(pending).length) return;
        clearTimeout(saveTimer);
        clearTimeout(retryTimer);
        const data = {revision, answers: expired ? {} : pending, submit: finalize && !expired};
        inflight = data;
        if (!expired) pending = {};
        store();
        setStatus(expired ? 'Đang xác nhận chốt bài…' : (finalize ? 'Đang nộp bài…' : 'Đang lưu…'));
        let retry = false;
        try {
            const response = await fetch(root.dataset.endpoint, {
                method: 'POST',
                headers: {'Content-Type': 'application/json', 'X-CSRFToken': form.querySelector('input').value},
                credentials: 'same-origin', body: JSON.stringify(data),
            });
            const result = await response.json();
            if (result.result && response.ok) {
                closed = true;
                dialog.close();
                try { localStorage.removeItem(storageKey); } catch { /* server has the final copy */ }
                // Let the normal in-contest link handler register this navigation.
                const resultLink = document.createElement('a');
                resultLink.href = result.result;
                resultLink.hidden = true;
                root.append(resultLink);
                resultLink.click();
                return;
            }
            if (!response.ok) {
                if (response.status === 409) {
                    blocked = true;
                    setStatus(result.error, true);
                    return;
                }
                if (response.status === 403 || response.status === 400) {
                    setStatus(result.error || 'Máy chủ từ chối lưu.', true);
                    submitting = false;
                    return;
                }
                throw new Error('Lỗi kết nối');
            }
            revision = result.revision;
            setStatus('Đã lưu trên máy chủ');
            inflight = null;
        } catch {
            retry = true;
            setStatus('Mất kết nối. Đáp án đang chờ gửi lại.', true);
        } finally {
            if (!closed) {
                if (inflight) pending = {...inflight.answers, ...pending};
                inflight = null;
                store();
                lockInputs();
                if (retry) retryTimer = setTimeout(() => send(submitting), 3000);
            }
        }
        if (!closed && !retry && (submitting || expired || Object.keys(pending).length)) {
            if (expired) retryTimer = setTimeout(() => send(false), 750);
            else if (submitting) send(true);
            else scheduleSave();
        }
    }

    try { savedDraft = JSON.parse(localStorage.getItem(storageKey) || 'null'); } catch { /* ignore corrupted storage */ }
    if (savedDraft) {
        flags = new Set(Array.isArray(savedDraft.flags) ? savedDraft.flags : []);
        if (savedDraft.revision === revision && deadline > performance.now()) {
            pending = savedDraft.pending || {};
            for (const q of questions) {
                const answer = pending[q.dataset.key];
                if (answer !== undefined) apply(q, answer);
            }
        }
    }
    showSection(savedDraft?.section || '1', false);
    if (window.matchMedia('(max-width: 740px)').matches) {
        root.querySelector('.paper-map-details').open = false;
    }
    progress();
    scheduleSave();
    for (const q of questions) {
        q.addEventListener('change', event => {
            if (event.target.matches('input, textarea, select')) changed(q);
        });
        q.addEventListener('input', event => {
            if (event.target.matches('textarea, input[type=text]')) changed(q);
        });
        q.addEventListener('click', event => {
            const button = event.target.closest('button');
            if (!button) return;
            if (button.classList.contains('paper-flag')) {
                const key = q.dataset.key;
                if (flags.has(key)) flags.delete(key);
                else flags.add(key);
                progress();
                store();
            }
            if (button.classList.contains('paper-clear')) {
                const row = button.closest('fieldset') || q;
                for (const input of row.querySelectorAll('input[type=radio]')) input.checked = false;
                changed(q);
            }
            if (button.hasAttribute('data-move')) {
                const row = button.closest('li');
                const list = row.parentElement;
                const next = button.dataset.move === '-1' ? row.previousElementSibling : row.nextElementSibling;
                if (!next) return;
                if (button.dataset.move === '-1') list.insertBefore(row, next);
                else list.insertBefore(next, row);
                row.querySelector('[data-move="' + button.dataset.move + '"]').focus();
                if (list.dataset.accepted === '1') changed(q);
            }
            if (button.hasAttribute('data-order-save') || button.hasAttribute('data-order-clear')) {
                q.querySelector('.paper-order').dataset.accepted = button.hasAttribute('data-order-save') ? '1' : '0';
                changed(q);
            }
        });
    }
    for (const button of root.querySelectorAll('[data-section]')) button.addEventListener('click', () => showSection(button.dataset.section, true));
    for (const button of mapButtons.values()) button.addEventListener('click', () => {
        const q = byId('question-' + button.dataset.jump);
        showSection(q.closest('[data-stage]').dataset.stage, false);
        q.focus({preventScroll: true});
        q.scrollIntoView({block: 'start'});
    });
    byId('paper-return').addEventListener('click', () => dialog.close());
    submit.addEventListener('click', () => {
        const completed = progress();
        byId('paper-submit-summary').textContent = 'Bạn đã nhập đáp án ở ' + completed + '/' + questions.length + ' câu. Bạn có thể quay lại kiểm tra trước khi nộp.';
        dialog.showModal();
    });
    confirm.addEventListener('click', () => {
        dialog.close();
        submitting = true;
        lockInputs();
        send(true);
    });
    window.addEventListener('online', () => send(submitting));
    window.addEventListener('beforeunload', event => {
        if (!closed && !expired && (inflight || Object.keys(pending).length)) {
            event.preventDefault();
            event.returnValue = '';
        }
    });
    function tick() {
        const sec = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
        const h = Math.floor(sec / 3600);
        const m = Math.floor(sec / 60) % 60;
        const s = sec % 60;
        timer.textContent = [h, m, s].map(n => String(n).padStart(2, '0')).join(':');
        timer.classList.toggle('paper-urgent', sec <= 300);
        if (!sec && !expired) {
            expired = true;
            dialog.close();
            lockInputs();
            send(false);
        }
    }
    tick();
    setInterval(tick, 350);
})();
