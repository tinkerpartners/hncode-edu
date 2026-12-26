(() => {
    'use strict';
    const root = document.getElementById('paper-take');
    if (!root) return;

    const preview = root.dataset.preview === '1';
    const byId = id => document.getElementById(id);
    const sync = byId('paper-sync');
    const timer = byId('paper-timer');
    const submit = byId('paper-submit');
    const dialog = byId('paper-submit-dialog');
    const form = byId('paper-csrf');
    const foot = root.querySelector('.paper-foot');
    const examBar = root.querySelector('.paper-exam-bar');
    function updateStickyOffset() {
        root.style.setProperty('--navbar-height', (byId('navigation')?.offsetHeight || 0) + 'px');
        const top = parseFloat(getComputedStyle(examBar).top) || 0;
        const below = Math.ceil(top + examBar.offsetHeight);
        root.style.setProperty('--paper-sticky-offset', below + 12 + 'px');
        root.style.setProperty('--paper-foot', foot.offsetHeight + 'px');
        root.style.setProperty('--paper-work', Math.max(420, window.innerHeight - root.getBoundingClientRect().top - window.scrollY) + 'px');
    }
    updateStickyOffset();
    window.addEventListener('resize', updateStickyOffset, {passive: true});
    if (window.ResizeObserver) {
        const watch = new ResizeObserver(updateStickyOffset);
        watch.observe(examBar);
        watch.observe(foot);
    }
    const confirm = byId('paper-confirm');
    const examMain = root.querySelector('.paper-exam-main');
    const questions = [...root.querySelectorAll('.paper-question')];
    const questionsByKey = new Map(questions.map(q => [q.dataset.key, q]));
    const mapButtons = new Map([...root.querySelectorAll('[data-jump]')].map(el => [el.dataset.jump, el]));
    const stages = [...root.querySelectorAll('[data-stage]')];
    const stageQuestions = new Map(stages.map(stage => [stage, [...stage.querySelectorAll('.paper-question')]]));
    // A passage with its questions is one page; loose questions of a section share one.
    const pages = [];
    for (const stage of stages) {
        let loose = null;
        for (const group of stage.querySelectorAll('.paper-group')) {
            const alone = Boolean(group.querySelector('.paper-side'));
            if (alone || !loose) {
                const page = {stage, groups: [], questions: [], split: group.classList.contains('has-side')};
                pages.push(page);
                loose = alone ? null : page;
            }
            const page = alone ? pages.at(-1) : loose;
            page.groups.push(group);
            page.questions.push(...group.querySelectorAll('.paper-question'));
        }
    }
    const pageOf = q => pages.findIndex(page => page.questions.includes(q));
    const range = page => {
        const [first, last] = [page.questions[0], page.questions.at(-1)].map(q => q?.dataset.number);
        return first === last ? 'Câu ' + first : 'Câu ' + first + '–' + last;
    };
    const wide = window.matchMedia('(min-width:1000px)');
    const strip = new Map();
    let deadline = root.dataset.seconds === '' ? null : performance.now() + Number(root.dataset.seconds) * 1000;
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
    let uploading = 0;
    let current = 0;
    let flags = new Set();
    const progressState = new Map();

    function store() {
        if (preview) return;
        try {
            sessionStorage.setItem(storageKey, JSON.stringify({
                version: 2, revision, pending, batch, flags: [...flags], page: current,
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
        if (question.querySelector('.paper-files-list li')) return 'complete';
        return (Array.isArray(value) ? value.length : value.trim()) ? 'complete' : 'empty';
    }

    function updateQuestion(q, answer = read(q)) {
        const state = completion(q, answer);
        progressState.set(q.dataset.key, state);
        const marked = flags.has(q.dataset.key);
        const label = {complete: 'đã trả lời', partial: 'chưa trả lời đủ', empty: 'chưa trả lời'};
        for (const button of [mapButtons.get(q.dataset.number), strip.get(q.dataset.number)]) {
            if (!button) continue;
            button.classList.toggle('has-answer', state === 'complete');
            button.classList.toggle('is-partial', state === 'partial');
            button.classList.toggle('is-flagged', marked);
            button.setAttribute('aria-label', 'Câu ' + q.dataset.number + ', ' + label[state] + (marked ? ', cần xem lại' : ''));
        }
        q.querySelector('.paper-flag').setAttribute('aria-pressed', String(marked));
    }

    function progress() {
        const states = [...progressState.values()];
        const complete = states.filter(value => value === 'complete').length;
        const partial = states.filter(value => value === 'partial').length;
        for (const el of root.querySelectorAll('[data-progress]')) el.textContent = complete + '/' + questions.length;
        byId('paper-bar').max = questions.length;
        byId('paper-bar').value = complete;
        byId('paper-review-count').textContent = flags.size ? flags.size + ' cần xem lại' : '';
        byId('paper-next-empty').disabled = complete === questions.length;
        for (const [stage, items] of stageQuestions) {
            const answered = items.filter(q => progressState.get(q.dataset.key) === 'complete').length;
            byId('paper-section-progress-' + stage.dataset.stage).textContent = answered + '/' + stage.dataset.count;
        }
        return {complete, partial};
    }

    function closeSide() {
        const open = root.querySelector('.paper-side.is-sheet');
        if (!open) return;
        open.classList.remove('is-sheet');
        document.documentElement.classList.remove('paper-lock');
        window.scrollTo(0, sideScroll);
        byId('paper-open-side').textContent = 'Xem bài đọc';
        watchSide();
    }

    function showMap(open) {
        byId('paper-map').hidden = !open && !wide.matches;
        byId('paper-map-open').setAttribute('aria-expanded', String(open));
    }

    function showPage(index, focus) {
        closeSide();
        current = pages[index] ? index : 0;
        const page = pages[current];
        if (!page) return;
        for (const stage of stages) stage.hidden = stage !== page.stage;
        for (const group of page.stage.querySelectorAll('.paper-group')) group.hidden = !page.groups.includes(group);
        root.classList.toggle('is-split', page.split);
        const note = page.stage.querySelector('.paper-instructions');
        if (note) {
            if (page.split) page.groups[0].querySelector('.paper-side').prepend(note);
            else page.stage.querySelector('h2').after(note);
        }
        const name = page.stage.querySelector('h2').textContent.trim();
        byId('paper-place').textContent = (stages.length > 1 ? name + ' · ' : '') + range(page);
        strip.clear();
        byId('paper-strip').replaceChildren(...page.questions.map(q => {
            const button = document.createElement('button');
            button.type = 'button';
            button.textContent = q.dataset.number;
            button.addEventListener('click', () => jump(q));
            strip.set(q.dataset.number, button);
            updateQuestion(q);
            return button;
        }));
        byId('paper-prev').disabled = current === 0;
        const next = pages[current + 1];
        byId('paper-next').firstElementChild.textContent = next ? range(next) : 'Nộp bài';
        byId('paper-next').classList.toggle('is-last', !next);
        byId('paper-next').setAttribute('aria-label', next ? 'Sang ' + range(next) : 'Nộp bài');
        byId('paper-next').hidden = !next && preview;
        for (const button of root.querySelectorAll('[data-section]')) button.setAttribute('aria-current', String(button.dataset.section === page.stage.dataset.stage));
        updateStickyOffset();
        for (const button of mapButtons.values()) button.classList.toggle('is-here', page.questions.some(q => q.dataset.number === button.dataset.jump));
        for (const button of mapButtons.values()) if (button.classList.contains('is-here') && wide.matches) { button.scrollIntoView({block: 'nearest'}); break; }
        fitOptions();
        if (focus) {
            window.scrollTo(0, 0);
            examMain.scrollTop = 0;
            for (const pane of root.querySelectorAll('.paper-stage:not([hidden]) :is(.paper-side,.paper-items)')) pane.scrollTop = 0;
        }
        watchSide();
        store();
    }

    function setStatus(message, error = false) {
        sync.textContent = message;
        sync.classList.toggle('paper-error', error);
    }

    function lockInputs() {
        for (const q of questions) for (const input of q.querySelectorAll('input, select, textarea, button')) input.disabled = expired || submitting || Boolean(conflict);
        if (submit) submit.disabled = byId('paper-next').disabled = expired || submitting || Boolean(conflict);
        confirm.disabled = submitting;
    }

    // A phone photo is several megabytes; the writing stays readable at this size.
    // Drawing it again also leaves out where and with which phone it was taken.
    async function smaller(file) {
        const picturePng = file.type === 'image/png';
        if (!file.type.startsWith('image/') || (picturePng && file.size < 900000)) return file;
        try {
            const picture = await createImageBitmap(file, {imageOrientation: 'from-image'});
            const scale = Math.min(1, 2200 / Math.max(picture.width, picture.height));
            const canvas = document.createElement('canvas');
            canvas.width = Math.round(picture.width * scale);
            canvas.height = Math.round(picture.height * scale);
            const pen = canvas.getContext('2d');
            pen.fillStyle = '#fff';
            pen.fillRect(0, 0, canvas.width, canvas.height);
            pen.drawImage(picture, 0, 0, canvas.width, canvas.height);
            picture.close?.();
            const blob = await new Promise(done => canvas.toBlob(done, 'image/jpeg', 0.85));
            return blob && (!picturePng || blob.size < file.size) ? new File([blob], file.name.replace(/\.\w+$/, '') + '.jpg', {type: 'image/jpeg'}) : file;
        } catch { return file; }
    }

    async function sendFile(q, fields) {
        const body = new FormData();
        for (const [name, value] of Object.entries(fields)) body.append(name, value);
        const response = await fetch(q.querySelector('.paper-files').dataset.upload, {
            method: 'POST', credentials: 'same-origin', headers: {'X-CSRFToken': token()}, body,
        });
        const result = await response.json().catch(() => ({error: response.status === 413 ? 'Tệp quá lớn.' : ''}));
        if (result.result) { closed = true; window.location.assign(result.result); throw new Error('Đã hết giờ làm bài.'); }
        if (!response.ok) throw new Error(result.error || 'Máy chủ chưa nhận được tệp.');
        return result;
    }

    // Say it before a slow upload, not after.
    function checked(file) {
        if (/\.hei[cf]$/i.test(file.name) || /hei[cf]/i.test(file.type)) throw new Error('Trình duyệt này chưa đọc được ảnh HEIC. Chụp bằng nút Chụp / chọn ảnh, hoặc chọn ảnh JPG, PNG.');
        if (file.size > 7 * 1024 * 1024) throw new Error('Tệp “' + file.name + '” lớn hơn 7 MB. Chọn tệp nhỏ hơn hoặc chụp từng trang.');
        return file;
    }

    async function addFiles(q, input) {
        const files = [...input.files];
        input.value = '';
        const box = q.querySelector('.paper-files');
        const note = box.querySelector('[data-file-note]');
        if (preview || !box.dataset.upload || !files.length) return;
        let sent = 0;
        uploading += 1;
        note.classList.remove('paper-error');
        try {
            for (const file of files) {
                note.textContent = 'Đang tải ' + (sent + 1) + '/' + files.length + '…';
                const item = await sendFile(q, {question: q.dataset.key, file: checked(await smaller(file))});
                sent += 1;
                const row = document.createElement('li');
                const link = document.createElement('a');
                const remove = document.createElement('button');
                row.dataset.token = item.token;
                link.href = item.url; link.target = '_blank'; link.rel = 'noopener';
                if (item.image) {
                    const image = document.createElement('img');
                    image.src = item.url; image.alt = item.name;
                    link.append(image);
                } else link.textContent = item.name;
                remove.type = 'button'; remove.className = 'paper-quiet'; remove.textContent = '×';
                remove.setAttribute('data-file-remove', '');
                remove.setAttribute('aria-label', 'Bỏ tệp ' + item.name);
                row.append(link, remove);
                box.querySelector('.paper-files-list').append(row);
            }
            note.textContent = 'Đã lưu ' + sent + ' tệp.';
        } catch (error) {
            note.classList.add('paper-error');
            note.textContent = (sent ? 'Đã lưu ' + sent + '/' + files.length + ' tệp. ' : '')
                + (error instanceof TypeError ? 'Mất mạng, tệp chưa được lưu. Chọn lại tệp để thử lại.' : error.message);
        } finally {
            uploading -= 1;
            updateQuestion(q);
            progress();
        }
    }

    async function removeFile(q, row) {
        const note = q.querySelector('[data-file-note]');
        if (preview || !window.confirm('Bỏ tệp này khỏi bài làm?')) return;
        try {
            await sendFile(q, {remove: row.dataset.token});
            row.remove();
            note.classList.remove('paper-error');
            note.textContent = 'Đã bỏ tệp.';
        } catch (error) {
            note.classList.add('paper-error');
            note.textContent = error instanceof TypeError ? 'Mất mạng, chưa bỏ được tệp.' : error.message;
        }
        updateQuestion(q);
        progress();
    }

    function scheduleSave() {
        clearTimeout(saveTimer);
        saveTimer = setTimeout(send, 500);
    }

    function changed(q) {
        if (expired || conflict || submitting || closed) return;
        const key = q.dataset.key;
        const value = read(q);
        if (preview) { updateQuestion(q, value); progress(); return; }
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
            ? 'Câu ' + numbers.join(', ') + ' ở trang này khác đáp án đã lưu từ cửa sổ hoặc máy khác. Chọn đáp án muốn giữ.'
            : 'Đáp án vừa được sửa từ cửa sổ hoặc máy khác. Kiểm tra lại trước khi nộp.';
        setStatus('Chọn đáp án muốn giữ', true);
    }

    // A new sign-in changes the token kept in the cookie.
    function token() {
        const cookie = /(?:^|;\s*)csrftoken=([^;]+)/.exec(document.cookie);
        return cookie ? decodeURIComponent(cookie[1]) : form.querySelector('input').value;
    }

    function signedOut(response) {
        const html = !(response.headers.get('Content-Type') || '').includes('json');
        if (html && ((response.redirected && /login/.test(response.url)) || response.status === 403)) throw Object.assign(new Error(), {login: true});
    }

    async function send() {
        if (preview || closed || active || (conflict && !expired)) return;
        if (!batch && !submitting && !expired && !Object.keys(pending).length) return;
        clearTimeout(saveTimer);
        clearTimeout(retryTimer);
        if (!batch) promotePending();
        // At the bell the server still takes what was typed, for a few seconds.
        if (expired) {
            for (const [key, item] of Object.entries(pending)) {
                batch.answers[key] = item.value;
                if (!Object.hasOwn(batch.base, key)) batch.base[key] = item.base;
            }
            pending = {};
            batch.submit = false;
        }
        active = true;
        const data = batch;
        store();
        setStatus(expired ? 'Đang xác nhận chốt bài…' : (data.submit ? 'Đang nộp bài…' : 'Đang lưu…'));
        let retry = false;
        let wait = 3000;
        try {
            const response = await fetch(root.dataset.endpoint, {
                method: 'POST',
                headers: {'Content-Type': 'application/json', 'X-CSRFToken': token()},
                credentials: 'same-origin', body: JSON.stringify(data),
            });
            signedOut(response);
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
                    // The same answers are likely refused again: ask less often.
                    retry = true;
                    wait = 10000;
                    return;
                }
                throw new Error('Lỗi kết nối');
            }
            revision = result.revision;
            if (timer && typeof result.seconds === 'number') {
                deadline = performance.now() + result.seconds * 1000;
                // The teacher gave more time after the bell rang here.
                if (expired && result.seconds > 1) expired = false;
            }
            for (const [key, value] of Object.entries(result.accepted || {})) {
                if (value === null) delete serverAnswers[key];
                else serverAnswers[key] = value;
            }
            if (result.answers) reconcile(result.answers);
            batch = null;
            setStatus('Đã lưu trên máy chủ');
        } catch (err) {
            retry = true;
            if (err.login) {
                setStatus('Cần đăng nhập lại để lưu bài. ', true);
                const link = document.createElement('a');
                link.href = '/accounts/login/?next=' + encodeURIComponent('/quiz/my-attempts/');
                link.target = '_blank';
                link.rel = 'noopener';
                link.textContent = 'Đăng nhập ở thẻ mới';
                sync.append(link);
            } else setStatus('Mất kết nối. Đáp án đang chờ gửi lại.', true);
        } finally {
            active = false;
            if (!closed) {
                store();
                lockInputs();
                if (retry) retryTimer = setTimeout(send, wait);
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
        if (deadline === null || deadline > performance.now()) {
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
    for (const q of questions) {
        q.addEventListener('change', event => {
            if (event.target.type === 'file') { addFiles(q, event.target); return; }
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
            if (button.hasAttribute('data-file-remove')) removeFile(q, button.closest('li'));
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
                list.dataset.accepted = '1';
                changed(q);
            }
            if (button.hasAttribute('data-order-save') || button.hasAttribute('data-order-clear')) {
                q.querySelector('.paper-order').dataset.accepted = button.hasAttribute('data-order-save') ? '1' : '0';
                changed(q);
            }
        });
    }
    for (const button of root.querySelectorAll('[data-section]')) button.addEventListener('click', () => {
        showMap(false);
        showPage(pages.findIndex(page => page.stage.dataset.stage === button.dataset.section), true);
    });
    function jump(q) {
        showMap(false);
        closeSide();
        const index = pageOf(q);
        if (index !== current) showPage(index, true);
        q.focus({preventScroll: true});
        if (wide.matches && !pages[index].split && pages[index].questions[0] === q) examMain.scrollTop = 0;
        else q.scrollIntoView({block: 'start'});
    }
    for (const button of mapButtons.values()) {
        button.addEventListener('click', () => jump(byId('question-' + button.dataset.jump)));
    }
    byId('paper-map-open').addEventListener('click', () => showMap(byId('paper-map').hidden));
    document.addEventListener('click', event => {
        if (!event.target.closest('#paper-map,#paper-map-open')) showMap(false);
    });
    document.addEventListener('keydown', event => {
        if (event.key !== 'Escape') return;
        showMap(false);
        closeSide();
    });
    byId('paper-prev').addEventListener('click', () => showPage(current - 1, true));
    byId('paper-next').addEventListener('click', () => {
        if (pages[current + 1]) showPage(current + 1, true);
        else submit?.click();
    });
    root.addEventListener('focusin', event => {
        const q = event.target.closest('.paper-question');
        if (q) for (const buttons of [strip, mapButtons]) for (const [number, button] of buttons) button.setAttribute('aria-current', String(number === q.dataset.number));
    });

    // Narrow screens: the passage scrolls away, so bring it back over the questions.
    let sideScroll = 0;
    let sideWatch = null;
    function watchSide() {
        sideWatch?.disconnect();
        const button = byId('paper-open-side');
        const side = pages[current]?.groups[0].querySelector('.paper-side');
        button.hidden = true;
        if (!side || !pages[current].split || !window.IntersectionObserver) return;
        const visibleQuestions = new Set();
        sideWatch = new IntersectionObserver(entries => {
            for (const entry of entries) {
                if (entry.isIntersecting) visibleQuestions.add(entry.target);
                else visibleQuestions.delete(entry.target);
            }
            // Keep the passage available while answering, even when its last
            // few lines remain visible above a short question.
            if (!side.classList.contains('is-sheet')) button.hidden = wide.matches || !visibleQuestions.size;
        }, {rootMargin: '-80px 0px'});
        for (const question of pages[current].questions) sideWatch.observe(question);
    }
    wide.addEventListener?.('change', () => { closeSide(); showMap(false); watchSide(); updateStickyOffset(); });
    showMap(false);
    function setNarrow(on) {
        root.classList.toggle('is-narrow', on);
        byId('paper-narrow').setAttribute('aria-pressed', String(on));
        fitOptions();
    }
    let narrow = window.innerWidth < 1200;
    try { narrow = JSON.parse(localStorage.getItem('hncode-quiz-take-narrow')) ?? narrow; } catch { /* optional */ }
    byId('paper-narrow').addEventListener('click', () => {
        setNarrow(!root.classList.contains('is-narrow'));
        try { localStorage.setItem('hncode-quiz-take-narrow', root.classList.contains('is-narrow')); } catch { /* optional */ }
    });
    // Short choices share a row when they fit on one line each.
    function fitOptions() {
        for (const list of root.querySelectorAll('.paper-stage:not([hidden]) .paper-group:not([hidden]) .paper-option-list')) {
            const rows = [...list.children];
            const plain = !list.querySelector('img, table');
            for (const columns of plain ? [4, 2, 1] : [1]) {
                list.style.setProperty('--columns', columns);
                if (columns === 1 || (rows.length >= columns && rows.length % columns === 0 && rows.every(row => row.offsetHeight < (row.querySelector('.mfrac') ? 84 : 60) && row.scrollWidth <= row.clientWidth + 1 && [...row.querySelectorAll('.katex')].every(x => x.getBoundingClientRect().right <= row.getBoundingClientRect().right)))) break;
            }
        }
    }
    setNarrow(narrow);
    let fitTimer;
    if (window.ResizeObserver) new ResizeObserver(() => { clearTimeout(fitTimer); fitTimer = setTimeout(fitOptions, 120); }).observe(examMain);
    document.fonts?.ready.then(() => fitOptions());
    window.addEventListener('load', () => setTimeout(fitOptions, 300));
    for (const group of root.querySelectorAll('.paper-group.has-side')) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'paper-to-items';
        button.textContent = 'Tới câu hỏi ↓';
        button.addEventListener('click', () => jump(group.querySelector('.paper-question')));
        group.querySelector('.paper-side').prepend(button);
    }
    byId('paper-open-side').addEventListener('click', event => {
        const side = pages[current].groups[0].querySelector('.paper-side');
        if (side.classList.contains('is-sheet')) { closeSide(); return; }
        sideScroll = window.scrollY;
        side.classList.add('is-sheet');
        document.documentElement.classList.add('paper-lock');
        event.target.textContent = 'Quay lại câu hỏi';
    });

    // Wide screens: drag the line between the passage and its questions.
    function setSide(value) {
        const width = Math.round(Math.min(70, Math.max(30, value)));
        root.style.setProperty('--paper-left', width + '%');
        for (const bar of root.querySelectorAll('.paper-divider')) bar.setAttribute('aria-valuenow', width);
        try { localStorage.setItem('hncode-quiz-take-split', width); } catch { /* optional */ }
    }
    for (const group of root.querySelectorAll('.paper-group.has-side')) {
        const bar = document.createElement('div');
        bar.className = 'paper-divider';
        bar.tabIndex = 0;
        for (const [name, value] of [['role', 'separator'], ['aria-orientation', 'vertical'], ['aria-label', 'Độ rộng bài đọc'], ['aria-valuemin', 30], ['aria-valuemax', 70], ['aria-valuenow', 50]]) bar.setAttribute(name, value);
        bar.addEventListener('pointerdown', event => { event.preventDefault(); bar.setPointerCapture(event.pointerId); });
        bar.addEventListener('pointermove', event => {
            if (!bar.hasPointerCapture(event.pointerId)) return;
            const box = group.getBoundingClientRect();
            setSide((event.clientX - box.left) / box.width * 100);
        });
        bar.addEventListener('keydown', event => {
            const step = {ArrowLeft: -3, ArrowRight: 3}[event.key];
            if (step) { event.preventDefault(); setSide(Number(bar.getAttribute('aria-valuenow')) + step); }
        });
        group.querySelector('.paper-side').after(bar);
    }
    try { const saved = Number(localStorage.getItem('hncode-quiz-take-split')); if (saved) setSide(saved); } catch { /* optional */ }
    byId('paper-next-empty').addEventListener('click', () => {
        const target = questions.find(q => {
            const state = progressState.get(q.dataset.key);
            return state !== 'complete' && pages[current].questions.includes(q);
        }) || questions.find(q => progressState.get(q.dataset.key) !== 'complete');
        if (target) jump(target);
    });
    showPage(Number(savedDraft?.page) || 0, false);
    for (const q of questions) updateQuestion(q);
    progress();
    lockInputs();
    scheduleSave();
    function resolveConflict(keep) {
        if (!conflict) return;
        const saved = conflict;
        revision = saved.revision;
        conflict = null;
        if (!keep) pending = {};
        for (const [key, entry] of Object.entries(pending)) entry.base = saved.answers[key] ?? null;
        reconcile(saved.answers);
        byId('paper-conflict').hidden = true;
        setStatus(keep ? 'Đang lưu đáp án ở trang này…' : 'Đã lấy đáp án đã lưu');
        lockInputs();
        store();
        send();
    }
    byId('paper-use-server').addEventListener('click', () => resolveConflict(false));
    byId('paper-keep-mine').addEventListener('click', () => resolveConflict(true));
    byId('paper-return').addEventListener('click', () => dialog.close());
    submit?.addEventListener('click', () => {
        if (uploading) { setStatus('Đợi tải xong ảnh bài làm rồi nộp.', true); return; }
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
        if (!closed && !expired && (uploading || batch || Object.keys(pending).length)) {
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
        if (sec <= 3 && sec && !active && !expired && Object.keys(pending).length) send();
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
        // Safari allows sound only from a tap: the element is started inside it.
        const SILENT = 'data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=';
        button.addEventListener('click', async () => {
            button.disabled = true;
            if (!sound) {
                sound = new Audio();
                sound.src = SILENT;
                sound.play().catch(() => {});
            }
            try {
                if (!sound.dataset.ready) {
                    show('Đang tải bài nghe…');
                    const response = await fetch(box.dataset.audio, {credentials: 'same-origin'});
                    if (!response.ok) throw new Error('Chưa tải được bài nghe. Bấm nghe để thử lại.');
                    sound.pause();
                    sound.src = URL.createObjectURL(await response.blob());
                    sound.dataset.ready = '1';
                    sound.addEventListener('timeupdate', () => { if (sound.duration) bar.value = sound.currentTime / sound.duration; });
                    sound.addEventListener('ended', () => {
                        bar.value = 0;
                        button.disabled = left < 1;
                        show(left < 1 ? 'Đã hết lượt nghe' : 'Còn ' + left + ' lượt');
                    });
                }
                sound.currentTime = 0;
                // A turn is counted only once the recording really plays.
                await sound.play();
                if (preview) { button.disabled = false; show('Đang phát'); return; }
                let result;
                try {
                    const response = await fetch(root.dataset.endpoint, {
                        method: 'POST', credentials: 'same-origin',
                        headers: {'Content-Type': 'application/json', 'X-CSRFToken': token()},
                        body: JSON.stringify({play: box.dataset.key}),
                    });
                    result = await response.json();
                    if (result.result) { window.location.assign(result.result); return; }
                    if (!response.ok) { left = 0; throw new Error(result.error); }
                } catch (error) {
                    sound.pause();
                    throw new Error(error.message || 'Chưa ghi được lượt nghe. Kiểm tra mạng rồi bấm nghe lại.');
                }
                left = result.left;
                show('Đang phát' + (left === null ? '' : ' · còn ' + left + ' lượt'));
            } catch (error) {
                show(error.name === 'NotSupportedError'
                    ? 'Trình duyệt chưa phát được tệp âm thanh này. Hãy báo giáo viên để kiểm tra tệp.'
                    : error.name === 'NotAllowedError'
                        ? 'Trình duyệt cần thêm một lần bấm để phát âm thanh. Bấm Nghe bài để thử lại.'
                        : (error.message || 'Chưa phát được bài nghe. Bấm nghe lại.'));
                button.disabled = left < 1;
            }
        });
    }
})();
