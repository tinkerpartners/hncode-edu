(() => {
    'use strict';
    const endpoint = document.querySelector('script[data-label-source]')?.dataset.labelSource;
    if (!endpoint) return;
    let hints;
    const load = () => hints ||= fetch(endpoint, {credentials:'same-origin'})
        .then(response => response.ok ? response.json() : {})
        .catch(() => ({}));
    for (const [index, input] of [...document.querySelectorAll('input[name=subject],input[name=topic],input[name=tags]')].entries()) {
        const list = document.createElement('datalist');
        list.id = 'quiz-label-hints-' + index;
        input.setAttribute('list', list.id);
        input.after(list);
        const refresh = async () => {
            const data = await load();
            const prefix = input.name === 'tags' && input.value.includes(',')
                ? input.value.slice(0, input.value.lastIndexOf(',') + 1).trim() + ' ' : '';
            list.replaceChildren(...(data[input.name] || []).map(value => {
                const option = document.createElement('option');
                option.value = prefix + value;
                return option;
            }));
        };
        input.addEventListener('focus', refresh);
        if (input.name === 'tags') input.addEventListener('input', refresh);
    }
})();
