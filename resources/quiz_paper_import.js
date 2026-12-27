/* Plan imports without mutating existing questions or their stable ids. */
((host) => {
    'use strict';
    const clone = value => JSON.parse(JSON.stringify(value));
    const count = sections => sections.reduce((n, s) => n + s.groups.reduce((m,g) => m + g.questions.length, 0), 0);
    function uniqueId(wanted, used, prefix) {
        if (wanted && !used.has(wanted)) { used.add(wanted); return wanted; }
        let number=1;
        while (used.has(prefix+number)) number++;
        const id=prefix+number;used.add(id);return id;
    }
    function plan(current, incoming, options={}) {
        if (!Array.isArray(incoming.sections) || !incoming.sections.length) throw new Error('Tệp chưa có câu để thêm.');
        const fresh=clone(incoming.sections);
        const added=count(fresh);
        if (!added) throw new Error('Tệp chưa có câu để thêm.');
        const previous=count(current.sections);
        if (added + (options.replace?0:previous)>200) throw new Error('Mỗi đề tối đa 200 câu.');
        const sections=options.replace?[]:clone(current.sections).filter(s=>s.groups.length || s.instructions);
        const target=options.target ? sections.find(s=>s.id===options.target) : null;
        if (options.target && !target && !options.replace) throw new Error('Phần đã chọn không còn tồn tại.');
        if (target && !options.replace) {
            const groups=fresh.flatMap(s=>s.groups);
            if (fresh.some(s=>s.instructions?.trim())) throw new Error('Nguồn có hướng dẫn riêng theo phần. Chọn Giữ các phần trong tệp để không mất lời dẫn.');
            const questionIds=new Set(target.groups.flatMap(g=>g.questions.map(q=>q.id)));
            const groupIds=new Set(target.groups.map(g=>g.id));
            for (const group of groups) {
                group.id=uniqueId(group.id,groupIds,'g');
                for (const q of group.questions) q.id=uniqueId(q.id,questionIds,'q');
            }
            let at=target.groups.length;
            if (options.after) {
                const found=target.groups.findIndex(g=>g.id===options.after);
                if(found<0) throw new Error('Vị trí chèn đã thay đổi. Chọn lại vị trí.');
                at=found+1;
            }
            target.groups.splice(at,0,...groups);
        } else {
            const ids=new Set(sections.map(s=>s.id));
            for(const section of fresh) { section.id=uniqueId(section.id,ids,'P'); sections.push(section); }
        }
        if (sections.length > 24) throw new Error('Mỗi đề tối đa 24 phần. Chọn một phần hiện có để chèn câu.');
        const drawings = options.replace ? {} : clone(current._tikz || {});
        for (const [id, code] of Object.entries(incoming._tikz || {})) {
            // The same macro may mean different figures in two project preambles.
            if (Object.hasOwn(drawings, id)) throw new Error('Nguồn bổ sung có mã hình TikZ trùng nguồn đang soạn. Nhập riêng và dựng hình trước, rồi lấy câu từ đề đó.');
            drawings[id] = code;
        }
        return {sections,drawings,added,previous,total:count(sections)};
    }
    host.quizPaperImport={plan,count,clone};
})(typeof window==='undefined'?globalThis:window);
