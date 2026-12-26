// Print dialog: options, preview pages, PDF and LaTeX downloads.
window.quizPrint = ({root, data, element, action, api, mark, byId, settle, open, label}) => {
    const KEY = 'hncode-quiz-print';
    const START = {mode: 'paper', size: '12pt', columns: 1, student: true, room: true, points: false, restart: false, solutions: false, school: '', exam: '', code: ''};
    const dialog = byId('paper-print-dialog');
    const form = byId('paper-print-form');
    const status = byId('paper-print-status');
    const notes = byId('paper-print-notes');
    const pages = byId('paper-print-pages');
    let pdf = null;
    let running = false;

    const boxes = ['student', 'room', 'points', 'restart', 'solutions'];
    const texts = ['mode', 'size', 'school', 'exam', 'code'];
    const field = name => form.elements.namedItem(name);

    function options() {
        const out = {columns: Number(field('columns').value), minutes: Number(field('minutes').value) || 0};
        for (const name of texts) out[name] = field(name).value.trim();
        for (const name of boxes) out[name] = field(name).checked;
        return out;
    }

    function fill() {
        let last = {};
        try { last = JSON.parse(localStorage.getItem(KEY)) || {}; } catch { /* optional */ }
        const values = {...START, minutes: data.minutes || 0};
        for (const name of ['school', 'exam', 'size', 'columns']) if (last[name]) values[name] = last[name];
        Object.assign(values, data.print || {});
        for (const name of [...texts, 'columns', 'minutes']) field(name).value = values[name] ?? '';
        for (const name of boxes) field(name).checked = values[name] === true;
        for (const name of ['mode', 'size', 'columns']) if (!field(name).value) field(name).value = START[name];
    }

    function follow() {
        form.querySelector('[data-needs-key]').hidden = field('mode').value === 'paper';
    }

    function stale() {
        pdf = null;
        byId('paper-print-save').hidden = byId('paper-print-open').hidden = true;
    }

    function keep() {
        follow();
        data.print = options();
        mark();
        try { localStorage.setItem(KEY, JSON.stringify(data.print)); } catch { /* optional */ }
        if (pdf) status.textContent = 'Lựa chọn đã đổi. Bấm Tạo PDF để cập nhật.';
        stale();
    }

    const fileName = ending => (byId('paper-title').value.trim().replace(/[\\/:*?"<>|]+/g, ' ') || 'de') +
        (field('mode').value === 'key' ? ' - dap an' : '') + ending;

    function download(content, name) {
        const link = element('a');
        link.href = URL.createObjectURL(content);
        link.download = name;
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 5000);
    }

    const blob = (text, type) => new Blob([Uint8Array.from(atob(text), c => c.charCodeAt(0))], {type});

    async function run(want) {
        if (running) return;
        running = true;
        const buttons = [form.querySelector('[type=submit]'), byId('paper-print-tex')].filter(Boolean);
        for (const button of buttons) button.disabled = true;
        status.className = '';
        status.textContent = want ? 'Đang tạo mã LaTeX…' : 'Đang tạo PDF…';
        notes.replaceChildren();
        if (!want) stale();
        try {
            if (!await settle()) throw new Error('Văn bản chưa được nhận. Sửa khung văn bản rồi thử lại.');
            const result = await api(root.dataset.save, {
                action: 'print', want, title: byId('paper-title').value, options: options(),
                paper: {sections: data.sections},
            });
            for (const text of result.notes) notes.append(element('li', text));
            if (want) {
                download(blob(result.zip, 'application/zip'), fileName('.zip'));
                status.textContent = 'Đã tạo mã LaTeX. Biên dịch bằng XeLaTeX.';
                return;
            }
            for (const problem of result.problems) {
                const row = element('li');
                if (problem.at) row.append(action(label(problem.at), () => { dialog.close(); open(problem.at); }));
                row.append(element('span', 'Nội dung có lỗi LaTeX'), element('small', ' · ' + problem.text));
                notes.append(row);
            }
            pages.replaceChildren(...result.pages.map((page, i) => {
                const image = element('img');
                image.src = 'data:image/png;base64,' + page;
                image.alt = 'Trang ' + (i + 1);
                return image;
            }));
            if (!result.pages.length) pages.append(element('p', 'Chưa có trang nào.'));
            pages.scrollTop = 0;
            status.textContent = '';
            if (result.pdf) {
                pdf = blob(result.pdf, 'application/pdf');
                byId('paper-print-save').hidden = byId('paper-print-open').hidden = false;
                status.textContent = 'Đã tạo ' + result.pages.length + ' trang.';
            }
        } catch (err) {
            status.className = 'paper-error';
            status.textContent = err.message;
        } finally {
            running = false;
            for (const button of buttons) button.disabled = false;
        }
    }

    byId('paper-open-print').addEventListener('click', () => {
        fill();
        follow();
        stale();
        status.textContent = '';
        notes.replaceChildren();
        pages.replaceChildren(element('p', 'Bấm Tạo PDF để xem bản in.', 'pe-meta'));
        dialog.showModal();
    });
    form.addEventListener('change', keep);
    form.addEventListener('submit', event => { event.preventDefault(); if (root.dataset.draw) run(''); });
    byId('paper-print-tex').addEventListener('click', () => run('tex'));
    byId('paper-print-save').addEventListener('click', () => pdf && download(pdf, fileName('.pdf')));
    byId('paper-print-open').addEventListener('click', () => {
        if (!pdf) return;
        const url = URL.createObjectURL(pdf);
        window.open(url, '_blank');
        setTimeout(() => URL.revokeObjectURL(url), 60000);
    });
};
