(() => {
    'use strict';
    const root = document.getElementById('paper-builder');
    if (!root) return;

    const byId = id => document.getElementById(id);
    const data = JSON.parse(byId('paper-data').textContent);
    const types = JSON.parse(byId('paper-kinds').textContent);
    const csrf = byId('paper-csrf').querySelector('[name=csrfmiddlewaretoken]').value;
    const status = byId('paper-status');
    // The same editor writes one item of the question bank: a question or a cluster.
    const desk = root.dataset.desk !== undefined;
    let revision = desk ? root.dataset.revision : Number(root.dataset.revision);
    let dirty = false;
    let generation = 0;
    let busy = false;
    let autoBusy = false;
    let editing = null;
    let editingSection = null;
    let onlyIssues = false;
    let onlyCurrent = false;
    let scope = 'q';
    let selected = null;
    let textBase = null;
    let textTimer = 0;
    let textRun = 0;
    let textPending = false;
    let previewTimer = 0;
    const frames = {
        toan: ['Toán', 90, [12, '0.25'], [4, '1'], [6, '0.5']],
        khtn: ['Vật lí, Hóa học, Sinh học, Địa lí', 50, [18, '0.25'], [4, '1'], [6, '0.25']],
        khxh: ['Lịch sử, GDKT và PL, Công nghệ, Tin học', 50, [24, '0.25'], [4, '1']],
        anh: ['Ngoại ngữ', 50, [40, '0.25']],
    };
    const frameTitles = ['Trắc nghiệm nhiều lựa chọn', 'Trắc nghiệm đúng sai', gettext('Trả lời ngắn')];
    let autosave = 0;
    let saveBlocked = false;
    let undo = null;
    const rendered = new Map();
    const lastHtml = new WeakMap();
    let hideKeys = false;
    let lastField = null;
    const bankOrigins = new WeakMap();
    const questionForms = new WeakMap();
    const cards = new Map();
    let choiceGroup = 0;
    let review = null;
    let intake = null;
    let groupToSave;
    let issues = [];

    function element(tag, label, cls) {
        const node = document.createElement(tag);
        if (label !== null && label !== undefined) node.textContent = label;
        if (cls) node.className = cls;
        return node;
    }

    function action(label, handler, cls) {
        const node = element('button', label, cls);
        node.type = 'button';
        node.addEventListener('click', handler);
        return node;
    }

    function input(label, value, change, settings = {}) {
        const wrapper = element('label', label, settings.type === 'checkbox' ? 'paper-check' : '');
        const field = element(settings.rows ? 'textarea' : 'input');
        if (settings.rows) field.rows = settings.rows;
        if (settings.type) field.type = settings.type;
        if (settings.placeholder) field.placeholder = settings.placeholder;
        if (settings.maxLength) field.maxLength = settings.maxLength;
        if (settings.type === 'checkbox') {
            field.checked = Boolean(value);
            wrapper.prepend(field);
        } else {
            field.value = value ?? '';
            wrapper.append(field);
        }
        field.addEventListener(settings.type === 'checkbox' ? 'change' : 'input', () => {
            change(settings.type === 'checkbox' ? field.checked : field.value);
            mark();
        });
        return wrapper;
    }

    function message(text, error = false) {
        status.textContent = text;
        status.classList.toggle('paper-error', error);
        // Saving is automatic; the button appears only when it needs the teacher.
        byId('paper-save-retry').hidden = desk || !(error && dirty);
    }

    function updateTotals() {
        let count = 0;
        let total = 0;
        issues = [];
        for (const section of data.sections) {
            for (const group of section.groups) {
                for (const q of group.questions) {
                    count++;
                    total += Math.round((Number(String(q.points).replace(',', '.')) || 0) * 100);
                    const issue = questionIssue(q);
                    if (issue) issues.push({section, group, q, issue});
                }
            }
        }
        const tabCount = byId('paper-tab-count');
        if (tabCount) tabCount.textContent = count;
        byId('paper-totals').textContent = (desk ? '' : data.sections.length + ' phần · ') + count + ' câu · ' + (total / 100).toLocaleString('vi-VN', {minimumFractionDigits: 2, maximumFractionDigits: 2}) + ' điểm';
        byId('paper-builder-check').hidden = desk || (!issues.length && !onlyIssues);
        if (desk) {
            const cluster = data.sections[0]?.groups[0];
            byId('paper-desk-more').hidden = !cluster || (!cluster.prompt && !cluster.audio && count < 2);
            byId('paper-outline').hidden = count < 2;
        }
        byId('paper-open-issue').textContent = onlyIssues ? 'Hiện tất cả câu' : 'Cần rà: ' + issues.length + ' câu';
        byId('paper-open-issue').setAttribute('aria-pressed', onlyIssues);
        refreshOutline();
        const note = byId('paper-scoring-note');
        if (note && editing && !editing.questions) note.textContent = scoringNote(editing);
    }

    const blankNumbers = text => [...String(text || '').matchAll(/\[\[([0-9]{1,2})\]\]/g)].map(match => Number(match[1]));

    function questionIssue(q) {
        if (q.import_issues?.length) return 'cần rà nội dung chuyển đổi';
        if (!String(q.body || '').trim()) return 'chưa có nội dung';
        const marks = q.kind === 'FB' ? blankNumbers(q.body) : [];
        if (marks.length && Array.isArray(q.key) && q.key.length &&
            (new Set(marks).size !== marks.length || marks.length !== q.key.length || Math.max(...marks) !== marks.length)) {
            return 'có số ô trống chưa khớp với đáp án: mỗi ô [[1]], [[2]]… chỉ dùng một lần, đánh số liền nhau';
        }
        if (q.kind !== 'ES' && (q.key == null || q.key === '' ||
            (Array.isArray(q.key) && (!q.key.length || q.key.some(k => Array.isArray(k) && !k.length))))) return 'chưa đủ đáp án';
        if (['MC', 'MA', 'TG', 'MT', 'OR'].includes(q.kind) &&
            ((q.options || []).length < (q.kind === 'TG' ? 4 : 2) || q.options.some(o => !o.id || !o.text.trim()))) {
            return 'chưa đủ phương án hoặc mệnh đề';
        }
        if (['MT', 'TG'].includes(q.kind) && q.options.some(o => !Object.hasOwn(q.key, o.id))) return 'chưa chọn đáp án cho mọi mục';
        if (q.kind === 'OR' && q.key.length !== q.options.length) return 'chưa chốt thứ tự đúng';
        return null;
    }

    function openIssue(item) {
        showTab('questions');
        openQuestion(item.q);
        message('Câu này ' + item.issue + '.', true);
    }

    function place(q) {
        for (const section of data.sections) for (const group of section.groups) if (group.questions.includes(q)) return {section, group};
        return null;
    }

    // Both panes follow the page; only full screen scrolls inside the builder.
    const scroller = () => root.classList.contains('is-full') ? root : document.scrollingElement;
    const headBottom = () => parseFloat(root.style.getPropertyValue('--pe-top')) || 0;

    function reveal(node) {
        if (!node || !node.offsetParent) return;
        if (root.classList.contains('is-tex')) { node.scrollIntoView({block: 'nearest'}); return; }
        const at = node.getBoundingClientRect();
        const top = headBottom() + 8;
        if (at.top < top || at.top > window.innerHeight * 0.75) scroller().scrollTop += at.top - top;
    }

    function select(q) {
        selected = q;
        for (const [other, card] of cards) card.classList.toggle('is-current', other === q);
        for (const button of byId('paper-outline').querySelectorAll('button')) button.setAttribute('aria-current', button.peQuestion === q);
        showNumber();
        if (onlyCurrent || scope === 'r') renderPreview();
        if (byId('paper-split').dataset.show !== 'edit') reveal(cards.get(q));
    }

    function openQuestion(q, focus = true) {
        if (scope === 'l') {
            latex.goto(q);
            select(q);
            return;
        }
        if (scope === 'r') {
            select(q);
            showPane('edit');
            review.render(byId('paper-pane'), q);
            refreshOutline();
            return;
        }
        if (scope !== 'q') {
            const spot = place(q);
            if (scope === 'p' && spot && textBase && spot.section.id !== textBase.id) loadText(spot.section).then(() => jumpText(q));
            else jumpText(q);
            select(q);
            return;
        }
        editing = q;
        editingSection = null;
        selected = q;
        showPane('edit');
        renderPane();
        select(q);
        if (focus) byId('paper-pane').querySelector('textarea')?.focus({preventScroll: true});
    }

    function showPane(name, chosen = false) {
        const split = byId('paper-split');
        // On a wide screen both panes stay unless the teacher picks one.
        if (!chosen && split.dataset.show === 'both') return;
        if (!chosen && split.dataset.show === name) return;
        split.dataset.show = name;
        for (const button of root.querySelectorAll('[data-pane]')) button.setAttribute('aria-pressed', button.dataset.pane === name);
        window.dispatchEvent(new Event('resize'));
    }

    function mark() {
        delete data._ai_review;
        dirty = true;
        generation += 1;
        updateTotals();
        clearTimeout(previewTimer);
        previewTimer = setTimeout(refreshPreview, 220);
        clearTimeout(autosave);
        if (saveBlocked) return;
        // A bank item is saved when its writer says so, never half written.
        if (desk) { message('Có thay đổi chưa lưu'); return; }
        message('Đang soạn…');
        autosave = setTimeout(() => save('save', true), 1800);
    }

    function nextId(list, prefix) {
        let i = list.length + 1;
        while (list.some(item => item.id === prefix + i)) i++;
        return prefix + i;
    }

    function newQuestion(section, kind = 'MC') {
        const index = section.groups.flatMap(g => g.questions);
        let number = index.length + 1;
        while (index.some(q => q.id === String(number))) number++;
        return {id: String(number), kind, points: index.at(-1)?.points || '1', body: '', key: kind === 'OR' ? initialOptions(kind).map(option => option.id) : undefined, options: initialOptions(kind), ...(kind === 'MT' && {targets: initialOptions(kind)})};
    }

    function initialOptions(kind) {
        const ids = {MC: 'abcd', MA: 'abcd', TG: 'abcd', OR: 'abc', MT: 'ab'}[kind] || '';
        return [...ids].map(id => ({id, text: ''}));
    }

    function newGroup(section, questions) {
        const group = {id: nextId(section.groups, 'g'), title: '', prompt: '', questions};
        section.groups.push(group);
        return group;
    }

    function ensureSection() {
        if (!data.sections.length) data.sections.push({id: 'I', title: 'Phần 1', groups: []});
        return data.sections.at(-1);
    }

    function renderAgain() {
        mark();
        clearTimeout(previewTimer);
        render();
    }

    function orderActions(items, item, label, update = null) {
        const controls = element('div', null, 'paper-inline paper-item-actions');
        controls.classList.add('pe-order');
        for (const [caption, dir] of [['Lên', -1], ['Xuống', 1]]) {
            const index = items.indexOf(item);
            const btn = action(caption, () => {
                items.splice(index + dir, 0, items.splice(index, 1)[0]);
                if (update) update();
                renderAgain();
            }, 'paper-quiet');
            btn.setAttribute('aria-label', caption + ' · ' + label);
            btn.disabled = !items[index + dir];
            controls.append(btn);
        }
        return controls;
    }

    function keyText(q) {
        if (q.key === undefined || q.key === null) return '';
        if (q.kind === 'TG' || q.kind === 'MT') return Object.entries(q.key).map(([k, v]) => k + '=' + (q.kind === 'TG' ? (v ? 'Đ' : 'S') : v)).join(', ');
        if (q.kind === 'FB' || q.kind === 'SA') return Array.isArray(q.key) ? q.key.map(v => v.join(' / ')).join(' ; ') : String(q.key);
        return Array.isArray(q.key) ? q.key.join(', ') : String(q.key);
    }

    function parseKey(q, value) {
        if (!value.trim()) return undefined;
        if (q.kind === 'TG' || q.kind === 'MT') {
            const entries = value.split(',').map(part => part.split('=').map(s => s.trim()));
            if (entries.some(part => part.length !== 2 || !part[1]) || new Set(entries.map(x => x[0])).size !== entries.length) return value;
            if (q.kind === 'TG') {
                const map = new Map([['đ', true], ['d', true], ['s', false], ['true', true], ['false', false]]);
                if (entries.some(x => !map.has(x[1].toLowerCase()))) return value;
                for (const part of entries) part[1] = map.get(part[1].toLowerCase());
            }
            return Object.fromEntries(entries);
        }
        if (q.kind === 'FB' || q.kind === 'SA') return value.split(/\s+;\s+/).map(group => group.split(' / ').map(v => v.trim()).filter(Boolean));
        if (q.kind === 'NU') return value.trim();
        return value.split(',').map(v => v.trim()).filter(Boolean);
    }

    const hints = {
        SA: 'Ví dụ Hà Nội / Hanoi', NU: 'Ví dụ -0,5',
    };

    function replaceMark(value, image) {
        const mark = /\[HÌNH TIKZ [^\]]*\]|\[ẢNH WORD CẦN SỬA\]/.exec(value);
        return mark ? value.replace(mark[0], () => image) : null;
    }

    async function uploadImage(file) {
        const fd = new FormData();
        fd.append('image', file);
        return (await api(root.dataset.import, fd)).image;
    }

    function acceptImages(field, store) {
        const take = async file => {
            message('Đang tải ảnh…');
            try {
                const image = await uploadImage(file);
                const swapped = replaceMark(field.value, image);
                if (swapped !== null) field.value = swapped;
                else field.setRangeText('\n\n' + image + '\n', field.selectionStart, field.selectionEnd, 'end');
                store(field.value);
                message('Đã chèn ảnh.');
            } catch (err) { message(err.message, true); }
        };
        const image = list => [...(list || [])].find(item => item.type.startsWith('image/'));
        field.addEventListener('paste', event => {
            const file = image(event.clipboardData?.files);
            if (file) { event.preventDefault(); take(file); }
        });
        field.addEventListener('drop', event => {
            const file = image(event.dataTransfer?.files);
            if (file) { event.preventDefault(); take(file); }
        });
        return take;
    }

    function picker(accept, take) {
        const upload = element('input');
        upload.type = 'file';
        upload.accept = accept;
        upload.hidden = true;
        upload.addEventListener('change', async () => {
            if (upload.files[0]) await take(upload.files[0]);
            upload.value = '';
        });
        return upload;
    }

    function settleDrawings(q) {
        if (!q.import_issues) return;
        const shown = [q.body, ...(q.options || []).map(o => o.text), ...(q.targets || []).map(o => o.text)].join('\n');
        if (shown.includes('[HÌNH TIKZ ')) return;
        q.import_issues = q.import_issues.filter(text => !text.startsWith('Câu có hình vẽ bằng TikZ'));
        if (!q.import_issues.length) delete q.import_issues;
    }

    // Every text of the paper that may hold a drawing mark or a rendered drawing.
    function eachText(visit) {
        for (const section of data.sections) {
            visit(section, 'instructions');
            for (const group of section.groups) {
                visit(group, 'prompt');
                for (const q of group.questions) {
                    visit(q, 'body');
                    visit(q, 'explanation');
                    for (const item of [...(q.options || []), ...(q.targets || [])]) visit(item, 'text');
                }
            }
        }
    }

    const ownDrawings = () => Object.fromEntries(Object.entries(data._tikz || {}).filter(([id]) => id.startsWith('ve00-')));

    function pendingDrawings() {
        const ids = new Set();
        eachText((object, key) => { for (const m of String(object[key] || '').matchAll(/\[HÌNH TIKZ ([a-z0-9]{4}-\d{1,3})\]/g)) if (data._tikz?.[m[1]]) ids.add(m[1]); });
        return [...ids];
    }

    const drawErrors = {};
    function refreshDrawings() {
        const bar = byId('paper-draw');
        const ids = pendingDrawings();
        bar.hidden = !ids.length || !root.dataset.draw;
        const failed = ids.filter(id => drawErrors[id]).length;
        byId('paper-draw-text').textContent = ids.length + ' hình TikZ chưa dựng' + (failed ? ' (' + failed + ' hình lỗi mã, mở câu để xem)' : '') + '.';
    }

    async function draw(ids) {
        if (byId('paper-draw-run').disabled) return;
        const context = JSON.stringify([data._source, data._import_sources, data._tikz]);
        const button = byId('paper-draw-run');
        button.disabled = true;
        byId('paper-draw').hidden = false;
        byId('paper-draw-text').textContent = 'Đang dựng ' + ids.length + ' hình…';
        try {
            const result = {images: {}, errors: {}};
            const sources = new Map();
            for (const id of ids) {
                const source = id.startsWith('ve00-') ? null :
                    (data._import_sources || []).find(item => item._drawing_ids?.includes(id)) || data._source;
                if (!sources.has(source)) sources.set(source, []);
                sources.get(source).push(id);
            }
            for (const [source, part] of sources) {
                if (!part.length) continue;
                const done = await api(root.dataset.save, {action: 'tikz', ids: part, paper: {_source: source, _tikz: data._tikz}});
                Object.assign(result.images, done.images);
                Object.assign(result.errors, done.errors);
            }
            if (context !== JSON.stringify([data._source, data._import_sources, data._tikz])) {
                message('Nguồn đã thay đổi khi đang dựng. Bấm Dựng hình để lấy bản mới.', true);
                return;
            }
            for (const id of ids) delete drawErrors[id];
            Object.assign(drawErrors, result.errors);
            eachText((object, key) => {
                let value = String(object[key] || '');
                for (const [id, asset] of Object.entries(result.images)) {
                    const image = '![Hình ' + id + '](' + asset + ')';
                    value = value.split('[HÌNH TIKZ ' + id + ']').join(image)
                        .replace(new RegExp('!\\[Hình ' + id + '\\]\\(asset:[a-f0-9-]{36}\\)', 'g'), image);
                }
                if (value !== String(object[key] || '')) object[key] = value;
            });
            for (const s of data.sections) for (const g of s.groups) for (const q of g.questions) settleDrawings(q);
            renderAgain();
            const failed = Object.keys(result.errors).length;
            message('Đã dựng ' + Object.keys(result.images).length + ' hình' + (failed ? ', ' + failed + ' hình lỗi' : '') + '.', failed > 0);
            if (scope !== 'q' && !textPending) loadText(data.sections.find(s => s.id === textBase?.id) || data.sections[0]);
        } catch (err) {
            message(err.message, true);
        } finally {
            button.disabled = false;
            refreshDrawings();
            window.dispatchEvent(new Event('resize'));
        }
    }

    function drawingFields(q) {
        const texts = [q.body, q.explanation, ...(q.options || []).map(o => o.text)].join('\n');
        const ids = [...new Set([...texts.matchAll(/\[HÌNH TIKZ ([a-z0-9]{4}-\d{1,3})\]|!\[Hình ([a-z0-9]{4}-\d{1,3})\]/g)].map(m => m[1] || m[2]))].filter(id => data._tikz?.[id]);
        if (!ids.length) return null;
        const box = element('details', null, 'pe-more');
        box.open = ids.some(id => drawErrors[id]);
        box.append(element('summary', 'Mã hình TikZ (' + ids.length + ')'));
        const list = element('div', null, 'paper-form paper-expand');
        for (const id of ids) {
            list.append(input('Hình ' + id, data._tikz[id], v => { data._tikz[id] = v; }, {rows: 6}));
            list.lastChild.querySelector('textarea').classList.add('pe-code');
            if (drawErrors[id]) list.append(element('p', drawErrors[id], 'paper-error'));
            if (root.dataset.draw) list.append(action('Dựng lại hình này', () => draw([id])));
        }
        box.append(list);
        return box;
    }

    function growField(field) {
        const fit = () => {
            // One scrollbar for the whole form; a field is as tall as its text.
            if (window.CSS?.supports?.('field-sizing', 'content')) return;
            const pane = byId('paper-pane');
            const top = pane.scrollTop;
            field.style.height = 'auto';
            field.style.height = field.scrollHeight + 2 + 'px';
            pane.scrollTop = top;
        };
        field.addEventListener('input', fit);
        requestAnimationFrame(fit);
    }

    function watchField(field, part) {
        field.pePart = part;
        field.addEventListener('focus', () => { lastField = field; });
        growField(field);
        return field;
    }

    function wrapText(before, after = before, sample = '') {
        const field = lastField?.isConnected ? lastField : byId('paper-pane').querySelector('textarea');
        if (!field) return;
        const picked = field.value.slice(field.selectionStart, field.selectionEnd) || sample;
        const start = field.selectionStart;
        field.focus();
        field.setRangeText(before + picked + after, field.selectionStart, field.selectionEnd, 'end');
        if (picked) field.setSelectionRange(start + before.length, start + before.length + picked.length);
        field.dispatchEvent(new Event('input', {bubbles: true}));
    }

    let mathTarget = null;
    async function openMath() {
        const field = lastField?.isConnected ? lastField : byId('paper-pane').querySelector('textarea');
        if (!field) return;
        // Edit the formula under the cursor, or start a new one.
        let from = field.selectionStart, to = field.selectionEnd, value = field.value.slice(from, to);
        for (const m of field.value.matchAll(/\$\$([\s\S]+?)\$\$|\$([^$\n]+)\$/g)) {
            if (m.index <= from && from < m.index + m[0].length) { from = m.index; to = m.index + m[0].length; value = m[1] ?? m[2]; }
        }
        mathTarget = {field, from, to};
        const dialog = byId('paper-math-dialog');
        const host = byId('paper-math-host');
        byId('paper-math-source').value = value;
        dialog.showModal();
        try {
            if (!window.customElements.get('math-field')) {
                host.textContent = 'Đang tải ô công thức…';
                await new Promise((done, fail) => {
                    const node = element('script');
                    node.src = 'https://cdn.jsdelivr.net/npm/mathlive@0.105.3/mathlive.min.js';
                    node.onload = done;
                    node.onerror = fail;
                    document.head.append(node);
                });
                await window.customElements.whenDefined('math-field');
                window.MathfieldElement.fontsDirectory = 'https://cdn.jsdelivr.net/npm/mathlive@0.105.3/fonts';
                window.MathfieldElement.soundsDirectory = null;
            }
            if (!host.querySelector('math-field')) {
                host.replaceChildren();
                const math = document.createElement('math-field');
                math.mathVirtualKeyboardPolicy = 'manual';
                math.addEventListener('input', () => { byId('paper-math-source').value = math.getValue('latex'); });
                host.append(math);
            }
            const math = host.querySelector('math-field');
            math.setValue(value, {silenceNotifications: true});
            math.focus();
        } catch { host.textContent = 'Chưa tải được ô công thức trực quan. Gõ LaTeX ở ô dưới.'; }
    }

    function insertMath() {
        const value = byId('paper-math-source').value.trim();
        const {field, from, to} = mathTarget;
        byId('paper-math-dialog').close();
        if (!value) return;
        const block = byId('paper-math-block').checked;
        field.focus();
        field.setRangeText(block ? '\n$$' + value + '$$\n' : '$' + value + '$', from, to, 'end');
        field.dispatchEvent(new Event('input', {bubbles: true}));
    }

    function formatBar(take) {
        const bar = element('div', null, 'pe-format');
        const tool = (label, title, run, cls = '') => {
            const button = action(label, run, cls);
            button.title = title;
            button.setAttribute('aria-label', title);
            // Keep the caret where the teacher left it.
            button.addEventListener('mousedown', event => event.preventDefault());
            bar.append(button);
        };
        tool('B', 'Đậm (Ctrl+B)', () => wrapText('**', '**', 'đậm'), 'pe-b');
        tool('I', 'Nghiêng (Ctrl+I)', () => wrapText('*', '*', 'nghiêng'), 'pe-i');
        tool('U', 'Gạch chân (Ctrl+U)', () => wrapText('<u>', '</u>', 'gạch chân'), 'pe-u');
        const insert = menu('Chèn ảnh, bảng hoặc danh sách', [
            ['Ảnh', () => take.click()],
            ['Bảng', () => wrapText('\n\n| Cột 1 | Cột 2 |\n|---|---|\n| ', ' | 2 |\n\n', '1')],
            ['Danh sách', () => wrapText('\n- ', '', 'mục')],
        ]);
        insert.firstChild.textContent = 'Chèn';
        insert.addEventListener('mousedown', event => event.preventDefault());
        bar.append(insert);
        // Everything for maths stays folded until it is asked for.
        const tools = element('div', null, 'qm-tools');
        tools.id = 'paper-math-tools';
        tools.hidden = !mathOpen;
        const row = element('div', null, 'qm-actions');
        const part = (label, title, run) => {
            const button = action(label, run);
            button.title = title;
            button.addEventListener('mousedown', event => event.preventDefault());
            row.append(button);
        };
        part('Soạn công thức trực quan', 'Ô công thức trực quan (Ctrl+M)', openMath);
        if (root.dataset.draw) part('Vẽ hình, đồ thị, bảng biến thiên', 'Hình TikZ theo mẫu', openDrawing);
        tools.append(window.quizMath.palette(tex => {
            const field = lastField?.isConnected ? lastField : byId('paper-pane').querySelector('textarea');
            if (field) window.quizMath.insertInto(field, tex);
        }), row);
        tool(gettext('Công cụ Toán'), 'Ký hiệu, công thức, hình vẽ', event => {
            mathOpen = !mathOpen;
            tools.hidden = !mathOpen;
            event.currentTarget.setAttribute('aria-expanded', String(mathOpen));
        }, 'qm-toggle');
        const toggle = bar.lastChild;
        toggle.setAttribute('aria-expanded', String(mathOpen));
        toggle.setAttribute('aria-controls', tools.id);
        toggle.prepend(element('span', '∑', 'qm-sigma'));
        bar.append(tools);
        return bar;
    }

    let mathOpen = false;

    function mathErrors(card, q) {
        const note = element('p', null, 'paper-error qm-errors');
        note.setAttribute('role', 'status');
        const check = () => {
            const texts = [q.body, ...(q.options || []).map(o => o.text), ...(q.targets || []).map(o => o.text), q.explanation];
            const bad = texts.flatMap(text => window.quizMath.errors(text)).slice(0, 3);
            note.hidden = !bad.length;
            note.textContent = bad.map(item => 'Công thức lỗi: ' + item.tex + ' (' + item.why + ')').join('\n');
        };
        let wait;
        card.addEventListener('input', () => { clearTimeout(wait); wait = setTimeout(check, 400); });
        check();
        return note;
    }

    // ---- own drawings: pick a model, edit its code, see it, insert it
    let drawTarget = null;
    function openDrawing() {
        const field = lastField?.isConnected ? lastField : byId('paper-pane').querySelector('textarea');
        if (!field) return;
        drawTarget = {field, at: field.selectionEnd, id: null, image: ''};
        const dialog = byId('paper-drawing-dialog');
        const list = byId('paper-drawing-models');
        if (!list.childElementCount) for (const [name, code] of window.quizMath.drawings) list.append(action(name, () => {
            byId('paper-drawing-code').value = code;
            for (const other of list.children) other.setAttribute('aria-pressed', String(other.textContent === name));
            showDrawing();
        }));
        dialog.showModal();
        if (!byId('paper-drawing-code').value) list.firstChild.click();
    }

    let drawingRun = 0;
    async function showDrawing() {
        const code = byId('paper-drawing-code').value.trim();
        const view = byId('paper-drawing-view');
        if (!code || !drawTarget) return '';
        const run = ++drawingRun;
        data._tikz ||= {};
        if (!drawTarget.id) {
            const used = new Set([...JSON.stringify(data).matchAll(/ve00-(\d{1,3})/g)].map(m => Number(m[1])));
            let n = 1;
            while (used.has(n)) n++;
            drawTarget.id = 've00-' + n;
        }
        view.replaceChildren(element('p', 'Đang dựng hình…', 'pe-meta'));
        try {
            const result = await api(root.dataset.save, {action: 'tikz', ids: [drawTarget.id], paper: {_tikz: {[drawTarget.id]: code}}});
            if (run !== drawingRun) return '';
            if (result.errors[drawTarget.id]) throw new Error(result.errors[drawTarget.id]);
            drawTarget.image = result.images[drawTarget.id];
            drawTarget.code = code;
            const picture = element('img');
            picture.alt = 'Hình vừa dựng';
            picture.src = root.dataset.save.replace(/save\/$/, 'asset/' + drawTarget.image.slice(6) + '/');
            view.replaceChildren(picture);
            return drawTarget.image;
        } catch (err) {
            if (run !== drawingRun) return '';
            if (/Đang dựng hình khác/.test(err.message)) {
                await new Promise(done => setTimeout(done, 1200));
                return run === drawingRun ? showDrawing() : '';
            }
            view.replaceChildren(element('p', err.message, 'paper-error'));
            return '';
        }
    }

    async function insertDrawing() {
        const code = byId('paper-drawing-code').value.trim();
        const image = drawTarget.image && drawTarget.code === code ? drawTarget.image : await showDrawing();
        if (!image) return;
        const {field, at, id} = drawTarget;
        data._tikz[id] = code;
        byId('paper-drawing-dialog').close();
        byId('paper-drawing-code').value = '';
        drawTarget = null;
        field.setRangeText('\n\n![Hình ' + id + '](' + image + ')\n\n', at, at, 'end');
        field.dispatchEvent(new Event('input', {bubbles: true}));
        renderAgain();
    }

    function mediaInput(label, object, key, rows) {
        const wrapper = element('div', null, 'paper-form');
        const set = value => {
            object[key] = value;
            settleDrawings(object);
        };
        const field = input(label, object[key], set, {rows});
        const textarea = watchField(field.querySelector('textarea'), key === 'prompt' ? 'prompt' : key);
        acceptImages(textarea, value => { set(value); renderAgain(); });
        wrapper.append(field);
        return wrapper;
    }

    function audioInput(group) {
        const box = element('fieldset', null, 'pe-fieldset');
        box.append(element('legend', gettext('Bài nghe')));
        const upload = picker('.mp3,.m4a,audio/mpeg,audio/mp4', async file => {
            message('Đang tải bài nghe…');
            try {
                const fd = new FormData();
                fd.append('audio', file);
                const result = await api(root.dataset.import, fd);
                const note = /\[nghe\s*:[^\]]*?(\d+)\s*lượt[^\]]*\]/i.exec(group.prompt || '');
                group.audio = {asset: result.audio, plays: group.audio?.plays ?? (note ? Number(note[1]) : 2)};
                group.prompt = (group.prompt || '').replace(/\[nghe\s*:[^\]]*\]/ig, '').trim();
                renderAgain();
            } catch (err) { message(err.message, true); }
        });
        const bar = element('div', null, 'paper-inline');
        bar.append(action(group.audio ? 'Đổi tệp' : 'Tải MP3 hoặc M4A', () => upload.click()), upload);
        if (group.audio) {
            bar.append(action('Gỡ bài nghe', () => { delete group.audio; renderAgain(); }, 'paper-quiet paper-danger'));
            const sound = element('audio');
            sound.controls = true;
            sound.preload = 'none';
            sound.src = root.dataset.save.replace(/save\/$/, 'asset/' + group.audio.asset.slice(6) + '/');
            box.append(sound);
            box.append(answerSelect('Số lượt nghe', String(group.audio.plays), [['0', gettext('Không giới hạn')], ['1', '1 lượt'], ['2', '2 lượt'], ['3', '3 lượt']],
                value => { group.audio.plays = Number(value || 0); }));
        }
        box.append(bar, element('small', 'Tối đa 7 MB. Khi có giới hạn, học sinh không tua được và tải lại trang không thêm lượt.', 'pe-meta'));
        return box;
    }

    function answerSelect(label, value, choices, onChange) {
        const wrapper = element('label', label);
        const field = element('select');
        field.setAttribute('aria-label', label);
        for (const [id, caption] of [['', 'Chọn…'], ...choices]) {
            const option = element('option', caption);
            option.value = id;
            field.append(option);
        }
        field.value = value ?? '';
        field.addEventListener('change', () => { onChange(field.value); mark(); });
        wrapper.append(field);
        return wrapper;
    }

    const matchName = (option, index) => String.fromCharCode(65 + index) + (option.text.trim() ? ' · ' + firstLine(option.text).slice(0, 40) : '');

    function editOptions(q, field) {
        const target = field === 'targets';
        const entries = q[field] ||= [];
        const holder = element('fieldset', null, 'paper-choice-editor');
        const sorted = q.kind === 'OR' && Array.isArray(q.key) && q.key.length === entries.length &&
            new Set(q.key).size === entries.length && q.key.every(id => entries.some(opt => opt.id === id));
        if (sorted) entries.sort((left, right) => q.key.indexOf(left.id) - q.key.indexOf(right.id));
        const choiceName = 'paper-answer-' + ++choiceGroup;
        const storeOrder = () => { q.key = entries.map(opt => opt.id); };
        const limit = q.kind === 'TG' ? 4 : 24;
        const pickable = !target && ['MC', 'MA'].includes(q.kind);
        holder.append(element('legend', target ? 'Mục ghép bên phải' : q.kind === 'OR' ? 'Thứ tự đúng từ trên xuống' : q.kind === 'TG' ? 'Các mệnh đề' : q.kind === 'MT' ? 'Mục ghép bên trái' : 'Phương án · bấm chữ cái để chọn đáp án'));
        const add = (at = entries.length, text = '') => {
            if (entries.length >= limit) return null;
            const id = [...'abcdefghijklmnopqrstuvwxyz'].find(letter => !entries.some(opt => opt.id === letter));
            const item = {id, text};
            entries.splice(at, 0, item);
            if (sorted) storeOrder();
            return item;
        };
        const focusOn = item => requestAnimationFrame(() => [...byId('paper-pane').querySelectorAll('textarea')].find(t => t.pePart === item)?.focus());
        const remove = item => {
            const index = entries.indexOf(item);
            entries.splice(index, 1);
            if (Array.isArray(q.key)) q.key = q.key.filter(id => id !== item.id);
            else if (q.key && target) q.key = Object.fromEntries(Object.entries(q.key).filter(([, id]) => id !== item.id));
            else if (q.key && typeof q.key === 'object') delete q.key[item.id];
            renderAgain();
        };
        entries.forEach((item, index) => {
            const label = String.fromCharCode(65 + index);
            const row = element('div', null, 'paper-choice-row');
            if (pickable) {
                const choose = element('label', null, 'pe-letter');
                const box = element('input');
                box.type = q.kind === 'MC' ? 'radio' : 'checkbox';
                box.name = choiceName;
                box.checked = Array.isArray(q.key) && q.key.includes(item.id);
                box.setAttribute('aria-label', 'Đáp án ' + label);
                box.addEventListener('change', () => {
                    const keys = new Set(Array.isArray(q.key) ? q.key : []);
                    if (q.kind === 'MC') q.key = [item.id];
                    else { if (box.checked) keys.add(item.id); else keys.delete(item.id); q.key = [...keys]; }
                    mark();
                });
                choose.append(box, element('span', label));
                choose.title = 'Chọn làm đáp án';
                row.append(choose);
            } else row.append(element('span', q.kind === 'TG' ? label.toLowerCase() : label, 'pe-letter-plain'));
            const text = element('textarea');
            text.rows = 1;
            text.maxLength = 4000;
            text.value = item.text;
            text.setAttribute('aria-label', (target ? 'Đích ' : 'Mục ') + label);
            text.addEventListener('input', () => {
                item.text = text.value;
                if (target) for (const option of byId('paper-pane').querySelectorAll('.pe-match option')) if (option.value === item.id) option.textContent = matchName(item, index);
                mark();
            });
            watchField(text, item);
            acceptImages(text, value => { item.text = value; mark(); });
            text.addEventListener('keydown', event => {
                if (event.key === 'Enter' && !event.shiftKey && !event.ctrlKey && !event.isComposing) {
                    event.preventDefault();
                    const next = entries[index + 1] || add();
                    if (!next) return;
                    if (!entries[index + 2] && entries[index + 1] === next) renderAgain();
                    focusOn(next);
                } else if (event.key === 'Backspace' && !text.value && entries.length > 2) {
                    event.preventDefault();
                    const previous = entries[index - 1] || entries[index + 1];
                    remove(item);
                    focusOn(previous);
                }
            });
            text.addEventListener('paste', event => {
                const lines = (event.clipboardData?.getData('text') || '').split(/\n|\s{2,}(?=[A-H][.)])|\t(?=[A-H][.)])/).map(l => l.trim()).filter(Boolean);
                if (lines.length < 2 || !lines.every(l => /^[*#]?[A-Ha-h][.)]\s*\S/.test(l))) return;
                event.preventDefault();
                lines.forEach((line, i) => {
                    const value = line.replace(/^[*#]?[A-Ha-h][.)]\s*/, '');
                    const place = entries[index + i];
                    if (place) place.text = value;
                    else add(entries.length, value);
                });
                renderAgain();
            });
            row.append(text);
            if (!target && q.kind === 'TG') {
                const truth = element('span', null, 'pe-truth');
                for (const [value, caption] of [[true, 'Đúng'], [false, 'Sai']]) {
                    const button = action(caption, () => {
                        q.key = q.key && typeof q.key === 'object' && !Array.isArray(q.key) ? q.key : {};
                        if (q.key[item.id] === value) delete q.key[item.id]; else q.key[item.id] = value;
                        for (const other of truth.children) other.setAttribute('aria-pressed', other.peValue === q.key[item.id]);
                        mark();
                    });
                    button.peValue = value;
                    button.setAttribute('aria-pressed', q.key?.[item.id] === value);
                    truth.append(button);
                }
                row.append(truth);
            }
            if (!target && q.kind === 'MT') {
                const match = answerSelect('Ghép với', q.key?.[item.id], (q.targets || []).map((opt, i) => [opt.id, matchName(opt, i)]), value => {
                    q.key ||= {};
                    if (value) q.key[item.id] = value; else delete q.key[item.id];
                });
                match.classList.add('pe-match');
                row.append(match);
            }
            if (q.kind === 'OR') row.append(orderActions(entries, item, label, storeOrder));
            const drop = action('×', () => remove(item), 'paper-quiet paper-danger');
            drop.setAttribute('aria-label', 'Xóa mục ' + label);
            drop.tabIndex = -1;
            row.append(drop);
            holder.append(row);
        });
        if (entries.length < limit) holder.append(action(target ? '+ Mục bên phải' : {MT: '+ Mục bên trái', OR: '+ Mục', TG: '+ Mệnh đề'}[q.kind] || '+ Phương án', () => {
            const item = add();
            renderAgain();
            focusOn(item);
        }, 'paper-quiet'));
        if (q.kind === 'OR' && entries.length && !sorted) holder.append(action('Dùng thứ tự này làm đáp án', () => {
            storeOrder();
            renderAgain();
        }));
        return holder;
    }

    function editBlanks(q, body) {
        const holder = element('fieldset', null, 'paper-choice-editor');
        const field = body.querySelector('textarea');
        const last = () => Math.max(0, ...blankNumbers(field.value).filter(id => id <= 20));
        let shown = 0;
        // The answers follow the blanks of the text; one already filled in is never dropped silently.
        const draw = () => {
            const wanted = last();
            if (wanted && Array.isArray(q.key)) while (q.key.length > wanted && !q.key.at(-1).length) q.key.pop();
            const count = Math.min(20, Math.max(1, Array.isArray(q.key) ? q.key.length : 0, wanted));
            shown = wanted;
            holder.replaceChildren(element('legend', 'Đáp án theo từng ô trống'));
            for (let i = 0; i < count; i++) {
                const row = input('Ô ' + (i + 1), q.key?.[i]?.join(' / '), value => {
                    q.key ||= [];
                    for (let j = q.key.length; j < count; j++) q.key.push([]);
                    q.key[i] = value.split(/\s+\/\s+/).map(v => v.trim()).filter(Boolean);
                }, {placeholder:'Cách viết tương đương, ví dụ Hà Nội / Hanoi'});
                holder.append(row);
                if (wanted && i >= wanted) holder.append(action('Bỏ đáp án ô ' + (i + 1) + ', nội dung không còn ô này', () => {
                    q.key.splice(i, 1);
                    mark();
                    draw();
                }, 'paper-quiet paper-danger'));
            }
            if (count < 20) holder.append(insert);
        };
        const insert = action('Chèn ô vào nội dung', () => {
            const existing = blankNumbers(field.value);
            const id = Math.max(0, ...existing) + 1;
            if (id > 20) return;
            field.setRangeText('[[' + id + ']]', field.selectionStart, field.selectionEnd, 'end');
            q.body = field.value;
            if (q.key || id > 1) {
                q.key ||= [];
                while (q.key.length < id) q.key.push([]);
            }
            renderAgain();
        });
        field.addEventListener('input', () => { if (last() !== shown) draw(); });
        draw();
        return holder;
    }

    function menu(label, entries) {
        const box = element('details', null, 'pe-menu');
        const summary = element('summary', '⋯');
        summary.setAttribute('aria-label', label);
        const list = element('div', null, 'pe-menu-list');
        for (const [caption, handler, options = {}] of entries) {
            if (options.hidden) continue;
            const item = action(caption, () => { box.open = false; handler(); }, 'paper-quiet' + (options.danger ? ' paper-danger' : ''));
            item.disabled = Boolean(options.disabled);
            list.append(item);
        }
        box.append(summary, list);
        box.hidden = !list.childElementCount;
        return box;
    }

    function offerUndo(text, restore) {
        undo = restore;
        renderAgain();
        byId('paper-undo').hidden = false;
        byId('paper-undo-text').textContent = text;
    }

    function removeQuestion(section, group, q) {
        const groups = [...section.groups];
        const questions = [...group.questions];
        group.questions.splice(group.questions.indexOf(q), 1);
        if (!group.questions.length && !group.prompt && !group.title) section.groups.splice(section.groups.indexOf(group), 1);
        if (editing === q) editing = null;
        offerUndo('Đã xóa câu.', () => { section.groups = groups; group.questions = questions; });
    }

    function removeFrom(owner, field, item, text) {
        const before = [...owner[field]];
        owner[field].splice(owner[field].indexOf(item), 1);
        editing = null;
        offerUndo(text, () => { owner[field] = before; });
    }

    // A question standing alone moves with its wrapper; inside a passage it moves within it.
    function lane(section, group, q) {
        return group.questions.length === 1 ? [section.groups, group] : [group.questions, q];
    }

    function move(items, item, dir) {
        const at = items.indexOf(item);
        items.splice(at + dir, 0, items.splice(at, 1)[0]);
        renderAgain();
    }

    function paint(node, value, owner = null, field = 'body') {
        node.classList.add('md-typeset', 'pe-rich');
        if (rendered.has(value)) {
            node.innerHTML = rendered.get(value);
            if (window.renderKatex) window.renderKatex(node);
            if (node.dataset.blankPreview) window.quizBlankPreview(node);
            if (owner) lastHtml.set(owner, {...lastHtml.get(owner), [field]: node.innerHTML});
        } else {
            const before = owner && lastHtml.get(owner)?.[field];
            if (before) node.innerHTML = before;
            else node.textContent = value;
            node.peSource = value;
            node.peOwner = owner;
            node.peField = field;
        }
        return node;
    }

    async function paintAll(area = byId('paper-sections')) {
        const nodes = [...area.querySelectorAll('.pe-rich')].filter(n => n.peSource);
        const wanted = [...new Set(nodes.map(n => n.peSource))].filter(v => !rendered.has(v));
        try {
            for (let i = 0; i < wanted.length; i += 80) {
                const part = wanted.slice(i, i + 80);
                const result = await api(root.dataset.save, {action: 'render', texts: part});
                part.forEach((value, at) => rendered.set(value, result.html[at]));
            }
        } catch { return; }
        for (const node of nodes) {
            if (!node.isConnected) continue;
            const value = node.peSource;
            node.peSource = null;
            paint(node, value, node.peOwner, node.peField);
        }
    }
    window.addEventListener('load', () => {
        for (const node of byId('paper-sections').querySelectorAll('.pe-rich')) if (!node.peSource && window.renderKatex && !node.querySelector('.katex')) window.renderKatex(node);
    });

    function answerLine(q) {
        if (q.kind === 'TF') return q.key?.[0] === 'true' ? 'Đúng' : q.key?.[0] === 'false' ? 'Sai' : '';
        // Choices are read by the letter the paper shows.
        if (['MC', 'MA'].includes(q.kind) && Array.isArray(q.key)) {
            const ids = (q.options || []).map(o => o.id);
            return q.key.map(id => ids.includes(id) ? String.fromCharCode(65 + ids.indexOf(id)) : id).join(', ');
        }
        return keyText(q);
    }

    const openSolutions = new WeakSet();

    // A click on a part of the preview opens that very part on the left.
    function spot(node, q, part) {
        node.classList.add('pe-spot');
        node.addEventListener('click', event => {
            if (event.target.closest('button,summary,a,audio,video') || String(window.getSelection())) return;
            event.stopPropagation();
            openQuestion(q, false);
            if (scope !== 'q') return;
            const field = [...byId('paper-pane').querySelectorAll('textarea')].find(t => t.pePart === part);
            if (field) { field.focus(); field.setSelectionRange(field.value.length, field.value.length); }
        });
        return node;
    }

    function ordinal(q) {
        return data.sections.flatMap(s => s.groups.flatMap(g => g.questions)).indexOf(q) + 1;
    }

    // Typing only redraws the card being edited, so the preview stays still.
    function refreshPreview() {
        const card = cards.get(editing);
        const here = editing && !editing.questions && place(editing);
        if (scope !== 'q' || !card?.isConnected || !here) { renderPreview(); return; }
        const fresh = questionCard(here.section, here.group, editing, ordinal(editing));
        card.replaceWith(fresh);
        updateTotals();
        refreshDrawings();
        paintAll();
    }

    function questionCard(section, group, q, number) {
        const card = element('article', null, 'pe-card');
        card.tabIndex = -1;
        cards.set(q, card);
        card.classList.toggle('is-current', selected === q);
        const issue = questionIssue(q);
        card.classList.toggle('has-issue', Boolean(issue));
        const head = element('header');
        const [items, item] = lane(section, group, q);
        const at = items.indexOf(item);
        const single = desk && group.questions.length === 1;
        const meta = element('span', types[q.kind] + ' · ' + String(q.points).replace('.', ',') + ' điểm', 'pe-meta');
        head.append(element('strong', 'Câu ' + number, 'pe-badge'), meta);
        if (issue) head.append(element('span', issue, 'pe-issue'));
        const tools = element('div', null, 'pe-tools pe-quiet-tools');
        const edit = action(gettext('Sửa'), () => openQuestion(q));
        edit.setAttribute('aria-label', 'Sửa câu ' + number);
        tools.append(edit, menu('Thao tác khác với câu ' + number, [
            ['Đưa lên', () => move(items, item, -1), {disabled: at <= 0, hidden: single}],
            ['Đưa xuống', () => move(items, item, 1), {disabled: at >= items.length - 1, hidden: single}],
            ['Nhân bản', () => duplicate(q), {hidden: soleItem(group)}],
            ['Thêm câu sau', () => addAfter(q), {hidden: soleItem(group)}],
            ['Lưu vào ngân hàng', () => storeGroup(group), {hidden: desk}],
            ['Xóa câu', () => removeQuestion(section, group, q), {danger: true, hidden: single}],
        ]));
        head.append(tools);
        const summary = paint(element('div', null, 'pe-compact-summary'), String(q.body || '').split(/\n\s*\n/)[0] || 'Chưa có nội dung');
        summary.title = 'Bấm để xem đầy đủ câu ' + number;
        head.insertBefore(summary, tools);
        const body = element('div');
        if (q.kind === 'FB') body.dataset.blankPreview = '1';
        card.append(head, spot(paint(body, q.body || 'Chưa có nội dung', q.kind === 'FB' ? null : q), q, 'body'));
        if (q.options?.length && q.kind !== 'TF') {
            const list = element('ol', null, 'pe-options');
            q.options.forEach((option, index) => {
                const row = element('li');
                const right = !hideKeys && ['MC', 'MA'].includes(q.kind) && Array.isArray(q.key) && q.key.includes(option.id);
                row.classList.toggle('is-key', right);
                const letter = String.fromCharCode(65 + index);
                row.append(element('b', letter), paint(element('div'), option.text === letter ? '(trong hình)' : option.text || '…', option, 'text'));
                spot(row, q, option);
                if (right) row.append(element('span', '✓ Đáp án', 'pe-key'));
                if (!hideKeys && q.kind === 'TG' && typeof q.key?.[option.id] === 'boolean') row.append(element('span', q.key[option.id] ? 'Đúng' : 'Sai', 'pe-key'));
                if (!hideKeys && q.kind === 'MT' && q.key?.[option.id]) {
                    row.append(element('span', '→ ' + ((q.targets || []).find(t => t.id === q.key[option.id])?.text || '?'), 'pe-key'));
                }
                list.append(row);
            });
            card.append(list);
            if (q.kind === 'MT' && q.targets?.length) {
                card.append(element('p', 'Mục bên phải', 'pe-meta'));
                const right = element('ol', null, 'pe-options');
                q.targets.forEach((option, index) => {
                    const row = element('li');
                    row.append(element('b', String.fromCharCode(65 + index)), paint(element('div'), option.text || '…', option, 'text'));
                    right.append(spot(row, q, option));
                });
                card.append(right);
            }
        } else if (q.kind !== 'ES' && !hideKeys) {
            card.append(element('p', 'Đáp án: ' + (answerLine(q) || 'chưa có'), 'pe-answer'));
        }
        if (q.explanation?.trim() && !hideKeys) {
            const solution = element('details', null, 'paper-solution');
            solution.open = openSolutions.has(q);
            solution.addEventListener('toggle', () => { if (solution.open) openSolutions.add(q); else openSolutions.delete(q); });
            solution.append(element('summary', gettext('Lời giải')), spot(paint(element('div'), q.explanation, q, 'explanation'), q, 'explanation'));
            card.append(solution);
        }
        card.addEventListener('click', event => {
            if (!event.target.closest('button,summary,a,details,audio') && !String(window.getSelection())) openQuestion(q, false);
        });
        return card;
    }

    function scoringNote(q) {
        if (q.kind === 'TG') return q.ladder !== false
            ? 'Đúng 0/1/2/3/4 ý nhận 0/10/25/50/100% điểm câu.' : 'Điểm được chia đều cho từng ý đúng.';
        if (q.kind === 'MT') return 'Điểm được chia đều cho từng cặp ghép đúng.';
        if (q.kind === 'FB') return q.partial !== false
            ? 'Mỗi ô đúng nhận phần điểm tương ứng.' : 'Cần điền đúng tất cả ô để nhận điểm.';
        if (q.kind === 'SA') return q.case_sensitive
            ? 'Phân biệt chữ hoa/thường và cách viết số; khoảng trắng được chuẩn hóa.'
            : 'Không phân biệt hoa/thường; số 2,5 và 2.50 được coi là tương đương.';
        if (q.kind === 'NU') return 'Đáp số được kiểm tra theo sai số và số chữ số thập phân đã thiết lập.';
        if (q.kind === 'ES') return 'Giáo viên chấm và nhận xét sau khi học sinh nộp.';
        if (q.kind === 'MA' && q.rule === 'partial_credit') return 'Điểm theo tỉ lệ phương án đúng đã chọn, trừ theo tỉ lệ phương án sai đã chọn, thấp nhất là 0.';
        if (q.kind === 'MA' && q.rule === 'right_minus_wrong') return 'Mỗi phương án sai trừ đi một phương án đúng, thấp nhất là 0.';
        if (q.kind === 'MA' && q.rule === 'correct_only') return 'Điểm theo số phương án đúng đã chọn. Chọn hết mọi phương án cũng được đủ điểm.';
        if (q.kind === 'MA') return 'Chọn đủ đáp án đúng và không chọn đáp án sai mới nhận điểm.';
        if (q.kind === 'OR') return 'Sắp xếp đúng toàn bộ thứ tự mới nhận điểm.';
        return 'Chọn đúng đáp án để nhận toàn bộ điểm câu.';
    }

    function questionFields(group, q, number) {
        const card = element('article', null, 'pe-card pe-editing paper-form');
        card.tabIndex = -1;
        questionForms.set(q, card);
        const heading = element('header', null, 'pe-edit-head');
        heading.append(element('strong', 'Câu ' + number, 'pe-badge'));
        const picker2 = picker('image/png,image/jpeg,image/webp,image/gif', async file => {
            const field = lastField?.isConnected ? lastField : card.querySelector('textarea');
            try {
                const image = await uploadImage(file);
                const swapped = replaceMark(field.value, image);
                field.focus();
                if (swapped !== null) field.value = swapped;
                else field.setRangeText('\n\n' + image + '\n', field.selectionStart, field.selectionEnd, 'end');
                field.dispatchEvent(new Event('input', {bubbles: true}));
            } catch (err) { message(err.message, true); }
        });
        const kind = element('label', null);
        kind.append(element('span', 'Dạng câu', 'paper-sr'));
        const select = element('select');
        for (const [id, label] of Object.entries(types)) {
            const option = element('option', label);
            option.value = id;
            option.selected = q.kind === id;
            select.append(option);
        }
        select.addEventListener('change', () => {
            const choices = ['MC', 'MA', 'TG', 'OR'];
            const keep = choices.includes(q.kind) && choices.includes(select.value) && (q.options || []).some(o => o.text.trim()) &&
                (select.value !== 'TG' || q.options.length <= 4);
            const single = q.kind === 'MC' && select.value === 'MA';
            q.kind = select.value;
            if (!single) q.key = undefined;
            if (!keep) q.options = initialOptions(q.kind);
            q.targets = q.kind === 'MT' ? initialOptions('MT') : [];
            // The rows of a new ordering question are written in the right order.
            if (q.kind === 'OR' && !keep) q.key = q.options.map(option => option.id);
            renderAgain();
        });
        kind.append(select);
        const points = input(gettext('Điểm'), q.points, v => { q.points = v; });
        points.classList.add('pe-points');
        points.querySelector('input').inputMode = 'decimal';
        heading.append(kind, points, stepper(q));
        const body = mediaInput(gettext('Nội dung'), q, 'body', 2);
        body.querySelector('textarea').addEventListener('paste', event => {
            const text = event.clipboardData?.getData('text') || '';
            if (String(q.body || '').trim() || !/(^|\n|\s{2,}|\t)\s*[*#]?A[.)]\s*\S[\s\S]*\bB[.)]\s*\S/.test(text)) return;
            event.preventDefault();
            pasteQuestion(q, text);
        });
        card.append(heading, formatBar(picker2), picker2, body);
        const scoring = element('p', scoringNote(q), 'pe-meta');
        scoring.id = 'paper-scoring-note';
        card.append(scoring);
        card.append(mathErrors(card, q));
        const assist = mendBar('AI hỗ trợ câu này', async () => questionText(q), async text => acceptQuestion(q, text), q);
        if (assist) card.append(assist);
        card.addEventListener('keydown', window.quizMath.tab);
        if (q.import_issues?.length) {
            const notice = element('div', null, 'paper-source-notice');
            notice.append(element('p', q.import_issues.join(' '), 'paper-error'));
            notice.append(input('Tôi đã đối chiếu với đề gốc', false, checked => {
                if (checked) { delete q.import_issues; renderAgain(); }
            }, {type: 'checkbox'}));
            card.append(notice);
        }
        if (q.kind === 'MT') card.append(editOptions(q, 'targets'));
        if (['MC', 'MA', 'TG', 'MT', 'OR'].includes(q.kind)) card.append(editOptions(q, 'options'));
        if (q.kind === 'TF') card.append(answerSelect(gettext('Đáp án'), q.key?.[0], [['true', 'Đúng'], ['false', 'Sai']], v => { q.key = v ? [v] : []; }));
        if (['SA', 'NU'].includes(q.kind)) card.append(input(q.kind === 'NU' ? gettext('Đáp số') : 'Đáp án (nhiều cách viết cách nhau bằng " / ")', keyText(q), v => { q.key = parseKey(q, v); }, {placeholder: hints[q.kind]}));
        if (q.kind === 'FB') card.append(editBlanks(q, body));
        card.append(mediaInput(gettext('Lời giải'), q, 'explanation', 1));
        const more = element('details', null, 'pe-more');
        more.append(element('summary', gettext('Tùy chọn khác')));
        const extra = element('div', null, 'paper-form paper-expand');
        if (q.kind === 'NU') {
            const policy = element('div', null, 'paper-form-grid');
            policy.append(input('Sai số cho phép', q.tolerance || '0', v => { q.tolerance = v; }),
                input('Số chữ số thập phân phải ghi', q.decimals, v => { q.decimals = v.trim() ? Number(v) : null; }));
            extra.append(policy);
        }
        if (q.kind === 'TG') extra.append(input('Chấm theo thang đúng/sai THPT (10% · 25% · 50% · 100%)', q.ladder !== false, v => { q.ladder = v; }, {type: 'checkbox'}));
        if (q.kind === 'FB') extra.append(input('Tính điểm từng ô đúng', q.partial !== false, v => { q.partial = v; }, {type: 'checkbox'}));
        if (q.kind === 'MA') {
            const rule = input('Cách chấm', q.rule || '', () => {}, {});
            const select = element('select');
            for (const [value, label] of [['', 'Đúng hết mới có điểm'], ['partial_credit', 'Từng phần, trừ theo tỉ lệ phương án sai'], ['right_minus_wrong', 'Mỗi phương án sai trừ một phương án đúng'], ['correct_only', 'Chỉ tính phương án đúng, không trừ sai']]) select.add(new Option(label, value, false, (q.rule || '') === value));
            select.addEventListener('change', () => { if (select.value) q.rule = select.value; else delete q.rule; mark(); card.querySelector('#paper-scoring-note').textContent = scoringNote(q); });
            rule.querySelector('input').replaceWith(select);
            extra.append(rule);
        }
        if (q.kind === 'ES') {
            extra.append(input('Cho nộp kèm ảnh hoặc PDF bài làm viết tay', q.files === true, v => { if (v) q.files = true; else delete q.files; }, {type: 'checkbox'}),
                element('p', 'Kỳ thi nghiêm ngặt không nhận tệp, vì mở máy ảnh hoặc hộp chọn tệp là rời màn hình thi.', 'pe-meta'));
        }
        if (q.kind === 'FB' || q.kind === 'SA') extra.append(input('Phân biệt chữ hoa và chữ thường', q.case_sensitive, v => { q.case_sensitive = v; }, {type: 'checkbox'}));
        if (q.kind === 'SA' || q.kind === 'NU') {
            const trial = element('div', null, 'paper-form');
            const answer = element('input');
            answer.setAttribute('aria-label', 'Thử đáp án học sinh');
            answer.placeholder = 'Nhập một cách trả lời để kiểm tra';
            const result = element('p', '', 'pe-meta');
            result.setAttribute('role', 'status');
            const button = action('Thử cách chấm', async () => {
                button.disabled = true;
                try {
                    const checked = await api(root.dataset.save, {action:'try_answer', question:q, answer:answer.value});
                    result.textContent = checked.earned + ' / ' + checked.maximum + ' điểm';
                } catch (error) { result.textContent = error.message; }
                finally { button.disabled = false; }
            });
            trial.append(answer, button, result);
            extra.append(trial);
        }
        if (['MC', 'MA', 'MT'].includes(q.kind)) extra.append(input('Giữ thứ tự phương án khi tráo', q.fixed, v => { q.fixed = v; }, {type: 'checkbox'}));
        const metadata = element('div', null, 'paper-form-grid');
        metadata.append(input('Mã câu', q.id, v => { q.id = v.trim(); }));
        for (const [key, label, max] of [['subject', gettext('Lĩnh vực'), 100], ['topic', gettext('Kiến thức'), 100], ['tags', gettext('Thẻ'), 255]]) {
            metadata.append(input(label, q[key], v => { q[key] = v; }, {maxLength: max}));
        }
        extra.append(metadata);
        if (q.source && data._source) extra.append(action('Mở nguồn: ' + q.source.file + ' · dòng ' + q.source.line, () => openSource(q.source), 'paper-quiet'));
        more.append(extra);
        const drawings = drawingFields(q);
        if (drawings) card.append(drawings);
        card.append(more);
        return card;
    }

    // AI repairs of what is on screen: a proposal with its differences first.
    function mendBar(title, read, accept, question = null) {
        if (root.dataset.ai !== '1') return null;
        const box = element('details', null, 'pe-mend');
        box.append(element('summary', title));
        const inside = element('div', null, 'paper-form paper-expand');
        const label = element('label', 'Yêu cầu thêm');
        const request = element('input');
        request.maxLength = 1000;
        request.placeholder = 'Ví dụ: đổi công thức sang LaTeX, rút gọn câu dẫn';
        label.append(request);
        const out = element('div');
        const bar = element('div', null, 'paper-inline');
        const buttons = [['all', 'Chuẩn hóa'], ['body', 'Chỉnh câu chữ'], ['key', 'Chép đáp án từ nguồn']].map(([target, text]) => action(text, async () => {
            buttons.forEach(b => { b.disabled = true; });
            out.replaceChildren(element('p', 'AI đang sửa…', 'pe-meta'));
            try {
                const before = await read();
                const result = await api(root.dataset.save, {action: 'ai', task: 'mend', text: before, target, request: request.value.trim(), fragment: false});
                const close = () => out.replaceChildren();
                out.replaceChildren(intake.offer(before, result, async () => {
                    try {
                        if (await read() !== before) throw new Error('Nội dung vừa thay đổi. Nhờ AI sửa lại.');
                        await accept(result.text);
                        close();
                    } catch (err) { out.append(element('p', err.message, 'paper-error')); }
                }, close));
            } catch (err) { out.replaceChildren(element('p', err.message, 'paper-error')); } finally { buttons.forEach(b => { b.disabled = false; }); }
        }, target === 'all' ? '' : 'paper-quiet'));
        bar.append(...buttons);
        if (question) {
            const solve = action(question.kind === 'ES' ? 'AI rà nội dung tự luận' : 'AI tạo / kiểm đáp án', () => openAI(question), 'paper-primary');
            inside.append(solve);
        }
        inside.append(label, bar, out);
        box.append(inside);
        return box;
    }

    const alone = q => {
        const {section, group} = place(q);
        return [{...section, instructions: '', groups: [{...group, prompt: '', title: '', audio: null, questions: [q]}]}];
    };

    async function questionText(q) {
        const {text} = await api(root.dataset.save, {action: 'to_text', sections: alone(q)});
        return text.trim();
    }

    async function acceptQuestion(q, text) {
        const result = await api(root.dataset.save, {action: 'from_text', text, sections: alone(q)});
        const found = result.sections.flatMap(s => s.groups.flatMap(g => g.questions));
        if (found.length !== 1 || found[0].id !== q.id) throw new Error('Đề xuất không còn là đúng câu này.');
        const before = structuredClone(q);
        const put = value => {
            for (const name of Object.keys(q)) delete q[name];
            Object.assign(q, value);
        };
        put(found[0]);
        mark();
        renderAgain();
        offerUndo('Đã nhận bản sửa câu ' + ordinal(q) + '.', () => put(before));
    }

    // A whole question pasted into an empty one is split into its parts.
    async function pasteQuestion(q, text) {
        const here = place(q);
        try {
            const result = await api(root.dataset.save, {action: 'from_text', sections: [], text: 'Phần X. X\nCâu ' + (/^\d+$/.test(q.id) ? q.id : '1') + '. ' + text.trim().replace(/^(câu|question)\s+\d+\s*[.:)]\s*/i, '')});
            const found = result.sections[0].groups.flatMap(g => g.questions);
            if (found.length !== 1 || !here) throw new Error(desk ? 'Mỗi lần viết một câu. Có nhiều câu thì dùng Nhập câu hỏi ở Ngân hàng.' : 'Mở Công cụ → Sửa cả đề để dán nhiều câu.');
            const {id, points, ...rest} = found[0];
            for (const field of ['options', 'targets', 'key']) delete q[field];
            Object.assign(q, rest);
            renderAgain();
            message('Đã tách câu hỏi, phương án và đáp án.');
        } catch (err) {
            q.body = text;
            renderAgain();
            message(err.message, true);
        }
    }

    function stepper(q) {
        const all = data.sections.flatMap(s => s.groups.flatMap(g => g.questions));
        const at = all.indexOf(q);
        const bar = element('div', null, 'paper-inline');
        for (const [caption, label, dir] of desk && all.length < 2 ? [] : [['←', 'Câu trước', -1], ['→', 'Câu sau', 1]]) {
            const button = action(caption, () => openQuestion(all[at + dir]));
            button.setAttribute('aria-label', label);
            button.disabled = !all[at + dir];
            bar.append(button);
        }
        const here = place(q);
        const [items, item] = here ? lane(here.section, here.group, q) : [[], q];
        const single = desk && here?.group.questions.length === 1;
        const lone = here && soleItem(here.group);
        if (here) bar.append(menu('Thao tác với câu đang sửa', [
            ['Thêm câu sau câu này', () => addAfter(q), {hidden: lone}],
            ['Đưa lên', () => move(items, item, -1), {disabled: items.indexOf(item) <= 0, hidden: single}],
            ['Đưa xuống', () => move(items, item, 1), {disabled: items.indexOf(item) >= items.length - 1, hidden: single}],
            ['Nhân bản', () => duplicate(q), {hidden: lone}],
            ['Lưu vào ngân hàng', () => storeGroup(here.group), {hidden: desk}],
            ['Xóa câu', () => removeQuestion(here.section, here.group, q), {danger: true, hidden: single}],
        ]));
        return bar;
    }

    function duplicate(q) {
        const {section, group} = place(q);
        const copy = structuredClone(q);
        copy.id = newQuestion(section).id;
        if (group.questions.length === 1 && !group.prompt && !group.audio) {
            section.groups.splice(section.groups.indexOf(group) + 1, 0, {id: nextId(section.groups, 'g'), title: '', prompt: '', questions: [copy]});
        } else group.questions.splice(group.questions.indexOf(q) + 1, 0, copy);
        selected = editing = copy;
        renderAgain();
        select(copy);
    }

    // A bank item holds one question, or several that share a passage.
    const soleItem = group => desk && group.questions.length === 1 && !group.prompt && !group.audio;

    function addAfter(q) {
        const {section, group} = place(q);
        if (soleItem(group)) { message('Mỗi mục là một câu. Thêm ngữ liệu trước nếu muốn soạn một cụm câu.'); return; }
        const fresh = newQuestion(section, q.kind);
        if (group.questions.length === 1 && !group.prompt && !group.audio) {
            section.groups.splice(section.groups.indexOf(group) + 1, 0, {id: nextId(section.groups, 'g'), title: '', prompt: '', questions: [fresh]});
        } else group.questions.splice(group.questions.indexOf(q) + 1, 0, fresh);
        mark();
        renderPreview();
        openQuestion(fresh);
    }

    function passageBlock(section, group) {
        const box = element('div', null, 'pe-passage');
        const head = element('header');
        head.append(element('strong', group.title || (group.audio ? gettext('Bài nghe') : 'Ngữ liệu chung')), element('span', group.questions.length + ' câu', 'pe-meta'));
        const tools = element('div', null, 'pe-tools');
        const at = section.groups.indexOf(group);
        tools.append(action(gettext('Sửa'), () => openGroup(group)));
        tools.append(menu('Thao tác khác với ngữ liệu', [
            ['Thêm câu vào ngữ liệu', () => { const q = newQuestion(section); group.questions.push(q); mark(); openQuestion(q); }],
            ['Đưa lên', () => move(section.groups, group, -1), {disabled: at <= 0, hidden: desk}],
            ['Đưa xuống', () => move(section.groups, group, 1), {disabled: at >= section.groups.length - 1, hidden: desk}],
            ['Lưu cả cụm vào ngân hàng', () => storeGroup(group), {hidden: desk}],
            ['Xóa cả cụm', () => removeFrom(section, 'groups', group, 'Đã xóa cụm câu.'), {danger: true, hidden: desk}],
        ]));
        head.append(tools);
        box.append(head);
        if (group.audio) box.append(element('p', group.audio.plays ? 'Bài nghe · ' + group.audio.plays + ' lượt' : 'Bài nghe · không giới hạn lượt', 'pe-answer'));
        if (group.prompt) box.append(paint(element('div'), group.prompt));
        return box;
    }

    function openGroup(group) {
        if (scope !== 'q') setScope('q');
        editing = group;
        editingSection = null;
        showPane('edit');
        renderPane();
    }

    function groupFields(group) {
        const box = element('div', null, 'paper-form pe-editing');
        const pick = picker('image/png,image/jpeg,image/webp,image/gif', async file => {
            const field = [...box.querySelectorAll('textarea')].find(t => t.pePart === 'prompt');
            try {
                const image = await uploadImage(file);
                field.focus();
                field.setRangeText('\n\n' + image + '\n', field.selectionStart, field.selectionEnd, 'end');
                field.dispatchEvent(new Event('input', {bubbles: true}));
            } catch (err) { message(err.message, true); }
        });
        box.append(element('strong', 'Ngữ liệu chung'), formatBar(pick), pick, input('Tên (tùy chọn)', group.title, v => { group.title = v; }),
            mediaInput('Nội dung ngữ liệu', group, 'prompt', 10), audioInput(group),
            input('Giữ vị trí khi tráo câu', group.fixed, v => { group.fixed = v; }, {type: 'checkbox'}));
        return box;
    }

    function sectionSettings(section) {
        const box = element('div', null, 'pe-section-settings paper-form');
        const grid = element('div', null, 'paper-form-grid');
        grid.append(input('Tên phần', section.title, v => { section.title = v; }), input('Mã phần', section.id, v => { section.id = v.trim(); }));
        const each = element('div', null, 'paper-inline');
        const score = element('input');
        score.inputMode = 'decimal';
        score.placeholder = 'Ví dụ 0,25';
        score.setAttribute('aria-label', 'Điểm cho mỗi câu trong phần');
        each.append(element('span', 'Điểm mỗi câu'), score, action('Áp dụng cho cả phần', () => {
            const value = score.value.trim().replace(',', '.');
            if (!/^\d+(\.\d{1,2})?$/.test(value)) { message('Nhập điểm, ví dụ 0,25.', true); return; }
            for (const group of section.groups) for (const q of group.questions) q.points = value;
            renderAgain();
            message('Đã đặt điểm cho cả phần.');
        }));
        const choices = element('div', null, 'paper-inline');
        choices.append(input('Tráo thứ tự câu', section.shuffle, v => { section.shuffle = v; }, {type: 'checkbox'}),
            input('Tráo phương án', section.shuffle_choices, v => { section.shuffle_choices = v; }, {type: 'checkbox'}));
        box.append(grid, input('Hướng dẫn của phần', section.instructions, v => { section.instructions = v; }, {rows: 2}), each, choices,
            element('span'));
        return box;
    }

    function showNumber() {
        const strip = byId('paper-outline');
        const at = strip.querySelector('[aria-current=true]');
        if (!at) return;
        const left = at.getBoundingClientRect().left - strip.getBoundingClientRect().left + strip.scrollLeft;
        if (left < strip.scrollLeft + 40 || left + at.offsetWidth > strip.scrollLeft + strip.clientWidth - 40) strip.scrollLeft = left - strip.clientWidth / 2;
    }

    function refreshOutline() {
        const outline = byId('paper-outline');
        if (!outline) return;
        const at = outline.scrollLeft;
        outline.replaceChildren();
        let number = 0;
        for (const section of data.sections) {
            const row = element('div', null, 'pe-numbers');
            if (data.sections.length > 1) {
                const name = element('strong', section.title || gettext('Phần'));
                name.title = section.title || '';
                row.append(name);
            }
            for (const group of section.groups) for (const q of group.questions) {
                number++;
                const jump = action(null, () => openQuestion(q));
                const issue = questionIssue(q);
                const state = review?.state(q) || '';
                const plain = String(q.body || '').replace(/!\[[^\]]*\]\([^)]*\)|\[HÌNH[^\]]*\]|[*_$#|]|<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
                jump.append(element('b', String(number)));
                jump.title = plain.slice(0, 120) || '(chưa có nội dung)';
                jump.dataset.state = state;
                jump.hidden = scope === 'r' && !review.visible(q) && q !== selected;
                jump.peQuestion = q;
                jump.classList.toggle('has-issue', Boolean(issue));
                jump.setAttribute('aria-current', selected === q);
                jump.setAttribute('aria-label', 'Tới câu ' + number + (issue ? ', ' + issue : state ? ', ' + review.labels[state] : ''));
                row.append(jump);
            }
            outline.append(row);
        }
        outline.scrollLeft = at;
        showNumber();
    }

    function setScope(name, location = null) {
        if (name === 'l' && !data._source) return;
        if (textPending && !window.confirm('Văn bản đang có thay đổi chưa nhận được. Bỏ phần chưa nhận?')) return;
        textPending = false;
        clearTimeout(textTimer);
        textRun++;
        if (scope === 'l' && name !== 'l') latex.leave();
        scope = name;
        root.classList.toggle('is-text', name === 'p' || name === 'a');
        root.classList.toggle('is-review', name === 'r');
        for (const button of root.querySelectorAll('[data-scope]')) button.setAttribute('aria-pressed', button.dataset.scope === name);
        for (const back of root.querySelectorAll('.pe-scope-back')) back.hidden = name === 'q';
        if (name === 'l') {
            textBase = null;
            editing = editingSection = null;
            latex.open(location);
            return;
        }
        if (name === 'r') {
            textBase = editing = editingSection = null;
            selected = (selected && place(selected) && selected) || data.sections.flatMap(s => s.groups.flatMap(g => g.questions))[0] || null;
            if (selected) openSolutions.add(selected);
            render();
            return;
        }
        if (name === 'q') {
            textBase = null;
            if (selected && place(selected)) editing = selected;
            render();
            return;
        }
        editing = editingSection = null;
        loadText((selected && place(selected)?.section) || data.sections[0]);
    }

    async function loadText(section) {
        const run = ++textRun;
        textBase = scope === 'a' ? {id: null} : {id: section?.id};
        const pane = byId('paper-pane');
        pane.replaceChildren(element('p', 'Đang mở văn bản…', 'pe-meta'));
        const sections = scope === 'a' ? data.sections : [section];
        try {
            const result = await api(root.dataset.save, {action: 'to_text', sections});
            if (run !== textRun) return;
            buildText(result.text);
        } catch (err) { if (run === textRun) pane.replaceChildren(element('p', err.message, 'paper-error')); }
    }

    function buildText(text) {
        const pane = byId('paper-pane');
        pane.replaceChildren();
        const head = element('div', null, 'paper-heading');
        if (scope === 'p' && data.sections.length > 1) {
            const pick = element('select');
            pick.setAttribute('aria-label', 'Phần đang sửa');
            data.sections.forEach(s => { const o = element('option', s.title || s.id); o.value = s.id; o.selected = s.id === textBase.id; pick.append(o); });
            pick.addEventListener('change', () => {
                if (textPending && !window.confirm('Bỏ phần văn bản chưa nhận được?')) { pick.value = textBase.id; return; }
                textPending = false;
                clearTimeout(textTimer);
                loadText(data.sections.find(s => s.id === pick.value));
            });
            head.append(pick);
        } else head.append(element('strong', scope === 'a' ? gettext('Cả đề') : 'Phần này'));
        const help = element('details', null, 'pe-help');
        help.append(element('summary', 'Cách viết'));
        help.append(element('pre', 'Câu 1 (0,5 điểm). Nội dung\n*A. Phương án đúng\nB. Phương án khác\n\nCâu 2. Xét các mệnh đề\n*a) Ý đúng\nb) Ý sai\n\nCâu 3. Tính\nĐáp án: 2,5\n\nCâu 4. Thủ đô là [[Hà Nội / Hanoi]].\n\nLời giải\nNội dung lời giải\n\nNgữ liệu: đoạn văn chung\nHết ngữ liệu'));
        head.append(help);
        const area = element('textarea', null, 'pe-text');
        area.id = 'paper-text';
        area.spellcheck = false;
        area.setAttribute('aria-label', 'Văn bản đề');
        area.value = text;
        const bar = element('div', null, 'paper-inline');
        const upload = picker('image/png,image/jpeg,image/webp,image/gif', acceptImages(area, () => queueText()));
        bar.append(action('Chèn ảnh', () => upload.click(), 'paper-quiet'), upload);
        const state = element('div', null, 'pe-text-state');
        state.id = 'paper-text-state';
        state.setAttribute('role', 'status');
        state.textContent = 'Dấu * đánh dấu đáp án. Bấm một câu bên phải để tới đúng chỗ.';
        area.addEventListener('input', queueText);
        for (const type of ['click', 'keyup']) area.addEventListener(type, () => { const q = textQuestion(area); if (q && q !== selected) select(q); });
        pane.append(head, area, bar, state);
        const assist = mendBar(scope === 'a' ? 'AI sửa cả đề' : 'AI sửa phần này', async () => area.value, async value => {
            area.value = value;
            queueText();
        });
        if (assist) area.before(assist);
        if (selected) jumpText(selected, false);
    }

    function queueText() {
        textPending = true;
        clearTimeout(autosave);
        byId('paper-text-state').classList.remove('paper-error');
        byId('paper-text-state').textContent = 'Đang gõ…';
        clearTimeout(textTimer);
        textTimer = setTimeout(applyText, 700);
    }

    async function applyText(accept = false) {
        const run = ++textRun;
        const area = byId('paper-text');
        const state = byId('paper-text-state');
        if (!area) return false;
        const index = textBase.id === null ? -1 : data.sections.findIndex(s => s.id === textBase.id);
        if (index < 0 && textBase.id !== null) {
            // The part was removed meanwhile; its text must not replace the paper.
            textPending = false;
            loadText(data.sections[0]);
            message('Phần đang sửa đã bị xóa. Đã mở phần đầu của đề.', true);
            return true;
        }
        const old = index < 0 ? data.sections : [data.sections[index]];
        let result;
        try { result = await api(root.dataset.save, {action: 'from_text', text: area.value, sections: old}); }
        catch (err) {
            if (run !== textRun) return false;
            state.classList.add('paper-error');
            state.textContent = err.message + ' Bản trước đó vẫn được giữ.';
            return false;
        }
        if (run !== textRun) return false;
        if (result.removed.length && accept !== true) {
            state.classList.add('paper-error');
            state.replaceChildren(element('span', 'Văn bản mới bỏ ' + result.removed.length + ' câu: ' + result.removed.slice(0, 8).join(', ') + '. '),
                action('Bỏ các câu này', () => applyText(true), 'paper-danger'),
                action('Khôi phục văn bản', () => { textPending = false; loadText(data.sections[index]); }));
            return false;
        }
        const key = selected && place(selected) ? place(selected).section.id + '/' + selected.id : null;
        const before = data.sections;
        if (index < 0) data.sections = result.sections;
        else {
            const others = data.sections.filter((_, i) => i !== index).map(s => s.id.toLowerCase());
            if (result.sections.some(s => others.includes(s.id.toLowerCase()))) {
                state.classList.add('paper-error');
                state.textContent = 'Mã phần trùng với phần khác của đề.';
                return false;
            }
            data.sections = [...before.slice(0, index), ...result.sections, ...before.slice(index + 1)];
            textBase = {id: result.sections[0].id};
        }
        textPending = false;
        selected = null;
        for (const s of data.sections) for (const g of s.groups) for (const q of g.questions) if (s.id + '/' + q.id === key) selected = q;
        state.classList.remove('paper-error');
        state.textContent = 'Đã nhận' + (result.added ? ' · thêm ' + result.added + ' câu' : '') + (result.removed.length ? ' · bỏ ' + result.removed.length + ' câu' : '');
        mark();
        if (result.removed.length) {
            undo = () => { data.sections = before; loadText(data.sections.find(s => s.id === textBase.id) || data.sections[0]); };
            byId('paper-undo').hidden = false;
            byId('paper-undo-text').textContent = 'Đã bỏ ' + result.removed.length + ' câu.';
        }
        return true;
    }

    function textMarks(area) {
        const marks = [];
        const pattern = /^(?:#{1,6}\s+)?(?:(phần)\s+([\w-]+)\s*[.)\-–:]|#?câu\s+([\w-]+)\s*(?:[([][^()[\]]{1,40}[)\]])?\s*[.:])/gimu;
        let part = textBase.id;
        for (const match of area.value.matchAll(pattern)) {
            if (match[1]) part = match[2];
            else marks.push({at: match.index, part, id: match[3]});
        }
        return marks;
    }

    function textQuestion(area) {
        const found = textMarks(area).filter(m => m.at <= area.selectionStart).at(-1);
        if (!found) return null;
        for (const s of data.sections) if (!found.part || s.id.toLowerCase() === String(found.part).toLowerCase()) for (const g of s.groups) for (const q of g.questions) if (q.id === found.id) return q;
        return null;
    }

    function jumpText(q, focus = true) {
        const area = byId('paper-text');
        const spot = place(q);
        if (!area || !spot) return;
        const found = textMarks(area).find(m => m.id === q.id && (!m.part || String(m.part).toLowerCase() === spot.section.id.toLowerCase()));
        if (!found) return;
        showPane('edit');
        area.setSelectionRange(found.at, found.at);
        // A hidden copy measures wrapped lines, which scrollTop needs.
        const copy = element('div', area.value.slice(0, found.at), 'pe-text pe-measure');
        const look = getComputedStyle(area);
        for (const name of ['fontFamily', 'fontSize', 'fontWeight', 'lineHeight', 'letterSpacing', 'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft']) copy.style[name] = look[name];
        copy.style.width = area.clientWidth + 'px';
        area.after(copy);
        area.scrollTop = Math.max(0, copy.scrollHeight - 40);
        if (area.scrollHeight <= area.clientHeight + 4) scroller().scrollTop += area.getBoundingClientRect().top + copy.scrollHeight - 40 - headBottom();
        copy.remove();
        if (focus) area.focus({preventScroll: true});
    }

    function showTab(name) {
        for (const tab of root.ownerDocument.querySelectorAll('[data-paper-tab]')) {
            tab.setAttribute('aria-selected', tab.dataset.paperTab === name);
            tab.tabIndex = tab.dataset.paperTab === name ? 0 : -1;
        }
        // A paper that has not been given out has no tab for this panel.
        if (byId('pe-tab-' + name).hidden) byId('pe-tab-questions').tabIndex = 0;
        for (const panel of document.querySelectorAll('[data-paper-panel]')) panel.hidden = panel.dataset.paperPanel !== name;
        const publish = byId('paper-publish');
        publish.setAttribute('aria-expanded', name === 'assignments');
        publish.hidden = desk || name === 'assignments';
    }

    function storeGroup(group) {
        groupToSave = group;
        const current = bankOrigins.get(group);
        const form = byId('paper-bank-save-form');
        const first = group.questions[0] || {};
        form.elements.title.value = current?.title || group.title || first.body?.split('\n')[0].slice(0, 120) || first.id || '';
        for (const field of ['subject', 'topic', 'tags']) form.elements[field].value = current?.[field] ?? (first[field] || '');
        byId('paper-bank-save-update').hidden = !current;
        byId('paper-bank-save-status').textContent = '';
        byId('paper-bank-save-dialog').showModal();
    }

    async function saveBankItem(event) {
        event.preventDefault();
        const group = groupToSave;
        const form = event.currentTarget;
        const current = bankOrigins.get(group);
        const fields = Object.fromEntries(new FormData(form));
        const update = current && event.submitter?.id === 'paper-bank-save-update';
        const button = event.submitter || form.querySelector('[type=submit]');
        button.disabled = true;
        try {
            const result = await api(root.dataset.bank, {...fields, action: update ? 'update' : 'store', id: current?.id, group});
            bankOrigins.set(group, {...fields, id: result.id});
            byId('paper-bank-save-dialog').close();
            message('Đã lưu vào ngân hàng câu hỏi.');
        } catch (err) {
            byId('paper-bank-save-status').textContent = err.message;
        } finally {
            button.disabled = false;
        }
    }

    function frameCount(index) {
        const frame = frames[data.frame];
        return frame && frame[index + 2] ? frame[index + 2][0] : null;
    }

    function render() {
        renderPreview();
        renderPane();
    }

    function renderPane() {
        if (scope === 'r') { review.render(byId('paper-pane'), selected); return; }
        if (scope !== 'q') return;
        const pane = byId('paper-pane');
        if (lastField && !lastField.isConnected) lastField = null;
        const top = pane.scrollTop;
        const same = pane.peShown === (editingSection || editing);
        pane.replaceChildren();
        const questions = data.sections.flatMap(s => s.groups.flatMap(g => g.questions));
        if (editing && editing.questions ? !data.sections.some(s => s.groups.includes(editing)) : editing && !questions.includes(editing)) editing = null;
        if (editingSection && !data.sections.includes(editingSection)) editingSection = null;
        if (editingSection) pane.append(sectionSettings(editingSection));
        else if (editing?.questions) pane.append(groupFields(editing));
        else if (editing) {
            const spot = place(editing);
            pane.append(questionFields(spot.group, editing, questions.indexOf(editing) + 1));
        } else if (questions.length) {
            pane.append(element('p', 'Chọn một câu ở khung xem để sửa.', 'pe-empty'));
        } else {
            const empty = element('div', null, 'pe-empty');
            const actions = element('div', null, 'paper-inline');
            empty.append(element('p', 'Bắt đầu soạn đề'), actions);
            actions.append(action('Soạn câu đầu tiên', () => newAtSelection(false), 'paper-primary'),
                action('Nhập tệp hoặc dán đề', () => byId('paper-import-dialog').showModal()),
                action('Lấy câu có sẵn', () => byId('paper-open-bank').click()));
            pane.append(empty);
        }
        pane.peShown = editingSection || editing;
        if (desk) byId('paper-desk-passage').setAttribute('aria-pressed', Boolean(editing?.questions));
        pane.scrollTop = same ? top : 0;
    }

    function renderPreview() {
        const area = byId('paper-sections');
        const view = scroller();
        const top = view.scrollTop;
        area.style.minHeight = area.offsetHeight + 'px';
        const active = document.activeElement;
        const menuOpen = area.contains(active) && active.closest('.pe-menu[open]');
        if (menuOpen) { previewTimer = setTimeout(renderPreview, 800); return; }
        area.replaceChildren();
        cards.clear();
        if (!data.sections.length) ensureSection();
        if (!data.sections.some(s => s.groups.length)) area.append(element('p', 'Đề chưa có câu nào.', 'pe-empty'));
        if (onlyIssues && !data.sections.some(s => s.groups.some(g => g.questions.some(questionIssue)))) onlyIssues = false;
        const only = (onlyCurrent || scope === 'r') && selected ? place(selected) : null;
        let number = 0;
        data.sections.forEach((section, index) => {
            const box = element('section', null, 'pe-section');
            const list = section.groups.flatMap(g => g.questions);
            const sum = list.reduce((n, q) => n + (Number(String(q.points).replace(',', '.')) || 0), 0);
            const head = element('header', null, 'pe-section-head');
            const expected = frameCount(index);
            const count = element('span', (expected ? list.length + '/' + expected : list.length) + ' câu · ' + sum.toLocaleString('vi-VN', {maximumFractionDigits: 2}) + ' điểm', 'pe-meta');
            if (expected && expected !== list.length) count.classList.add('pe-issue');
            head.append(element('h2', section.title || 'Phần ' + (index + 1)), count);
            head.append(menu('Thao tác với ' + (section.title || 'phần'), [
                ['Tên, điểm và cách tráo', () => { if (scope !== 'q') setScope('q'); editingSection = section; showPane('edit'); renderPane(); }],
                ['Thêm ngữ liệu, bài nghe', () => {
                    const group = newGroup(section, [newQuestion(section)]);
                    if (scope !== 'q') setScope('q');
                    mark();
                    renderPreview();
                    openGroup(group);
                }],
                ['Đưa phần lên', () => move(data.sections, section, -1), {disabled: index === 0}],
                ['Đưa phần xuống', () => move(data.sections, section, 1), {disabled: index === data.sections.length - 1}],
                ['Xóa phần', () => removeFrom(data, 'sections', section, 'Đã xóa phần.'), {danger: true}],
            ]));
            if (!only && !desk) {
                box.append(head);
                if (section.instructions) box.append(paint(element('div', null, 'pe-answer'), section.instructions));
            }
            for (const group of section.groups) {
                const cluster = group.prompt || group.title || group.audio || group.questions.length !== 1;
                const holder = cluster ? element('div', null, 'pe-cluster') : box;
                const shown = [];
                for (const q of group.questions) {
                    number++;
                    if (only && q !== selected) continue;
                    if (onlyIssues && !questionIssue(q) && selected !== q) continue;
                    shown.push(questionCard(section, group, q, number));
                }
                if ((onlyIssues || only) && !shown.length) continue;
                if (cluster) { holder.append(passageBlock(section, group)); box.append(holder); }
                holder.append(...shown);
            }
            if (!onlyIssues && !only && !desk) {
                const add = element('div', null, 'pe-add');
                add.append(action('+ Thêm câu', () => {
                    const q = newQuestion(section, list.at(-1)?.kind || 'MC');
                    newGroup(section, [q]);
                    if (scope !== 'q') setScope('q');
                    mark();
                    renderPreview();
                    openQuestion(q);
                }));
                box.append(add);
            }
            if (box.childElementCount) area.append(box);
        });
        updateTotals();
        refreshDrawings();
        paintAll();
        area.style.minHeight = '';
        view.scrollTop = top;
    }

    async function api(url, data, html = false) {
        const headers = {'X-CSRFToken': csrf};
        const opts = {};
        if (data !== undefined) {
            opts.method = 'POST';
            if (data instanceof FormData) opts.body = data;
            else {
                headers['Content-Type'] = 'application/json';
                opts.body = JSON.stringify(data);
            }
        }
        const response = await fetch(url, {...opts, headers, credentials: 'same-origin'});
        if (html && response.ok) return response.text();
        let result;
        try { result = await response.json(); } catch { throw new Error('Máy chủ không trả về dữ liệu. Vui lòng thử lại.'); }
        if (!response.ok) throw Object.assign(new Error(result.error || 'Thao tác chưa hoàn tất.'), {status: response.status});
        // Compiling and AI run in a worker; ask until the answer is ready.
        if (result.job && data?.action !== 'job') {
            for (let wait = 800, waited = 0; waited < 360000; waited += wait, wait = Math.min(wait * 1.4, 3000)) {
                await new Promise(done => setTimeout(done, wait));
                const state = await api(url, {action: 'job', id: result.job});
                if (!state.job) return state;
            }
            throw new Error('Việc xử lý quá lâu. Thử lại sau.');
        }
        return result;
    }

    function firstLine(text) {
        return String(text || '').replace(/!\[[^\]]*\]\([^)]*\)|\[HÌNH[^\]]*\]|<[^>]+>|\*\*|\$+/g, ' ').replace(/[ \t]+/g, ' ').split('\n').map(line => line.trim()).find(Boolean)?.slice(0, 120) || '';
    }

    function deskName() {
        const group = data.sections[0].groups[0];
        return group.title || firstLine(group.prompt) || firstLine(group.questions[0].body) || types[group.questions[0].kind];
    }

    // A name nobody chose follows the question; a chosen one stays.
    let givenName = '';

    function useDesk(id, stamp) {
        root.dataset.desk = id;
        for (const name of ['save', 'import']) root.dataset[name] = root.dataset[name].replace(/\/\d+\/(\w+)\/$/, '/' + id + '/$1/');
        revision = stamp;
        history.replaceState(null, '', id ? root.dataset.item.replace(/\/0\/$/, '/' + id + '/') : root.dataset.write);
        byId('paper-heading').textContent = id ? 'Sửa câu hỏi' : 'Viết câu hỏi';
        const remove = byId('paper-desk-remove');
        if (remove) { remove.hidden = !id; remove.elements.revision.value = stamp; }
    }

    function blankDesk(kind = 'MC', points = '1') {
        const section = data.sections[0] || {id: 'bank', title: 'Ngân hàng'};
        section.groups = [];
        data.sections = [section];
        const q = newQuestion(section, kind);
        q.points = points;
        newGroup(section, [q]);
        undo = null;
        byId('paper-undo').hidden = true;
        selected = editing = q;
        return q;
    }

    async function storeDesk(next = false) {
        if (busy) return false;
        if (issues.length) { openIssue(issues[0]); return false; }
        const group = data.sections[0].groups[0];
        const title = byId('paper-title');
        const last = group.questions.at(-1);
        if (!title.value.trim() || title.value === givenName) title.value = givenName = deskName();
        busy = true;
        const sent = generation;
        const buttons = [byId('paper-desk-save'), byId('paper-desk-next')].filter(Boolean);
        for (const button of buttons) button.disabled = true;
        // Nothing typed now would survive the switch to a new question.
        byId('paper-pane').inert = next;
        message('Đang lưu…');
        try {
            const result = await api(root.dataset.save, {
                action: 'store', revision, title: title.value,
                labels: Object.fromEntries(['subject', 'topic', 'tags'].map(name => [name, byId('paper-label-' + name).value])),
                paper: {sections: data.sections},
            });
            dirty = !next && generation !== sent;
            byId('paper-pane').inert = false;
            if (next) {
                useDesk(0, '');
                title.value = givenName = '';
                const q = blankDesk(last.kind, last.points);
                render();
                openQuestion(q);
                window.scrollTo(0, 0);
                message('Đã lưu vào ngân hàng. Viết câu tiếp theo.');
            } else {
                useDesk(result.id, result.revision);
                message(dirty ? 'Có thay đổi chưa lưu' : 'Đã lưu vào ngân hàng');
            }
            return true;
        } catch (err) {
            message(err.message, true);
            return false;
        } finally {
            busy = false;
            byId('paper-pane').inert = false;
            for (const button of buttons) button.disabled = false;
        }
    }

    async function save(mode, quiet = false) {
        if (desk && mode !== 'preview') return storeDesk();
        if (autoBusy) return false;
        clearTimeout(autosave);
        if (textPending && !(mode === 'save' && quiet)) {
            clearTimeout(textTimer);
            if (!await applyText()) { message('Văn bản chưa được nhận. Xem thông báo dưới khung sửa.', true); return false; }
        }
        if (busy) {
            if (!quiet) return new Promise(done => setTimeout(() => done(save(mode)), 300));
            autosave = setTimeout(() => save('save', true), 1000);
            return false;
        }
        if (['publish', 'prepare', 'preview'].includes(mode) && issues.length) {
            openIssue(issues[0]);
            return false;
        }
        busy = true;
        const sent = generation;
        message(mode === 'save' ? 'Đang lưu…' : 'Đang xử lý…');
        try {
            const response = await api(root.dataset.save, {
                action: mode, revision: revision, title: byId('paper-title').value,
                description: byId('paper-description').value,
                labels: Object.fromEntries(['subject', 'topic', 'tags'].map(name => [name, byId('paper-label-' + name).value])),
                settings: data.review || {},
                paper: data,
            }, mode === 'preview');
            if (mode === 'preview') {
                showPreview(response);
                message(dirty ? 'Có thay đổi chưa lưu' : 'Đã mở bản xem trước');
            } else {
                revision = response.revision;
                dirty = generation !== sent;
                if (response.version) {
                    const base = byId('paper-delivery-list') ? 'Đã giao' : 'Sẵn sàng';
                    byId('paper-version').textContent = base + (response.version > 1 ? ' · bản ' + response.version : '');
                }
                message(textPending ? 'Đã lưu, trừ phần văn bản chưa nhận.' : 'Đã lưu', textPending);
                if (dirty) autosave = setTimeout(() => save('save', true), 1000);
                if (response.version && !dirty && mode === 'publish') window.location.reload();
                if (response.version_id) {
                    for (const form of document.querySelectorAll('#paper-assignments form[data-assignment-target]')) {
                        let input = form.querySelector('[name=version_id]');
                        if (!input) { input = element('input'); input.type = 'hidden'; input.name = 'version_id'; form.append(input); }
                        input.value = response.version_id;
                    }
                }
            }
            return mode === 'preview' || !dirty;
        } catch (err) {
            // A rejected save stops the timer; the next manual save tries again.
            saveBlocked = err.status === 409;
            message(err.message, true);
            return false;
        } finally {
            busy = false;
        }
    }

    function showNotice(warnings) {
        const notice = byId('paper-import-notice');
        notice.hidden = !warnings.length;
        notice.textContent = warnings.join(' ');
    }

    function mergeImported(next, options={}) {
        const copy=window.quizPaperImport.clone;
        const before=copy(data);
        const result=window.quizPaperImport.plan(data,next,options);
        const adoptingSource=Boolean(next._source && (options.replace || result.previous===0));
        if (next._source && !adoptingSource) {
            data._import_sources ||= [];
            if (data._import_sources.length>=8) throw new Error('Đề đã giữ 8 nguồn bổ sung. Lưu nguồn hiện có trước khi nhập thêm.');
            data._import_sources.push({...copy(next._source), _drawing_ids: Object.keys(next._tikz || {})});
            // Source coordinates belong to the incoming project, not the main one.
            const oldKeys=new Set(data.sections.flatMap(s=>s.groups.flatMap(g=>g.questions.map(q=>s.id+'/'+q.id))));
            for(const s of result.sections) for(const g of s.groups) for(const q of g.questions) {
                if(!oldKeys.has(s.id+'/'+q.id)) delete q.source;
            }
        }
        data.sections=result.sections;
        if(options.replace) {
            delete data._source;delete data._tikz;delete data._intake;delete data._import_sources;
            byId('paper-scale').checked=data.scale10=next.scale10===true;
        }
        if(adoptingSource) data._source=copy(next._source);
        data._tikz=result.drawings;
        if(adoptingSource || options.replace) { latex.reset();showLatexChoice(); }
        selected=editing=null;
        offerUndo('Đã nhập '+result.added+' câu. Có thể hoàn tác.',()=>{
            for(const name of Object.keys(data)) delete data[name];
            Object.assign(data,before);selected=editing=null;
            byId('paper-scale').checked=data.scale10===true;latex.reset();showLatexChoice();
        });
        return result;
    }

    let pendingImport=null;
    function previewImport(result) {
        pendingImport=result;
        byId('paper-import-mode').value='append';
        byId('paper-import-replace-confirm').checked=false;
        const target=byId('paper-import-target');target.replaceChildren();
        const fresh=element('option','Giữ các phần trong tệp');fresh.value='';target.append(fresh);
        for(const section of data.sections) { const opt=element('option',section.title);opt.value=section.id;target.append(opt); }
        const count=window.quizPaperImport.count(result.paper.sections);
        byId('paper-import-overview').textContent=result.paper.sections.length+' phần · '+count+' câu · Chưa thay đổi đề hiện tại.';
        const parts=byId('paper-import-parts');parts.replaceChildren();
        for(const s of result.paper.sections) parts.append(element('li',s.title+' · '+window.quizPaperImport.count([s])+' câu'));
        byId('paper-import-dialog').close();refreshImportPositions();
        byId('paper-import-preview').showModal();
    }
    function refreshImportPositions() {
        const replacing=byId('paper-import-mode').value==='replace';
        byId('paper-import-replace-check').hidden=!replacing;
        const target=byId('paper-import-target');target.disabled=replacing;
        const after=byId('paper-import-after');after.replaceChildren();
        const end=element('option','Cuối phần');end.value='';after.append(end);
        const section=data.sections.find(s=>s.id===target.value);
        for(const [index,g] of (section?.groups || []).entries()) { const opt=element('option','Sau cụm/câu '+(index+1));opt.value=g.id;after.append(opt); }
        after.disabled=replacing || !section;
        updateImportPlan();
    }
    function updateImportPlan() {
        if(!pendingImport) return;
        const options={replace:byId('paper-import-mode').value==='replace',target:byId('paper-import-target').value,after:byId('paper-import-after').value};
        const note=byId('paper-import-plan'),button=byId('paper-import-apply');
        try {
            const result=window.quizPaperImport.plan(data,pendingImport.paper,options);
            note.textContent=(options.replace?'Thay '+result.previous+' câu cũ bằng ':'Giữ '+result.previous+' câu cũ, thêm ')+result.added+' câu. Sau nhập: '+result.total+' câu.';
            if(pendingImport.paper._source && result.previous && !options.replace) note.textContent+=' Nguồn LaTeX được giữ riêng, không ghi đè project đang soạn.';
            button.disabled=options.replace && !byId('paper-import-replace-confirm').checked;
            button.textContent=options.replace?'Thay nội dung bản nháp':'Thêm vào đề';
        }catch(error) { note.textContent=error.message;button.disabled=true; }
    }

    let takeFrom = 'papers';
    let takePaper = null;

    function addGroup(section, group, item) {
        const existing = section.groups.flatMap(g => g.questions);
        group.id = nextId(section.groups, 'g');
        for (const q of group.questions) {
            q.id = newQuestion(section).id;
            while (existing.some(old => old.id === q.id)) q.id = String(Number(q.id) + 1);
            existing.push(q);
        }
        section.groups.push(group);
        if (item?.source === 'paper') bankOrigins.set(group, item);
        selected = group.questions[0] || selected;
    }

    function takeSection() {
        return data.sections[Number(byId('paper-bank-section').value)] || ensureSection();
    }

    function finishTake(count) {
        if (scope !== 'q') setScope('q');
        editing = selected;
        renderAgain();
        byId('paper-bank-dialog').close();
        message('Đã thêm ' + count + ' mục.');
    }

    // Items join the paper in the order they were ticked.
    let tick = 0;
    const chosenBoxes = () => [...byId('paper-bank-items').querySelectorAll('input:checked')].sort((a, b) => a.peTick - b.peTick);

    function takeRow(list, take, parts, item = null) {
        const row = element('li');
        const label = element('label', null, 'pe-take-row');
        const box = element('input');
        box.type = 'checkbox';
        box.peTake = take;
        box.peItem = item;
        box.addEventListener('change', () => { box.peTick = ++tick; countTaken(); });
        const left = element('div');
        left.append(...parts);
        label.append(box, left);
        row.append(label);
        list.append(row);
    }

    function countTaken() {
        const count = chosenBoxes().length;
        byId('paper-take-run').textContent = count ? 'Thêm ' + count + ' mục vào đề' : 'Chọn câu để thêm';
        byId('paper-take-run').disabled = !count;
    }

    let bankRun = 0;
    async function fetchBank() {
        // Only the latest search may fill the list.
        const run = ++bankRun;
        const field = byId('paper-bank-search').querySelector('[name=q]');
        const status = byId('paper-bank-status');
        const list = byId('paper-bank-items');
        field.placeholder = takeFrom === 'bank' ? 'Tên, môn hoặc chủ đề' : takePaper ? 'Nội dung câu trong đề này' : 'Tên đề hoặc nội dung câu';
        byId('paper-take-back').hidden = !takePaper;
        byId('paper-take-bar').hidden = true;
        status.textContent = 'Đang tìm…';
        list.replaceChildren();
        try {
            const query = new URLSearchParams({q: field.value});
            if (takeFrom === 'papers') query.set('from', 'papers');
            if (takePaper) query.set('paper', takePaper);
            const response = await api(root.dataset.bank + '?' + query);
            if (run !== bankRun) return;
            byId('paper-take-from').textContent = response.title || '';
            if (response.papers) showPapers(list, response.papers);
            else if (response.groups) showGroups(list, response.groups);
            else showBank(list, response.items);
            status.textContent = !list.children.length ? 'Không tìm thấy mục phù hợp.'
                : response.more ? 'Đang hiện ' + list.children.length + ' mục mới nhất. Tìm theo tên, môn hoặc chủ đề để thấy các mục khác.' : '';
        } catch (err) { if (run === bankRun) status.textContent = err.message; }
    }

    function showPapers(list, papers) {
        for (const paper of papers) {
            const row = element('li');
            const left = element('div');
            left.append(element('strong', paper.title), element('small', paper.subject));
            row.append(left, action(gettext('Xem câu'), () => { takePaper = paper.code; fetchBank(); }));
            list.append(row);
        }
    }

    function showGroups(list, groups) {
        for (const group of groups) {
            takeRow(list, {source: 'draft', paper: takePaper, at: group.at},
                [element('strong', group.label), element('small', [group.part, group.kind].filter(Boolean).join(' · ')), paint(element('div'), group.hint)]);
        }
        byId('paper-take-bar').hidden = !groups.length;
        countTaken();
        paintAll(list);
    }

    function showBank(list, items) {
        for (const item of items) {
            takeRow(list, {source: item.source, id: item.id},
                [element('strong', item.title), element('small', [item.kind, item.subject, item.topic, item.tags].filter(Boolean).join(' · '))], item);
        }
        byId('paper-take-bar').hidden = !items.length;
        countTaken();
    }

    byId('paper-take-run').addEventListener('click', async () => {
        const chosen = chosenBoxes();
        const button = byId('paper-take-run');
        const section = takeSection();
        button.disabled = true;
        let done = 0;
        try {
            for (const box of chosen) {
                byId('paper-bank-status').textContent = 'Đang thêm ' + (done + 1) + ' / ' + chosen.length + '…';
                const {group} = await api(root.dataset.bank, {action: 'load', ...box.peTake});
                addGroup(section, group, box.peItem);
                box.checked = false;
                done++;
            }
            finishTake(done);
        } catch (err) {
            if (done) renderAgain();
            byId('paper-bank-status').textContent = (done ? 'Đã thêm ' + done + ' mục. ' : '') + err.message;
        } finally { countTaken(); }
    });
    byId('paper-take-all').addEventListener('click', () => {
        const boxes = [...byId('paper-bank-items').querySelectorAll('input')];
        const all = boxes.every(box => box.checked);
        for (const box of boxes) {
            if (box.checked === all) box.peTick = ++tick;
            box.checked = !all;
        }
        countTaken();
    });
    byId('paper-take-back').addEventListener('click', () => { takePaper = null; fetchBank(); });
    for (const button of root.querySelectorAll('[data-take]')) button.addEventListener('click', () => {
        takeFrom = button.dataset.take;
        takePaper = null;
        for (const other of root.querySelectorAll('[data-take]')) other.setAttribute('aria-pressed', other === button);
        fetchBank();
    });

    byId('paper-open-issue').addEventListener('click', () => {
        onlyIssues = !onlyIssues;
        renderPreview();
    });
    byId('paper-undo-action').addEventListener('click', () => {
        undo?.();
        undo = null;
        byId('paper-undo').hidden = true;
        renderAgain();
    });
    byId('paper-add-section').addEventListener('click', event => {
        event.target.closest('details').open = false;
        const section = {id: nextId(data.sections, 'P'), title: 'Phần ' + (data.sections.length + 1), groups: []};
        data.sections.push(section);
        if (scope !== 'q') setScope('q');
        editingSection = section;
        renderAgain();
    });
    document.addEventListener('click', event => {
        const ask = event.target.closest('[data-confirm]')?.dataset.confirm;
        if (ask && !window.confirm(ask)) event.preventDefault();
    });
    const tabs = [...document.querySelectorAll('[data-paper-tab]:not([hidden])')];
    for (const tab of tabs) {
        tab.addEventListener('click', () => {
            showTab(tab.dataset.paperTab);
            history.replaceState(null, '', '#paper-' + tab.dataset.paperTab);
        });
        tab.addEventListener('keydown', event => {
            const step = {ArrowRight: 1, ArrowLeft: -1}[event.key];
            if (!step) return;
            const next = tabs[(tabs.indexOf(tab) + step + tabs.length) % tabs.length];
            next.focus();
            next.click();
        });
    }
    document.addEventListener('click', event => {
        for (const box of root.querySelectorAll('.pe-menu[open]')) if (!box.contains(event.target) || event.target.closest('.pe-toolbar .pe-menu-list button')) box.open = false;
    });
    for (const button of root.querySelectorAll('[data-scope]')) button.addEventListener('click', () => {
        setScope(button.dataset.scope);
    });
    for (const button of root.querySelectorAll('[data-pane]')) button.addEventListener('click', () => showPane(button.dataset.pane, true));
    byId('paper-hide-keys').addEventListener('change', event => {
        hideKeys = event.target.checked;
        renderPreview();
    });
    byId('paper-full').addEventListener('click', () => setFull(!root.classList.contains('is-full')));
    byId('paper-full-exit').addEventListener('click', () => setFull(false));
    function setFull(on) {
        root.classList.toggle('is-full', on);
        document.documentElement.classList.toggle('pe-lock', on);
        byId('paper-full').setAttribute('aria-pressed', on);
        byId('paper-full-exit').hidden = !on;
        window.dispatchEvent(new Event('resize'));
    }
    byId('paper-math-insert').addEventListener('click', insertMath);
    byId('paper-drawing-run').addEventListener('click', showDrawing);
    byId('paper-drawing-insert').addEventListener('click', insertDrawing);
    byId('paper-math-source').addEventListener('input', event => byId('paper-math-host').querySelector('math-field')?.setValue(event.target.value, {silenceNotifications: true}));
    document.addEventListener('keydown', event => {
        if (byId('pe-panel-questions').hidden || document.querySelector('dialog[open]')) return;
        const key = event.key.toLowerCase();
        const command = event.ctrlKey || event.metaKey;
        if (command && key === 's') { event.preventDefault(); save('save'); return; }
        if (event.key === 'Escape' && root.classList.contains('is-full') && !event.target.closest('.ace_editor')) { setFull(false); return; }
        if (scope !== 'q') return;
        if (command && key === 'b') { event.preventDefault(); wrapText('**', '**', 'đậm'); }
        else if (command && key === 'i') { event.preventDefault(); wrapText('*', '*', 'nghiêng'); }
        else if (command && key === 'u') { event.preventDefault(); wrapText('<u>', '</u>', 'gạch chân'); }
        else if (command && key === 'm') { event.preventDefault(); openMath(); }
        else if (command && key === 'enter' && editing && !editing.questions) { event.preventDefault(); addAfter(editing); }
        else if (event.altKey && ['arrowup', 'arrowdown'].includes(key) && editing && !editing.questions) {
            event.preventDefault();
            const all = data.sections.flatMap(x => x.groups.flatMap(g => g.questions));
            const next = all[all.indexOf(editing) + (key === 'arrowdown' ? 1 : -1)];
            if (next) openQuestion(next);
        }
    });
    const compact = byId('paper-compact');
    try { compact.checked = localStorage.getItem('hncode-quiz-compact') !== '0'; } catch { compact.checked = true; }
    root.classList.toggle('is-compact', compact.checked);
    compact.addEventListener('change', () => {
        root.classList.toggle('is-compact', compact.checked);
        try { localStorage.setItem('hncode-quiz-compact', compact.checked ? '1' : '0'); } catch { /* optional preference */ }
    });
    byId('paper-only-current').addEventListener('change', event => {
        onlyCurrent = event.target.checked;
        renderPreview();
    });
    const split = byId('paper-split');
    const head = byId('paper-head');
    const fitSplit = () => {
        if (!split.offsetParent) return;
        const top = (parseFloat(getComputedStyle(head).top) || 0) + head.offsetHeight;
        root.style.setProperty('--pe-top', top + 'px');
        root.style.setProperty('--pe-height', Math.max(380, root.classList.contains('is-tex') && !root.classList.contains('is-full') ? window.innerHeight - split.getBoundingClientRect().top - window.scrollY - 6 : window.innerHeight - top - 10) + 'px');
    };
    window.addEventListener('resize', fitSplit, {passive: true});
    if (window.ResizeObserver) new ResizeObserver(fitSplit).observe(head);
    const divider = byId('paper-divider');
    function setWidth(value) {
        const width = Math.round(Math.min(75, Math.max(25, value)));
        split.style.setProperty('--pe-left', width + '%');
        divider.setAttribute('aria-valuenow', width);
        try { localStorage.setItem('hncode-quiz-split', width); } catch { /* optional */ }
    }
    try { const saved = Number(localStorage.getItem('hncode-quiz-split')); if (saved) setWidth(saved); } catch { /* optional */ }
    divider.addEventListener('pointerdown', event => { divider.setPointerCapture(event.pointerId); });
    divider.addEventListener('pointermove', event => {
        if (!divider.hasPointerCapture(event.pointerId)) return;
        const box = split.getBoundingClientRect();
        setWidth((event.clientX - box.left) / box.width * 100);
    });
    divider.addEventListener('keydown', event => {
        const step = {ArrowLeft: -3, ArrowRight: 3}[event.key];
        if (step) { event.preventDefault(); setWidth(Number(divider.getAttribute('aria-valuenow')) + step); }
    });
    for (const [key, frame] of Object.entries(frames)) {
        const option = element('option', frame[0] + ' · ' + frame[1] + ' phút · ' + frame.slice(2).map(f => f[0]).join(' + ') + ' câu');
        option.value = key;
        byId('paper-frame').append(option);
    }
    byId('paper-frame').value = data.frame || '';
    byId('paper-apply-frame').addEventListener('click', () => {
        const key = byId('paper-frame').value;
        if (!key) { delete data.frame; renderAgain(); byId('paper-frame-note').textContent = 'Đã bỏ khung đề.'; return; }
        const frame = frames[key];
        if (data.sections.some(s => s.groups.length) && !window.confirm('Đặt lại điểm từng câu theo khung ' + frame[0] + '?')) return;
        data.frame = key;
        data.minutes = frame[1];
        data.scale10 = byId('paper-scale').checked = true;
        frame.slice(2).forEach(([, points], i) => {
            if (!data.sections[i]) data.sections.push({id: nextId(data.sections, 'P'), title: frameTitles[i], groups: []});
            for (const group of data.sections[i].groups) for (const q of group.questions) q.points = points;
        });
        for (const field of document.querySelectorAll('[data-assignment-target] [name=time_limit]')) field.value = frame[1];
        renderAgain();
        byId('paper-frame-note').textContent = 'Đã áp dụng khung ' + frame[0] + '. Số câu còn thiếu hiện cạnh tên phần.';
    });
    byId('paper-split-ten').addEventListener('click', () => {
        const list = data.sections.flatMap(s => s.groups.flatMap(g => g.questions));
        if (!list.length || !window.confirm('Đặt lại điểm của ' + list.length + ' câu để tổng bằng 10?')) return;
        const base = Math.floor(1000 / list.length);
        const extra = 1000 - base * list.length;
        list.forEach((q, i) => { q.points = ((base + (i < extra ? 1 : 0)) / 100).toFixed(2); });
        renderAgain();
        message('Đã chia đều 10 điểm.');
    });
    byId('paper-scale').checked = data.scale10 === true;
    byId('paper-scale').addEventListener('change', () => { data.scale10 = byId('paper-scale').checked; mark(); });
    for (const id of ['paper-title', 'paper-description', 'paper-label-subject', 'paper-label-topic', 'paper-label-tags']) byId(id).addEventListener('input', mark);
    byId('paper-bank-save-form').addEventListener('submit', saveBankItem);
    for (const [id, mode] of [['paper-save-draft', 'save'], ['paper-save-retry', 'save'], ['paper-preview', 'preview']]) byId(id).addEventListener('click', () => save(mode));
    byId('paper-publish').addEventListener('click', () => {
        if (issues.length) { openIssue(issues[0]); return; }
        showTab('assignments');
        history.replaceState(null, '', '#paper-assignments');
        const more = byId('paper-assign-form');
        if (more.tagName === 'DETAILS') { more.open = true; more.scrollIntoView({block: 'center'}); }
        else window.scrollTo({top: 0, behavior: 'smooth'});
    });
    for (const btn of root.querySelectorAll('[data-close]')) btn.addEventListener('click', () => btn.closest('dialog').close());
    byId('paper-open-import').addEventListener('click', () => byId('paper-import-dialog').showModal());
    byId('paper-import-back').addEventListener('click', () => {
        byId('paper-import-preview').close();
        byId('paper-import-dialog').showModal();
    });
    byId('paper-import-form').addEventListener('submit', async event => {
        if(event.defaultPrevented) return;
        event.preventDefault();
        const form = event.currentTarget;
        const status = byId('paper-import-status');
        const submit = form.querySelector('[type=submit]');
        const fd = new FormData(form);
        if (!fd.get('key_only') && /\.pdf$/i.test(fd.get('source')?.name || '')) {
            byId('paper-read-intake').click();
            return;
        }
        if (fd.get('key_only')) fd.append('paper', JSON.stringify(data));
        submit.disabled = true;
        status.textContent = 'Đang đọc tệp…';
        try {
            const result = await api(root.dataset.import, fd);
            if (!fd.get('key_only')) { previewImport(result); return; }
            data.sections = result.paper.sections;
            if (scope !== 'q') { textPending = false; setScope('q'); }
            renderAgain();
            form.reset();
            byId('paper-import-dialog').close();
            status.textContent = '';
            showNotice(result.warnings);
        } catch (err) { status.textContent = err.message + ' Bấm “Rà từng câu trước” để sửa nội dung rồi nhập.'; }
        finally { submit.disabled = false; }
    });
    for(const id of ['paper-import-mode','paper-import-target']) byId(id).addEventListener('change',refreshImportPositions);
    for(const id of ['paper-import-after','paper-import-replace-confirm']) byId(id).addEventListener('change',updateImportPlan);
    byId('paper-import-apply').addEventListener('click',()=>{
        if(!pendingImport) return;
        const replacing=byId('paper-import-mode').value==='replace';
        if(replacing && !byId('paper-import-replace-confirm').checked) return;
        try {
            mergeImported(pendingImport.paper,{replace:replacing,target:byId('paper-import-target').value,after:byId('paper-import-after').value});
            if(scope!=='q') { textPending=false;setScope('q'); }
            renderAgain();showNotice(pendingImport.warnings || []);pendingImport=null;
            byId('paper-import-preview').close();
            byId('paper-import-form').reset();
        }catch(error){ byId('paper-import-plan').textContent=error.message; }
    });
    function newAtSelection(passage) {
        const section=data.sections.find(s=>s.groups.some(g=>g.questions.includes(selected))) || ensureSection();
        const q=newQuestion(section),group=newGroup(section,[q]);
        if(scope!=='q') setScope('q');
        mark();renderPreview();
        if(passage) openGroup(group);else openQuestion(q);
    }
    byId('paper-add-one').addEventListener('click',()=>newAtSelection(false));
    byId('paper-add-passage').addEventListener('click',()=>newAtSelection(true));
    const sourceFiles=byId('paper-import-source-file');
    function viewImportedSource(){
        const [index,name]=JSON.parse(sourceFiles.value || '[0,""]');
        byId('paper-import-source-text').value=data._import_sources?.[index]?.files?.[name] || '';
    }
    byId('paper-import-source-open').addEventListener('click',()=>{
        sourceFiles.replaceChildren();
        for(const [index,source] of (data._import_sources || []).entries()) for(const name of Object.keys(source.files)) {
            const opt=element('option','Nguồn '+(index+1)+' · '+name);opt.value=JSON.stringify([index,name]);sourceFiles.append(opt);
        }
        if(!sourceFiles.options.length){ message('Chưa có nguồn LaTeX nhập kèm. Nguồn chính mở trong Công cụ → Nguồn LaTeX.');return; }
        viewImportedSource();byId('paper-import-sources').showModal();
    });
    sourceFiles.addEventListener('change',viewImportedSource);
    byId('paper-import-source-download').addEventListener('click',()=>{
        if(!sourceFiles.value) return;
        const [,name]=JSON.parse(sourceFiles.value);
        const url=URL.createObjectURL(new Blob([byId('paper-import-source-text').value],{type:'text/plain;charset=utf-8'}));
        const link=element('a');link.href=url;link.download=name.split('/').at(-1);link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
    });
    byId('paper-open-bank').addEventListener('click', () => {
        const select = byId('paper-bank-section');
        select.replaceChildren();
        data.sections.forEach((s, i) => {
            const opt = element('option', s.title);
            opt.value = i;
            select.append(opt);
        });
        byId('paper-bank-dialog').showModal();
        fetchBank();
    });
    byId('paper-bank-search').addEventListener('submit', event => { event.preventDefault(); fetchBank(); });
    window.addEventListener('beforeunload', event => {
        if (dirty || autoBusy || textPending) {
            event.preventDefault();
            event.returnValue = '';
        }
    });
    function showPreview(html) {
        byId('paper-preview-frame').srcdoc = html;
        if (!byId('paper-preview-dialog').open) byId('paper-preview-dialog').showModal();
    }


    const deliveryConfigs = JSON.parse(byId('paper-deliveries').textContent);
    const assignmentForms = [...document.querySelectorAll('[data-assignment-target]')];
    const assignmentDefaults = new Map();
    for (const form of assignmentForms) {
        const fields = ['time_limit', 'points', 'max_attempts', 'hide_results', 'review_what', 'review_when', 'review_at', 'open_at', 'close_at'];
        assignmentDefaults.set(form, Object.fromEntries(fields.map(name => {
            const field = form.elements.namedItem(name);
            return [name, field?.type === 'checkbox' ? field.checked : field?.value];
        })));
        const note = element('p', '', 'quiz-assignment-note');
        note.setAttribute('role', 'status');
        form.append(note);
        const source = form.querySelector('[name=lesson],[name=contest]');
        const sourceError = source ? element('p', '', 'paper-field-error') : null;
        if (sourceError) {
            sourceError.setAttribute('role', 'alert');
            source.closest('label')?.append(sourceError);
        }
        const setSourceError = msg => {
            if (!sourceError) return;
            sourceError.textContent = msg || '';
            source.parentElement?.querySelector('.select2-container')?.classList.toggle('is-invalid', Boolean(msg));
        };
        let filled = false;
        // Once the teacher edits a field, the form is theirs and is not reset.
        for (const type of ['input', 'change']) form.addEventListener(type, event => { if (fields.includes(event.target.name)) filled = false; });
        const severalNote = (used, locked) => [
            used > locked ? (used - locked) + ' bài học đã được giao đề này và sẽ nhận cấu hình ở đây.' : '',
            locked ? locked + ' bài học đã có người làm nên giữ cấu hình cũ.' : '',
        ].filter(Boolean).join(' ');
        const refresh = () => {
            const chosen = source ? [...source.selectedOptions].map(option => option.value).filter(Boolean) : [];
            source?.setCustomValidity(chosen.length ? '' : source.name === 'lesson' ? 'Chọn ít nhất một bài học.' : 'Chọn kỳ thi.');
            if (chosen.length) setSourceError('');
            const used = deliveryConfigs.filter(row =>
                row.target === form.dataset.assignmentTarget &&
                (!source || chosen.includes(String(row.source)))
            );
            const several = chosen.length > 1;
            // Several places share one form, so only a single one fills it in.
            const config = several ? null : used[0];
            const locked = used.filter(row => row.locked).length;
            if (several) {
                form.querySelector('[type=submit]').disabled = locked === chosen.length;
                note.textContent = severalNote(used.length, locked);
                return;
            }
            // Keep what the teacher has typed; undo only a configuration filled in here.
            const values = config || (filled ? assignmentDefaults.get(form) : {});
            filled = Boolean(config);
            for (const name of fields) {
                const field = form.elements.namedItem(name);
                // An empty review level follows the version and has no choice here.
                if (!field || values[name] === null || values[name] === undefined || (name === 'review_what' && !values[name])) continue;
                if (field.type === 'checkbox') field.checked = Boolean(values[name]);
                else field.value = values[name];
            }
            form.querySelector('[data-review-rules]')?.refresh?.();
            // Folded settings stay folded only while they hold the usual values.
            const usual = assignmentDefaults.get(form);
            const extra = form.querySelector('.pe-rules');
            if (config && extra.querySelector('[name]') && fields.some(name => {
                const field = form.elements.namedItem(name);
                return field && extra.contains(field) && (field.type === 'checkbox' ? field.checked : field.value) !== usual[name];
            })) extra.open = true;
            form.querySelector('[type=submit]').disabled = Boolean(config?.locked);
            note.textContent = config?.locked
                ? 'Nơi này đã có người làm hoặc kỳ thi đã bắt đầu. Bấm Sửa trong bảng Đã giao để đổi giờ, lượt và mức xem lại.'
                : config ? 'Đang sửa cấu hình lần giao đã chọn. Bản mới được chốt khi lưu và giao.' : '';
        };
        if (source?.dataset.sourceSearch && window.jQuery?.fn.select2) {
            form.noValidate = true;
            window.jQuery(source).select2({
                width:'100%', placeholder:'Tìm nơi giao',
                ajax:{
                    url:source.dataset.sourceSearch, delay:250,
                    data:params=>({term:params.term || '', page:params.page || 1}),
                    processResults:data=>({results:data.results, pagination:{more:data.more}}),
                },
            }).on('change', refresh);
        } else {
            source?.addEventListener('change', refresh);
        }
        form.checkSource = () => {
            if (!source) return true;
            const chosen = [...source.selectedOptions].map(option => option.value).filter(Boolean);
            if (chosen.length) { setSourceError(''); return true; }
            setSourceError(source.name === 'lesson' ? 'Chọn ít nhất một bài học.' : 'Chọn kỳ thi.');
            const box = source.parentElement?.querySelector('.select2-container');
            box?.scrollIntoView({block:'center', behavior:'smooth'});
            (box?.querySelector('.select2-search__field, .select2-selection') || source).focus({preventScroll:true});
            return false;
        };
        form.refreshDelivery = refresh;
        refresh();
    }
    function chooseTarget(name) {
        for (const form of assignmentForms) form.hidden = form.dataset.assignmentTarget !== name;
        for (const button of document.querySelectorAll('[data-choose-target]')) button.setAttribute('aria-pressed', button.dataset.chooseTarget === name);
    }
    for (const button of document.querySelectorAll('[data-choose-target]')) button.addEventListener('click', () => chooseTarget(button.dataset.chooseTarget));
    for (const form of document.querySelectorAll('#paper-assignments form[data-assignment-target]')) {
        form.addEventListener('submit', async event => {
            event.preventDefault();
            if (form.checkSource && !form.checkSource()) return;
            // A browser cannot point at a field inside a folded block.
            if (form.querySelector('.pe-rules :invalid')) form.querySelector('.pe-rules').open = true;
            if (!form.reportValidity()) return;
            byId('paper-assignment-status').textContent = 'Đang lưu và kiểm tra đề…';
            const ready = await save('prepare');
            if (!ready) {
                byId('paper-assignment-status').textContent = 'Chưa giao được: ' + status.textContent;
                return;
            }
            form.action = form.action.split('#')[0] + '#paper-assignments';
            HTMLFormElement.prototype.submit.call(form);
        });
    }

    function openSource(location) {
        if (!data._source) return;
        showTab('questions');
        setScope('l', location);
    }

    function showLatexChoice() {
        root.querySelector('[data-scope=l]').hidden = !data._source;
        byId('paper-start-latex').hidden = Boolean(data._source);
    }

    const latex = window.quizLatex({
        root, data, element, action, api, message, mark, byId,
        scope: () => scope,
        selected: () => selected,
        follow: q => { if (place(q)) select(q); },
        settle: settleDrawings,
        merged: (before, restore, quiet) => {
            if (quiet) {
                const previous = before.flatMap(s => s.groups.flatMap(g => g.questions));
                const location = selected?.source;
                const all = data.sections.flatMap(s => s.groups.flatMap(g => g.questions));
                selected = all.find(q => q === selected || (location && q.source?.file === location.file && q.id === selected?.id)) || all[previous.indexOf(selected)] || null;
                editing = null;
                mark();
                renderPreview();
                return;
            }
            undo = () => { data.sections = before; restore(); };
            selected = null;
            editing = null;
            mark();
            clearTimeout(previewTimer);
            renderPreview();
            byId('paper-undo').hidden = false;
            byId('paper-undo-text').textContent = 'Đã cập nhật câu hỏi từ nguồn.';
        },
    });
    review = window.quizReview({
        root, data, element, action, api, mark, message, paint, paintAll, place, ordinal, answerLine, offerUndo,
        issueOf: questionIssue,
        autoStart: async () => {
            if (textPending) throw new Error('Nhận hoặc bỏ văn bản đang sửa trước khi chạy AI.');
            if ((dirty || busy) && !await save('save')) throw new Error('Chưa lưu được bản nháp.');
            clearTimeout(autosave);
            autoBusy = true;
            root.classList.add('is-ai-running');
            return crypto.randomUUID();
        },
        autoQuestion: async (q, run, force = false) => {
            const spot = place(q);
            if (!spot) throw new Error('Câu đã thay đổi vị trí. Tải lại đề.');
            const result = await api(root.dataset.save, {action: 'ai', task: 'auto', ref: spot.section.id + '/' + q.id, revision, run, force});
            for (const field of Object.keys(q)) delete q[field];
            Object.assign(q, result.question);
            revision = Math.max(revision, result.revision);
            if (!result.skipped) delete data._ai_review;
            generation++;
            updateTotals(); refreshOutline(); renderPreview();
            if (result.result?.error) throw Object.assign(new Error(result.result.reasoning), {question: true});
            return result;
        },
        autoFinish: () => { autoBusy = false; root.classList.remove('is-ai-running'); },
        confirmWhole: async () => {
            if ((dirty || busy) && !await save('save')) throw new Error('Chưa lưu được bản nháp.');
            const result = await api(root.dataset.save, {action: 'ai_finalize', revision});
            Object.assign(data, result.paper);
            revision = result.revision;
            selected = data.sections.flatMap(s => s.groups.flatMap(g => g.questions))[0] || null;
            updateTotals(); render();
            message('Đã xác nhận xem lại toàn đề. Bản nháp chưa được giao.');
        },
        viewWhole: () => { setScope('q'); hideKeys = false; showPane('view', true); renderPreview(); },
        open: q => { openSolutions.add(q); openQuestion(q); },
        edit: q => { selected = q; setScope('q'); openQuestion(q); },
        show: () => { if (scope === 'r') { review.render(byId('paper-pane'), selected); refreshOutline(); } },
    });
    function openAI(question = null, start = false) {
        if (textPending) { message('Nhận phần văn bản đang sửa trước khi nhờ AI rà soát.', true); return; }
        if (data._intake) return intake.start();
        showTab('questions');
        if (question) selected = question;
        setScope('r');
        if (byId('paper-split').dataset.show === 'view') showPane('edit', true);
        if (start) return review.start();
        if (question) return review.start(question);
    }
    byId('paper-ai-review')?.addEventListener('click', () => openAI());
    root.addEventListener('click', event => {
        if (!autoBusy || event.target.closest('.pr-batch-stop')) return;
        event.preventDefault(); event.stopImmediatePropagation();
    }, true);
    root.addEventListener('keydown', event => {
        if (autoBusy && !event.target.closest('.pr-batch-stop')) { event.preventDefault(); event.stopImmediatePropagation(); }
    }, true);
    intake = window.quizIntake({
        saveDraft: () => save('save'),
        checkAnswers: () => openAI(null, true),
        root, data, element, action, api, mark, byId, paint, paintAll,
        take: result => {
            mergeImported(result.paper);
            if (scope !== 'q') { textPending = false; setScope('q'); }
            selected = editing = data.sections.flatMap(s => s.groups.flatMap(g => g.questions))[0] || null;
            renderAgain();
            showNotice(result.warnings);
        },
    });
    byId('paper-read-intake').addEventListener('click', async event => {
        const button = event.currentTarget;
        const form = byId('paper-import-form');
        const fd = new FormData(form);
        fd.delete('key_only');
        fd.set('intake', '1');
        button.disabled = true;
        byId('paper-import-status').textContent = 'Đang đọc tệp…';
        try {
            if (data._intake && !window.confirm('Thay văn bản đang rà bằng nội dung mới?')) return;
            const result = await api(root.dataset.import, fd);
            form.reset();
            byId('paper-import-dialog').close();
            intake.start(result);
        } catch (err) { byId('paper-import-status').textContent = err.message; return; } finally { button.disabled = false; }
        byId('paper-import-status').textContent = '';
    });
    window.quizPrint({
        root, data, element, action, api, mark, byId,
        settle: async () => {
            clearTimeout(textTimer);
            return !textPending || await applyText();
        },
        open: at => {
            const [si, gi, qi] = at.split('.').map(Number);
            const q = data.sections[si]?.groups[gi]?.questions[qi];
            if (q) { setScope('q'); showTab('questions'); openQuestion(q); }
        },
        label: at => {
            let n = 0;
            for (const [i, s] of data.sections.entries()) for (const [j, g] of s.groups.entries()) for (const k of g.questions.keys()) {
                n += 1;
                if ([i, j, k].join('.') === at) return 'Câu ' + n;
            }
            return gettext('Đề');
        },
    });
    byId('paper-start-latex').addEventListener('click', event => {
        event.target.closest('details').open = false;
        latex.start();
        showLatexChoice();
        setScope('l');
    });
    showLatexChoice();
    if (desk) {
        byId('paper-desk-save').addEventListener('click', () => storeDesk());
        byId('paper-desk-next')?.addEventListener('click', () => storeDesk(true));
        byId('paper-desk-passage').addEventListener('click', () => {
            const group = data.sections[0].groups[0];
            if (editing?.questions) openQuestion(group.questions[0]);
            else { openGroup(group); byId('paper-pane').querySelector('textarea')?.focus({preventScroll: true}); }
        });
        byId('paper-desk-more').addEventListener('click', () => {
            const group = data.sections[0].groups[0];
            const q = newQuestion(data.sections[0], group.questions.at(-1)?.kind);
            group.questions.push(q);
            mark();
            renderPreview();
            openQuestion(q);
        });
        byId('paper-desk-remove')?.addEventListener('submit', () => { dirty = false; });
        byId('paper-desk-info').open = !window.matchMedia('(max-width:900px)').matches;
        if (!data.sections[0]?.groups.length) blankDesk();
        else if (byId('paper-title').value === deskName()) givenName = deskName();
    }
    const openFromHash = () => {
        if (desk) { showTab('questions'); return; }
        const opened = window.location.hash.replace('#paper-', '');
        showTab(['settings', 'assignments'].includes(opened) ? opened : 'questions');
        // The hash names an element too; keep the paper's own bar in view.
        if (opened) window.scrollTo(0, 0);
    };
    window.addEventListener('hashchange', openFromHash);
    openFromHash();
    byId('paper-draw-run').addEventListener('click', () => draw(pendingDrawings()));
    showPane(window.matchMedia('(max-width:900px)').matches ? 'edit' : 'both', true);
    const target = new URLSearchParams(window.location.search).get('question');
    if (target && /^\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(target)) {
        const [si, gi, qi] = target.split('.').map(Number);
        const section = data.sections[si];
        const group = section?.groups[gi];
        const question = group?.questions[qi];
        if (question) {
            showTab('questions');
            render();
            openQuestion(question);
            paintAll().then(() => reveal(cards.get(question)));
            return;
        }
    }
    selected = editing = data.sections.flatMap(s => s.groups.flatMap(g => g.questions))[0] || null;
    render();
    if (new URLSearchParams(window.location.search).get('review') === '1') setScope('r');
    // A fresh import draws once by itself; later runs are the teacher's choice.
    if (root.dataset.draw && revision === 0 && pendingDrawings().length) draw(pendingDrawings());
})();
