// Review the source as a paper, with optional tools for individual blocks.
window.quizIntake = ({root, data, element, action, api, mark, byId, paint, paintAll, take, saveDraft, checkAnswers}) => {
    const ai = root.dataset.ai === '1';
    const dialog = byId('paper-intake-dialog');
    const listBox = byId('paper-intake-list');
    const main = byId('paper-intake-main');
    const status = byId('paper-intake-status');
    const LIMIT = 18000;
    let blocks = [];
    let report = {warnings: [], error: '', count: 0};
    let at = 0;
    let view = 'one';
    let filter = 'all';
    let timer = 0;
    let run = 0;
    let job = null;
    let busy = null;
    let paperProposal = null;
    let taking = false;
    const state = () => data._intake;
    const call = body => api(root.dataset.save, {action: 'intake', ...body});
    const whole = () => blocks.map(b => b.text).join('\n');

    function say(text, error = false) {
        status.textContent = text;
        status.classList.toggle('paper-error', error);
    }

    function keep() {
        if (!data._intake) return;
        data._intake.text = whole();
        if (paperProposal && (paperProposal.before !== state().text || paperProposal.key !== state().key)) {
            paperProposal = null;
            byId('paper-intake-proposal')?.remove();
        }
        mark();
    }

    // Blocks keep their proposal and failure while the text around them moves.
    async function refresh(text = whole()) {
        const mine = ++run;
        const before = whole();
        busy = (async () => {
            const result = await call({step: 'inspect', text, key: state()?.key || ''});
            // Typed on meanwhile: that edit has its own check on the way.
            if (mine !== run || whole() !== before) return;
            const old = new Map();
            for (const b of blocks) if (b.proposal || b.failed) old.set(b.text, b);
            blocks = result.blocks.map(b => {
                const before = old.get(b.text);
                return before ? {...b, proposal: before.proposal, failed: before.failed, working: before.working} : b;
            });
            report = result;
            at = Math.min(at, Math.max(0, blocks.length - 1));
            keep();
        })();
        try { await busy; } catch (err) { if (mine === run) say(err.message, true); }
    }

    function partOf(index) {
        let from = index;
        while (from > 0 && blocks[from].kind !== 'part') from--;
        let to = index + 1;
        while (to < blocks.length && !['part', 'end'].includes(blocks[to].kind)) to++;
        return [from, to];
    }

    const bad = b => Boolean(b.issue && b.issue_type !== 'answer') ||
        (b.kind === 'head' && !report.count);
    const needsAnswers = () => blocks.some(b => b.issue_type === 'answer');
    const tone = b => b.working ? 'busy' : b.proposal ? 'offer' : bad(b) ? 'bad' : b.kind === 'question' ? 'ok' : '';
    const tones = {busy: 'AI đang sửa', offer: 'có đề xuất', bad: 'cần sửa', ok: 'đọc được'};
    const shown = b => filter === 'all' || (filter === 'bad' ? bad(b) : Boolean(b.proposal));

    function draw() {
        drawHead();
        drawList();
        drawMain();
    }

    function drawHead() {
        const questions = blocks.filter(b => b.kind === 'question');
        const wrong = blocks.filter(bad);
        const offers = blocks.filter(b => b.proposal);
        const head = byId('paper-intake-head');
        head.replaceChildren();
        const sum = element('p', null, 'qi-sum');
        sum.append(element('strong', (questions.length || report.count) + ' câu'));
        sum.append(element('span', wrong.length ? wrong.length + ' chỗ cần rà nguồn' : 'Nguồn đã đọc', 'pr-chip ' + (wrong.length ? 'is-fix' : 'is-ok')));
        if (needsAnswers()) sum.append(element('small', 'Có câu cần bổ sung đáp án', 'pe-meta'));
        head.append(sum);
        const pick = element('div', null, 'pe-scope');
        pick.setAttribute('role', 'group');
        pick.setAttribute('aria-label', 'Lọc khối');
        for (const [id, label] of [['all', 'Tất cả'], ['bad', 'Cần sửa ' + wrong.length], ...(offers.length || filter === 'offer' ? [['offer', 'Đề xuất ' + offers.length]] : [])]) {
            const button = action(label, () => { filter = id; draw(); });
            button.setAttribute('aria-pressed', filter === id);
            pick.append(button);
        }
        head.append(pick, element('span', null, 'pe-grow'));
        if (ai) {
            if (job) head.append(element('span', 'AI ' + job.done + '/' + job.total, 'pe-meta'), action('Dừng', () => { job.stop = true; drawHead(); }));
            else {
                const format = action('AI chuẩn hóa nguồn', proposePaper);
                format.disabled = taking;
                const fix = action('AI sửa chỗ lỗi (' + wrong.length + ')', () => many(blocks.filter(bad), 'all'), 'paper-quiet');
                fix.disabled = !wrong.length || taking;
                head.append(format, fix);
            }
            const safe = offers.filter(b => b.proposal.safe === true);
            if (offers.length) {
                const all = action('Nhận ' + safe.length + ' đề xuất đã qua kiểm tra cấu trúc', () => acceptAll(safe));
                all.disabled = !safe.length || Boolean(job);
                head.append(all);
            }
        }
        const go = action('Đưa vào trình soạn', () => finish(false), 'paper-primary');
        go.disabled = Boolean(job || taking || paperProposal || report.error || !report.count);
        head.append(go);
        if (ai && needsAnswers()) {
            const solve = action('Đưa vào và AI kiểm đáp án', () => finish(true));
            solve.disabled = go.disabled || (data.sections || []).some(s => s.groups.some(g => g.questions.length));
            if (!solve.disabled || go.disabled) head.append(solve);
        }
    }

    function drawList() {
        listBox.replaceChildren();
        const everything = action('Cả đề', () => { view = 'all'; draw(); }, 'qi-item is-part');
        everything.setAttribute('aria-current', view === 'all');
        listBox.append(everything);
        blocks.forEach((b, i) => {
            if (b.kind === 'head' && !b.text.trim()) return;
            if (b.kind !== 'part' && !shown(b)) return;
            const name = b.kind === 'question' ? 'Câu ' + b.label : b.label;
            const item = action(null, () => open(i), 'qi-item' + (b.kind === 'part' ? ' is-part' : ''));
            const mood = tone(b);
            item.append(element('span', name));
            if (mood) {
                const dot = element('i', null, 'qi-dot is-' + mood);
                dot.title = tones[mood];
                item.append(dot);
                item.setAttribute('aria-label', name + ', ' + tones[mood]);
            }
            item.setAttribute('aria-current', view === 'one' && i === at);
            listBox.append(item);
        });
        listBox.querySelector('[aria-current=true]')?.scrollIntoView({block: 'nearest'});
    }

    function shownText(b) {
        return b.kind === 'part' ? blocks.slice(...partOf(blocks.indexOf(b))).map(x => x.text).join('\n') : b.text;
    }

    async function open(i) {
        await settle();
        at = Math.min(i, blocks.length - 1);
        view = 'one';
        draw();
    }

    async function settle() {
        await line;
        if (timer) {
            clearTimeout(timer);
            timer = 0;
            await refresh();
        } else if (busy) { try { await busy; } catch { /* shown already */ } }
    }

    function edited(node) {
        clearTimeout(timer);
        timer = setTimeout(async () => {
            timer = 0;
            await refresh();
            drawHead();
            drawList();
            // Typing may have split this block; keep the field the teacher is in.
            const b = blocks[at];
            if (view === 'one' && b && node.isConnected && node.value === shownText(b)) drawView(b);
            else if (view === 'one') drawMain();
            else drawWarnings();
        }, 600);
    }

    function area(label, value, change) {
        const wrap = element('label', label, 'qi-field');
        const field = element('textarea', null, 'pe-text');
        field.spellcheck = false;
        field.value = value;
        field.addEventListener('input', () => change(field.value, field));
        wrap.append(field);
        return wrap;
    }

    function drawWarnings() {
        const box = byId('paper-intake-warnings');
        if (!box) return;
        box.replaceChildren(...[report.error, ...(state()?.warnings || []), ...report.warnings].filter(Boolean).map(t => element('p', t, 'paper-error')));
    }

    function pdfSource() {
        const pages = state()?.pdf_pages;
        if (!pages?.length) return null;
        const box = element('details', null, 'paper-form');
        box.append(element('summary', 'Đối chiếu PDF gốc · ' + pages.length + ' trang'));
        const select = element('select');
        select.setAttribute('aria-label', 'Trang PDF gốc');
        pages.forEach((page, index) => { const option = element('option', 'Trang ' + page.page); option.value = index; select.append(option); });
        const view = element('div');
        box.append(select, view, element('p', 'Nhận toàn đề rồi bấm AI rà soát để tự giải và kiểm tra đáp án. Chưa tự giao bài.', 'pe-meta'));
        const show = () => { view.replaceChildren(paint(element('div'), '![Trang PDF gốc](' + pages[Number(select.value)].image + ')')); paintAll(view); };
        select.addEventListener('change', show);
        box.addEventListener('toggle', () => { if (box.open && !view.childElementCount) show(); });
        return box;
    }

    function drawMain() {
        main.replaceChildren();
        if (view === 'all') {
            const left = element('div', null, 'qi-edit');
            left.append(element('div', null, 'qi-warnings'));
            left.firstChild.id = 'paper-intake-warnings';
            const original = pdfSource(); if (original) left.append(original);
            left.append(area('Đề', whole(), (value, node) => { blocks = [{kind: 'head', label: '', text: value}]; keep(); edited(node); }));
            const keys = area('Đáp án rời', state()?.key || '', (value, node) => { data._intake.key = value; keep(); edited(node); });
            keys.classList.add('is-short');
            left.append(keys);
            main.append(left);
            if (paperProposal && paperProposal.before === whole()) {
                const right = element('div', null, 'qi-view');
                right.id = 'paper-intake-proposal';
                const current = paperProposal;
                right.append(offer(current.before, current.result, async () => {
                    await settle();
                    if (paperProposal !== current || whole() !== current.before || state()?.key !== current.key) {
                        say('Nguồn đã thay đổi. Hãy chạy AI lại.', true);
                        return;
                    }
                    paperProposal = null;
                    await refresh(current.result.text);
                    say('Đã nhận bản nguồn đã chuẩn hóa.');
                    status.append(action('Hoàn tác', async () => {
                        if (whole() !== current.result.text) { say('Nguồn đã được sửa tiếp.', true); return; }
                        await refresh(current.before);
                        say('Đã hoàn tác.');
                        draw();
                    }, 'paper-quiet'));
                    draw();
                }, () => { paperProposal = null; draw(); }));
                main.append(right);
            }
            drawWarnings();
            return;
        }
        const b = blocks[at];
        if (!b) return;
        const left = element('div', null, 'qi-edit');
        const head = element('div', null, 'paper-heading');
        head.append(element('h3', b.kind === 'question' ? 'Câu ' + b.label : b.label));
        const nav = element('div', null, 'paper-inline');
        for (const [text, label, dir] of [['←', 'Khối trước', -1], ['→', 'Khối sau', 1]]) {
            const list = blocks.map((x, i) => i).filter(i => blocks[i].text.trim() && shown(blocks[i]));
            const next = dir > 0 ? list.find(i => i > at) : list.reverse().find(i => i < at);
            const button = action(text, () => open(next));
            button.setAttribute('aria-label', label);
            button.disabled = next === undefined;
            nav.append(button);
        }
        head.append(nav);
        left.append(head);
        const original = pdfSource(); if (original) left.append(original);
        left.append(area(b.kind === 'question' ? 'Đề' : b.kind === 'part' ? 'Đề của cả phần' : 'Nội dung', shownText(b), (value, node) => {
            if (b.kind === 'part') {
                const [from, to] = partOf(at);
                blocks.splice(from, to - from, {kind: 'part', label: b.label, text: value});
            } else {
                blocks[at].text = value;
                delete blocks[at].proposal;
                delete blocks[at].failed;
            }
            keep();
            edited(node);
        }));
        if (b.kind === 'question') left.append(answerField(b));
        if (ai && b.text.trim()) left.append(helper(b));
        const right = element('div', null, 'qi-view');
        right.id = 'paper-intake-view';
        main.append(left, right);
        drawView(b);
    }

    const hints = {MC: 'Ví dụ B', MA: 'Ví dụ A, C', TF: 'Đúng hoặc Sai', TG: 'Ví dụ a=Đ, b=S, c=Đ, d=S', NU: 'Ví dụ -0,5', SA: 'Ví dụ Hà Nội / Hanoi', FB: 'Các ô cách nhau bằng ;', MT: 'Ví dụ a=x, b=y', OR: 'Ví dụ b, a, c'};

    function answerField(b) {
        const form = element('form', null, 'qi-answer');
        const label = element('label', 'Đáp án');
        const field = element('input');
        const kind = b.question?.kind;
        field.value = b.question?.key || '';
        field.maxLength = 2000;
        field.placeholder = hints[kind] || 'Ví dụ B hoặc 12,5';
        field.disabled = kind === 'ES';
        label.append(field);
        const save = element('button', 'Lưu đáp án');
        save.type = 'submit';
        save.disabled = field.disabled;
        form.append(label, save);
        form.addEventListener('submit', async event => {
            event.preventDefault();
            await settle();
            await answer(b.label, at, field.value);
        });
        return form;
    }

    // One answer at a time: each is written into the text the last one left.
    let line = Promise.resolve();
    function answer(...args) {
        line = line.then(() => writeAnswer(...args));
        return line;
    }

    async function writeAnswer(label, index, value) {
        const b = blocks[index];
        if (!b || b.label !== label) return;
        const kind = b.question?.kind;
        try {
            const result = await call({step: 'answer', text: b.text, value: ['MC', 'MA', 'OR'].includes(kind) ? value.toUpperCase() : value});
            b.text = result.text;
            delete b.proposal;
            await refresh();
            say('Đã ghi đáp án câu ' + label + '.');
            const here = blocks[at];
            if (here?.kind === 'part' && view === 'one') {
                // Keep the table: the teacher is tabbing through it.
                drawHead();
                drawList();
                main.querySelector('.qi-field textarea').value = shownText(here);
            } else draw();
        } catch (err) { say(err.message, true); }
    }

    function partAnswers() {
        const [from, to] = partOf(at);
        const box = element('section', null, 'qi-part');
        box.append(element('h3', 'Đáp án của phần'));
        const table = element('div', null, 'qi-keys');
        blocks.slice(from, to).forEach((b, i) => {
            if (b.kind !== 'question') return;
            const label = element('label', 'Câu ' + b.label);
            const field = element('input');
            field.value = b.question?.key || '';
            field.placeholder = hints[b.question?.kind] || '';
            field.disabled = b.question?.kind === 'ES';
            if (!field.value && !field.disabled) label.className = 'is-missing';
            field.addEventListener('change', () => answer(b.label, from + i, field.value));
            label.append(field);
            table.append(label);
        });
        box.append(table);
        const paste = element('details');
        paste.append(element('summary', 'Dán bảng đáp án'));
        const form = element('form', null, 'paper-form paper-expand');
        const field = element('textarea');
        field.rows = 3;
        field.placeholder = '1A 2B 3C\nCâu 4: 12,5';
        field.setAttribute('aria-label', 'Bảng đáp án của phần');
        const go = element('button', 'Ghi vào phần này');
        go.type = 'submit';
        form.append(field, go);
        form.addEventListener('submit', async event => {
            event.preventDefault();
            await settle();
            const [a, z] = partOf(at);
            try {
                const result = await call({step: 'answers', text: blocks.slice(a, z).map(x => x.text).join('\n'), value: field.value});
                await refresh([...blocks.slice(0, a).map(x => x.text), result.text, ...blocks.slice(z).map(x => x.text)].join('\n'));
                say('Đã ghi đáp án ' + result.count + ' câu.');
                draw();
            } catch (err) { say(err.message, true); }
        });
        paste.append(form);
        box.append(paste);
        return box;
    }

    function helper(b) {
        const box = element('section', null, 'qi-ai');
        box.append(element('h3', b.kind === 'part' ? 'AI sửa cả phần' : 'AI sửa khối này'));
        const label = element('label', 'Yêu cầu thêm');
        const request = element('input');
        request.maxLength = 1000;
        request.placeholder = 'Ví dụ: tách 4 phương án, đổi công thức sang LaTeX';
        label.append(request);
        const bar = element('div', null, 'paper-inline');
        const queue = () => {
            if (b.kind !== 'part') return [blocks[at]];
            const [from, to] = partOf(at);
            return blocks.slice(from, to).filter(x => x.text.trim());
        };
        for (const [target, text] of [['all', 'Sửa định dạng'], ['body', 'Chỉ sửa đề'], ['key', 'Chỉ sửa đáp án']]) {
            const button = action(text, async () => {
                const wish = request.value.trim();
                await settle();
                many(queue(), target, wish);
            }, target === 'all' ? '' : 'paper-quiet');
            button.disabled = Boolean(job) || Boolean(b.working);
            bar.append(button);
        }
        box.append(label, bar);
        if (b.failed) box.append(element('p', b.failed, 'paper-error'));
        return box;
    }

    function drawView(b) {
        const pane = byId('paper-intake-view');
        if (!pane) return;
        pane.replaceChildren();
        if (b.working) pane.append(element('p', 'AI đang sửa…', 'pe-meta'));
        if (b.proposal) pane.append(proposal(b));
        if (b.issue) pane.append(element('p', b.issue, 'paper-error'));
        if (b.kind === 'part') pane.append(partAnswers());
        const q = b.question;
        if (q) {
            const card = element('article', null, 'qi-card');
            const top = element('header', null, 'pe-edit-head');
            top.append(element('strong', 'Câu ' + b.label, 'pe-badge'), element('span', q.type, 'pe-meta'), element('span', null, 'pe-grow'), element('span', q.points.replace('.', ',') + ' điểm', 'pe-meta'));
            card.append(top, paint(element('div'), q.body));
            if (q.options.length) {
                const chosen = new Set(q.key.split(',').map(v => v.trim().toLowerCase()));
                const rows = element('ol', null, 'pe-options');
                for (const o of q.options) {
                    const row = element('li', null, ['MC', 'MA'].includes(q.kind) && chosen.has(o.id) ? 'is-key' : '');
                    row.append(element('b', q.kind === 'TG' ? o.id + ')' : o.id.toUpperCase()), paint(element('div'), o.text));
                    rows.append(row);
                }
                card.append(rows);
            }
            for (const t of q.targets) card.append(paint(element('div'), t.id + '. ' + t.text));
            card.append(element('p', q.kind === 'ES' ? 'Chấm tay' : 'Đáp án: ' + (q.key || 'chưa có'), q.key || q.kind === 'ES' ? 'qi-key' : 'qi-key paper-error'));
            if (q.explanation) {
                const more = element('details');
                more.append(element('summary', 'Lời giải'), paint(element('div'), q.explanation));
                card.append(more);
            }
            pane.append(card);
        } else if (!b.proposal && b.kind === 'head') pane.append(element('p', bad(b) ? 'Chưa nhận ra câu nào. Mỗi câu bắt đầu bằng “Câu 1.”' + (ai ? ' Bấm “AI chuẩn hóa nguồn” để chuyển sang mẫu này.' : '') : 'Phần mở đầu đề.', 'pe-meta'));
        else if (!b.proposal && b.kind === 'passage') pane.append(paint(element('div'), b.text.replace(/^ngữ liệu\s*:\s*/i, '')));
        else if (!b.proposal && b.kind === 'end') pane.append(element('p', 'Bảng đáp án và lời giải ở cuối đề được ghép vào từng câu theo số.', 'pe-meta'));
        paintAll(pane);
    }

    // Lines that differ, in order. Long texts skip the quadratic comparison.
    function diff(before, after) {
        const a = before.split('\n');
        const b = after.split('\n');
        if (a.length * b.length > 160000) return [...a.map(t => ['-', t]), ...b.map(t => ['+', t])];
        const best = Array.from({length: a.length + 1}, () => new Uint16Array(b.length + 1));
        for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--) best[i][j] = a[i] === b[j] ? best[i + 1][j + 1] + 1 : Math.max(best[i + 1][j], best[i][j + 1]);
        const out = [];
        let i = 0;
        let j = 0;
        while (i < a.length || j < b.length) {
            if (i < a.length && j < b.length && a[i] === b[j]) { out.push([' ', a[i++]]); j++; }
            else if (i < a.length && (j >= b.length || best[i + 1][j] >= best[i][j + 1])) out.push(['-', a[i++]]);
            else out.push(['+', b[j++]]);
        }
        return out;
    }

    function offer(before, result, accept, drop) {
        const box = element('section', null, 'qi-offer');
        box.append(element('h3', 'Đề xuất của AI'));
        for (const text of result.warnings) box.append(element('p', text, 'paper-error'));
        if (result.retried) box.append(element('p', 'AI đã thử sửa lại một lần từ đề gốc sau khi kiểm tra máy phát hiện khác biệt.', 'pe-meta'));
        if (!result.safe) box.append(element('p', 'Cần đối chiếu đề gốc trước khi nhận. Đề xuất này không được nhận hàng loạt.', 'paper-error'));
        if (result.notes.length) {
            const notes = element('ul', null, 'pr-notes');
            for (const text of result.notes) notes.append(element('li', text));
            box.append(notes);
        }
        if (result.same) {
            box.append(element('p', result.safe ? 'Không có gì cần đổi.' : 'AI giữ nguyên nội dung; vẫn cần kiểm tra các lưu ý trên.', 'pe-meta'), action('Đóng', drop, 'paper-quiet'));
            return box;
        }
        const rows = element('div', null, 'qi-diff');
        for (const [sign, text] of diff(before.trim(), result.text.trim())) {
            if (sign === ' ' && !text.trim()) continue;
            const row = element('div', null, sign === '+' ? 'is-new' : sign === '-' ? 'is-old' : '');
            row.append(element('span', sign === ' ' ? '' : sign), element('span', text));
            rows.append(row);
        }
        const bar = element('div', null, 'paper-inline');
        bar.append(action(result.safe ? 'Nhận' : 'Tôi đã đối chiếu — nhận bản nháp', accept, 'paper-primary'), action('Bỏ', drop, 'paper-quiet'));
        box.append(rows, bar);
        return box;
    }

    function proposal(b) {
        return offer(b.text, b.proposal, async () => { await settle(); await acceptAll(blocks.includes(b) ? [b] : blocks.filter(x => x.text === b.text && x.proposal)); }, () => { delete b.proposal; draw(); });
    }

    async function acceptAll(list) {
        const before = whole();
        const chosen = new Set(list.filter(b => b.proposal));
        const texts = blocks.map(b => {
            if (!chosen.has(b)) return b.text;
            // Blank lines between blocks belong to the layout, not to the AI.
            const tail = b.text.match(/\n*$/)[0];
            const text = b.proposal.text + tail;
            delete b.proposal;
            return text;
        });
        blocks = blocks.map((b, i) => ({...b, text: texts[i]}));
        await refresh(texts.join('\n'));
        say('Đã nhận ' + chosen.size + ' đề xuất. ');
        status.append(action('Hoàn tác', async () => { await refresh(before); say('Đã hoàn tác.'); draw(); }, 'paper-quiet'));
        draw();
    }

    // Long unread text is cut before something that looks like a question.
    function cut(text) {
        const lines = text.split('\n');
        const out = [];
        let rows = [];
        let size = 0;
        for (const line of lines) {
            const looks = /^\W*(?:bài|câu|question|phần|\d{1,3}\s*[.):])/iu.test(line);
            if (size > 4500 && (looks || (size > 9000 && !line.trim()) || size + line.length > LIMIT)) {
                out.push(rows.join('\n'));
                rows = [];
                size = 0;
            }
            rows.push(line);
            size += line.length + 1;
        }
        out.push(rows.join('\n'));
        return out;
    }

    async function repair(b, target, request) {
        const pieces = b.text.length > LIMIT ? cut(b.text) : [b.text];
        const key = [state()?.key, blocks.find(x => x.kind === 'end')?.text].filter(Boolean).join('\n').slice(0, 8000);
        const done = [];
        for (const piece of pieces) {
            if (job?.stop) throw new Error('Đã dừng.');
            if (!piece.trim()) { done.push({text: piece, notes: [], warnings: [], same: true}); continue; }
            done.push(await api(root.dataset.save, {action: 'ai', task: 'mend', text: piece, target, request, key: b.kind === 'end' ? '' : key, fragment: pieces.length > 1 || !['whole', 'question'].includes(b.kind)}));
        }
        return {
            text: done.map(r => r.text).join('\n'),
            notes: done.flatMap(r => r.notes).slice(0, 12),
            warnings: [...new Set(done.flatMap(r => r.warnings))],
            same: done.every(r => r.same),
            safe: done.every(r => r.safe === true),
            retried: done.some(r => r.retried),
        };
    }

    async function syncSource() {
        if (state()?.pdf_pages?.length && !await saveDraft()) {
            throw new Error('Chưa lưu nguồn PDF. Hãy lưu rồi thử lại.');
        }
    }

    async function proposePaper() {
        if (job || taking) return;
        const mine = {total: 1, done: 0, stop: false};
        job = mine;
        drawHead();
        try {
            await settle();
            const before = whole();
            if (!before.trim()) return;
            if (before.length > LIMIT && blocks.filter(b => b.kind === 'question').length === 0) {
                throw new Error('Nguồn dài chưa nhận diện được câu. Dùng mục Cả đề để tách phần cần xử lý rồi thử lại.');
            }
            await syncSource();
            const source = state();
            const key = source.key;
            const result = await repair({kind: 'whole', text: before}, 'all', '');
            if (mine.stop || state() !== source || before !== whole() || key !== source.key || !dialog.open) return;
            // Reject unparseable proposals before allowing replacement of the source.
            const checked = await call({step: 'take', text: result.text, key: source.key || ''}).catch(() => {
                throw new Error('AI chưa tách được đề này thành câu. Thử lại, hoặc viết “Câu 1.”, “Câu 2.” trước mỗi câu.');
            });
            if (mine.stop || state() !== source || before !== whole() || key !== source.key || !dialog.open) return;
            const count = checked.paper.sections.reduce((total, section) =>
                total + section.groups.reduce((sum, group) => sum + group.questions.length, 0), 0);
            if (report.count && count < report.count) {
                result.warnings.push('Số câu đọc được giảm từ ' + report.count + ' còn ' + count + '. Đối chiếu lại đề gốc.');
                result.safe = false;
            }
            result.warnings = [...new Set([...result.warnings, ...checked.warnings.filter(note => !note.includes('Chưa có đáp án'))])];
            if (result.same && !result.warnings.length && !result.notes.length) { say('Nguồn đã đúng mẫu.'); return; }
            paperProposal = {before, key, result};
            view = 'all';
            say('Đã đọc ' + count + ' câu từ đề xuất. Đối chiếu bản chuẩn hóa rồi nhận một lần.');
        } catch (error) {
            if (!mine.stop) say(error.message, true);
        } finally {
            if (job === mine) job = null;
            draw();
        }
    }

    async function many(list, target, request = '') {
        if (job || taking) return;
        const queue = [...list];
        if (!queue.length) return;
        job = {total: queue.length, done: 0, stop: false};
        const mine = job;
        drawHead();
        try { await syncSource(); }
        catch (error) { job = null; say(error.message, true); drawHead(); return; }
        const worker = async () => {
            while (queue.length && !mine.stop) {
                const b = queue.shift();
                const sent = b.text;
                b.working = true;
                b.failed = '';
                draw();
                let result = null;
                let failed = '';
                try { result = await repair(b, target, request); } catch (err) { failed = err.message; }
                // The list may have been read again meanwhile.
                for (const x of blocks.filter(x => x.text === sent)) {
                    x.working = false;
                    if (result) x.proposal = result;
                    x.failed = failed;
                }
                mine.done++;
                if (/khóa AI|hạn mức|cổng OpenRouter|mô hình AI/i.test(failed)) mine.stop = true;
                if (failed) say(failed, true);
                // A field being typed in is not redrawn under the teacher.
                if (dialog.contains(document.activeElement) && /^(TEXTAREA|INPUT)$/.test(document.activeElement.tagName)) { drawHead(); drawList(); if (view === 'one' && blocks[at]) drawView(blocks[at]); }
                else draw();
            }
        };
        say('');
        await Promise.all([worker(), worker()]);
        for (const b of blocks) b.working = false;
        job = null;
        const offers = blocks.filter(b => b.proposal && !b.proposal.same).length;
        if (!mine.stop) say(offers ? 'Có ' + offers + ' đề xuất chờ duyệt.' : 'Không có gì cần đổi.');
        for (const b of blocks) if (b.proposal?.same && blocks[at] !== b) delete b.proposal;
        draw();
    }

    async function finish(withAI) {
        if (taking || job || paperProposal) return;
        taking = true;
        drawHead();
        try {
            await settle();
            const text = whole();
            const source = state();
            const key = source?.key;
            const result = await call({step: 'take', text, key: key || ''});
            if (state() !== source || whole() !== text || state()?.key !== key || !dialog.open) throw new Error('Nguồn đã thay đổi. Hãy kiểm tra lại.');
            take(result);
            delete data._intake;
            mark();
            dialog.close();
            byId('paper-intake-open').hidden = true;
            if (withAI) await checkAnswers();
        } catch (err) {
            say(err.message, true);
            const i = blocks.findIndex(b => b.issue);
            if (i >= 0) open(i);
        } finally { taking = false; if (dialog.open) drawHead(); }
    }

    async function start(source) {
        if (source) data._intake = {text: source.text, key: source.key || '', warnings: source.warnings || [], ...(source.pdf_pages ? {pdf_pages: source.pdf_pages} : {})};
        if (!data._intake) return;
        byId('paper-intake-open').hidden = false;
        blocks = [];
        report = {warnings: [], error: '', count: 0};
        at = 0;
        view = 'one';
        filter = 'all';
        paperProposal = null;
        say('Đang đọc…');
        if (!dialog.open) dialog.showModal();
        await refresh(data._intake.text);
        if (report.error || state()?.pdf_pages?.length) view = 'all';
        if (blocks.length) say('');
        const first = blocks.findIndex(bad);
        at = first >= 0 ? first : Math.max(0, blocks.findIndex(b => b.kind === 'question'));
        draw();
    }

    byId('paper-intake-drop').addEventListener('click', () => {
        if (!window.confirm('Bỏ văn bản đang rà? Câu đã có trong đề được giữ.')) return;
        if (job) job.stop = true;
        delete data._intake;
        mark();
        byId('paper-intake-open').hidden = true;
        dialog.close();
    });
    byId('paper-intake-open').addEventListener('click', () => start());
    byId('paper-intake-open').hidden = !data._intake;
    dialog.addEventListener('close', () => { if (job) job.stop = true; });
    if (data._intake) start();

    return {start, offer};
};
