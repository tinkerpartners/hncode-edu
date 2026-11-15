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
    const openSections = new Set(data.sections.length ? [data.sections[0]] : []);
    const openGroups = new Set();
    const bankOrigins = new WeakMap();
    const questionForms = new WeakMap();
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
        if (!String(q.body || '').trim()) return 'chưa có nội dung';
        if (q.kind !== 'ES' && (q.key === undefined || q.key === null || q.key === '')) return 'chưa có đáp án';
        if (['MC', 'MA', 'TG', 'MT', 'OR'].includes(q.kind) &&
            ((q.options || []).length < (q.kind === 'TG' ? 4 : 2) || q.options.some(o => !o.id || !o.text.trim()))) {
            return 'chưa đủ phương án hoặc mệnh đề';
        }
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
        return {id: nextId(index, 'q'), kind: kind, points: '1', body: '', key: undefined, options: []};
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

    function orderActions(items, item, label) {
        const controls = element('div', null, 'paper-inline paper-item-actions');
        for (const [caption, dir] of [['Lên', -1], ['Xuống', 1]]) {
            const index = items.indexOf(item);
            const btn = action(caption, () => {
                items.splice(index + dir, 0, items.splice(index, 1)[0]);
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
        MC: 'Ví dụ B', MA: 'Ví dụ A, C', TF: 'true = Đúng, false = Sai',
        TG: 'Ví dụ a=Đ, b=S, c=Đ, d=S', SA: 'Các cách viết cách nhau bởi dấu / có khoảng trắng',
        FB: 'Dùng [[1]], [[2]] trong đề. Đáp án: cat / cats ; dog',
        NU: 'Ví dụ -0,5', MT: 'Ví dụ a=x, b=y', OR: 'Ví dụ b, a, c',
    };

    function setOptions(q, field, raw) {
        q[field] = raw.split('\n').filter(line => line.trim()).map(line => {
            const sep = line.indexOf('|');
            return sep < 0 ? {id: '', text: line} : {id: line.slice(0, sep).trim(), text: line.slice(sep + 1).trim().replace(/\u2424/g, '\n')};
        });
    }

    function optionsText(arr) {
        return (arr || []).map(v => v.id + ' | ' + v.text.replace(/\n/g, '\u2424')).join('\n');
    }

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

    function questionFields(group, q) {
        const card = element('article', null, 'paper-question paper-form');
        card.tabIndex = -1;
        questionForms.set(q, card);
        const heading = element('header', null, 'paper-heading');
        heading.append(element('strong', 'Câu ' + q.id), orderActions(group.questions, q, 'câu ' + q.id));
        const grid = element('div', null, 'paper-form-grid');
        const kind = element('label', 'Dạng câu');
        const select = element('select');
        for (const [id, label] of Object.entries(types)) {
            const option = element('option', label);
            option.value = id;
            option.selected = q.kind === id;
            select.append(option);
        }
        select.addEventListener('change', () => {
            q.kind = select.value;
            q.key = undefined;
            q.options = q.kind === 'TG' ? ['a', 'b', 'c', 'd'].map(id => ({id, text: ''})) : [];
            q.targets = [];
            renderAgain();
        });
        kind.append(select);
        grid.append(input('Mã câu', q.id, v => { q.id = v.trim(); }), kind, input('Điểm', q.points, v => { q.points = v; }));
        card.append(heading, grid, mediaInput('Nội dung câu hỏi (Markdown)', q, 'body', 3));
        if (['MC', 'MA', 'TG', 'MT', 'OR'].includes(q.kind)) {
            const label = q.kind === 'TG' ? 'Các ý, mỗi dòng mã | mệnh đề' : 'Các lựa chọn, mỗi dòng mã | nội dung';
            card.append(input(label, optionsText(q.options), v => setOptions(q, 'options', v), {rows: 4, placeholder: 'A | Nội dung phương án'}));
        }
        if (q.kind === 'MT') card.append(input('Các mục ghép, mỗi dòng mã | nội dung', optionsText(q.targets), v => setOptions(q, 'targets', v), {rows: 3}));
        if (q.kind !== 'ES') card.append(input('Đáp án', keyText(q), v => { q.key = parseKey(q, v); }, {placeholder: hints[q.kind]}));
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
        return card;
    }

    async function storeGroup(group) {
        const current = bankOrigins.get(group);
        const title = window.prompt('Tên để tìm trong ngân hàng', group.title || group.questions[0]?.id || '');
        if (!title) return;
        const subject = window.prompt('Môn học (có thể để trống)', current?.subject || '');
        if (subject === null) return;
        const topic = window.prompt('Chủ đề (có thể để trống)', current?.topic || '');
        if (topic === null) return;
        try {
            const update = current && window.confirm('Cập nhật mục đã có trong ngân hàng? Bấm Hủy để lưu thành mục mới.');
            const result = await api(root.dataset.bank, {action: update ? 'update' : 'store', id: current?.id, title, subject, topic, group});
            bankOrigins.set(group, {id: result.id, subject, topic});
            message('Đã lưu vào ngân hàng câu hỏi.');
        } catch (err) {
            message(err.message, true);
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
            body.append(grid, input('Hướng dẫn của phần', s.instructions, v => { s.instructions = v; }, {rows: 2}), choices, orderActions(data.sections, s, 'phần ' + s.id));
            for (const g of s.groups) {
                const detail = element('details', null, 'paper-group-edit');
                detail.open = openGroups.has(g);
                detail.addEventListener('toggle', () => detail.open ? openGroups.add(g) : openGroups.delete(g));
                detail.append(element('summary', (g.title || (g.questions.length > 1 ? 'Cụm ' + g.id : 'Câu ' + (g.questions[0]?.id || g.id))) + ' · ' + g.questions.length + ' câu'));
                if (detail.open) buildGroup();
                detail.addEventListener('toggle', () => { if (detail.open && detail.children.length === 1) buildGroup(); });
                function buildGroup() {
                    const content = element('div', null, 'paper-form paper-expand');
                    content.append(input('Tên ngữ liệu hoặc cụm', g.title, v => { g.title = v; }),
                        mediaInput('Ngữ liệu dùng chung', g, 'prompt', 3),
                        input('Giữ vị trí cụm khi tráo câu', g.fixed, v => { g.fixed = v; }, {type: 'checkbox'}),
                        orderActions(s.groups, g, 'cụm ' + g.id));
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
        if (busy) return;
        if (mode === 'publish' && issues.length) {
            openIssue(issues[0]);
            return;
        }
        if (mode === 'publish' && !window.confirm('Phát hành phiên bản đề này? Hãy xem trước và rà đáp án nếu chưa kiểm tra.')) return;
        const popup = mode === 'preview' ? window.open('', '_blank') : null;
        if (mode === 'preview' && !popup) {
            message('Cho phép mở cửa sổ mới để xem trước đề.', true);
            return;
        }
        busy = true;
        const sent = generation;
        message('Đang xử lý…');
        try {
            const response = await api(root.dataset.save, {
                action: mode, revision: revision, title: byId('paper-title').value,
                description: byId('paper-description').value,
                settings: {answers: byId('paper-answers').checked, correctness: byId('paper-correctness').checked},
                paper: data,
            }, mode === 'preview');
            if (popup) {
                popup.document.open();
                popup.document.write(response);
                popup.document.close();
                message(dirty ? 'Có thay đổi chưa lưu' : 'Đã mở bản xem trước');
            } else {
                revision = response.revision;
                dirty = generation !== sent;
                const label = response.version ? 'Đã phát hành v' + response.version : 'Đã lưu nháp';
                if (response.version) byId('paper-version').textContent = label;
                message(dirty ? label + ' · Có thay đổi mới chưa lưu' : label);
                if (response.version && !dirty) window.location.reload();
            }
        } catch (err) {
            if (popup) popup.close();
            message(err.message, true);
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
                left.append(element('strong', item.title), element('small', [item.subject, item.topic].filter(Boolean).join(' · ')));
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
    for (const id of ['paper-title', 'paper-description', 'paper-answers', 'paper-correctness']) byId(id).addEventListener('input', mark);
    for (const [id, mode] of [['paper-save-draft', 'save'], ['paper-preview', 'preview'], ['paper-publish', 'publish']]) byId(id).addEventListener('click', () => save(mode));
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
    render();
})();
