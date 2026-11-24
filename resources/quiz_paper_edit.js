(() => {
    'use strict';
    const root = document.getElementById('paper-builder');
    if (!root) return;

    const byId = id => document.getElementById(id);
    const data = JSON.parse(byId('paper-data').textContent);
    const types = JSON.parse(byId('paper-kinds').textContent);
    const csrf = byId('paper-csrf').querySelector('[name=csrfmiddlewaretoken]').value;
    const status = byId('paper-status');
    const contentMenu = root.querySelector('.paper-actions-menu');
    const compactScreen = window.matchMedia('(max-width: 640px)');
    const fitContentMenu = () => { contentMenu.open = !compactScreen.matches; };
    fitContentMenu();
    compactScreen.addEventListener('change', fitContentMenu);
    let revision = Number(root.dataset.revision);
    let dirty = false;
    let generation = 0;
    let busy = false;
    const openSections = new Set(data.sections.length ? [data.sections[0]] : []);
    const openGroups = new Set();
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
        byId('paper-totals').textContent = data.sections.length + ' phần · ' + count + ' câu · ' + (total / 100).toLocaleString('vi-VN', {minimumFractionDigits: 2, maximumFractionDigits: 2}) + ' điểm';
        byId('paper-builder-check').hidden = !issues.length;
        byId('paper-open-issue').textContent = issues.length + ' câu cần kiểm tra';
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
        openSections.add(item.section);
        openGroups.add(item.group);
        render();
        const card = questionForms.get(item.q);
        if (card) {
            card.classList.add('paper-issue-focus');
            const warning = element('p', 'Câu này ' + item.issue + '.', 'paper-error');
            card.querySelector('header').after(warning);
            card.focus({preventScroll: true});
            card.scrollIntoView({block: 'center'});
        }
        message('Phần ' + item.section.id + ', câu ' + item.q.id + ' · ' + item.issue, true);
    }

    function mark() {
        dirty = true;
        generation += 1;
        updateTotals();
        message('Có thay đổi chưa lưu');
    }

    function nextId(list, prefix) {
        let i = list.length + 1;
        while (list.some(item => item.id === prefix + i)) i++;
        return prefix + i;
    }

    function newQuestion(section, kind = 'MC') {
        const index = section.groups.flatMap(g => g.questions);
        return {id: nextId(index, 'q'), kind: kind, points: '1', body: '', key: undefined, options: initialOptions(kind)};
    }

    function initialOptions(kind) {
        const ids = kind === 'TG' ? ['a', 'b', 'c', 'd'] : ['MC', 'MA'].includes(kind) ? ['a', 'b'] : [];
        return ids.map(id => ({id, text: ''}));
    }

    function newGroup(section, withQuestion) {
        const group = {id: nextId(section.groups, 'g'), title: '', prompt: '', questions: withQuestion ? [newQuestion(section)] : []};
        section.groups.push(group);
        openGroups.add(group);
        return group;
    }

    function renderAgain() {
        mark();
        render();
    }

    function orderActions(items, item, label, update = null) {
        const controls = element('div', null, 'paper-inline paper-item-actions');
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
        controls.append(action('Xóa', () => {
            if (window.confirm('Xóa ' + label + ' khỏi bản nháp?')) {
                items.splice(items.indexOf(item), 1);
                renderAgain();
            }
        }, 'paper-quiet paper-danger'));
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
            row.append(input((target ? 'Đích ' : 'Mục ') + label, item.text,
                value => { item.text = value; }, {rows: 2, maxLength: 4000}));
            if (!target && ['MC', 'MA'].includes(q.kind)) {
                const choose = element('label', 'Đáp án', 'paper-check');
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
            row.append(action('Xóa ' + label, () => {
                entries.splice(index, 1);
                if (Array.isArray(q.key)) q.key = q.key.filter(id => id !== item.id);
                else if (q.key && target) q.key = Object.fromEntries(Object.entries(q.key).filter(([, id]) => id !== item.id));
                else if (q.key && typeof q.key === 'object') delete q.key[item.id];
                renderAgain();
            }, 'paper-quiet paper-danger'));
            holder.append(row);
        });
        if (entries.length < (q.kind === 'TG' ? 4 : 24)) holder.append(action(target ? 'Thêm mục ghép' : 'Thêm lựa chọn', () => {
            entries.push({id: nextId(entries, 'o'), text: ''});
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

    function questionFields(group, q) {
        const card = element('article', null, 'paper-question paper-form');
        card.tabIndex = -1;
        questionForms.set(q, card);
        const heading = element('header', null, 'paper-heading');
        heading.append(element('strong', 'Câu ' + q.id), orderActions(group.questions, q, 'câu ' + q.id));
        const grid = element('div', null, 'paper-form-grid');
        const kind = element('label', 'Dạng câu');
        const select = element('select');
        select.setAttribute('aria-label', 'Dạng câu');
        for (const [id, label] of Object.entries(types)) {
            const option = element('option', label);
            option.value = id;
            option.selected = q.kind === id;
            select.append(option);
        }
        select.addEventListener('change', () => {
            q.kind = select.value;
            q.key = undefined;
            q.options = initialOptions(q.kind);
            q.targets = [];
            renderAgain();
        });
        kind.append(select);
        grid.append(input('Mã câu', q.id, v => { q.id = v.trim(); }), kind, input('Điểm', q.points, v => { q.points = v; }));
        const body = mediaInput('Nội dung câu hỏi', q, 'body', 3);
        card.append(heading, grid, body);
        if (q.source && data._source) {
            card.append(action(q.source.file + ' · dòng ' + q.source.line, () => openSource(q.source), 'paper-quiet'));
        }
        if (q.import_issues?.length) {
            const notice = element('div', null, 'paper-source-notice');
            notice.append(element('p', q.import_issues.join(' '), 'paper-error'));
            notice.append(input('Tôi đã kiểm tra và sửa nội dung chuyển đổi', false, checked => {
                if (checked) { delete q.import_issues; renderAgain(); }
            }, {type: 'checkbox'}));
            card.append(notice);
        }
        if (q.kind === 'MT') card.append(editOptions(q, 'targets'));
        if (['MC', 'MA', 'TG', 'MT', 'OR'].includes(q.kind)) card.append(editOptions(q, 'options'));
        if (q.kind === 'TF') card.append(answerSelect('Đáp án', q.key?.[0], [['true', 'Đúng'], ['false', 'Sai']], v => { q.key = v ? [v] : []; }));
        if (['SA', 'NU'].includes(q.kind)) card.append(input(q.kind === 'NU' ? 'Đáp số' : 'Đáp án chấp nhận', keyText(q), v => { q.key = parseKey(q, v); }, {placeholder: hints[q.kind]}));
        if (q.kind === 'FB') card.append(editBlanks(q, body));
        if (q.kind === 'NU') {
            const policy = element('div', null, 'paper-form-grid');
            policy.append(input('Sai số tuyệt đối', q.tolerance || '0', v => { q.tolerance = v; }),
                input('Số chữ số thập phân cần ghi (không bắt buộc)', q.decimals, v => { q.decimals = v.trim() ? Number(v) : null; }));
            card.append(policy);
        }
        if (q.kind === 'TG') card.append(input('Chấm theo thang đúng/sai THPT', q.ladder !== false, v => { q.ladder = v; }, {type: 'checkbox'}));
        if (q.kind === 'FB') card.append(input('Tính một phần theo số ô đúng', q.partial !== false, v => { q.partial = v; }, {type: 'checkbox'}));
        if (q.kind === 'FB' || q.kind === 'SA') card.append(input('Phân biệt chữ hoa và chữ thường', q.case_sensitive, v => { q.case_sensitive = v; }, {type: 'checkbox'}));
        if (['MC', 'MA', 'MT'].includes(q.kind)) card.append(input('Giữ thứ tự phương án', q.fixed, v => { q.fixed = v; }, {type: 'checkbox'}));
        card.append(input('Lời giải sau công bố', q.explanation, v => { q.explanation = v; }, {rows: 2}));
        const labels = element('details');
        labels.append(element('summary', 'Phân loại câu hỏi'));
        const metadata = element('div', null, 'paper-form-grid paper-expand');
        for (const [key, label, max] of [['subject', 'Lĩnh vực', 100], ['topic', 'Kiến thức', 100], ['tags', 'Thẻ, cách nhau bằng dấu phẩy', 255]]) {
            metadata.append(input(label, q[key], v => { q[key] = v; }, {maxLength: max}));
        }
        labels.append(metadata);
        card.append(labels);
        return card;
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
        if (!data.sections.length) area.append(element('p', 'Thêm phần hoặc nhập đề Word / Markdown để bắt đầu.', 'paper-card'));
        data.sections.forEach((s, i) => {
            const fold = element('details', null, 'paper-card paper-section');
            fold.open = openSections.has(s);
            fold.addEventListener('toggle', () => fold.open ? openSections.add(s) : openSections.delete(s));
            const count = s.groups.reduce((n, g) => n + g.questions.length, 0);
            fold.append(element('summary', (s.title || 'Phần ' + (i + 1)) + ' · ' + count + ' câu'));
            const body = element('div', null, 'paper-form paper-expand');
            const grid = element('div', null, 'paper-form-grid');
            grid.append(input('Mã phần', s.id, v => { s.id = v.trim(); }), input('Tên phần', s.title, v => { s.title = v; }));
            const choices = element('div', null, 'paper-inline');
            choices.append(input('Tráo câu hoặc cụm', s.shuffle, v => { s.shuffle = v; }, {type: 'checkbox'}),
                input('Tráo phương án', s.shuffle_choices, v => { s.shuffle_choices = v; }, {type: 'checkbox'}));
            const settings = element('details');
            settings.append(element('summary', 'Tên phần, hướng dẫn và cách tráo'));
            const settingsBody = element('div', null, 'paper-form paper-expand');
            settingsBody.append(grid, input('Hướng dẫn của phần', s.instructions, v => { s.instructions = v; }, {rows: 2}), choices, orderActions(data.sections, s, 'phần ' + s.id));
            settings.append(settingsBody);
            body.append(settings);
            for (const g of s.groups) {
                const detail = element('details', null, 'paper-group-edit');
                detail.open = openGroups.has(g);
                detail.addEventListener('toggle', () => detail.open ? openGroups.add(g) : openGroups.delete(g));
                const first = g.questions[0];
                const heading = g.title || (g.questions.length > 1 ? 'Cụm ' + g.questions.length + ' câu' : 'Câu ' + (first?.id || g.id));
                const hint = (g.prompt || first?.body || '').replace(/\s+/g, ' ').slice(0, 100);
                detail.append(element('summary', heading + (hint ? ' · ' + hint : ' · Chưa có nội dung')));
                if (detail.open) buildGroup();
                detail.addEventListener('toggle', () => { if (detail.open && detail.children.length === 1) buildGroup(); });
                function buildGroup() {
                    const content = element('div', null, 'paper-form paper-expand');
                    const contextFields = element('div', null, 'paper-form paper-expand');
                    contextFields.append(input('Tên ngữ liệu hoặc cụm', g.title, v => { g.title = v; }),
                        mediaInput('Ngữ liệu dùng chung', g, 'prompt', 3),
                        input('Giữ vị trí cụm khi tráo câu', g.fixed, v => { g.fixed = v; }, {type: 'checkbox'}));
                    const passageSettings = element('details');
                    passageSettings.open = Boolean(g.title || g.prompt || !g.questions.length);
                    passageSettings.append(element('summary', 'Ngữ liệu và tùy chọn của cụm'), contextFields);
                    content.append(passageSettings, orderActions(s.groups, g, 'cụm ' + g.id));
                    for (const q of g.questions) content.append(questionFields(g, q));
                    const row = element('div', null, 'paper-inline');
                    row.append(action('Thêm câu vào cụm', () => { g.questions.push(newQuestion(s)); renderAgain(); }),
                        action('Lưu cụm vào ngân hàng', () => storeGroup(g)));
                    content.append(row);
                    detail.append(content);
                }
                body.append(detail);
            }
            const buttons = element('div', null, 'paper-inline');
            buttons.append(action('Thêm câu độc lập', () => { newGroup(s, true); renderAgain(); }),
                action('Thêm cụm ngữ liệu', () => { newGroup(s, false); renderAgain(); }));
            body.append(buttons);
            fold.append(body);
            area.append(fold);
        });
        updateTotals();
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
        if (!response.ok) throw new Error(result.error || 'Thao tác chưa hoàn tất.');
        return result;
    }

    async function save(mode) {
        if (busy) return false;
        if (['publish', 'prepare'].includes(mode) && issues.length) {
            openIssue(issues[0]);
            return false;
        }
        if (mode === 'publish' && !window.confirm('Phát hành phiên bản đề này? Hãy xem trước và rà đáp án nếu chưa kiểm tra.')) return;
        busy = true;
        const sent = generation;
        message('Đang xử lý…');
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
                const label = response.version ? 'Đã phát hành v' + response.version : 'Đã lưu nháp';
                if (response.version) byId('paper-version').textContent = label;
                message(dirty ? label + ' · Có thay đổi mới chưa lưu' : label);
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
                openSections.add(section);
                continue;
            }
            for (const group of section.groups) {
                if (existing.groups.some(g => g.id === group.id)) group.id = nextId(existing.groups, 'g');
                existing.groups.push(group);
            }
            openSections.add(existing);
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
                    const section = data.sections[Number(byId('paper-bank-section').value)];
                    if (!section) { status.textContent = 'Thêm một phần trước khi lấy câu.'; return; }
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
                        openSections.add(section);
                        openGroups.add(group);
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

    byId('paper-open-issue').addEventListener('click', () => { if (issues.length) openIssue(issues[0]); });
    byId('paper-add-section').addEventListener('click', () => {
        const section = {id: nextId(data.sections, 'part'), title: 'Phần ' + (data.sections.length + 1), groups: []};
        data.sections.push(section);
        openSections.add(section);
        renderAgain();
    });
    byId('paper-scale').checked = data.scale10 === true;
    byId('paper-scale').addEventListener('change', () => { data.scale10 = byId('paper-scale').checked; mark(); });
    for (const id of ['paper-title', 'paper-description', 'paper-answers', 'paper-correctness', 'paper-label-subject', 'paper-label-topic', 'paper-label-tags']) byId(id).addEventListener('input', mark);
    byId('paper-bank-save-form').addEventListener('submit', saveBankItem);
    for (const [id, mode] of [['paper-save-draft', 'save'], ['paper-preview', 'preview']]) byId(id).addEventListener('click', () => save(mode));
    byId('paper-publish').addEventListener('click', () => {
        const section = byId('paper-assignments');
        section.hidden = false;
        section.scrollIntoView({block: 'start', behavior: 'smooth'});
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
                const expanded = new Set(data.sections.filter(s => openSections.has(s)).map(s => s.id));
                data.sections = result.paper.sections;
                for (const s of data.sections) if (expanded.has(s.id)) openSections.add(s);
            }
            else mergeImported(result.paper);
            renderAgain();
            form.reset();
            byId('paper-import-dialog').close();
            status.textContent = '';
            message(result.warnings.length ? result.warnings.join(' ') : 'Đã đọc đề. Kiểm tra nội dung trước khi phát hành.', result.warnings.length > 0);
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
            form.closest('details').open = true;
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
                byId('paper-assignment-status').textContent = 'Đề chưa sẵn sàng. Kiểm tra thông báo ở trình soạn.';
                return;
            }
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
        openSections.clear();
        data.sections.forEach(s => openSections.add(s));
        byId('paper-source-dialog').close();
        renderAgain();
        message('Đã nhận nội dung từ nguồn. Bấm Lưu để giữ bản nháp.');
    });
    if (window.location.hash === '#paper-assignments') byId('paper-assignments').hidden = false;
    const target = new URLSearchParams(window.location.search).get('question');
    if (target && /^\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(target)) {
        const [si, gi, qi] = target.split('.').map(Number);
        const section = data.sections[si];
        const group = section?.groups[gi];
        const question = group?.questions[qi];
        if (question) {
            openSections.add(section);
            openGroups.add(group);
            render();
            const card = questionForms.get(question);
            card.focus({preventScroll:true});
            card.scrollIntoView({block:'center'});
            return;
        }
    }
    render();
})();
