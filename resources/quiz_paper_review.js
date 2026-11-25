// Review workspace: one question at a time, teacher verdicts and AI findings.
window.quizReview = ({root, data, element, action, api, mark, message, paint, paintAll, place, ordinal, answerLine, issueOf, open, edit, show}) => {
    const ai = root.dataset.ai === '1';
    const failed = new WeakMap();
    const working = new Set();
    let filter = 'all';
    let batch = null;

    const list = () => data.sections.flatMap(s => s.groups.flatMap(g => g.questions));

    // A verdict belongs to one wording of the question.
    function face(q) {
        const text = JSON.stringify([q.kind, q.body, q.options, q.targets, q.key, q.explanation, q.tolerance].map(v => v ?? null));
        let hash = 2166136261;
        for (let i = 0; i < text.length; i++) hash = Math.imul(hash ^ text.charCodeAt(i), 16777619) >>> 0;
        return hash.toString(36) + text.length.toString(36);
    }

    const verdict = q => q.review?.face === face(q) ? q.review.state : '';
    const finding = q => q.ai?.face === face(q) ? q.ai : null;
    const suspect = q => {
        const found = finding(q);
        return Boolean(found && (['key_wrong', 'unclear'].includes(found.verdict) || found.issues.some(i => i.severity === 'error')));
    };

    // What the question rail shows: '', ok, fix, suspect or issue.
    function state(q) {
        if (verdict(q)) return verdict(q);
        if (issueOf(q)) return 'issue';
        if (suspect(q)) return 'suspect';
        return finding(q) ? 'checked' : '';
    }

    const labels = {ok: 'đã duyệt', fix: 'cần sửa', suspect: 'AI nghi ngờ', issue: 'chưa hợp lệ', checked: 'AI đã kiểm'};
    const filters = [
        ['all', 'Tất cả', () => true],
        ['todo', 'Chưa duyệt', q => !verdict(q)],
        ['suspect', 'Cần xem', q => ['fix', 'suspect', 'issue'].includes(state(q))],
    ];
    const visible = q => filters.find(f => f[0] === filter)[2](q);

    function setVerdict(q, value) {
        if (verdict(q) === value) delete q.review;
        else q.review = {state: value, face: face(q), ...(q.review?.note ? {note: q.review.note} : {})};
        mark();
        if (value === 'ok' && verdict(q) === 'ok') step(q, 1, true);
        else show();
    }

    function step(q, dir, todo = false) {
        const all = list();
        const at = all.indexOf(q);
        const rest = dir > 0 ? all.slice(at + 1) : all.slice(0, at).reverse();
        const next = (todo && rest.find(x => visible(x) && !verdict(x))) || rest.find(visible) || rest[0];
        if (next) open(next); else show();
    }

    function slim(q) {
        const {review, ai: found, source, ...rest} = q;
        return rest;
    }

    async function check(q) {
        if (working.has(q)) return;
        working.add(q);
        failed.delete(q);
        show();
        const sent = face(q);
        try {
            const result = await api(root.dataset.save, {action: 'ai', task: 'review', question: slim(q), prompt: place(q)?.group.prompt || ''});
            if (face(q) === sent) { q.ai = {...result, face: sent}; mark(); }
        } catch (err) { failed.set(q, err.message); } finally {
            working.delete(q);
            show();
        }
    }

    // Two questions at a time; the teacher can stop between them.
    async function runAll(title) {
        const queue = list().filter(q => !finding(q) && !issueOf(q));
        if (!queue.length) { message('Không còn câu nào cần chạy.'); return; }
        batch = {title, total: queue.length, done: 0, stop: false};
        const job = batch;
        const worker = async () => {
            while (queue.length && !job.stop) {
                const q = queue.shift();
                await check(q);
                job.done++;
                // A refused key or an empty account fails every question.
                if (/khóa AI|hạn mức|cổng OpenRouter/i.test(failed.get(q) || '')) { job.stop = true; message(failed.get(q), true); }
                show();
            }
        };
        show();
        await Promise.all([worker(), worker()]);
        batch = null;
        const bad = list().filter(suspect).length;
        if (!job.stop) message('AI đã kiểm ' + job.done + ' câu, ' + bad + ' câu cần xem.');
        show();
    }

    function summary() {
        const all = list();
        const count = name => all.filter(q => verdict(q) === name).length;
        const box = element('div', null, 'pr-summary');
        const bar = element('progress');
        bar.max = all.length || 1;
        bar.value = count('ok');
        bar.setAttribute('aria-label', 'Số câu đã duyệt');
        box.append(element('strong', 'Đã duyệt ' + count('ok') + '/' + all.length), bar);
        const pick = element('div', null, 'pe-scope');
        pick.setAttribute('role', 'group');
        pick.setAttribute('aria-label', 'Lọc câu');
        for (const [id, label, test] of filters) {
            const button = action(label + (id === 'all' ? '' : ' ' + all.filter(test).length), () => { filter = id; show(); });
            button.setAttribute('aria-pressed', filter === id);
            pick.append(button);
        }
        box.append(pick);
        if (ai) {
            const tools = element('div', null, 'paper-inline');
            if (batch) tools.append(element('span', batch.title + ' ' + batch.done + '/' + batch.total, 'pe-meta'), action('Dừng', () => { batch.stop = true; show(); }, 'paper-quiet'));
            else tools.append(action('AI kiểm cả đề', () => runAll('Đang kiểm')));
            box.append(tools);
        }
        return box;
    }

    const verdicts = {
        agree: ['ok', 'AI giải ra cùng đáp án'],
        key_ok: ['ok', 'Đáp án của đề đúng sau khi đối chiếu'],
        key_wrong: ['bad', 'Đáp án của đề có thể sai'],
        unclear: ['warn', 'Chưa đủ căn cứ để kết luận'],
        none: ['ok', 'Đã kiểm nội dung đề'],
    };
    const parts = {body: 'Nội dung', options: 'Phương án', explanation: 'Lời giải', image: 'Hình', answer: 'Đáp án'};

    function aiBlock(q) {
        const box = element('section', null, 'pr-ai');
        const head = element('div', null, 'paper-inline');
        const busy = working.has(q);
        const run = action(busy ? 'AI đang làm…' : finding(q) ? 'Kiểm lại' : 'AI kiểm câu này', () => check(q));
        run.disabled = busy;
        head.append(run);
        box.append(head);
        if (failed.has(q)) box.append(element('p', failed.get(q), 'paper-error'));
        const found = finding(q);
        if (found) {
            const [tone, text] = verdicts[found.verdict] || verdicts.unclear;
            const line = element('p', text, 'pr-verdict is-' + tone);
            box.append(line);
            if (found.verdict !== 'none') {
                const pair = element('dl', null, 'pr-pair');
                pair.append(element('dt', 'Đáp án đề'), paint(element('dd'), answerLine(q) || '—'), element('dt', 'AI'), paint(element('dd'), found.answer || '—'));
                box.append(pair);
            }
            if (found.reasoning) {
                const why = element('details');
                why.open = tone !== 'ok';
                why.append(element('summary', 'Cách giải của AI'), paint(element('div'), found.reasoning));
                box.append(why);
            }
            if (found.issues.length) {
                const rows = element('ul', null, 'pr-issues');
                for (const issue of found.issues) {
                    const row = element('li', null, issue.severity === 'error' ? 'is-error' : '');
                    row.append(element('strong', parts[issue.field] || 'Đề'), paint(element('div'), issue.message));
                    if (issue.suggestion) row.append(paint(element('div', null, 'pe-meta'), 'Gợi ý: ' + issue.suggestion));
                    rows.append(row);
                }
                box.append(rows);
            }
        }
        return box;
    }

    function panel(q) {
        const pane = element('div', null, 'pr-panel');
        pane.append(summary());
        if (!q) { pane.append(element('p', 'Đề chưa có câu nào.', 'pe-empty')); return pane; }
        const head = element('header', null, 'pr-head');
        head.append(element('strong', 'Câu ' + ordinal(q)), element('span', labels[state(q)] || 'chưa duyệt', 'pr-chip is-' + (state(q) || 'none')));
        const nav = element('div', null, 'paper-inline');
        for (const [text, label, dir] of [['←', 'Câu trước (K)', -1], ['→', 'Câu sau (J)', 1]]) {
            const button = action(text, () => step(q, dir));
            button.title = label;
            button.setAttribute('aria-label', label);
            nav.append(button);
        }
        head.append(nav);
        pane.append(head);
        if (issueOf(q)) pane.append(element('p', 'Câu này ' + issueOf(q) + '.', 'paper-error'));
        const bar = element('div', null, 'pr-actions');
        const ok = action('✓ Đạt', () => setVerdict(q, 'ok'), 'pr-ok');
        const bad = action('✕ Cần sửa', () => setVerdict(q, 'fix'), 'pr-fix');
        ok.title = 'Phím A';
        bad.title = 'Phím X';
        ok.disabled = Boolean(issueOf(q));
        ok.setAttribute('aria-pressed', verdict(q) === 'ok');
        bad.setAttribute('aria-pressed', verdict(q) === 'fix');
        bar.append(ok, bad, action('Sửa câu này', () => edit(q), 'paper-quiet'));
        pane.append(bar);
        if (verdict(q) === 'fix' || q.review?.note) {
            const label = element('label', 'Ghi chú');
            const note = element('textarea');
            note.rows = 2;
            note.maxLength = 1000;
            note.value = q.review?.note || '';
            note.addEventListener('input', () => {
                q.review = {...(q.review || {state: 'fix', face: face(q)}), note: note.value};
                mark();
            });
            label.append(note);
            pane.append(label);
        }
        if (ai) pane.append(aiBlock(q));
        return pane;
    }

    document.addEventListener('keydown', event => {
        if (!root.classList.contains('is-review') || event.ctrlKey || event.metaKey || event.altKey) return;
        if (event.target.closest('input,textarea,select,[contenteditable],.ace_editor') || document.querySelector('dialog[open]')) return;
        const q = window.quizReview.current;
        if (!q) return;
        const key = event.key.toLowerCase();
        if (key === 'a' && !issueOf(q)) setVerdict(q, 'ok');
        else if (key === 'x') setVerdict(q, 'fix');
        else if (key === 'j') step(q, 1);
        else if (key === 'k') step(q, -1);
        else return;
        event.preventDefault();
    });

    return {
        state, visible, labels,
        render(pane, q) {
            window.quizReview.current = q;
            const top = pane.scrollTop;
            const same = pane.peShown === q;
            pane.replaceChildren(panel(q));
            pane.peShown = q;
            pane.scrollTop = same ? top : 0;
            paintAll(pane);
        },
    };
};
