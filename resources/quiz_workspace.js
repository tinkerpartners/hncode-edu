(() => {
    'use strict';
    let active = null;
    function close() {
        if (!active) return;
        const {details, panel, trigger} = active;
        active = null;
        if (panel.hidePopover && panel.matches(':popover-open')) panel.hidePopover();
        details.open = false;
        trigger.setAttribute('aria-expanded', 'false');
        trigger.setAttribute('aria-haspopup', 'true');
    }
    function place() {
        if (!active) return;
        const {panel, trigger} = active;
        const anchor = trigger.getBoundingClientRect();
        const edge = 8, gap = 5;
        const below = innerHeight - anchor.bottom - edge - gap;
        const above = anchor.top - edge - gap;
        panel.style.maxHeight = Math.max(44, Math.max(below, above)) + 'px';
        const rect = panel.getBoundingClientRect();
        panel.style.left = Math.max(edge, Math.min(anchor.right - rect.width, innerWidth - rect.width - edge)) + 'px';
        panel.style.top = Math.max(edge, below >= rect.height || below >= above ? anchor.bottom + gap : anchor.top - rect.height - gap) + 'px';
    }
    for (const details of document.querySelectorAll('.quiz-management-table details.pe-menu')) {
        const trigger = details.querySelector('summary');
        const panel = details.querySelector('.pe-menu-list');
        if (!trigger || !panel) continue;
        panel.classList.add('quiz-row-menu');
        panel.setAttribute('popover', 'auto');
        trigger.setAttribute('aria-expanded', 'false');
        trigger.addEventListener('click', event => {
            event.preventDefault();
            const same = active?.details === details;
            close();
            if (same) return;
            details.open = true;
            active = {details, panel, trigger};
            trigger.setAttribute('aria-expanded', 'true');
            if (panel.showPopover) panel.showPopover();
            place();
        });
        panel.addEventListener('toggle', event => {
            if (event.newState === 'closed' && active?.panel === panel) close();
        });
        details.addEventListener('toggle', () => {
            if (!details.open && active?.details === details) close();
        });
    }
    document.addEventListener('click', event => {
        if (active && !active.details.contains(event.target)) close();
    });
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && active) {
            const trigger = active.trigger;
            close(); trigger.focus();
        }
    });
    // Scrolling does not leave a detached menu hovering over a different row.
    window.addEventListener('scroll', event => {
        if (active && (!(event.target instanceof Node) || !active.panel.contains(event.target))) close();
    }, {capture:true, passive:true});
    window.addEventListener('resize', close, {passive:true});
})();
