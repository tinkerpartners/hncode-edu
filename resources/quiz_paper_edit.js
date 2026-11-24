(() => {
    'use strict';
    const root = document.getElementById('paper-builder');
    if (!root) return;

    const byId = id => document.getElementById(id);
    const data = JSON.parse(byId('paper-data').textContent);
    const types = JSON.parse(byId('paper-kinds').textContent);
    const csrf = byId('paper-csrf').querySelector('[name=csrfmiddlewaretoken]').value;
    const status = byId('paper-status');
    let revision = Number(root.dataset.revision);
    let dirty = false;
    let generation = 0;
    let busy = false;
    let editing = null;
    let editingSection = null;
    let onlyIssues = false;
    let autosave = 0;
    let saveBlocked = false;
    let undo = null;
    const rendered = new Map();
    const bankOrigins = new WeakMap();
    const questionForms = new WeakMap();
    let choiceGroup = 0;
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
        byId('paper-totals').textContent = data.sections.length + ' phần · ' + count + ' câu · ' + (total / 100).toLocaleString('vi-VN', {minimumFractionDigits: 2, maximumFractionDigits: 2}) + ' điểm';
        byId('paper-builder-check').hidden = !issues.length && !onlyIssues;
        byId('paper-open-issue').textContent = onlyIssues ? 'Hiện tất cả câu' : 'Cần rà: ' + issues.length + ' câu';
        byId('paper-open-issue').setAttribute('aria-pressed', onlyIssues);
        refreshOutline();
    }

    function questionIssue(q) {
        if (q.import_issues?.length) return 'cần rà nội dung chuyển đổi';
        if (!String(q.body || '').trim()) return 'chưa có nội dung';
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

    function openQuestion(q) {
        editing = q;
        editingSection = null;
        render();
        const card = questionForms.get(q);
        if (!card) return;
        card.scrollIntoView({block: 'start'});
        card.querySelector('textarea')?.focus({preventScroll: true});
    }

    function mark() {
        dirty = true;
        generation += 1;
        updateTotals();
        clearTimeout(autosave);
        if (saveBlocked) return;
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
        return {id: String(number), kind, points: index.at(-1)?.points || '1', body: '', key: undefined, options: initialOptions(kind)};
    }

    function initialOptions(kind) {
        const ids = ['MC', 'MA', 'TG'].includes(kind) ? ['a', 'b', 'c', 'd'] : [];
        return ids.map(id => ({id, text: ''}));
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

    function mediaInput(label, object, key, rows) {
        const wrapper = element('div', null, 'paper-form');
        const field = input(label, object[key], val => { object[key] = val; }, {rows});
        const upload = element('input');
        upload.type = 'file';
        upload.accept = 'image/png,image/jpeg,image/webp,image/gif';
        upload.hidden = true;
        upload.addEventListener('change', async () => {
            if (!upload.files[0]) return;
            const fd = new FormData();
            fd.append('image', upload.files[0]);
            try {
                const result = await api(root.dataset.import, fd);
                object[key] = (object[key] || '') + '\n\n' + result.image + '\n';
                field.querySelector('textarea').value = object[key];
                mark();
                message('Đã chèn ảnh riêng tư vào đề.');
            } catch (err) {
                message(err.message, true);
            } finally {
                upload.value = '';
            }
        });
        wrapper.append(field, action('Chèn ảnh', () => upload.click(), 'paper-quiet'), upload);
        return wrapper;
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

    function editOptions(q, field) {
        const target = field === 'targets';
        const entries = q[field] ||= [];
        const holder = element('fieldset', null, 'paper-choice-editor');
        const sorted = q.kind === 'OR' && Array.isArray(q.key) && q.key.length === entries.length &&
            new Set(q.key).size === entries.length && q.key.every(id => entries.some(opt => opt.id === id));
        if (sorted) entries.sort((left, right) => q.key.indexOf(left.id) - q.key.indexOf(right.id));
        const choiceName = 'paper-answer-' + ++choiceGroup;
        const storeOrder = () => { q.key = entries.map(opt => opt.id); };
        holder.append(element('legend', target ? 'Mục ghép bên phải' : q.kind === 'OR' ? 'Thứ tự đúng từ trên xuống' : q.kind === 'TG' ? 'Các mệnh đề' : q.kind === 'MT' ? 'Mục ghép bên trái' : 'Các phương án'));
        entries.forEach((item, index) => {
            const label = String.fromCharCode(65 + index);
            const row = element('div', null, 'paper-choice-row');
            const answerField = input(label, item.text, value => { item.text = value; }, {rows: 1, maxLength: 4000});
            answerField.classList.add('pe-choice-text');
            row.append(answerField);
            if (!target && ['MC', 'MA'].includes(q.kind)) {
                const choose = element('label', 'Đúng', 'paper-check');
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
                choose.prepend(box);
                row.append(choose);
            }
            if (!target && q.kind === 'TG') {
                row.append(answerSelect('Đáp án ' + label, q.key?.[item.id]?.toString(), [['true', 'Đúng'], ['false', 'Sai']], value => {
                    q.key ||= {};
                    if (value) q.key[item.id] = value === 'true'; else delete q.key[item.id];
                }));
            }
            if (!target && q.kind === 'MT') {
                row.append(answerSelect('Ghép với', q.key?.[item.id], (q.targets || []).map((opt, i) => [opt.id, 'Đích ' + String.fromCharCode(65 + i)]), value => {
                    q.key ||= {};
                    if (value) q.key[item.id] = value; else delete q.key[item.id];
                }));
            }
            if (q.kind === 'OR') row.append(orderActions(entries, item, label, storeOrder));
            const drop = action('×', () => {
                entries.splice(index, 1);
                if (Array.isArray(q.key)) q.key = q.key.filter(id => id !== item.id);
                else if (q.key && target) q.key = Object.fromEntries(Object.entries(q.key).filter(([, id]) => id !== item.id));
                else if (q.key && typeof q.key === 'object') delete q.key[item.id];
                renderAgain();
            }, 'paper-quiet paper-danger');
            drop.setAttribute('aria-label', 'Xóa mục ' + label);
            row.append(drop);
            holder.append(row);
        });
        if (entries.length < (q.kind === 'TG' ? 4 : 24)) holder.append(action(target ? 'Thêm mục ghép' : 'Thêm lựa chọn', () => {
            const letters = [...'abcdefghijklmnopqrstuvwxyz'].find(id => !entries.some(opt => opt.id === id));
            entries.push({id: letters, text: ''});
            renderAgain();
        }));
        if (q.kind === 'OR' && entries.length && !sorted) holder.append(action('Dùng thứ tự này làm đáp án', () => {
            storeOrder();
            renderAgain();
        }));
        return holder;
    }

    function editBlanks(q, body) {
        const holder = element('fieldset', null, 'paper-choice-editor');
        holder.append(element('legend', 'Đáp án theo từng ô trống'));
        const ids = [...(q.body || '').matchAll(/\[\[([0-9]{1,2})\]\]/g)].map(match => Number(match[1]));
        const count = Math.min(20, Math.max(1, q.key?.length || 0, ...ids));
        for (let i = 0; i < count; i++) {
            holder.append(input('Ô ' + (i + 1), q.key?.[i]?.join(' / '), value => {
                q.key ||= [];
                for (let j = q.key.length; j < count; j++) q.key.push([]);
                q.key[i] = value.split(/\s+\/\s+/).map(v => v.trim()).filter(Boolean);
            }, {placeholder:'Cách viết tương đương, ví dụ Hà Nội / Hanoi'}));
        }
        if (count < 20 || !ids.length) holder.append(action('Chèn ô vào nội dung', () => {
            const field = body.querySelector('textarea');
            const existing = [...field.value.matchAll(/\[\[([0-9]{1,2})\]\]/g)].map(match => Number(match[1]));
            const id = Math.max(0, ...existing) + 1;
            if (id > 20) return;
            field.setRangeText('[[' + id + ']]', field.selectionStart, field.selectionEnd, 'end');
            q.body = field.value;
            if (q.key || id > 1) {
                q.key ||= [];
                while (q.key.length < id) q.key.push([]);
            }
            renderAgain();
        }));
        return holder;
    }

    function menu(label, entries) {
        const box = element('details', null, 'pe-menu');
        const summary = element('summary', '⋯');
        summary.setAttribute('aria-label', label);
        const list = element('div', null, 'pe-menu-list');
        for (const [caption, handler, options = {}] of entries) {
            const item = action(caption, () => { box.open = false; handler(); }, 'paper-quiet' + (options.danger ? ' paper-danger' : ''));
            item.disabled = Boolean(options.disabled);
            list.append(item);
        }
        box.append(summary, list);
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

    function paint(node, value) {
        node.classList.add('md-typeset', 'pe-rich');
        if (rendered.has(value)) {
            node.innerHTML = rendered.get(value);
            if (window.katex && window.renderKatex) window.renderKatex(node);
        } else {
            node.textContent = value;
            node.peSource = value;
        }
        return node;
    }

    async function paintAll() {
        const nodes = [...byId('paper-sections').querySelectorAll('.pe-rich')].filter(n => n.peSource);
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
            paint(node, value);
        }
    }
    window.addEventListener('load', () => {
        for (const node of byId('paper-sections').querySelectorAll('.pe-rich')) if (!node.peSource && window.renderKatex && !node.querySelector('.katex')) window.renderKatex(node);
    });

    function answerLine(q) {
        if (q.kind === 'TF') return q.key?.[0] === 'true' ? 'Đúng' : q.key?.[0] === 'false' ? 'Sai' : '';
        return keyText(q);
    }

    function questionCard(section, group, q, number) {
        const card = element('article', null, 'pe-card');
        card.tabIndex = -1;
        questionForms.set(q, card);
        const issue = questionIssue(q);
        card.classList.toggle('has-issue', Boolean(issue));
        const head = element('header');
        const [items, item] = lane(section, group, q);
        const at = items.indexOf(item);
        const meta = element('span', types[q.kind] + ' · ' + String(q.points).replace('.', ',') + ' điểm', 'pe-meta');
        head.append(element('strong', 'Câu ' + number), meta);
        if (issue) head.append(element('span', issue, 'pe-issue'));
        const tools = element('div', null, 'pe-tools');
        const edit = action('Sửa', () => openQuestion(q));
        edit.setAttribute('aria-label', 'Sửa câu ' + number);
        tools.append(edit, menu('Thao tác khác với câu ' + number, [
            ['Đưa lên', () => move(items, item, -1), {disabled: at <= 0}],
            ['Đưa xuống', () => move(items, item, 1), {disabled: at >= items.length - 1}],
            ['Nhân bản', () => {
                const copy = structuredClone(q);
                copy.id = newQuestion(section).id;
                if (group.questions.length === 1 && !group.prompt) {
                    section.groups.splice(section.groups.indexOf(group) + 1, 0, {id: nextId(section.groups, 'g'), title: '', prompt: '', questions: [copy]});
                } else group.questions.splice(group.questions.indexOf(q) + 1, 0, copy);
                renderAgain();
            }],
            ['Lưu vào ngân hàng', () => storeGroup(group)],
            ['Xóa câu', () => removeQuestion(section, group, q), {danger: true}],
        ]));
        head.append(tools);
        card.append(head, paint(element('div'), q.body || 'Chưa có nội dung'));
        if (q.options?.length && q.kind !== 'TF') {
            const list = element('ol', null, 'pe-options');
            q.options.forEach((option, index) => {
                const row = element('li');
                const right = ['MC', 'MA'].includes(q.kind) && Array.isArray(q.key) && q.key.includes(option.id);
                row.classList.toggle('is-key', right);
                row.append(element('b', String.fromCharCode(65 + index)), paint(element('div'), option.text || '…'));
                if (right) row.append(element('span', '✓ Đáp án', 'pe-key'));
                if (q.kind === 'TG' && typeof q.key?.[option.id] === 'boolean') row.append(element('span', q.key[option.id] ? 'Đúng' : 'Sai', 'pe-key'));
                if (q.kind === 'MT' && q.key?.[option.id]) {
                    row.append(element('span', '→ ' + ((q.targets || []).find(t => t.id === q.key[option.id])?.text || '?'), 'pe-key'));
                }
                list.append(row);
            });
            card.append(list);
        } else if (q.kind !== 'ES') {
            card.append(element('p', 'Đáp án: ' + (answerLine(q) || 'chưa có'), 'pe-answer'));
        }
        if (q.explanation?.trim()) card.append(element('p', 'Có lời giải', 'pe-answer'));
        card.addEventListener('dblclick', event => {
            if (!event.target.closest('button,summary,a')) openQuestion(q);
        });
        return card;
    }

    function questionFields(group, q, number) {
        const card = element('article', null, 'pe-card pe-editing paper-form');
        card.tabIndex = -1;
        questionForms.set(q, card);
        const heading = element('header', null, 'paper-heading');
        heading.append(element('strong', 'Câu ' + number), action('Xong', () => { editing = null; render(); questionForms.get(q)?.focus({preventScroll: true}); }, 'paper-primary'));
        const grid = element('div', null, 'pe-basics');
        const kind = element('label', 'Dạng câu');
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
            q.targets = [];
            renderAgain();
        });
        kind.append(select);
        grid.append(kind, input('Điểm', q.points, v => { q.points = v; }));
        const body = mediaInput('Nội dung', q, 'body', 3);
        const live = element('div', null, 'pe-live md-typeset');
        live.hidden = true;
        let timer;
        const refresh = async () => {
            const value = q.body || '';
            live.hidden = !/[$!\\*|]/.test(value);
            if (live.hidden) return;
            try {
                const result = await api(root.dataset.save, {action: 'render', texts: [value]});
                if (q.body !== value) return;
                live.innerHTML = result.html[0];
                if (window.katex && window.renderKatex) window.renderKatex(live);
            } catch { /* the next keystroke retries */ }
        };
        body.querySelector('textarea').addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(refresh, 600); });
        refresh();
        card.append(heading, grid, body, live);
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
        if (q.kind === 'TF') card.append(answerSelect('Đáp án', q.key?.[0], [['true', 'Đúng'], ['false', 'Sai']], v => { q.key = v ? [v] : []; }));
        if (['SA', 'NU'].includes(q.kind)) card.append(input(q.kind === 'NU' ? 'Đáp số' : 'Đáp án (nhiều cách viết cách nhau bằng " / ")', keyText(q), v => { q.key = parseKey(q, v); }, {placeholder: hints[q.kind]}));
        if (q.kind === 'FB') card.append(editBlanks(q, body));
        card.append(input('Lời giải (hiện sau khi công bố)', q.explanation, v => { q.explanation = v; }, {rows: 2}));
        const more = element('details', null, 'pe-more');
        more.append(element('summary', 'Tùy chọn khác'));
        const extra = element('div', null, 'paper-form paper-expand');
        if (q.kind === 'NU') {
            const policy = element('div', null, 'paper-form-grid');
            policy.append(input('Sai số cho phép', q.tolerance || '0', v => { q.tolerance = v; }),
                input('Số chữ số thập phân phải ghi', q.decimals, v => { q.decimals = v.trim() ? Number(v) : null; }));
            extra.append(policy);
        }
        if (q.kind === 'TG') extra.append(input('Chấm theo thang đúng/sai THPT (10% · 25% · 50% · 100%)', q.ladder !== false, v => { q.ladder = v; }, {type: 'checkbox'}));
        if (q.kind === 'FB') extra.append(input('Tính điểm từng ô đúng', q.partial !== false, v => { q.partial = v; }, {type: 'checkbox'}));
        if (q.kind === 'FB' || q.kind === 'SA') extra.append(input('Phân biệt chữ hoa và chữ thường', q.case_sensitive, v => { q.case_sensitive = v; }, {type: 'checkbox'}));
        if (['MC', 'MA', 'MT'].includes(q.kind)) extra.append(input('Giữ thứ tự phương án khi tráo', q.fixed, v => { q.fixed = v; }, {type: 'checkbox'}));
        const metadata = element('div', null, 'paper-form-grid');
        metadata.append(input('Mã câu', q.id, v => { q.id = v.trim(); }));
        for (const [key, label, max] of [['subject', 'Lĩnh vực', 100], ['topic', 'Kiến thức', 100], ['tags', 'Thẻ', 255]]) {
            metadata.append(input(label, q[key], v => { q[key] = v; }, {maxLength: max}));
        }
        extra.append(metadata);
        if (q.source && data._source) extra.append(action('Mở nguồn: ' + q.source.file + ' · dòng ' + q.source.line, () => openSource(q.source), 'paper-quiet'));
        more.append(extra);
        card.append(more);
        return card;
    }

    function passageBlock(section, group) {
        const box = element('div', null, 'pe-passage');
        const head = element('header');
        head.append(element('strong', group.title || 'Ngữ liệu chung'), element('span', group.questions.length + ' câu', 'pe-meta'));
        const tools = element('div', null, 'pe-tools');
        const at = section.groups.indexOf(group);
        tools.append(editing === group
            ? action('Xong', () => { editing = null; render(); }, 'paper-primary')
            : action('Sửa ngữ liệu', () => { editing = group; render(); }));
        tools.append(menu('Thao tác khác với ngữ liệu', [
            ['Thêm câu vào ngữ liệu', () => { const q = newQuestion(section); group.questions.push(q); mark(); openQuestion(q); }],
            ['Đưa lên', () => move(section.groups, group, -1), {disabled: at <= 0}],
            ['Đưa xuống', () => move(section.groups, group, 1), {disabled: at >= section.groups.length - 1}],
            ['Lưu cả cụm vào ngân hàng', () => storeGroup(group)],
            ['Xóa cả cụm', () => removeFrom(section, 'groups', group, 'Đã xóa cụm câu.'), {danger: true}],
        ]));
        head.append(tools);
        box.append(head);
        if (editing === group) {
            box.append(input('Tên (tùy chọn)', group.title, v => { group.title = v; }), mediaInput('Nội dung ngữ liệu', group, 'prompt', 6),
                input('Giữ vị trí khi tráo câu', group.fixed, v => { group.fixed = v; }, {type: 'checkbox'}));
        } else if (group.prompt) box.append(paint(element('div'), group.prompt));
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
        }));
        const choices = element('div', null, 'paper-inline');
        choices.append(input('Tráo thứ tự câu', section.shuffle, v => { section.shuffle = v; }, {type: 'checkbox'}),
            input('Tráo phương án', section.shuffle_choices, v => { section.shuffle_choices = v; }, {type: 'checkbox'}));
        box.append(grid, input('Hướng dẫn của phần', section.instructions, v => { section.instructions = v; }, {rows: 2}), each, choices,
            action('Xong', () => { editingSection = null; render(); }, 'paper-primary'));
        return box;
    }

    function refreshOutline() {
        const outline = byId('paper-outline');
        if (!outline) return;
        outline.replaceChildren();
        let number = 0;
        for (const section of data.sections) {
            const block = element('div');
            block.append(element('strong', section.title || 'Phần'));
            const row = element('div', null, 'pe-numbers');
            for (const group of section.groups) for (const q of group.questions) {
                number++;
                const jump = action(String(number), () => {
                    if (onlyIssues) { onlyIssues = false; render(); }
                    const card = questionForms.get(q);
                    card?.scrollIntoView({block: 'center', behavior: 'smooth'});
                    card?.focus({preventScroll: true});
                });
                const issue = questionIssue(q);
                jump.classList.toggle('has-issue', Boolean(issue));
                jump.setAttribute('aria-label', 'Tới câu ' + number + (issue ? ', ' + issue : ''));
                row.append(jump);
            }
            block.append(row);
            outline.append(block);
        }
    }

    function showTab(name) {
        for (const tab of root.ownerDocument.querySelectorAll('[data-paper-tab]')) {
            tab.setAttribute('aria-selected', tab.dataset.paperTab === name);
            tab.tabIndex = tab.dataset.paperTab === name ? 0 : -1;
        }
        for (const panel of document.querySelectorAll('[data-paper-panel]')) panel.hidden = panel.dataset.paperPanel !== name;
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

    function render() {
        const area = byId('paper-sections');
        area.replaceChildren();
        if (!data.sections.some(s => s.groups.length)) {
            area.append(element('p', 'Đề chưa có câu nào. Nhập tệp Word, dán nội dung, lấy từ ngân hàng hoặc thêm câu bên dưới.', 'pe-empty'));
            ensureSection();
        }
        if (onlyIssues && !editing && !data.sections.some(s => s.groups.some(g => g.questions.some(questionIssue)))) onlyIssues = false;
        let number = 0;
        data.sections.forEach((section, index) => {
            const box = element('section', null, 'pe-section');
            const list = section.groups.flatMap(g => g.questions);
            const sum = list.reduce((n, q) => n + (Number(String(q.points).replace(',', '.')) || 0), 0);
            const head = element('header', null, 'pe-section-head');
            head.append(element('h2', section.title || 'Phần ' + (index + 1)),
                element('span', list.length + ' câu · ' + sum.toLocaleString('vi-VN', {maximumFractionDigits: 2}) + ' điểm', 'pe-meta'));
            head.append(menu('Thao tác với ' + (section.title || 'phần'), [
                ['Tên, điểm và cách tráo', () => { editingSection = section; render(); }],
                ['Đưa phần lên', () => move(data.sections, section, -1), {disabled: index === 0}],
                ['Đưa phần xuống', () => move(data.sections, section, 1), {disabled: index === data.sections.length - 1}],
                ['Xóa phần', () => removeFrom(data, 'sections', section, 'Đã xóa phần.'), {danger: true}],
            ]));
            box.append(head);
            if (editingSection === section) box.append(sectionSettings(section));
            for (const group of section.groups) {
                const cluster = group.prompt || group.title || group.questions.length !== 1 || editing === group;
                const holder = cluster ? element('div', null, 'pe-cluster') : box;
                const cards = [];
                for (const q of group.questions) {
                    number++;
                    if (onlyIssues && !questionIssue(q) && editing !== q) continue;
                    cards.push(editing === q ? questionFields(group, q, number) : questionCard(section, group, q, number));
                }
                if (onlyIssues && !cards.length) continue;
                if (cluster) { holder.append(passageBlock(section, group)); box.append(holder); }
                holder.append(...cards);
            }
            if (!onlyIssues) {
                const add = element('div', null, 'pe-add');
                add.append(action('+ Thêm câu', () => {
                    const last = list.at(-1);
                    const q = newQuestion(section, last?.kind || 'MC');
                    newGroup(section, [q]);
                    mark();
                    openQuestion(q);
                }), action('+ Ngữ liệu chung', () => {
                    const q = newQuestion(section);
                    editing = newGroup(section, [q]);
                    renderAgain();
                }, 'paper-quiet'));
                box.append(add);
            }
            area.append(box);
        });
        updateTotals();
        paintAll();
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
        return result;
    }

    async function save(mode, quiet = false) {
        clearTimeout(autosave);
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
                settings: {answers: byId('paper-answers').checked, correctness: byId('paper-correctness').checked},
                paper: data,
            }, mode === 'preview');
            if (mode === 'preview') {
                showPreview(response);
                message(dirty ? 'Có thay đổi chưa lưu' : 'Đã mở bản xem trước');
            } else {
                revision = response.revision;
                dirty = generation !== sent;
                const label = response.version ? 'Đã chốt v' + response.version : 'Đã lưu';
                if (response.version) byId('paper-version').textContent = label;
                message(label);
                if (dirty) autosave = setTimeout(() => save('save', true), 1000);
                if (response.version && !dirty && mode === 'publish') window.location.reload();
                if (response.version_id) {
                    for (const form of document.querySelectorAll('#paper-assignments form')) {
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

    function mergeImported(next) {
        const [first] = data.sections;
        if (data.sections.length === 1 && first.id === 'A' && first.title === 'Phần 1' &&
            !first.groups.length && !first.instructions && !first.shuffle && !first.shuffle_choices) {
            data.sections = [];
        }
        for (const section of next.sections) {
            const existing = data.sections.find(s => s.id === section.id);
            if (!existing) continue;
            const ids = new Set(existing.groups.flatMap(g => g.questions.map(q => q.id)));
            if (section.groups.some(g => g.questions.some(q => ids.has(q.id)))) {
                throw new Error('Phần ' + section.id + ' có mã câu trùng. Đổi mã hoặc thay nội dung phần trước khi nhập.');
            }
        }
        for (const section of next.sections) {
            const existing = data.sections.find(s => s.id === section.id);
            if (!existing) {
                data.sections.push(section);
                continue;
            }
            for (const group of section.groups) {
                if (existing.groups.some(g => g.id === group.id)) group.id = nextId(existing.groups, 'g');
                existing.groups.push(group);
            }
        }
        if (next._source) data._source = next._source;
        byId('paper-open-source').hidden = !data._source;
        if (next.scale10) byId('paper-scale').checked = data.scale10 = true;
    }

    async function fetchBank() {
        const input = byId('paper-bank-search').querySelector('[name=q]');
        const status = byId('paper-bank-status');
        const list = byId('paper-bank-items');
        status.textContent = 'Đang tìm…';
        try {
            const response = await api(root.dataset.bank + '?q=' + encodeURIComponent(input.value));
            list.replaceChildren();
            status.textContent = response.items.length ? '' : 'Không tìm thấy câu hoặc cụm.';
            for (const item of response.items) {
                const row = element('li');
                const left = element('div');
                left.append(element('strong', item.title), element('small', [item.subject, item.topic, item.tags].filter(Boolean).join(' · ')));
                const right = element('div', null, 'paper-inline');
                right.append(action('Thêm', async () => {
                    const section = data.sections[Number(byId('paper-bank-section').value)] || ensureSection();
                    try {
                        const {group} = await api(root.dataset.bank, {action: 'load', id: item.id, source: item.source});
                        const existing = section.groups.flatMap(g => g.questions);
                        group.id = nextId(section.groups, 'g');
                        for (const q of group.questions) {
                            if (existing.some(old => old.id === q.id)) q.id = nextId(existing, 'q');
                            existing.push(q);
                        }
                        section.groups.push(group);
                        if (item.source === 'paper') bankOrigins.set(group, item);
                        renderAgain();
                        byId('paper-bank-dialog').close();
                    } catch (err) { status.textContent = err.message; }
                }));
                if (item.source === 'paper') right.append(action('Xóa', async () => {
                    if (!window.confirm('Xóa mục này khỏi ngân hàng?')) return;
                    try { await api(root.dataset.bank, {action: 'remove', id: item.id}); await fetchBank(); }
                    catch (err) { status.textContent = err.message; }
                }, 'paper-quiet paper-danger'));
                row.append(left, right);
                list.append(row);
            }
        } catch (err) { status.textContent = err.message; }
    }

    byId('paper-open-issue').addEventListener('click', () => {
        onlyIssues = !onlyIssues;
        editing = null;
        render();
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
        editingSection = section;
        renderAgain();
    });
    const tabs = [...document.querySelectorAll('[data-paper-tab]')];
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
        for (const box of root.querySelectorAll('.pe-menu[open]')) if (!box.contains(event.target)) box.open = false;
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
    for (const id of ['paper-title', 'paper-description', 'paper-answers', 'paper-correctness', 'paper-label-subject', 'paper-label-topic', 'paper-label-tags']) byId(id).addEventListener('input', mark);
    byId('paper-bank-save-form').addEventListener('submit', saveBankItem);
    for (const [id, mode] of [['paper-save-draft', 'save'], ['paper-preview', 'preview']]) byId(id).addEventListener('click', () => save(mode));
    byId('paper-publish').addEventListener('click', () => {
        if (issues.length) { openIssue(issues[0]); return; }
        showTab('assignments');
        window.scrollTo({top: 0, behavior: 'smooth'});
    });
    for (const btn of root.querySelectorAll('[data-close]')) btn.addEventListener('click', () => btn.closest('dialog').close());
    byId('paper-open-import').addEventListener('click', () => byId('paper-import-dialog').showModal());
    byId('paper-import-form').addEventListener('submit', async event => {
        event.preventDefault();
        const form = event.currentTarget;
        const status = byId('paper-import-status');
        const submit = form.querySelector('[type=submit]');
        const fd = new FormData(form);
        if (fd.get('key_only')) fd.append('paper', JSON.stringify(data));
        submit.disabled = true;
        status.textContent = 'Đang đọc tệp…';
        try {
            const result = await api(root.dataset.import, fd);
            if (fd.get('key_only')) {
                data.sections = result.paper.sections;
            }
            else mergeImported(result.paper);
            renderAgain();
            form.reset();
            byId('paper-import-dialog').close();
            status.textContent = '';
            const notice = byId('paper-import-notice');
            notice.hidden = !result.warnings.length;
            notice.textContent = result.warnings.join(' ');
        } catch (err) { status.textContent = err.message; }
        finally { submit.disabled = false; }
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
        if (dirty) {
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
        const fields = ['time_limit', 'points', 'max_attempts', 'hide_results'];
        assignmentDefaults.set(form, Object.fromEntries(fields.map(name => {
            const field = form.elements.namedItem(name);
            return [name, field?.type === 'checkbox' ? field.checked : field?.value];
        })));
        const note = element('p', '', 'quiz-assignment-note');
        note.setAttribute('role', 'status');
        form.append(note);
        const source = form.querySelector('[name=lesson],[name=contest]');
        const refresh = () => {
            const config = deliveryConfigs.find(row =>
                row.target === form.dataset.assignmentTarget &&
                (!source || String(row.source) === source.value)
            );
            const values = config || assignmentDefaults.get(form);
            for (const name of fields) {
                const field = form.elements.namedItem(name);
                if (!field || values[name] === null || values[name] === undefined) continue;
                if (field.type === 'checkbox') field.checked = Boolean(values[name]);
                else field.value = values[name];
            }
            form.querySelector('[type=submit]').disabled = Boolean(config?.locked);
            note.textContent = config?.locked
                ? 'Lần giao đã có người làm hoặc Contest đã bắt đầu. Mở nguồn để theo dõi, hoặc sao chép đề cho lần giao mới.'
                : config ? 'Đang sửa cấu hình lần giao đã chọn. Bản mới được chốt khi lưu và giao.' : '';
        };
        if (source?.dataset.sourceSearch && window.jQuery?.fn.select2) {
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
        form.refreshDelivery = refresh;
        refresh();
    }
    function chooseTarget(name) {
        for (const form of assignmentForms) form.hidden = form.dataset.assignmentTarget !== name;
        for (const button of document.querySelectorAll('[data-choose-target]')) button.setAttribute('aria-pressed', button.dataset.chooseTarget === name);
    }
    for (const button of document.querySelectorAll('[data-choose-target]')) button.addEventListener('click', () => chooseTarget(button.dataset.chooseTarget));
    for (const button of document.querySelectorAll('[data-configure-delivery]')) {
        button.addEventListener('click', () => {
            const config = deliveryConfigs.find(row=>String(row.id) === button.dataset.configureDelivery);
            const form = assignmentForms.find(form=>form.dataset.assignmentTarget === config?.target);
            if (!form) return;
            const source = form.querySelector('[name=lesson],[name=contest]');
            if (source) {
                if (![...source.options].some(option=>option.value === String(config.source))) {
                    const option = element('option', button.closest('tr').querySelector('.quiz-table-title').textContent.trim());
                    option.value = config.source;
                    source.append(option);
                }
                source.value = config.source;
                if (window.jQuery?.fn.select2) window.jQuery(source).trigger('change');
                else form.refreshDelivery();
            } else form.refreshDelivery();
            chooseTarget(form.dataset.assignmentTarget);
            form.scrollIntoView({block:'center',behavior:'smooth'});
        });
    }

    for (const form of document.querySelectorAll('#paper-assignments form')) {
        form.addEventListener('submit', async event => {
            event.preventDefault();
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

    let sourceEdit, sourceFile, sourceParsed;
    function storeSourceFile() {
        if (sourceEdit && sourceFile) sourceEdit.files[sourceFile] = byId('paper-source-text').value;
    }
    function selectSourceFile(filename, line = 1) {
        storeSourceFile();
        sourceFile = filename;
        const textarea = byId('paper-source-text');
        textarea.value = sourceEdit.files[filename];
        byId('paper-source-file').value = filename;
        const offset = textarea.value.split('\n').slice(0, Math.max(0, line - 1)).join('\n').length;
        textarea.focus();
        textarea.setSelectionRange(offset, offset);
        textarea.scrollTop = Math.max(0, line - 3) * 24;
    }
    function openSource(location) {
        if (!data._source) return;
        sourceEdit = structuredClone(data._source);
        sourceFile = null;
        sourceParsed = null;
        for (const id of ['paper-source-file', 'paper-source-main']) {
            const select = byId(id);
            select.replaceChildren();
            for (const name of Object.keys(sourceEdit.files)) {
                const option = element('option', name);
                option.value = name;
                select.append(option);
            }
        }
        byId('paper-source-main').value = sourceEdit.main;
        byId('paper-source-status').textContent = (sourceEdit.warnings || []).join(' ');
        byId('paper-source-apply').disabled = true;
        byId('paper-source-dialog').showModal();
        selectSourceFile(location?.file || sourceEdit.main, location?.line || 1);
    }
    byId('paper-open-source').hidden = !data._source;
    byId('paper-open-source').addEventListener('click', () => openSource());
    byId('paper-source-file').addEventListener('change', event => selectSourceFile(event.target.value));
    const invalidateSource = () => {
        sourceParsed = null;
        byId('paper-source-apply').disabled = true;
    };
    byId('paper-source-text').addEventListener('input', invalidateSource);
    byId('paper-source-main').addEventListener('change', invalidateSource);
    byId('paper-source-parse').addEventListener('click', async () => {
        storeSourceFile();
        sourceEdit.main = byId('paper-source-main').value;
        const button = byId('paper-source-parse');
        button.disabled = true;
        const status = byId('paper-source-status');
        status.textContent = 'Đang phân tích…';
        try {
            const fd = new FormData();
            fd.set('latex_source', JSON.stringify(sourceEdit));
            const result = await api(root.dataset.import, fd);
            sourceParsed = result.paper;
            const before = data.sections.flatMap(s => s.groups.flatMap(g => g.questions.map(q => s.id + '/' + q.id)));
            const after = sourceParsed.sections.flatMap(s => s.groups.flatMap(g => g.questions.map(q => s.id + '/' + q.id)));
            const added = after.filter(id => !before.includes(id)).length;
            const removed = before.filter(id => !after.includes(id)).length;
            status.textContent = before.length + ' → ' + after.length + ' câu · ' + added + ' mã mới · ' + removed + ' mã bị bỏ. ' +
                'Rà toàn bộ câu có nội dung thay đổi trước khi nhận. ' + result.warnings.join(' ');
            byId('paper-source-apply').disabled = false;
            const html = await api(root.dataset.save, {
                action:'preview', title:byId('paper-title').value,
                description:byId('paper-description').value, paper:sourceParsed,
            }, true);
            showPreview(html);
        } catch (err) { status.textContent += ' ' + err.message; }
        finally { button.disabled = false; }
    });
    byId('paper-source-apply').addEventListener('click', () => {
        if (!sourceParsed || !window.confirm('Thay toàn bộ nội dung câu trong bản nháp bằng kết quả vừa phân tích? Các chỉnh sửa câu hiện tại chỉ được giữ nếu đã có trong nguồn.')) return;
        data.sections = sourceParsed.sections;
        data._source = sourceParsed._source;
        byId('paper-source-dialog').close();
        renderAgain();
        message('Đã nhận nội dung từ nguồn.');
    });
    const openFromHash = () => {
        const opened = window.location.hash.replace('#paper-', '');
        showTab(['settings', 'assignments'].includes(opened) ? opened : 'questions');
    };
    window.addEventListener('hashchange', openFromHash);
    openFromHash();
    const target = new URLSearchParams(window.location.search).get('question');
    if (target && /^\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(target)) {
        const [si, gi, qi] = target.split('.').map(Number);
        const section = data.sections[si];
        const group = section?.groups[gi];
        const question = group?.questions[qi];
        if (question) {
            showTab('questions');
            openQuestion(question);
            return;
        }
    }
    render();
})();
