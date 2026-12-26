/* Pure three-way source merge. No network, DOM or AI. */
globalThis.quizLatexMerge = (() => {
    'use strict';
    const flat = paper => paper.sections.flatMap(s => s.groups.flatMap(g => g.questions.map(q => ({key: s.id + '/' + q.id, q, s, g}))));
    const noPictures = value => value.replace(/!\[Hình ([0-9a-f]{4}-\d{1,3})\]\(asset:[0-9a-f-]{36}\)/g, '[HÌNH TIKZ $1]');
    const equal = (a, b) => noPictures(JSON.stringify(a) ?? 'null') === noPictures(JSON.stringify(b) ?? 'null');
    const fields = ['kind', 'points', 'body', 'options', 'key', 'explanation', 'targets', 'partial', 'ladder', 'rule', 'files', 'case_sensitive', 'decimals', 'tolerance'];
    const face = q => fields.map(k => q[k] ?? null);
    // Options, kind and key must remain a coherent answer schema.
    const answer = ['kind', 'options', 'key', 'targets'];
    function question(base, fresh, current, keep = true) {
        if (!current) return {q: fresh, conflicts: []};
        const q = {...current, id: fresh.id, source: fresh.source};
        const conflicts = [];
        const groups = [answer, ...[...new Set([...Object.keys(base), ...Object.keys(fresh)])]
            .filter(k => !['id', 'source', ...answer].includes(k)).map(k => [k])];
        for (const keys of groups) {
            const take = object => keys.map(k => object[k] ?? null);
            if (equal(take(base), take(fresh))) continue;
            const conflict = !equal(take(base), take(current)) && !equal(take(fresh), take(current));
            if (conflict) conflicts.push(keys.join('/'));
            if (conflict && keep) continue;
            for (const key of keys) {
                if (fresh[key] === undefined) delete q[key];
                else q[key] = fresh[key];
            }
        }
        return {q, conflicts};
    }
    function plan(old, fresh, data) {
        const before = new Map(flat(old).map(item => [item.key, item]));
        const current = new Map(flat(data).map(item => [item.key, item.q]));
        const unused = new Map(before);
        const items = flat(fresh).map(item => ({...item, kind: 'changed'}));
        for (const item of items) {
            const candidates = [...unused.values()].filter(b => equal(face(b.q), face(item.q)));
            const same = candidates.find(b => b.key === item.key) || (candidates.length === 1 ? candidates[0] : null);
            if (same) { item.from = same.key; item.base = same.q; item.kind = 'same'; unused.delete(same.key); }
        }
        for (const item of items) {
            if (!item.from && unused.has(item.key)) {
                item.from = item.key; item.base = unused.get(item.key).q; unused.delete(item.key);
            }
            if (!item.from) item.kind = 'added';
            else {
                item.deleted = !current.has(item.from);
                item.conflicts = question(item.base, item.q, current.get(item.from)).conflicts;
                if (item.deleted && item.kind === 'changed') item.conflicts.push('đã xoá thủ công');
                item.manual = item.conflicts.length > 0;
            }
        }
        return {plan: items, current, removed: [...unused.keys()], before};
    }
    // Preserve question/group/section additions made in the visual editor.
    function preserveAdditions(sections, previous, base) {
        const known = new Set(flat(base).map(item => item.key));
        const occupied = new Set(flat({sections}).map(item => item.key));
        for (const s of previous) for (const g of s.groups) {
            const extra = g.questions.filter(q => !known.has(s.id + '/' + q.id));
            if (!extra.length) continue;
            let target = sections.find(item => item.id === s.id);
            if (!target) { target = {...s, groups: []}; sections.push(target); }
            let group = target.groups.find(item => item.id === g.id);
            if (!group) { group = {...g, questions: []}; target.groups.push(group); }
            for (let q of extra) {
                let id = q.id;
                while (occupied.has(s.id + '/' + id)) id += '-manual';
                if (id !== q.id) q = {...q, id};
                occupied.add(s.id + '/' + id);
                group.questions.push(q);
            }
        }
        return sections;
    }
    // A cache of rendered pictures is reusable across a plain prose edit only.
    // TeX, styles, image replacements and drawing edits invalidate it conservatively.
    function sameDrawingContext(a, b, oldDrawings, newDrawings) {
        if (!equal(a?.images, b?.images) || !equal(oldDrawings, newDrawings) || a?.main !== b?.main || a?.engine !== b?.engine) return false;
        const left = a?.files || {}, right = b?.files || {};
        if (!equal(Object.keys(left).sort(), Object.keys(right).sort())) return false;
        for (const name of Object.keys(left)) {
            if (left[name] === right[name]) continue;
            if (!name.endsWith('.tex')) return false;
            const x = left[name].split('\n'), y = right[name].split('\n');
            if (x.length !== y.length) return false;
            let depth = 0;
            for (let i = 0; i < x.length; i++) {
                if (x[i] !== y[i] && (depth !== 0 || /[\\{}%$&#^_]/.test(x[i] + y[i]))) return false;
                depth += (x[i].match(/(?<!\\)\{/g) || []).length - (x[i].match(/(?<!\\)\}/g) || []).length;
            }
        }
        return true;
    }
    return {flat, equal, question, plan, preserveAdditions, sameDrawingContext};
})();
