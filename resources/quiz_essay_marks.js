/* Marking essays: one-tap marks, turning photos, and no lost marks when the page is left. */
document.addEventListener('DOMContentLoaded', () => {
    'use strict';
    const form = document.getElementById('essay-marks');
    if (!form) return;
    let dirty = false;
    form.addEventListener('input', () => { dirty = true; });
    form.addEventListener('submit', () => { dirty = false; });
    // A page photographed sideways: turn it here, sized to the card and the screen.
    function lay(link) {
        const img = link.querySelector('img');
        const turn = Number(link.dataset.turn || 0);
        const sideways = turn % 180 !== 0;
        link.style.cssText = img.style.cssText = '';
        if (!turn || !img.naturalWidth) return;
        const ratio = img.naturalHeight / img.naturalWidth;
        let width = img.offsetWidth;
        if (sideways) {
            const room = link.closest('.paper-files-list').clientWidth;
            width = Math.min(Math.min(room, img.naturalHeight) / ratio, Math.max(416, innerHeight * 0.85));
        }
        const height = width * ratio;
        link.style.cssText = `position:relative;display:block;width:${sideways ? height : width}px;height:${sideways ? width : height}px`;
        img.style.cssText = `position:absolute;left:50%;top:50%;width:${width}px;height:${height}px;max-width:none;max-height:none;transform:translate(-50%,-50%) rotate(${turn}deg)`;
    }
    window.addEventListener('resize', () => form.querySelectorAll('[data-turn]').forEach(lay));
    form.addEventListener('click', event => {
        const turner = event.target.closest('[data-file-turn]');
        if (turner) {
            const link = turner.parentElement.querySelector('a');
            link.dataset.turn = (Number(link.dataset.turn || 0) + 90) % 360;
            lay(link);
            return;
        }
        const quick = event.target.closest('[data-mark]');
        if (!quick) return;
        const field = quick.closest('.paper-essay-mark').querySelector('input[type=number]');
        field.value = quick.dataset.mark;
        field.dispatchEvent(new Event('input', {bubbles: true}));
    });
    window.addEventListener('beforeunload', event => {
        if (dirty) { event.preventDefault(); event.returnValue = ''; }
    });
});
