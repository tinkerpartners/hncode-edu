(() => {
    // Save and revisit marks change in place, so a long list keeps its position.
    // Anything unexpected falls back to the plain form post.
    document.addEventListener('submit', async event => {
        const form = event.target.closest('form[data-exam-mark]');
        const button = event.submitter;
        if (!form || !button || event.defaultPrevented || form.dataset.plain) return;
        event.preventDefault();
        if (form.dataset.pending) return;
        form.dataset.pending = '1';
        // Leaving the page can cancel the request; posting the form then would
        // take the reader back from the page they chose.
        let leaving = false;
        const leave = () => { leaving = true; };
        window.addEventListener('beforeunload', leave);
        window.addEventListener('pagehide', leave);

        try {
            const body = new FormData(form);
            body.set(button.name, button.value);
            const response = await fetch(form.action, {
                method: 'POST', body, headers: {'X-Exam-Mark': '1'},
            });
            if (!response.ok || response.headers.get('X-Exam-Mark') !== '1') {
                throw new Error('unexpected answer');
            }
            const holder = document.createElement('template');
            holder.innerHTML = await response.text();
            const updated = holder.content.querySelector('form[data-exam-mark]');
            const focused = form.contains(document.activeElement);
            form.replaceWith(updated);
            if (focused) updated.querySelector('button').focus({preventScroll: true});
        } catch (error) {
            if (leaving) {
                delete form.dataset.pending;
                return;
            }
            form.dataset.plain = '1';
            form.requestSubmit(button);
        } finally {
            window.removeEventListener('beforeunload', leave);
            window.removeEventListener('pagehide', leave);
        }
    });
})();
