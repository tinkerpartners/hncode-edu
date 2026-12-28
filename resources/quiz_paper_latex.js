/* LaTeX project workspace of the Quiz editor: source, compile, PDF, questions. */
window.quizLatex = ctx => {
    'use strict';
    const {root, data, element, action, api, message, mark, byId} = ctx;
    const ACE = 'https://cdnjs.cloudflare.com/ajax/libs/ace/1.36.2/';
    const sessions = new Map();
    let ace;
    let editor;
    let file;
    let built = null;
    let builtFrom = '';
    let running = false;
    let timer = 0;
    let shown = 'one';
    let here = null;
    let readTimer = 0;
    let reading = false;
    const results = {one: null, all: null};
    const recent = new Map();
    const marks = new Map();
    let baseline = null;
    let zoom = 1;
    let followTimer = 0;

    function script(src) {
        return new Promise((done, fail) => {
            const node = document.createElement('script');
            node.src = src;
            node.onload = done;
            node.onerror = () => fail(new Error('Chưa tải được trình soạn mã. Kiểm tra mạng rồi thử lại.'));
            document.head.append(node);
        });
    }

    async function loadAce() {
        if (!window.ace?.edit) await script(ACE + 'ace.min.js');
        ace = window.ace;
        ace.config.set('basePath', ACE);
        if (!ace.require('ace/ext/language_tools')) await script(ACE + 'ext-language_tools.min.js');
    }

    const project = () => data._source;
    const names = () => Object.keys(project().files).sort((a, b) => (a === project().main ? -1 : b === project().main ? 1 : a.localeCompare(b)));
    const stamp = () => JSON.stringify([project().main, project().engine, project().files, project().images || {}]);

    const snippets = [
        ['Câu hỏi (problem)', '\\begin{problem}{01}\n{\n    Nội dung câu hỏi\n}\n\\end{problem}\n\n\\begin{proof}\n    Lời giải\n\\end{proof}\n\n\\begin{solution}{01}\n    {{{12}}}\n\\end{solution}\n'],
        ['Câu ex_test', '\\begin{ex}\n    Nội dung câu hỏi\n    \\choice\n    {\\True Phương án đúng}\n    {Phương án}\n    {Phương án}\n    {Phương án}\n    \\loigiai{Lời giải}\n\\end{ex}\n'],
        ['Câu exam', '\\question[1] Nội dung câu hỏi\n\\begin{choices}\n    \\CorrectChoice Phương án đúng\n    \\choice Phương án\n\\end{choices}\n'],
        ['Phân số', '\\frac{a}{b}'], ['Căn bậc hai', '\\sqrt{x}'], ['Hệ phương trình', '\\begin{cases}\n    x + y = 1 \\\\\n    x - y = 0\n\\end{cases}'],
        ['Tích phân', '\\int_{a}^{b} f(x)\\,dx'], ['Giới hạn', '\\lim_{x \\to 0}'], ['Tổng', '\\sum_{i=1}^{n}'],
        ['Ảnh', '\\begin{center}\n    \\includegraphics[width=8cm]{images/ten-anh.png}\n\\end{center}\n'],
        ['Hình TikZ', '\\begin{center}\n\\begin{tikzpicture}\n    \\draw (0,0) -- (3,0) -- (0,2) -- cycle;\n\\end{tikzpicture}\n\\end{center}\n'],
        ['Bảng', '\\begin{center}\n\\begin{tabular}{|c|c|c|}\n    \\hline\n    A & B & C \\\\ \\hline\n    1 & 2 & 3 \\\\ \\hline\n\\end{tabular}\n\\end{center}\n'],
        ['Danh sách', '\\begin{itemize}\n    \\item Mục\n\\end{itemize}\n'],
    ];

    const words = ('begin end section subsection subsection* textbf textit underline emph item includegraphics frac dfrac sqrt left right sum int lim infty leq geq neq times div cdot pi alpha beta gamma Delta angle perp parallel rightarrow Rightarrow Leftrightarrow mathbb mathbf text quad qquad draw node fill coordinate foreach choice choiceTF CorrectChoice question True shortans loigiai input include newcommand usepackage').split(' ');

    function useTheme() {
        const dark = document.querySelector('.paper-page').classList.contains('paper-dark');
        editor.setTheme(dark ? 'ace/theme/tomorrow_night' : 'ace/theme/chrome');
    }

    function sessionOf(name) {
        if (!sessions.has(name)) {
            const session = ace.createEditSession(project().files[name], 'ace/mode/latex');
            session.setUseWrapMode(true);
            session.setTabSize(2);
            session.setUndoManager(new ace.UndoManager());
            session.on('change', () => {
                keepRead();
                project().files[name] = session.getValue();
                mark();
                refreshState();
                schedule(1100);
                clearTimeout(readTimer);
                readTimer = setTimeout(autoRead, 2200);
            });
            sessions.set(name, session);
            placeMarks(name);
            foldHead(session);
        }
        return sessions.get(name);
    }

    // ---- which question the cursor is in
    const questions = () => data.sections.flatMap(s => s.groups.flatMap(g => g.questions));
    function placeMarks(name) {
        const session = sessions.get(name);
        if (!session) return;
        for (const item of marks.get(name) || []) item.anchor.detach();
        marks.set(name, questions().filter(q => q.source?.file === name && q.source.line).map(q => ({q, anchor: session.doc.createAnchor(q.source.line - 1, 0)})));
    }

    // The preamble is rarely what a teacher came to edit.
    function foldHead(session) {
        const last = session.getLength() - 1;
        for (let row = 0; row <= last; row++) {
            if (!/^\s*\\begin\{document\}/.test(session.getLine(row))) continue;
            if (row < 6) return;
            const {Range} = ace.require('ace/range');
            try { session.addFold('… phần khai báo', new Range(0, session.getLine(0).length, row - 1, session.getLine(row - 1).length)); } catch { /* already folded */ }
            return;
        }
    }

    function around(row) {
        const list = [...(marks.get(file) || [])].sort((a, b) => a.anchor.row - b.anchor.row);
        if (!list.length) return null;
        let at = list.findIndex((item, i) => item.anchor.row <= row && (i + 1 === list.length || list[i + 1].anchor.row > row));
        if (at < 0) at = 0;
        const session = sessions.get(file);
        let to = at + 1 < list.length ? list[at + 1].anchor.row : session.getLength();
        for (let i = list[at].anchor.row; i < to; i++) if (/^\s*\\end\{document\}/.test(session.getLine(i))) to = i;
        return {q: list[at].q, from: list[at].anchor.row, to};
    }

    // Only the current question is kept; every other line of the body goes blank, so line numbers stay true.
    function oneProject(spot) {
        const {main, files} = project();
        const keep = /^\s*\\(?:(?:re)?newcommand|providecommand|def|setlength|setcounter|definecolor|tikzset|pgfplotsset|tcbset|newtcolorbox|newenvironment|usetikzlibrary|(?:begin|end)\{questions\})/;
        const blank = (text, from, to, inBody, extra) => {
            const lines = text.split('\n');
            const open = inBody ? lines.findIndex(line => /\\begin\{document\}/.test(line)) : -1;
            let close = inBody ? lines.findIndex(line => /\\end\{document\}/.test(line)) : lines.length;
            if (close < 0) close = lines.length;
            let depth = 0;
            let within = false;
            // Definitions inside an environment belong to another question.
            let nested = 0;
            const level = lines.map((line, i) => {
                const now = nested;
                if (i > open) for (const m of line.replace(/%.*$/, '').matchAll(/\\(begin|end)\{([A-Za-z*]+)\}/g)) {
                    if (!/^(?:document|questions|multicols\*?)$/.test(m[2])) nested = Math.max(0, nested + (m[1] === 'begin' ? 1 : -1));
                }
                return now;
            });
            return lines.map((line, i) => {
                if (i <= open || i >= close || (i >= from && i < to)) return line;
                // A definition may run over several lines.
                const starts = level[i] === 0 && keep.test(line);
                if (!within && !starts && !extra?.test(line)) return '';
                if (within || (starts && !/\\(?:begin|end)\{questions\}/.test(line))) {
                    const bare = line.replace(/\\[{}%\\]/g, '').replace(/%.*$/, '');
                    depth = Math.max(0, depth + (bare.match(/\{/g) || []).length - (bare.match(/\}/g) || []).length);
                    within = depth > 0 || /^\s*[{[]/.test(lines[i + 1] || '');
                }
                return line;
            }).join('\n');
        };
        if (!/\\begin\{document\}/.test(files[main] || '')) return null;
        const copy = {...files};
        if (file === main) copy[main] = blank(files[main], spot.from, spot.to, true);
        else {
            const stem = file.replace(/\.tex$/i, '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
            const call = new RegExp('\\\\(?:input|include|subfile)\\s*\\{(?:\\./)?' + stem + '(?:\\.tex)?\\}');
            if (!call.test(files[main])) return null;
            copy[main] = blank(files[main], -1, -1, true, call);
            copy[file] = blank(files[file], spot.from, spot.to, false);
        }
        return {...project(), files: copy};
    }

    function schedule(wait) {
        clearTimeout(timer);
        if (byId('tex-auto')?.checked && root.dataset.draw) timer = setTimeout(() => compile(true), wait);
    }

    function follow() {
        if (!editor) return;
        const spot = around(editor.getCursorPosition().row);
        if (!spot || spot.q === here) return;
        here = spot.q;
        ctx.follow(here);
        if (shown === 'one') schedule(350);
        refreshState();
    }

    // Remember the source that the questions were last read from.
    function keepRead() {
        if (!data._sourceRead) data._sourceRead = {main: project().main, files: {...project().files}, images: {...project().images}};
    }

    function openFile(name, line = 0) {
        if (!project().files[name] && project().files[name] !== '') name = project().main;
        file = name;
        editor.setSession(sessionOf(name));
        markProblems();
        drawFiles();
        if (line) {
            editor.gotoLine(line, 0, true);
            editor.session.addGutterDecoration?.(line - 1, 'tex-here');
            setTimeout(() => editor.session.removeGutterDecoration?.(line - 1, 'tex-here'), 1500);
        }
        editor.focus();
        setTimeout(follow, 0);
    }

    function drawFiles() {
        const list = byId('tex-files');
        list.replaceChildren();
        for (const name of names()) {
            const button = action(name, () => openFile(name), 'tex-file');
            button.setAttribute('aria-current', name === file);
            if (name === project().main) button.append(element('small', ' chính'));
            const errors = (built?.problems || []).filter(p => p.file === name && p.level === 'error').length;
            if (errors) button.append(element('b', String(errors)));
            list.append(button);
        }
        const pictures = Object.keys(project().images || {}).sort((a, b) => a.localeCompare(b, 'vi', {numeric: true}));
        if (pictures.length) {
            const box = element('details', null, 'pe-menu pe-menu-end tex-pictures');
            const choices = element('div', null, 'pe-menu-list');
            for (const name of pictures) choices.append(action(name, () => {
                box.open = false;
                editor.insert('\\includegraphics[width=8cm]{' + name + '}');
                editor.focus();
            }, 'paper-quiet'));
            box.append(element('summary', 'Ảnh (' + pictures.length + ')'), choices);
            list.append(box);
        }
    }

    function validName(name, endings) {
        return /^(?!.*(?:^|\/)\.)[\w .,()+@-]{1,80}(?:\/[\w .,()+@-]{1,80}){0,7}$/.test(name) && endings.test(name);
    }

    function addFile() {
        const name = window.prompt('Tên tệp mới, ví dụ chuong1.tex', 'phan2.tex');
        if (!name) return;
        if (!validName(name, /\.(tex|sty|cls|bib)$/i) || project().files[name] !== undefined) { message('Tên tệp không hợp lệ hoặc đã có.', true); return; }
        keepRead();
        project().files[name] = '';
        mark();
        openFile(name);
    }

    function removeFile() {
        if (file === project().main) { message('Không xóa được file chính. Chọn file chính khác trước.', true); return; }
        if (!window.confirm('Xóa ' + file + ' khỏi project?')) return;
        keepRead();
        delete project().files[file];
        sessions.delete(file);
        mark();
        openFile(project().main);
    }

    async function addImage(picked) {
        const name = window.prompt('Tên ảnh trong project', 'images/' + picked.name.replace(/[^\w.-]/g, '_'));
        if (!name) return;
        if (!validName(name, /\.(png|jpe?g)$/i)) { message('Ảnh dùng tên .png hoặc .jpg, không dấu.', true); return; }
        try {
            const fd = new FormData();
            fd.append('image', picked);
            const result = await api(root.dataset.import, fd);
            keepRead();
            project().images = {...project().images, [name]: /asset:[0-9a-f-]{36}/.exec(result.image)[0]};
            mark();
            drawFiles();
            refreshState();
            clearTimeout(readTimer);
            readTimer = setTimeout(autoRead, 300);
            message('Đã thêm ' + name + '. Bấm tên ảnh để chèn.');
        } catch (err) { message(err.message, true); }
    }

    function refreshState() {
        const node = byId('tex-state');
        if (!node) return;
        const stale = built && builtFrom !== stamp();
        const errors = built?.problems.filter(p => p.level === 'error').length || 0;
        node.textContent = running ? 'Đang dựng…' : !built ? '' : stale ? 'Đã sửa, chưa dựng lại' : errors ? errors + ' lỗi' : 'Không lỗi';
        node.classList.toggle('is-ok', !running && Boolean(built) && !stale && !errors);
        node.classList.toggle('is-bad', !running && errors > 0);
        byId('tex-read').hidden = !data._sourceRead;
    }

    function markProblems() {
        for (const [name, session] of sessions) {
            session.setAnnotations((built?.problems || []).filter(p => p.file === name && p.line).map(p => ({row: p.line - 1, column: 0, text: p.text + (p.near ? '\n' + p.near : ''), type: p.level === 'error' ? 'error' : 'warning'})));
        }
    }

    const explain = [
        [/Option clash for package (\S+)/, 'Gói được nạp hai lần với tùy chọn khác nhau. Gộp vào một dòng \\usepackage.'],
        [/Undefined control sequence/, 'Lệnh chưa được định nghĩa. Kiểm tra chính tả hoặc gói còn thiếu.'],
        [/Missing \$ inserted/, 'Thiếu dấu $ quanh công thức.'],
        [/Missing [{}] inserted|Extra [{}]|Runaway argument|File ended while/, 'Dấu ngoặc { } chưa cân.'],
        [/File `?[^']*' not found/, 'Thiếu tệp hoặc gói này trong project.'],
        [/Environment (\S+) undefined/, 'Môi trường chưa được định nghĩa.'],
        [/\\begin\{[^}]*\}.*ended by/, '\\begin và \\end không khớp tên.'],
        [/Misplaced alignment tab/, 'Dấu & đặt ngoài bảng, hoặc cần viết \\&.'],
        [/Unicode character/, 'Ký tự lạ. Thử đổi bộ biên dịch sang XeLaTeX.'],
    ];

    function showProblems() {
        const box = byId('tex-problems');
        box.replaceChildren();
        if (!built) { box.hidden = true; return; }
        const errors = built.problems.filter(p => p.level === 'error');
        const warnings = built.problems.filter(p => p.level !== 'error');
        box.hidden = !errors.length && !warnings.length && !built.timeout && built.pages.length > 0;
        if (box.hidden) return;
        const head = element('summary', built.timeout ? 'Dừng vì quá thời gian' : errors.length ? errors.length + ' lỗi' + (warnings.length ? ', ' + warnings.length + ' cảnh báo' : '') : warnings.length + ' cảnh báo');
        const fold = element('details');
        fold.open = errors.length > 0 || built.timeout;
        fold.append(head);
        const list = element('ul');
        for (const p of [...errors, ...warnings].slice(0, 60)) {
            const row = element('li');
            const open = action((p.file || project().main) + (p.line ? ':' + p.line : ''), () => openFile(p.file, p.line), 'paper-quiet');
            const note = explain.find(([pattern]) => pattern.test(p.text));
            row.append(open, element('span', note ? note[1] : p.text));
            if (note) row.append(element('small', p.text + (p.near ? ' · ' + p.near : '')));
            list.append(row);
        }
        const log = element('details');
        log.append(element('summary', 'Nhật ký TeX'), element('pre', built.log));
        fold.append(list, log);
        box.append(fold);
    }

    async function compile(auto = false, whole = shown === 'all') {
        if (!editor) return;
        if (running) { if (auto) timer = setTimeout(() => compile(true, whole), 700); return; }
        clearTimeout(timer);
        const spot = whole ? null : around(editor.getCursorPosition().row);
        const part = spot && oneProject(spot);
        if (!whole && !part) {
            if (auto) return;
            whole = true;
        }
        if (shown !== 'questions' || !auto) setShown(whole ? 'all' : 'one');
        const slot = whole ? 'all' : 'one';
        const sent = stamp();
        const source = part || project();
        const key = JSON.stringify([source.main, source.engine, source.files, source.images || {}]);
        const take = result => {
            const old = results[slot]?.result;
            const bad = !result.pages.length && old;
            results[slot] = {result: bad && slot === 'all' ? {...result, pages: old.pages, sizes: old.sizes, boxes: old.boxes, files: old.files} : result, from: sent};
            recent.delete(key);
            recent.set(key, result);
            if (recent.size > 30) recent.delete(recent.keys().next().value);
            pickResult();
        };
        if (recent.has(key)) { take(recent.get(key)); return; }
        running = true;
        byId('tex-compile').disabled = true;
        refreshState();
        try {
            const result = await api(root.dataset.save, {action: 'compile', paper: {_source: source}});
            take(result);
            if (slot === 'one' && here && spot.q !== here) schedule(100);
            if (!auto) message(result.problems.some(p => p.level === 'error') ? 'Biên dịch xong, có lỗi.' : 'Biên dịch xong.', result.problems.some(p => p.level === 'error'));
        } catch (err) {
            if (auto && /Đang biên dịch/.test(err.message)) timer = setTimeout(() => compile(true, whole), 2500);
            else {
                byId('tex-pdf')?.replaceChildren(element('p', err.message, 'paper-error'));
                message(err.message, true);
            }
        } finally {
            running = false;
            if (byId('tex-compile')) byId('tex-compile').disabled = false;
            refreshState();
        }
    }

    // The viewer, the problem list and the gutter follow the result that is on screen.
    function pickResult() {
        const held = results[shown === 'all' ? 'all' : 'one'];
        built = held?.result || null;
        builtFrom = held?.from || '';
        if (!editor) return;
        showPages();
        showProblems();
        markProblems();
        drawFiles();
        refreshState();
    }

    function showPages() {
        const view = byId('tex-pdf');
        const top = view.scrollTop;
        view.replaceChildren();
        if (!built?.pages.length) {
            view.append(element('p', !root.dataset.draw ? 'Máy chủ chưa bật dịch vụ biên dịch LaTeX.' : built ? 'Chưa dựng được. Xem danh sách lỗi ở khung trái.' : shown === 'all' ? 'Bấm Dựng cả đề.' : 'Đặt con trỏ vào một câu để xem câu đó.', 'pe-empty'));
            return;
        }
        built.pages.forEach((page, index) => {
            const sheet = element('div', null, 'tex-page');
            sheet.style.width = (zoom * 100) + '%';
            if (shown === 'one') cropLater(sheet);
            const picture = element('img');
            picture.alt = 'Trang ' + (index + 1);
            picture.src = 'data:image/png;base64,' + page;
            sheet.append(picture, element('span', (index + 1) + ' / ' + built.pages.length, 'tex-number'));
            sheet.addEventListener('click', event => {
                const size = built.sizes[index];
                if (!size) return;
                const box = picture.getBoundingClientRect();
                toSource(index + 1, (event.clientX - box.left) / box.width * size[0], (event.clientY - box.top) / box.height * size[1]);
            });
            view.append(sheet);
        });
        view.scrollTop = top;
    }

    // One question rarely fills a sheet: hide the empty foot of the page.
    function cropLater(sheet) {

        requestAnimationFrame(() => {
            const picture = sheet.querySelector('img');
            const cut = () => {
                const w = 160, h = Math.round(w * picture.naturalHeight / picture.naturalWidth);
                const canvas = document.createElement('canvas');
                canvas.width = w;
                canvas.height = h;
                const pen = canvas.getContext('2d', {willReadFrequently: true});
                pen.drawImage(picture, 0, 0, w, h);
                const ink = pen.getImageData(0, 0, w, h).data;
                const filled = row => { for (let x = 0; x < w; x++) if (ink[(row * w + x) * 4 + 1] < 225) return true; return false; };
                let last = Math.floor(h * 0.955);
                while (last > 0 && !filled(last)) last--;
                sheet.style.aspectRatio = w + ' / ' + Math.min(h, last + 8);
                sheet.style.overflow = 'hidden';
            };
            if (picture.complete && picture.naturalWidth) cut(); else picture.addEventListener('load', cut, {once: true});
        });

    }

    function toSource(page, x, y) {
        let best = null;
        for (const [p, f, line, left, up, down] of built.boxes) {
            if (p !== page || !built.files[f]?.endsWith('.tex') || project().files[built.files[f]] === undefined) continue;
            const dy = y < up ? up - y : y > down ? y - down : 0;
            const dx = x < left ? (left - x) / 4 : 0;
            const score = dy * 3 + dx + (down - up) / 50;
            if (!best || score < best.score) best = {score, f, line};
        }
        if (best) openFile(built.files[best.f], best.line);
        else message('Chưa tìm được dòng nguồn cho vị trí này.');
    }

    function toPage() {
        setShown('all');
        if (!built?.boxes.length) { compile(false, true); return; }
        setShown('all');
        const index = built.files.indexOf(file);
        const row = editor.getCursorPosition().row + 1;
        let best = null;
        for (const [page, f, line, , up, down] of built.boxes) {
            if (f !== index) continue;
            const score = line >= row ? line - row : (row - line) * 1.5;
            if (!best || score < best.score) best = {score, page, up, down};
        }
        if (!best) { message('Dòng này chưa có trong PDF.'); return; }
        const view = byId('tex-pdf');
        const sheet = view.querySelectorAll('.tex-page')[best.page - 1];
        const size = built.sizes[best.page - 1];
        if (!sheet || !size) return;
        const scale = sheet.querySelector('img').clientHeight / size[1];
        view.scrollTop = sheet.offsetTop - view.offsetTop + best.up * scale - view.clientHeight / 3;
        const flash = element('i', null, 'tex-flash');
        flash.style.top = best.up * scale + 'px';
        flash.style.height = Math.max(14, (best.down - best.up) * scale) + 'px';
        sheet.append(flash);
        setTimeout(() => flash.remove(), 1800);
    }

    async function savePdf() {
        try {
            message('Đang tạo PDF…');
            const result = await api(root.dataset.save, {action: 'compile', want: 'pdf', paper: {_source: project()}});
            if (!result.pdf) throw new Error('Chưa tạo được PDF. Sửa lỗi rồi thử lại.');
            const raw = Uint8Array.from(atob(result.pdf), c => c.charCodeAt(0));
            const link = element('a');
            link.href = URL.createObjectURL(new Blob([raw], {type: 'application/pdf'}));
            link.download = project().main.split('/').pop().replace(/\.tex$/i, '') + '.pdf';
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href), 5000);
            message('Đã tạo PDF.');
        } catch (err) { message(err.message, true); }
    }

    // ---- questions: three-way merge between last read source, new source and manual edits
    const {flat} = window.quizLatexMerge;
    let readBase = null;
    let readStamp = null;

    async function parse(source) {
        const fd = new FormData();
        fd.set('latex_source', JSON.stringify(source));
        return api(root.dataset.import, fd);
    }

    // Questions follow the source while nothing is lost; anything else waits for the teacher.
    async function autoRead() {
        if (byId('tex-merge') && !byId('tex-merge').hidden) return;
        if (!editor || !data._sourceRead || reading) { if (reading) readTimer = setTimeout(autoRead, 1500); return; }
        reading = true;
        const sent = stamp();
        try {
            const result = await planRead();
            if (!editor) return;
            if (stamp() !== sent) { readTimer = setTimeout(autoRead, 1200); return; }
            const risky = result.removed.length || result.plan.some(p => p.manual) || result.fresh.warnings.length > result.old.warnings.length;
            if (risky) byId('tex-read').dataset.need = '1';
            else {
                delete byId('tex-read').dataset.need;
                applyMerge(result.plan, result.current, result.fresh, true);
            }
            refreshState();
        } catch { if (byId('tex-read')) { byId('tex-read').dataset.need = '1'; refreshState(); } } finally { reading = false; }
    }

    async function planRead() {
            const sent = stamp();
            const [old, fresh] = await Promise.all([
                baseline || parse({...project(), ...data._sourceRead}),
                parse(project()),
            ]);
            baseline = old;
            readBase = old.paper;
            readStamp = sent;
            const result = window.quizLatexMerge.plan(old.paper, fresh.paper, data);
            return {old, fresh, ...result};
    }

    async function readQuestions() {
        if (reading) { message('Đang đọc nguồn, vui lòng chờ.'); return; }
        reading = true;
        const panel = byId('tex-merge');
        panel.hidden = false;
        panel.replaceChildren(element('p', 'Đang đọc lại câu hỏi từ nguồn…'));
        try {
            const result = await planRead();
            showMerge(panel, result.plan, result.removed, result.current, result.fresh);
        } catch (err) { panel.replaceChildren(element('p', err.message, 'paper-error'), action('Đóng', () => { panel.hidden = true; })); } finally { reading = false; }
    }

    function showMerge(panel, plan, removed, current, fresh) {
        const changed = plan.filter(p => p.kind === 'changed');
        const added = plan.filter(p => p.kind === 'added');
        panel.replaceChildren(element('strong', 'Cập nhật câu hỏi từ nguồn'));
        panel.append(element('p', changed.length + ' câu đổi · ' + added.length + ' câu mới · ' + removed.length + ' câu bị bỏ · ' + (plan.length - changed.length - added.length) + ' câu giữ nguyên'));
        const list = element('ul');
        for (const item of [...changed, ...added]) {
            const row = element('li');
            row.append(action('Câu ' + item.q.id, () => openFile(item.q.source?.file || project().main, item.q.source?.line || 1), 'paper-quiet'),
                element('span', (item.kind === 'added' ? 'mới · ' : '') + item.q.body.replace(/\s+/g, ' ').slice(0, 90)));
            if (item.manual) {
                const keep = element('label', item.deleted ? 'Giữ việc đã xoá câu trong trình soạn' : 'Giữ các trường xung đột đã sửa tay', 'paper-check');
                const box = element('input');
                box.type = 'checkbox';
                box.checked = true;
                box.addEventListener('change', () => { item.keep = box.checked; });
                item.keep = true;
                row.append(element('small', 'Trùng thay đổi: ' + item.conflicts.join(', ')));
                keep.prepend(box);
                row.append(keep);
            }
            list.append(row);
        }
        for (const key of removed) list.append(element('li', 'Bỏ câu ' + key));
        for (const text of fresh.warnings.slice(0, 3)) list.append(element('li', text));
        panel.append(list);
        const bar = element('div', null, 'paper-inline');
        bar.append(action('Cập nhật', () => applyMerge(plan, current, fresh), 'paper-primary'), action('Để sau', () => { panel.hidden = true; }));
        panel.append(bar);
    }

    function applyMerge(plan, current, fresh, quiet = false) {
        if (readStamp !== stamp()) { message('Nguồn đã thay đổi. Bấm Xem thay đổi câu hỏi để đọc bản mới.', true); return; }
        const before = data.sections;
        const oldTikz = data._tikz;
        const oldReview = data._ai_review;
        const contextSame = window.quizLatexMerge.sameDrawingContext({...project(), ...data._sourceRead}, project(), readBase._tikz, fresh.paper._tikz);
        const pictures = new Map();
        for (const m of (contextSame ? JSON.stringify(before) : '').matchAll(/!\[Hình ([0-9a-f]{4}-\d{1,3})\]\((asset:[0-9a-f-]{36})\)/g)) pictures.set(m[1], m[0]);

        const old = new Map(before.map(s => [s.id, s]));
        for (const item of plan) {
            if (item.deleted && item.keep !== false) {
                item.g.questions.splice(item.g.questions.indexOf(item.q), 1);
                continue;
            }
            let q = item.q;
            const now = item.from && current.get(item.from);
            if (now) q = window.quizLatexMerge.question(item.base, q, now, item.keep !== false).q;
            // Invalidated pictures return to markers and are drawn in the new context.
            const pictureText = value => typeof value === 'string' ? value.replace(/!\[Hình ([0-9a-f]{4}-\d{1,3})\]\(asset:[0-9a-f-]{36}\)/g, (image, id) => contextSame ? image : '[HÌNH TIKZ ' + id + ']').replace(/\[HÌNH TIKZ ([0-9a-f]{4}-\d{1,3})\]/g, (mark, id) => pictures.get(id) || mark) : value;
            q = {...q, body: pictureText(q.body), explanation: pictureText(q.explanation)};
            for (const field of ['options', 'targets']) if (q[field]) q[field] = q[field].map(o => ({...o, text: pictureText(o.text)}));
            ctx.settle(q);
            item.g.questions[item.g.questions.indexOf(item.q)] = q;
        }
        data.sections = fresh.paper.sections.map(s => {
            const kept = old.get(s.id);
            const base = readBase.sections.find(item => item.id === s.id);
            if (!kept || !base) return s;
            const metadata = item => Object.fromEntries(Object.entries(item).filter(([key]) => key !== 'groups'));
            for (const group of s.groups) {
                const bg = base.groups.find(g => g.id === group.id);
                const cg = kept.groups.find(g => g.id === group.id);
                if (bg && cg) {
                    const strip = g => Object.fromEntries(Object.entries(g).filter(([key]) => key !== 'questions'));
                    Object.assign(group, window.quizLatexMerge.question(strip(bg), strip(group), strip(cg)).q);
                }
            }
            return {...window.quizLatexMerge.question(metadata(base), metadata(s), metadata(kept)).q, groups: s.groups};
        });
        window.quizLatexMerge.preserveAdditions(data.sections, before, readBase);
        data.sections = data.sections.map(s => ({...s, groups: s.groups.filter(g => g.questions.length)})).filter(s => s.groups.length);
        delete data._ai_review;
        const codes = {...oldTikz, ...fresh.paper._tikz};
        for (const [id, code] of Object.entries(oldTikz || {})) if (readBase._tikz?.[id] === fresh.paper._tikz?.[id]) codes[id] = code;
        const referenced = new Set([...JSON.stringify(data.sections).matchAll(/(?:HÌNH TIKZ |Hình )([a-z0-9]{4}-\d{1,3})/g)].map(m => m[1]));
        data._tikz = Object.fromEntries(Object.entries(codes).filter(([id]) => referenced.has(id)));
        project().warnings = fresh.paper._source.warnings;
        const read = data._sourceRead;
        delete data._sourceRead;
        baseline = null;
        byId('tex-merge').hidden = true;
        delete byId('tex-read').dataset.need;
        ctx.merged(before, () => { data._sourceRead = read; data._tikz = oldTikz; data._ai_review = oldReview; refreshState(); }, quiet);
        for (const name of sessions.keys()) placeMarks(name);
        here = null;
        follow();
        refreshState();
        if (!quiet) message('Đã cập nhật các trường thay đổi; giữ câu thêm tay.' + (!contextSame ? ' Hình được dựng lại khi ngữ cảnh LaTeX thay đổi.' : ''));
    }

    function setShown(name) {
        shown = name;
        for (const button of root.querySelectorAll('[data-tex-view]')) button.setAttribute('aria-pressed', button.dataset.texView === name);
        byId('tex-pdf').hidden = name === 'questions';
        byId('tex-pdf').classList.toggle('is-one', name === 'one');
        byId('tex-tools').hidden = name !== 'all';
        byId('paper-sections').hidden = name !== 'questions';
        byId('paper-only-current').closest('label').hidden = name !== 'questions';
        pickResult();
        if (name === 'questions' && here) ctx.follow(here);
    }

    // Same palette as the question editor; places to fill become tab stops.
    function insertMath(tex) {
        const pos = editor.getCursorPosition();
        const before = editor.session.getTextRange({start: {row: Math.max(0, pos.row - 12), column: 0}, end: pos});
        const open = before.replace(/\\[$\\]/g, '').replace(/%.*$/gm, '');
        const inside = (open.split('$').length - 1) % 2 === 1 || /\\\[(?![\s\S]*\\\])|\\\((?![\s\S]*\\\))/.test(before) || /\\begin\{(?:align|equation|gather|cases|aligned)\*?\}(?![\s\S]*\\end\{(?:align|equation|gather|cases|aligned)\*?\})/.test(before);
        let n = 0;
        const body = tex.replace(/\\/g, '\\\\').replace(/\$/g, '\\$').replace(/□/g, () => '\u0001' + (++n) + '\u0002').replace(/\u0001(\d+)\u0002/g, '$${$1}');
        editor.insertSnippet((inside ? '' : '\\$') + body + (inside ? '' : '\\$') + '$0');
        editor.focus();
    }

    function goto(q) {
        if (!editor) return;
        for (const [name, list] of marks) {
            const item = list.find(m => m.q === q);
            if (item && project().files[name] !== undefined) { openFile(name, item.anchor.row + 1); return; }
        }
        if (q.source) openFile(q.source.file, q.source.line);
    }

    async function open(location) {
        const pane = byId('paper-pane');
        pane.replaceChildren(element('p', 'Đang mở trình soạn LaTeX…', 'pe-meta'));
        try { await loadAce(); } catch (err) { pane.replaceChildren(element('p', err.message, 'paper-error')); return; }
        if (ctx.scope() !== 'l') return;
        project().images ||= {};
        pane.replaceChildren();
        const bar = element('div', null, 'tex-bar');
        const run = element('div', null, 'tex-run');
        const one = action('Dựng câu này', () => compile(false, false), 'paper-primary');
        one.id = 'tex-compile';
        one.title = 'Ctrl + Enter';
        const all = action('Cả đề', () => compile(false, true));
        all.title = 'Ctrl + Shift + Enter';
        run.append(one, all);
        const auto = element('label', 'Tự động', 'paper-check');
        const box = element('input');
        box.type = 'checkbox';
        box.id = 'tex-auto';
        try { box.checked = localStorage.getItem('hncode-tex-auto') !== '0'; } catch { /* optional */ }
        box.addEventListener('change', () => { try { localStorage.setItem('hncode-tex-auto', box.checked ? '1' : '0'); } catch { /* optional */ } });
        auto.prepend(box);
        const read = action('Xem thay đổi câu hỏi', readQuestions);
        read.id = 'tex-read';
        const sync = action('→ PDF', toPage, 'paper-quiet');
        sync.title = 'Tới vị trí con trỏ trong PDF cả đề (Ctrl + Alt + J)';
        const symbols = window.quizMath.palette(insertMath);
        symbols.hidden = true;
        const sigma = action('∑ Công cụ Toán', () => {
            symbols.hidden = !symbols.hidden;
            sigma.setAttribute('aria-pressed', String(!symbols.hidden));
            editor.resize();
        }, 'paper-quiet');
        sigma.setAttribute('aria-pressed', String(!symbols.hidden));
        const insert = element('details', null, 'pe-menu');
        insert.append(element('summary', 'Chèn'));
        const choices = element('div', null, 'pe-menu-list');
        for (const [label, text] of [...snippets, ...window.quizMath.drawings.map(([name, code]) => ['Hình: ' + name, '\\begin{center}\n' + code + '\n\\end{center}\n'])]) choices.append(action(label, () => { insert.open = false; editor.insert(text); editor.focus(); }, 'paper-quiet'));
        insert.append(choices);
        const more = element('details', null, 'pe-menu pe-menu-end');
        const summary = element('summary', '⋯');
        summary.setAttribute('aria-label', 'Thao tác với project');
        const picker = element('input');
        picker.type = 'file';
        picker.accept = 'image/png,image/jpeg';
        picker.hidden = true;
        picker.addEventListener('change', () => { if (picker.files[0]) addImage(picker.files[0]); picker.value = ''; });
        const tools = element('div', null, 'pe-menu-list');
        const close = fn => () => { more.open = false; fn(); };
        tools.append(action('Thêm tệp', close(addFile), 'paper-quiet'), action('Thêm ảnh', close(() => picker.click()), 'paper-quiet'),
            action('Đặt tệp này làm file chính', close(() => { if (!file.endsWith('.tex')) return; keepRead(); project().main = file; mark(); drawFiles(); refreshState(); }), 'paper-quiet'),
            action('Xóa tệp này', close(removeFile), 'paper-quiet paper-danger'), action('Tải PDF', close(savePdf), 'paper-quiet'),
            action('Đổi bộ biên dịch', close(() => { project().engine = project().engine === 'xelatex' ? 'pdflatex' : 'xelatex'; mark(); refreshState(); message('Dùng ' + (project().engine === 'xelatex' ? 'XeLaTeX' : 'pdfLaTeX') + '.'); }), 'paper-quiet'));
        more.append(summary, tools);
        const state = element('span', '', 'pe-meta');
        state.id = 'tex-state';
        bar.append(run, auto, sigma, insert, read, state, sync, more, picker);
        const files = element('div', null, 'tex-files');
        files.id = 'tex-files';
        const host = element('div', null, 'tex-editor');
        const merge = element('div', null, 'tex-merge');
        merge.id = 'tex-merge';
        merge.hidden = true;
        const problems = element('div', null, 'tex-problems');
        problems.id = 'tex-problems';
        problems.hidden = true;
        pane.append(bar, symbols, files, merge, host, problems);
        editor = ace.edit(host);
        editor.setOptions({fontSize: 14, showPrintMargin: false, enableBasicAutocompletion: true, enableLiveAutocompletion: true, scrollPastEnd: 0.3});
        editor.completers = [{getCompletions: (e, s, pos, prefix, done) => done(null, words.map(word => ({caption: '\\' + word, value: word, meta: 'LaTeX', score: 10})))}];
        editor.commands.addCommand({name: 'compile', bindKey: {win: 'Ctrl-Enter', mac: 'Command-Enter'}, exec: () => compile(false, false)});
        editor.commands.addCommand({name: 'compileAll', bindKey: {win: 'Ctrl-Shift-Enter', mac: 'Command-Shift-Enter'}, exec: () => compile(false, true)});
        editor.on('changeSelection', () => { clearTimeout(followTimer); followTimer = setTimeout(follow, 90); });
        editor.on('changeSession', () => editor.selection.on('changeCursor', () => { clearTimeout(followTimer); followTimer = setTimeout(follow, 90); }));
        editor.commands.addCommand({name: 'sync', bindKey: {win: 'Ctrl-Alt-J', mac: 'Command-Alt-J'}, exec: toPage});
        useTheme();
        openFile(location?.file || file || project().main, location?.line || 0);
        showViewer();
        here = null;
        const start = ctx.selected();
        if (!location && start) goto(start);
        follow();
        if (!here) schedule(200);
        if (data._sourceRead) readTimer = setTimeout(autoRead, 300);
        refreshState();
    }

    function showViewer() {
        const head = root.querySelector('.pe-view-head');
        let box = byId('tex-viewer');
        if (!box) {
            box = element('div', null, 'paper-inline');
            box.id = 'tex-viewer';
            for (const [name, label] of [['one', 'Câu này'], ['all', 'PDF cả đề'], ['questions', 'Học sinh thấy']]) {
                const button = action(label, () => setShown(name));
                button.dataset.texView = name;
                box.append(button);
            }
            const tools = element('span', null, 'paper-inline');
            tools.id = 'tex-tools';
            for (const [label, title, step] of [['−', 'Thu nhỏ', -0.15], ['+', 'Phóng to', 0.15]]) {
                const button = action(label, () => { zoom = Math.min(2.2, Math.max(0.4, zoom + step)); for (const sheet of root.querySelectorAll('.tex-page')) sheet.style.width = (zoom * 100) + '%'; }, 'paper-quiet');
                button.setAttribute('aria-label', title);
                tools.append(button);
            }
            box.append(tools);
            head.prepend(box);
            const view = element('div', null, 'tex-pdf');
            view.id = 'tex-pdf';
            view.append(element('p', root.dataset.draw ? 'Bấm Biên dịch để tạo PDF.' : 'Máy chủ chưa bật dịch vụ biên dịch LaTeX.', 'pe-empty'));
            byId('paper-sections').before(view);
        }
        box.hidden = false;
        root.classList.add('is-tex');
        window.scrollTo(0, 0);
        window.dispatchEvent(new Event('resize'));
        setShown(shown);
    }

    function leave() {
        root.classList.remove('is-tex');
        if (byId('tex-viewer')) {
            byId('tex-viewer').hidden = true;
            byId('tex-pdf').hidden = true;
        }
        byId('paper-sections').hidden = false;
        byId('paper-only-current').closest('label').hidden = false;
        editor?.destroy();
        editor = null;
        sessions.clear();
        marks.clear();
        clearTimeout(timer);
        clearTimeout(readTimer);
    }

    function reset() {
        built = null;
        results.one = results.all = null;
        recent.clear();
        marks.clear();
        baseline = null;
        sessions.clear();
        delete data._sourceRead;
    }

    const template = '\\documentclass[12pt]{article}\n\\usepackage[utf8]{inputenc}\n\\usepackage[utf8]{vietnam}\n\\usepackage[margin=2cm]{geometry}\n\\usepackage{amsmath,amssymb,graphicx,tikz}\n\\usepackage[most]{tcolorbox}\n\\newtcolorbox{problem}[2][]{breakable,colback=blue!2!white,colframe=blue!50!black,title={Câu #2},#1}\n\\newenvironment{proof}{\\par\\textbf{Lời giải.} }{\\par}\n\\newenvironment{solution}[1]{\\par\\textbf{Đáp án: }}{\\par\\bigskip}\n\\begin{document}\n\n\\section*{Phần I}\n\n\\begin{problem}{01}\n{\n    Tính $\\frac{1}{2} + \\frac{1}{2}$.\n}\n\\end{problem}\n\n\\begin{proof}\n    Hai nửa bằng một.\n\\end{proof}\n\n\\begin{solution}{01}\n    {{{1}}}\n\\end{solution}\n\n\\end{document}\n';

    function start() {
        data._source = {format: 'latex', main: 'main.tex', files: {'main.tex': template}, images: {}, warnings: []};
        data._sourceRead = {main: 'main.tex', files: {'main.tex': '\\documentclass{article}\\begin{document}\\question x\\end{document}'}, images: {}};
        baseline = {paper: {sections: []}, warnings: []};
        mark();
    }

    return {open, leave, start, reset, goto, refresh: () => editor && useTheme()};
};
