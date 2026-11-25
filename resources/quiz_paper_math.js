/* Maths tools shared by the question editor and the LaTeX workspace. */
window.quizMath = (() => {
    'use strict';
    // □ is a place to fill in.
    const groups = [
        ['Cơ bản', ['\\dfrac{□}{□}', '\\sqrt{□}', '\\sqrt[□]{□}', '□^{□}', '□_{□}', '\\left(□\\right)', '\\left|□\\right|', '\\pm', '\\cdot', '\\times', ':', '\\%', '\\ldots', '\\infty', '\\text{□}']],
        ['So sánh', ['=', '\\neq', '\\le', '\\ge', '\\approx', '\\equiv', '\\Rightarrow', '\\Leftrightarrow', '\\to', '\\mid', '\\vdots', '\\sim', '\\forall', '\\exists']],
        ['Tập hợp', ['\\in', '\\notin', '\\subset', '\\cup', '\\cap', '\\setminus', '\\varnothing', '\\mathbb{R}', '\\mathbb{Z}', '\\mathbb{N}', '\\mathbb{Q}', '\\left\\{□\\right\\}', '\\left[□;□\\right]', '\\left(□;□\\right]', '\\mathrm{C}_{□}^{□}', '\\mathrm{A}_{□}^{□}', '\\overline{□}']],
        ['Giải tích', ["f'(x)", '\\lim\\limits_{x \\to □} □', '\\displaystyle\\int □\\,\\mathrm{d}x', '\\displaystyle\\int\\limits_{□}^{□} □\\,\\mathrm{d}x', '\\displaystyle\\sum_{□}^{□} □', '\\log_{□} □', '\\ln □', '\\mathrm{e}^{□}', '\\sin', '\\cos', '\\tan', '\\cot', '\\max\\limits_{□}', '\\min\\limits_{□}']],
        ['Hình học', ['\\overrightarrow{□}', '\\vec{□}', '\\widehat{□}', '\\angle □', '\\triangle □', '\\perp', '\\parallel', '^\\circ', '\\left(□;□;□\\right)', '\\mathrm{d}\\left(□,□\\right)', '\\left(P\\right)\\colon □', '\\Delta', '\\pi']],
        ['Hy Lạp', ['\\alpha', '\\beta', '\\gamma', '\\delta', '\\varepsilon', '\\theta', '\\lambda', '\\mu', '\\pi', '\\rho', '\\sigma', '\\varphi', '\\omega', '\\Omega', '\\Delta', '\\Sigma']],
        ['Hệ, ma trận', ['\\begin{cases} □ \\\\ □ \\end{cases}', '\\left[\\begin{aligned} □ \\\\ □ \\end{aligned}\\right.', '\\begin{aligned} □ &= □ \\\\ &= □ \\end{aligned}', '\\begin{pmatrix} □ & □ \\\\ □ & □ \\end{pmatrix}', '\\begin{vmatrix} □ & □ \\\\ □ & □ \\end{vmatrix}']],
    ];
    const shown = tex => tex.replace(/\\text\{□\}/g, '\\text{chữ}').replace(/□/g, '\\square');
    const katexOf = (tex, node) => {
        if (!window.katex) { node.textContent = tex; return; }
        try { window.katex.render(tex, node, {throwOnError: true, displayMode: false}); } catch { node.textContent = tex; }
    };

    /* Is the offset inside $…$ or \(…\)? Returns the formula that holds it. */
    function formulaAt(text, at) {
        for (const m of text.matchAll(/\$\$([\s\S]*?)\$\$|(?<!\\)\$((?:\\.|[^$\\])*)\$|\\\(([\s\S]*?)\\\)|\\\[([\s\S]*?)\\\]/g)) {
            if (m.index < at && at < m.index + m[0].length) return {from: m.index, to: m.index + m[0].length, text: m[0], tex: m[1] ?? m[2] ?? m[3] ?? m[4]};
        }
        return null;
    }

    function errors(text) {
        if (!window.katex) return [];
        const found = [];
        const plain = String(text || '');
        for (const m of plain.matchAll(/\$\$([\s\S]*?)\$\$|(?<!\\)\$((?:\\.|[^$\\])*)\$|\\\(([\s\S]*?)\\\)|\\\[([\s\S]*?)\\\]/g)) {
            const tex = m[1] ?? m[2] ?? m[3] ?? m[4];
            if (!tex.trim() || tex.length > 2000) continue;
            try { window.katex.renderToString(tex, {throwOnError: true, strict: 'ignore'}); } catch (err) { found.push({at: m.index, tex: tex.slice(0, 60), why: String(err.message).replace(/^KaTeX parse error:\s*/, '').slice(0, 120)}); }
        }
        return found;
    }

    /* Put a template at the caret of a textarea, wrapped in $…$ when needed. */
    function insertInto(field, tex) {
        const from = field.selectionStart, to = field.selectionEnd;
        const picked = field.value.slice(from, to);
        const inside = formulaAt(field.value, from);
        let first = true;
        let caret = -1;
        let body = '';
        for (const piece of tex.split(/(□)/)) {
            if (piece !== '□') { body += piece; continue; }
            if (first && picked) body += picked;
            else if (caret < 0) caret = body.length;
            first = false;
        }
        if (caret < 0) caret = body.length;
        const glue = !inside && /[^\s(]$/.test(field.value.slice(0, from)) ? ' ' : '';
        const text = inside ? body : glue + '$' + body + '$';
        field.focus();
        field.setRangeText(text, from, to, 'end');
        const spot = from + caret + (inside ? 0 : glue.length + 1);
        field.setSelectionRange(spot, spot);
        field.dispatchEvent(new Event('input', {bubbles: true}));
    }

    /* Tab walks through empty places, then leaves the formula. */
    function tab(event) {
        const field = event.target;
        if (event.key !== 'Tab' || event.shiftKey || event.ctrlKey || event.altKey || field.tagName !== 'TEXTAREA' || field.readOnly) return;
        const now = formulaAt(field.value, field.selectionStart);
        if (!now) return;
        const rest = field.value.slice(field.selectionStart, now.to);
        const empty = /\{\}/.exec(rest);
        const next = empty ? field.selectionStart + empty.index + 1 : now.to;
        if (next === field.selectionStart) return;
        event.preventDefault();
        field.setSelectionRange(next, next);
    }

    function palette(insert) {
        const box = document.createElement('div');
        box.className = 'qm-palette';
        const names = document.createElement('div');
        names.className = 'qm-tabs';
        const keys = document.createElement('div');
        keys.className = 'qm-keys';
        let current = 0;
        try { current = Math.min(groups.length - 1, Number(localStorage.getItem('hncode-quiz-math-tab')) || 0); } catch { /* optional */ }
        const show = index => {
            current = index;
            [...names.children].forEach((node, i) => node.setAttribute('aria-pressed', String(i === index)));
            keys.replaceChildren(...groups[index][1].map(tex => {
                const key = document.createElement('button');
                key.type = 'button';
                key.title = tex.replace(/□/g, '…');
                key.setAttribute('aria-label', key.title);
                katexOf(shown(tex), key);
                key.addEventListener('mousedown', event => event.preventDefault());
                key.addEventListener('click', () => insert(tex));
                return key;
            }));
        };
        groups.forEach(([name], i) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.textContent = name;
            button.addEventListener('mousedown', event => event.preventDefault());
            button.addEventListener('click', () => { show(i); try { localStorage.setItem('hncode-quiz-math-tab', i); } catch { /* optional */ } });
            names.append(button);
        });
        box.append(names, keys);
        show(current);
        // The formula renderer loads after the page.
        if (!window.katex) window.addEventListener('load', () => show(current), {once: true});
        return box;
    }

    // Drawings a maths teacher needs most. All compile with tikz, pgfplots and tkz-tab.
    const drawings = [
        ['Bảng biến thiên', '\\begin{tikzpicture}\n  \\tkzTabInit[lgt=1.5,espcl=2.5]{$x$/0.8,$y\'$/0.8,$y$/2}{$-\\infty$,$-1$,$1$,$+\\infty$}\n  \\tkzTabLine{,+,0,-,0,+,}\n  \\tkzTabVar{-/$-\\infty$,+/$4$,-/$0$,+/$+\\infty$}\n\\end{tikzpicture}'],
        ['Bảng xét dấu', '\\begin{tikzpicture}\n  \\tkzTabInit[lgt=1.5,espcl=2]{$x$/0.8,$f(x)$/0.8}{$-\\infty$,$1$,$3$,$+\\infty$}\n  \\tkzTabLine{,+,0,-,0,+,}\n\\end{tikzpicture}'],
        ['Đồ thị hàm bậc ba', '\\begin{tikzpicture}[>=stealth]\n  \\draw[->] (-2.6,0) -- (2.8,0) node[below] {$x$};\n  \\draw[->] (0,-1) -- (0,4.8) node[left] {$y$};\n  \\node[below left] at (0,0) {$O$};\n  \\draw[thick,blue,domain=-2.15:2.1,samples=80] plot (\\x,{(\\x)^3-3*(\\x)+2});\n  \\draw[dashed] (-1,0) node[below] {$-1$} -- (-1,4) -- (0,4) node[right] {$4$};\n  \\node[below] at (1,0) {$1$};\n\\end{tikzpicture}'],
        ['Parabol', '\\begin{tikzpicture}[>=stealth]\n  \\draw[->] (-2,0) -- (4,0) node[below] {$x$};\n  \\draw[->] (0,-1.5) -- (0,3.5) node[left] {$y$};\n  \\node[below left] at (0,0) {$O$};\n  \\draw[thick,blue,domain=-1.1:3.1,samples=60] plot (\\x,{(\\x)^2-2*(\\x)});\n  \\draw[dashed] (1,0) node[above] {$1$} -- (1,-1) -- (0,-1) node[left] {$-1$};\n\\end{tikzpicture}'],
        ['Đồ thị phân thức', '\\begin{tikzpicture}[>=stealth,scale=.7]\n  \\draw[->] (-4,0) -- (5,0) node[below] {$x$};\n  \\draw[->] (0,-3) -- (0,6) node[left] {$y$};\n  \\node[below left] at (0,0) {$O$};\n  \\draw[dashed] (1,-3) -- (1,6) (-4,2) -- (5,2);\n  \\draw[thick,blue,domain=-4:.4,samples=60] plot (\\x,{2+2/(\\x-1)});\n  \\draw[thick,blue,domain=1.55:5,samples=60] plot (\\x,{2+2/(\\x-1)});\n\\end{tikzpicture}'],
        ['Tam giác', '\\begin{tikzpicture}\n  \\coordinate (A) at (1.2,2.4); \\coordinate (B) at (0,0); \\coordinate (C) at (4,0);\n  \\coordinate (H) at (1.2,0);\n  \\draw[thick] (A) -- (B) -- (C) -- cycle (A) -- (H);\n  \\draw (H) ++(.22,0) -- ++(0,.22) -- ++(-.22,0);\n  \\node[above] at (A) {$A$}; \\node[left] at (B) {$B$}; \\node[right] at (C) {$C$}; \\node[below] at (H) {$H$};\n\\end{tikzpicture}'],
        ['Đường tròn', '\\begin{tikzpicture}\n  \\draw[thick] (0,0) circle (1.6);\n  \\fill (0,0) circle (1.2pt) node[below] {$O$};\n  \\coordinate (A) at (150:1.6); \\coordinate (B) at (20:1.6);\n  \\draw (0,0) -- (A) -- (B) -- cycle;\n  \\node[left] at (A) {$A$}; \\node[right] at (B) {$B$};\n\\end{tikzpicture}'],
        ['Hình chóp S.ABCD', '\\begin{tikzpicture}[scale=.9]\n  \\coordinate (A) at (0,0); \\coordinate (B) at (-1.6,-1.4); \\coordinate (D) at (3.4,0);\n  \\coordinate (C) at (1.8,-1.4); \\coordinate (S) at (0,3);\n  \\draw[thick] (S) -- (B) -- (C) -- (D) -- (S) -- (C);\n  \\draw[dashed] (S) -- (A) -- (B) (A) -- (D) (A) -- (C) (B) -- (D);\n  \\node[above] at (S) {$S$}; \\node[left] at (B) {$B$}; \\node[below] at (C) {$C$}; \\node[right] at (D) {$D$}; \\node[above left] at (A) {$A$};\n\\end{tikzpicture}'],
        ['Hình lập phương', '\\begin{tikzpicture}[scale=.9]\n  \\coordinate (A) at (.9,.7); \\coordinate (B) at (0,0); \\coordinate (C) at (2.4,0); \\coordinate (D) at (3.3,.7);\n  \\foreach \\p in {A,B,C,D} \\coordinate (\\p1) at ($(\\p)+(0,2.4)$);\n  \\draw[thick] (B) -- (C) -- (D) -- (D1) -- (A1) -- (B1) -- (C1) -- (D1) (B) -- (B1) (C) -- (C1);\n  \\draw[dashed] (A) -- (B) (A) -- (D) (A) -- (A1);\n  \\node[above left] at (A) {$A$}; \\node[left] at (B) {$B$}; \\node[below] at (C) {$C$}; \\node[right] at (D) {$D$};\n  \\node[above] at (A1) {$A\'$}; \\node[left] at (B1) {$B\'$}; \\node[below right] at (C1) {$C\'$}; \\node[right] at (D1) {$D\'$};\n\\end{tikzpicture}'],
        ['Hệ trục Oxyz', '\\begin{tikzpicture}[>=stealth]\n  \\draw[->] (0,0) -- (-1.4,-1.2) node[left] {$x$};\n  \\draw[->] (0,0) -- (3,0) node[below] {$y$};\n  \\draw[->] (0,0) -- (0,2.6) node[left] {$z$};\n  \\node[above left] at (0,0) {$O$};\n  \\fill (1.4,1.1) circle (1.4pt) node[right] {$A$};\n\\end{tikzpicture}'],
        ['Trục số', '\\begin{tikzpicture}[>=stealth]\n  \\draw[->] (-3,0) -- (4,0);\n  \\draw[very thick] (-1,0) -- (2,0);\n  \\node at (-1,0) {\\Large$[$}; \\node at (2,0) {\\Large$)$};\n  \\node[below=4pt] at (-1,0) {$-1$}; \\node[below=4pt] at (2,0) {$2$};\n\\end{tikzpicture}'],
        ['Biểu đồ cột', '\\begin{tikzpicture}\n  \\begin{axis}[ybar,bar width=18pt,width=9cm,height=6cm,ymin=0,symbolic x coords={[0;30),[30;60),[60;90),[90;120)},xtick=data,nodes near coords]\n    \\addplot coordinates {([0;30),5) ([30;60),12) ([60;90),15) ([90;120),8)};\n  \\end{axis}\n\\end{tikzpicture}'],
    ];

    return {palette, insertInto, tab, errors, formulaAt, drawings};
})();
