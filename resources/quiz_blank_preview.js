/* Read-only answer slots in the teacher preview; never changes question data. */
window.quizBlankPreview = root => {
    const fraction = /\(\s*(\[\[\d{1,2}\]\])\s*\)\s*\/\s*\(\s*(\[\[\d{1,2}\]\])\s*\)/g;
    const walk = () => {
        const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
        const nodes = [];
        while (walker.nextNode()) if (!walker.currentNode.parentElement.closest('code,pre,script,.katex,.paper-blank-preview')) nodes.push(walker.currentNode);
        return nodes;
    };
    for (const node of walk()) {
        const text = node.textContent;
        let end = 0;
        const parts = document.createDocumentFragment();
        for (const match of text.matchAll(fraction)) {
            parts.append(text.slice(end, match.index));
            const box = document.createElement('span');
            box.className = 'paper-answer-fraction';
            for (const [index, name] of ['numerator', 'denominator'].entries()) {
                const part = document.createElement('span');
                part.className = 'paper-' + name;
                part.textContent = match[index + 1];
                box.append(part);
            }
            parts.append(box);
            end = match.index + match[0].length;
        }
        if (end) { parts.append(text.slice(end)); node.replaceWith(parts); }
    }
    for (const node of walk()) {
        const text = node.textContent;
        let end = 0;
        const parts = document.createDocumentFragment();
        for (const match of text.matchAll(/\[\[(\d{1,2})\]\]/g)) {
            parts.append(text.slice(end, match.index));
            const slot = document.createElement('span');
            slot.className = 'paper-blank-preview';
            slot.textContent = 'Ô ' + match[1];
            parts.append(slot);
            end = match.index + match[0].length;
        }
        if (end) { parts.append(text.slice(end)); node.replaceWith(parts); }
    }
};
