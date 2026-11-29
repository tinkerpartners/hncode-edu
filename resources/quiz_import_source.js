(() => {
    'use strict';
    const t = value => window.gettext ? gettext(value) : value;
    for (const picker of document.querySelectorAll('.quiz-template-picker')) {
        picker.querySelector('[data-template-profile]').addEventListener('change', event => {
            const profile = event.target.value;
            for (const link of picker.querySelectorAll('[data-template-link]')) {
                link.href = link.dataset.base + '?profile=' + profile;
            }
        });
    }
    for (const form of document.querySelectorAll('[data-quiz-source]')) {
        const source = form.querySelector('[name=source]');
        const text = form.querySelector('[name=markdown]');
        const select = form.querySelector('[name=main_file]');
        const mainLabel = form.querySelector('.quiz-project-main');
        const projectStatus = form.querySelector('.quiz-project-status');
        const status = form.querySelector('[data-file-status]');
        const submit = form.querySelector('button[type=submit]');
        const submitLabel = submit.textContent;
        let sequence = 0;
        let pending = false;
        const refreshReview = () => {
            const button = form.querySelector('#paper-read-intake');
            if (button) button.hidden = Boolean(form.querySelector('[name=key_only]')?.checked ||
                (!source.disabled && /\.(tex|zip)$/i.test(source.files[0]?.name || '')));
        };
        const refreshMode = () => {
            const keysOnly=form.querySelector('[name=key_only]')?.checked;
            const mode = form.querySelector('[name=source_mode]:checked').value;
            for (const panel of form.querySelectorAll('[data-source-panel]')) {
                const active = !keysOnly && panel.dataset.sourcePanel === mode;
                panel.hidden = !active;
                for (const field of panel.querySelectorAll('input,select,textarea')) field.disabled = !active;
                if (panel.matches('textarea')) panel.disabled = !active;
            }
            source.required = !keysOnly && mode === 'file';
            text.required = !keysOnly && mode === 'paste';
            text.disabled = keysOnly || mode !== 'paste';
            form.querySelector('[name=key]').required=Boolean(keysOnly);
            refreshReview();
        };
        form.querySelector('[name=key_only]')?.addEventListener('change',refreshMode);
        form.addEventListener('reset',()=>queueMicrotask(() => { refreshMode(); source.dispatchEvent(new Event('change')); }));
        for (const radio of form.querySelectorAll('[name=source_mode]')) radio.addEventListener('change', refreshMode);
        if (text.value.trim() || new URLSearchParams(location.search).get('paste')) form.querySelector('[name=source_mode][value=paste]').checked = true;
        refreshMode();
        text.addEventListener('input', () => text.setCustomValidity(''));
        form.querySelector('[data-clear-source]').addEventListener('click', () => { source.value=''; source.dispatchEvent(new Event('change')); });
        source.addEventListener('change', async () => {
            const id = ++sequence;
            pending = false;
            refreshReview();
            select.replaceChildren(); select.required = false; mainLabel.hidden = true; projectStatus.textContent = '';
            source.setCustomValidity('');
            form.querySelector('[data-file-actions]').hidden = !source.files.length;
            const file = source.files[0];
            if (!file) { status.textContent = ''; return; }
            status.textContent = file.name + ' · ' + (file.size / 1024 / 1024).toFixed(2) + ' MB';
            const maximum = /\.zip$/i.test(file.name) ? 30 : 10;
            if (file.size > maximum * 1024 * 1024 || !/\.(docx|pdf|md|txt|tex|zip)$/i.test(file.name)) {
                const error = t('Tệp phải đúng định dạng và dung lượng hiển thị phía trên.');
                source.setCustomValidity(error); status.textContent += ' · ' + error; return;
            }
            if (!/\.(tex|zip)$/i.test(file.name)) return;
            const body = new FormData(); body.set('source', file);
            projectStatus.textContent = t('Đang tìm file chính LaTeX…'); pending = true;
            try {
                const response = await fetch(source.dataset.projectManifest, {method:'POST', body, credentials:'same-origin', headers:{'X-CSRFToken':form.querySelector('[name=csrfmiddlewaretoken]').value}});
                const result = await response.json();
                if (id !== sequence) return;
                if (!response.ok) {
                    // A ZIP containing Markdown is handled by the importer instead.
                    if (/\.zip$/i.test(file.name) && String(result.error).startsWith('Project cần có .tex')) { projectStatus.textContent = t('ZIP sẽ được kiểm tra khi đọc đề.'); return; }
                    throw new Error(result.error || t('Chưa đọc được project.'));
                }
                if (!result.selected) {
                    const empty = document.createElement('option'); empty.value=''; empty.textContent=t('Chọn file chính'); select.append(empty);
                }
                for (const name of result.files) { const option=document.createElement('option'); option.value=name; option.textContent=name; select.append(option); }
                if (result.selected) select.value=result.selected;
                select.required = !result.selected;
                mainLabel.hidden = result.files.length <= 1;
                projectStatus.textContent = result.selected
                    ? t('File chính: ') + result.selected + ' · ' + result.files.length + ' file LaTeX'
                    : t('Project có nhiều nguồn. Chọn file chính chứa đề cần nhập.');
            } catch (error) { if (id === sequence) projectStatus.textContent = error.message; }
            finally { if (id === sequence) pending = false; }
        });
        const drop = form.querySelector('.pe-drop');
        for (const type of ['dragenter','dragover']) drop.addEventListener(type, event => { event.preventDefault(); drop.classList.add('is-dragging'); });
        drop.addEventListener('dragleave', () => drop.classList.remove('is-dragging'));
        drop.addEventListener('drop', event => {
            event.preventDefault(); drop.classList.remove('is-dragging');
            if (event.dataTransfer.files.length !== 1) { status.textContent=t('Chọn một tệp đề mỗi lần.'); return; }
            source.files=event.dataTransfer.files; source.dispatchEvent(new Event('change'));
        });
        form.addEventListener('submit', event => {
            if (pending && !source.disabled) { event.preventDefault(); projectStatus.textContent=t('Đang đọc danh sách file. Chờ một chút rồi bấm lại.'); return; }
            if (!source.disabled && !source.files.length || !text.disabled && !text.value.trim()) {
                event.preventDefault();
                if (!text.disabled) text.setCustomValidity(t('Nhập nội dung đề trước khi đọc.'));
                (text.disabled ? source : text).reportValidity(); return;
            }
            if (form.dataset.nativeSubmit === 'busy') { event.preventDefault(); return; }
            if (!event.defaultPrevented && !form.id.startsWith('paper-import')) {
                form.dataset.nativeSubmit='busy';
                submit.disabled=true;
                submit.textContent=t('Đang đọc đề…');
            }
        });
        window.addEventListener('pageshow', () => {
            if (form.dataset.nativeSubmit !== 'busy') return;
            delete form.dataset.nativeSubmit;
            submit.disabled = false;
            submit.textContent = submitLabel;
            refreshMode();
        });
    }
})();
