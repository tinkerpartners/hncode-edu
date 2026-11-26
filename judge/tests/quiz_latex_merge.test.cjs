const {test} = require('node:test');
const assert = require('node:assert/strict');
require('../../resources/quiz_latex_merge.js');
const {question, plan, preserveAdditions, sameDrawingContext} = globalThis.quizLatexMerge;
const q = id => ({id, kind:'MC', body:'Question '+id, points:'1', options:[{id:'a',text:'Yes'},{id:'b',text:'No'}], key:['a'], explanation:'Reason'});
const paper = () => ({sections:[{id:'I',title:'Part I',groups:[{id:'g',prompt:'Passage',questions:[q('1'),q('2')]}]}]});
const clone = value => structuredClone(value);

test('source text change preserves manually adjusted points and tags', () => {
    const base=q('1'), fresh={...base,body:'New question'}, current={...base,points:'5',tags:['Math']};
    const result=question(base,fresh,current);
    assert.equal(result.q.body,'New question');
    assert.equal(result.q.points,'5');
    assert.deepEqual(result.q.tags,['Math']);
    assert.deepEqual(result.conflicts,[]);
});
test('same-field conflict defaults to manual, other source fields still update', () => {
    const base=q('1'), fresh={...base,body:'Source',explanation:'New solution'}, current={...base,body:'Manual'};
    const result=question(base,fresh,current);
    assert.deepEqual(result.conflicts,['body']);
    assert.equal(result.q.body,'Manual');
    assert.equal(result.q.explanation,'New solution');
    assert.equal(question(base,fresh,current,false).q.body,'Source');
});
test('answer options and key are kept together on conflicting schema edits', () => {
    const base=q('1'), fresh={...base,kind:'SA',options:undefined,key:['3']}, current={...base,key:['b']};
    const result=question(base,fresh,current);
    assert.equal(result.q.kind,'MC');
    assert.deepEqual(result.q.key,['b']);
    assert.equal(result.conflicts.length,1);
});
test('drawn image is equivalent to its source marker during comparison', () => {
    const base={...q('1'),body:'[HÌNH TIKZ abcd-1]'}, fresh={...base,explanation:'Changed'}, current={...base,body:'![Hình abcd-1](asset:00000000-0000-0000-0000-000000000001)'};
    const result=question(base,fresh,current);
    assert.equal(result.q.body,current.body);
    assert.deepEqual(result.conflicts,[]);
});
test('reordered questions retain identity; only actual edits are changed', () => {
    const old=paper(), fresh=clone(old), current=clone(old);
    fresh.sections[0].groups[0].questions.reverse();
    const result=plan(old,fresh,current);
    assert.deepEqual(result.plan.map(p=>[p.kind,p.from]),[['same','I/2'],['same','I/1']]);
    fresh.sections[0].groups[0].questions[0].body='Edited second';
    assert.deepEqual(plan(old,fresh,current).plan.map(p=>p.kind),['changed','same']);
});
test('insertions and removals are explicit, not matched by array position', () => {
    const old=paper(), fresh=clone(old);
    fresh.sections[0].groups[0].questions=[q('3'),q('2')];
    const result=plan(old,fresh,old);
    assert.deepEqual(result.plan.map(p=>p.kind),['added','same']);
    assert.deepEqual(result.removed,['I/1']);
});
test('a question deleted in the visual editor stays deleted; a source edit requires review', () => {
    const old=paper(), fresh=clone(old), current=clone(old);
    current.sections[0].groups[0].questions.shift();
    let item=plan(old,fresh,current).plan[0];
    assert.equal(item.deleted,true);
    assert.equal(item.manual,false);
    fresh.sections[0].groups[0].questions[0].body='Changed deleted question';
    item=plan(old,fresh,current).plan[0];
    assert.equal(item.deleted,true);
    assert.equal(item.manual,true);
});
test('manual additions survive source reread, including separate sections', () => {
    const base=paper(), current=clone(base), fresh=clone(base);
    current.sections[0].groups[0].questions.push(q('manual'));
    current.sections.push({id:'II',groups:[{id:'m',prompt:'Audio',questions:[q('1')]}]});
    preserveAdditions(fresh.sections,current.sections,base);
    assert.equal(fresh.sections[0].groups[0].questions.at(-1).id,'manual');
    assert.equal(fresh.sections[1].groups[0].prompt,'Audio');
});
test('manual additions with colliding new source identifiers are preserved once', () => {
    const base=paper(), current=clone(base), fresh=clone(base);
    current.sections[0].groups[0].questions.push({...q('3'),body:'Manual addition'});
    fresh.sections[0].groups[0].questions.push(q('3'));
    preserveAdditions(fresh.sections,current.sections,base);
    assert.deepEqual(fresh.sections[0].groups[0].questions.slice(-2).map(q=>q.id),['3','3-manual']);
});
test('unchanged source and plain prose can reuse drawings', () => {
    const a={main:'main.tex',files:{'main.tex':'\\begin{document}\nA simple question\n\\end{document}'},images:{}};
    assert.equal(sameDrawingContext(a,clone(a),{},{}),true);
    const b=clone(a); b.files['main.tex']=b.files['main.tex'].replace('simple','better');
    assert.equal(sameDrawingContext(a,b,{},{}),true);
});
test('macro, style, image content, drawing and engine changes invalidate reuse', () => {
    const a={main:'main.tex',engine:'xelatex',files:{'main.tex':'\\def\\scale{2}\nQuestion','base.sty':'abc'},images:{'a.png':'asset:old'}};
    for (const edit of [b=>b.files['main.tex']=b.files['main.tex'].replace('{2}','{3}'),b=>b.files['base.sty']='xyz',b=>b.images['a.png']='asset:new',b=>b.engine='pdflatex']) {
        const b=clone(a);edit(b);assert.equal(sameDrawingContext(a,b,{},{}),false);
    }
    assert.equal(sameDrawingContext(a,a,{id:'old'},{id:'new'}),false);
});
test('multiline macro body edits cannot reuse a picture', () => {
    const a={main:'main.tex',files:{'main.tex':'\\def\\scale{\n2\n}'}}, b=clone(a);
    b.files['main.tex']=b.files['main.tex'].replace('\n2','\n3');
    assert.equal(sameDrawingContext(a,b,{},{}),false);
});
