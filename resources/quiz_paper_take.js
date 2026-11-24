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
    const examBar = root.querySelector('.paper-exam-bar');
    function updateStickyOffset() {
        const top = parseFloat(getComputedStyle(examBar).top) || 0;
        root.style.setProperty('--paper-sticky-offset', Math.ceil(top + examBar.offsetHeight + 12) + 'px');
    }
    updateStickyOffset();
    window.addEventListener('resize', updateStickyOffset, {passive: true});
    if (window.ResizeObserver) new ResizeObserver(updateStickyOffset).observe(examBar);
    const confirm = byId('paper-confirm');
    const questions = [...root.querySelectorAll('.paper-question')];
    const questionsByKey = new Map(questions.map(q => [q.dataset.key, q]));
    const mapButtons = new Map([...root.querySelectorAll('[data-jump]')].map(el => [el.dataset.jump, el]));
    const stages = [...root.querySelectorAll('[data-stage]')];
    const stageQuestions = new Map(stages.map(stage => [stage, [...stage.querySelectorAll('.paper-question')]]));
    const deadline = root.dataset.seconds === '' ? null : performance.now() + Number(root.dataset.seconds) * 1000;
    const storageKey = 'hncode-paper:' + root.dataset.user + ':' + root.dataset.session;
    let revision = Number(root.dataset.revision);
    let pending = {};
    let serverAnswers = JSON.parse(byId('paper-saved-answers').textContent);
    let batch = null;
    let active = false;
    let saveTimer;
    let retryTimer;
    let closed = false;
    let expired = false;
    let conflict = null;
    let submitting = false;
    let current = '1';
    let flags = new Set();
    const progressState = new Map();

    function store() {
        try {
            sessionStorage.setItem(storageKey, JSON.stringify({
                version: 2, revision, pending, batch, flags: [...flags], section: current,
            }));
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
        if (answer === null || answer === undefined) {
            answer = ['TG', 'MT'].includes(kind) ? {}
                : ['MC', 'MA', 'TF', 'OR', 'FB'].includes(kind) ? [] : '';
        }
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

    function completion(question, value) {
        if (question.dataset.kind === 'FB') {
            const entries = value.filter(v => v.trim() !== '').length;
            return !entries ? 'empty' : (entries === value.length ? 'complete' : 'partial');
        }
        if (['TG', 'MT'].includes(question.dataset.kind)) {
            const entries = Object.keys(value).length;
            const required = question.querySelectorAll('[data-part]').length;
            return !entries ? 'empty' : (entries === required ? 'complete' : 'partial');
        }
        return (Array.isArray(value) ? value.length : value.trim()) ? 'complete' : 'empty';
    }

    function updateQuestion(q, answer = read(q)) {
        const state = completion(q, answer);
        progressState.set(q.dataset.key, state);
        const button = mapButtons.get(q.dataset.number);
        const marked = flags.has(q.dataset.key);
        button.classList.toggle('has-answer', state === 'complete');
        button.classList.toggle('is-partial', state === 'partial');
        button.classList.toggle('is-flagged', marked);
        const label = {complete: 'đã trả lời', partial: 'chưa trả lời đủ', empty: 'chưa trả lời'};
        button.setAttribute('aria-label', 'Câu ' + q.dataset.number + ', ' + label[state] + (marked ? ', cần xem lại' : ''));
        q.querySelector('.paper-flag').setAttribute('aria-pressed', String(marked));
    }

    function progress() {
        const states = [...progressState.values()];
        const complete = states.filter(value => value === 'complete').length;
        const partial = states.filter(value => value === 'partial').length;
        byId('paper-progress').textContent = complete + '/' + questions.length;
        const bar = byId('paper-progress-bar');
        bar.max = questions.length;
        bar.value = complete;
        byId('paper-review-count').textContent = flags.size ? flags.size + ' cần xem lại' : '';
        byId('paper-next-empty').disabled = complete === questions.length;
        for (const [stage, items] of stageQuestions) {
            const answered = items.filter(q => progressState.get(q.dataset.key) === 'complete').length;
            byId('paper-section-progress-' + stage.dataset.stage).textContent = answered + '/' + stage.dataset.count;
        }
        return {complete, partial};
    }

    function showSection(id, focus) {
        if (!stages.some(el => el.dataset.stage === id)) id = '1';
        current = id;
        const stageSelect = byId('paper-stage-select');
        if (stageSelect) stageSelect.value = id;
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
        for (const q of questions) for (const input of q.querySelectorAll('input, select, textarea, button')) input.disabled = expired || submitting || Boolean(conflict);
        submit.disabled = expired || submitting || Boolean(conflict);
        confirm.disabled = submitting;
    }

    function scheduleSave() {
        clearTimeout(saveTimer);
        saveTimer = setTimeout(send, 500);
    }

    function changed(q) {
        if (expired || conflict || submitting || closed) return;
        const key = q.dataset.key;
        const value = read(q);
        const base = pending[key] ? pending[key].base
            : (Object.hasOwn(batch?.answers || {}, key) ? batch.answers[key] : (serverAnswers[key] ?? null));
        pending[key] = {base, value};
        setStatus('Đang chờ lưu…');
        updateQuestion(q, value);
        progress();
        store();
        scheduleSave();
    }

    function promotePending() {
        batch = {
            revision,
            answers: Object.fromEntries(Object.entries(pending).map(([key, item]) => [key, item.value])),
            base: Object.fromEntries(Object.entries(pending).map(([key, item]) => [key, item.base])),
            submit: submitting,
        };
        pending = {};
    }

    function reconcile(answers) {
        serverAnswers = answers;
        for (const q of questions) {
            const key = q.dataset.key;
            if (!Object.hasOwn(pending, key)) apply(q, answers[key]);
            updateQuestion(q);
        }
        progress();
    }

    function recordConflict(result) {
        for (const [key, value] of Object.entries(batch.answers)) {
            if (!Object.hasOwn(pending, key)) pending[key] = {base: batch.base[key], value};
        }
        batch = null;
        conflict = result;
        submitting = false;
        byId('paper-conflict').hidden = false;
        const numbers = result.conflicts.map(key => questionsByKey.get(key)?.dataset.number).filter(Boolean);
        byId('paper-conflict-text').textContent = numbers.length
            ? 'Có thay đổi khác nhau ở câu ' + numbers.join(', ') + '. Chọn phiên bản bạn muốn giữ.'
            : 'Đáp án trên máy chủ vừa thay đổi. Kiểm tra lại trước khi nộp.';
        setStatus('Cần kiểm tra phiên bản đáp án', true);
    }

    async function send() {
        if (closed || active || (conflict && !expired)) return;
        if (!batch && !submitting && !expired && !Object.keys(pending).length) return;
        clearTimeout(saveTimer);
        clearTimeout(retryTimer);
        if (expired) batch = {revision, answers: {}, base: {}, submit: false};
        else if (!batch) promotePending();
        active = true;
        const data = batch;
        store();
        setStatus(expired ? 'Đang xác nhận chốt bài…' : (data.submit ? 'Đang nộp bài…' : 'Đang lưu…'));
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
                try { sessionStorage.removeItem(storageKey); } catch { /* server has the final copy */ }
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
                    recordConflict(result);
                    return;
                }
                if (response.status === 403 || response.status === 400) {
                    setStatus(result.error || 'Máy chủ từ chối lưu.', true);
                    for (const [key, value] of Object.entries(data.answers)) {
                        if (!Object.hasOwn(pending, key)) pending[key] = {base: data.base[key], value};
                    }
                    batch = null;
                    submitting = false;
                    return;
                }
                throw new Error('Lỗi kết nối');
            }
            revision = result.revision;
            for (const [key, value] of Object.entries(result.accepted || {})) {
                if (value === null) delete serverAnswers[key];
                else serverAnswers[key] = value;
            }
            if (result.answers) reconcile(result.answers);
            batch = null;
            setStatus('Đã lưu trên máy chủ');
        } catch {
            retry = true;
            setStatus('Mất kết nối. Đáp án đang chờ gửi lại.', true);
        } finally {
            active = false;
            if (!closed) {
                store();
                lockInputs();
                if (retry) retryTimer = setTimeout(send, 3000);
            }
        }
        if (!closed && !retry && (submitting || expired || Object.keys(pending).length)) {
            if (expired) retryTimer = setTimeout(send, 750);
            else if (submitting) send();
            else scheduleSave();
        }
    }

    let savedDraft;
    try {
        let raw = sessionStorage.getItem(storageKey);
        if (!raw) {
            raw = localStorage.getItem(storageKey);
            if (raw) {
                sessionStorage.setItem(storageKey, raw);
                localStorage.removeItem(storageKey);
            }
        }
        savedDraft = JSON.parse(raw || 'null');
    } catch { /* ignore unavailable or corrupted storage */ }
    if (savedDraft) {
        flags = new Set(Array.isArray(savedDraft.flags) ? savedDraft.flags : []);
        if (deadline > performance.now()) {
            if (savedDraft.version === 2) {
                pending = savedDraft.pending || {};
                batch = savedDraft.batch || null;
                if (batch) batch.submit = false; // A recovered tab can review before submitting again.
            } else {
                const sameVersion = savedDraft.revision === revision;
                for (const [key, value] of Object.entries(savedDraft.pending || {})) {
                    pending[key] = {base: sameVersion ? (serverAnswers[key] ?? null) : undefined, value};
                }
                if (!sameVersion && Object.keys(pending).length) {
                    batch = {answers: {}, base: {}};
                    recordConflict({answers: serverAnswers, revision, conflicts: Object.keys(pending)});
                }
            }
            const restored = {...(batch?.answers || {}), ...Object.fromEntries(
                Object.entries(pending).map(([key, item]) => [key, item.value])
            )};
            for (const [key, value] of Object.entries(restored)) {
                const q = questionsByKey.get(key);
                if (q) apply(q, value);
            }
        }
    }
    showSection(savedDraft?.section || '1', false);
    if (window.matchMedia('(max-width: 740px)').matches) {
        root.querySelector('.paper-map-details').open = false;
    }
    for (const q of questions) updateQuestion(q);
    progress();
    lockInputs();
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
                updateQuestion(q);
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
    byId('paper-stage-select')?.addEventListener('change', event => showSection(event.target.value, true));
    function jump(q) {
        showSection(q.closest('[data-stage]').dataset.stage, false);
        if (window.matchMedia('(max-width: 740px)').matches) {
            root.querySelector('.paper-map-details').open = false;
        }
        q.focus({preventScroll: true});
        q.scrollIntoView({block: 'start'});
    }
    for (const button of mapButtons.values()) {
        button.addEventListener('click', () => jump(byId('question-' + button.dataset.jump)));
    }
    byId('paper-next-empty').addEventListener('click', () => {
        const target = questions.find(q => {
            const state = progressState.get(q.dataset.key);
            return state !== 'complete' && q.closest('[data-stage]').dataset.stage === current;
        }) || questions.find(q => progressState.get(q.dataset.key) !== 'complete');
        if (target) jump(target);
    });
    function resolveConflict(keep) {
        if (!conflict) return;
        const saved = conflict;
        revision = saved.revision;
        conflict = null;
        if (!keep) pending = {};
        for (const [key, entry] of Object.entries(pending)) entry.base = saved.answers[key] ?? null;
        reconcile(saved.answers);
        byId('paper-conflict').hidden = true;
        setStatus(keep ? 'Đang đồng bộ đáp án bạn chọn…' : 'Đã mở đáp án trên máy chủ');
        lockInputs();
        store();
        send();
    }
    byId('paper-use-server').addEventListener('click', () => resolveConflict(false));
    byId('paper-keep-mine').addEventListener('click', () => resolveConflict(true));
    byId('paper-return').addEventListener('click', () => dialog.close());
    submit.addEventListener('click', () => {
        const {complete, partial} = progress();
        const remaining = questions.length - complete - partial;
        byId('paper-submit-summary').textContent = 'Đã nhập đáp án ' + (complete + partial) + '/' + questions.length
            + ' câu. ' + (partial ? partial + ' câu chưa trả lời đủ. ' : '')
            + (remaining ? remaining + ' câu bỏ trống. ' : '');
        dialog.showModal();
    });
    confirm.addEventListener('click', () => {
        dialog.close();
        submitting = true;
        lockInputs();
        send();
    });
    window.addEventListener('online', send);
    window.addEventListener('beforeunload', event => {
        if (!closed && !expired && (batch || Object.keys(pending).length)) {
            event.preventDefault();
            event.returnValue = '';
        }
    });
    function tick() {
        const sec = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
        const h = Math.floor(sec / 3600);
        const m = Math.floor(sec / 60) % 60;
        const s = sec % 60;
        const label = [h, m, s].map(n => String(n).padStart(2, '0')).join(':');
        if (timer.textContent !== label) timer.textContent = label;
        timer.classList.toggle('paper-urgent', sec <= 300);
        if (!sec && !expired) {
            expired = true;
            dialog.close();
            lockInputs();
            send();
        }
    }
    if (deadline !== null) {
        tick();
        setInterval(tick, 350);
    }

    for (const box of root.querySelectorAll('.paper-audio[data-plays]')) {
        const button = box.querySelector('[data-audio-play]');
        if (!button) continue;
        const note = box.querySelector('[data-audio-note]');
        const bar = box.querySelector('progress');
        let left = Number(box.dataset.left);
        let sound = null;
        const show = text => { note.textContent = text; };
        button.disabled = left < 1;
        if (left < 1) show('Đã hết lượt nghe');
        button.addEventListener('click', async () => {
            button.disabled = true;
            try {
                if (!sound) {
                    show('Đang tải bài nghe…');
                    const response = await fetch(box.dataset.audio, {credentials: 'same-origin'});
                    if (!response.ok) throw new Error('Chưa tải được bài nghe. Bấm nghe để thử lại.');
                    sound = new Audio(URL.createObjectURL(await response.blob()));
                    sound.addEventListener('timeupdate', () => { if (sound.duration) bar.value = sound.currentTime / sound.duration; });
                    sound.addEventListener('ended', () => {
                        bar.value = 0;
                        button.disabled = left < 1;
                        show(left < 1 ? 'Đã hết lượt nghe' : 'Còn ' + left + ' lượt');
                    });
                }
                // The turn is counted only once the recording is ready to play.
                const response = await fetch(root.dataset.endpoint, {
                    method: 'POST', credentials: 'same-origin',
                    headers: {'Content-Type': 'application/json', 'X-CSRFToken': form.querySelector('[name=csrfmiddlewaretoken]').value},
                    body: JSON.stringify({play: box.dataset.key}),
                });
                const result = await response.json();
                if (result.result) { window.location.assign(result.result); return; }
                if (!response.ok) { left = 0; throw new Error(result.error); }
                left = result.left;
                sound.currentTime = 0;
                await sound.play();
                show('Đang phát · còn ' + left + ' lượt');
            } catch (error) {
                show(error.message || 'Chưa phát được bài nghe.');
                button.disabled = left < 1;
            }
        });
    }
})();
