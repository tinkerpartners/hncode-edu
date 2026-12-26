// The samples: tabs and copying on their page, and the same page in a dialog
// over an import form, where a sample goes straight into the paste box.
(() => {
    'use strict';
    const t = value => window.gettext ? gettext(value) : value;

    const pick = (root, tab, focus) => {
        for (const other of root.querySelectorAll('[role=tab]')) {
            const on = other === tab;
            other.setAttribute('aria-selected', on);
            other.tabIndex = on ? 0 : -1;
            root.querySelector('#' + other.getAttribute('aria-controls')).hidden = !on;
        }
        if (focus) tab.focus();
    };

    const copy = async button => {
        const pre = button.closest('[role=tabpanel]').querySelector('pre');
        const icon = button.firstElementChild;
        try {
            await navigator.clipboard.writeText(pre.textContent);
            button.replaceChildren(icon, ' ' + t('Đã chép'));
        } catch {
            // No clipboard outside HTTPS: leave the text selected instead.
            getSelection().selectAllChildren(pre);
            button.replaceChildren(icon, ' ' + t('Đã chọn, bấm Ctrl+C'));
        }
    };

    const bind = root => {
        root.addEventListener('click', event => {
            const tab = event.target.closest('[role=tab]');
            if (tab) pick(root, tab);
            const button = event.target.closest('[data-sample-copy]');
            if (button) copy(button);
        });
        root.addEventListener('keydown', event => {
            const tab = event.target.closest('[role=tab]');
            const step = {ArrowRight: 1, ArrowLeft: -1}[event.key];
            if (!tab || !step) return;
            event.preventDefault();
            const tabs = [...root.querySelectorAll('[role=tab]')];
            pick(root, tabs[(tabs.indexOf(tab) + step + tabs.length) % tabs.length], true);
        });
    };

    const plain = event => event.button || event.ctrlKey || event.metaKey || event.shiftKey;
    let dialog, body, form;
    let asked = 0;

    const load = async (href, focus) => {
        const id = ++asked;
        const url = new URL(href, location.href);
        url.searchParams.set('part', '1');
        try {
            const response = await fetch(url, {credentials: 'same-origin'});
            if (!response.ok || response.redirected) throw new Error();
            const html = await response.text();
            if (id !== asked) return;
            body.innerHTML = html;
        } catch {
            if (id !== asked) return;
            const link = document.createElement('a');
            link.href = href;
            link.target = '_blank';
            link.textContent = t('Chưa mở được mẫu. Mở ở trang riêng.');
            body.replaceChildren(link);
            return;
        }
        // Nowhere to paste when only an answer file is asked for.
        const box = form?.querySelector('[name=markdown]');
        const use = body.querySelector('[data-sample-use]');
        if (use && (!box || form.querySelector('[name=key_only]')?.checked)) use.remove();
        if (window.renderKatex) renderKatex(body.querySelector('#smp-shown'));
        body.scrollTop = 0;
        if (focus) body.querySelector('h2')?.focus({preventScroll: true});
    };

    const use = () => {
        const box = form.querySelector('[name=markdown]');
        if (box.value.trim() && !confirm(t('Thay nội dung đang có trong ô nhập đề bằng mẫu này?'))) return;
        box.value = body.querySelector('#smp-source pre').textContent;
        const mode = form.querySelector('[name=source_mode][value=paste]');
        mode.checked = true;
        mode.dispatchEvent(new Event('change', {bubbles: true}));
        box.dispatchEvent(new Event('input', {bubbles: true}));
        dialog.close();
        box.focus();
        box.setSelectionRange(0, 0);
        box.scrollTop = 0;
    };

    const build = () => {
        dialog = document.createElement('dialog');
        dialog.className = 'paper-dialog smp-dialog';
        dialog.setAttribute('aria-label', t('Tệp mẫu'));
        const head = document.createElement('div');
        head.className = 'paper-heading';
        const title = document.createElement('strong');
        title.textContent = t('Tệp mẫu');
        const close = document.createElement('button');
        close.type = 'button';
        close.textContent = '×';
        close.setAttribute('aria-label', t('Đóng'));
        close.addEventListener('click', () => dialog.close());
        head.append(title, close);
        body = document.createElement('div');
        body.className = 'smp-body';
        dialog.append(head, body);
        document.querySelector('.paper-page').append(dialog);
        bind(body);
        body.addEventListener('click', event => {
            if (plain(event)) return;
            const link = event.target.closest('[data-sample-link],[data-sample-use]');
            if (!link) return;
            event.preventDefault();
            if (link.matches('[data-sample-use]')) use(); else load(link.href, true);
        });
        body.addEventListener('change', event => {
            if (event.target.matches('[data-sample-pick]')) load(event.target.value, true);
        });
    };

    for (const opener of document.querySelectorAll('[data-quiz-samples]')) {
        opener.addEventListener('click', event => {
            if (plain(event) || !window.HTMLDialogElement) return;
            event.preventDefault();
            if (!dialog) build();
            form = opener.closest('form');
            body.textContent = t('Đang mở mẫu…');
            dialog.showModal();
            load(opener.href);
        });
    }

    const page = document.querySelector('.smp');
    if (page) {
        bind(page);
        page.querySelector('[data-sample-pick]').addEventListener('change', event => { location.href = event.target.value; });
    }
})();
