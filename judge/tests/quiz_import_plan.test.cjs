const {test}=require('node:test');
const assert=require('node:assert/strict');
require('../../resources/quiz_paper_import.js');
const {plan}=globalThis.quizPaperImport;
const question=id=>({id,kind:'MC',body:'Original '+id,points:'1',key:['a'],options:[{id:'a',text:'Yes'},{id:'b',text:'No'}]});
const paper=()=>({sections:[{id:'I',title:'Original',groups:[{id:'g1',prompt:'Shared passage',questions:[question('1'),question('2')]}]}]});

test('append repeated section and question numbers preserves every original id and passage',()=>{
 const old=paper(),incoming=paper(),snapshot=JSON.stringify(old);
 const result=plan(old,incoming);
 assert.equal(result.total,4);assert.equal(JSON.stringify(old),snapshot);
 assert.deepEqual(result.sections[0],old.sections[0]);
 assert.notEqual(result.sections[1].id,'I');assert.equal(result.sections[1].groups[0].questions.length,2);
 assert.equal(incoming.sections[0].id,'I');
});
test('insert group after selected group renames only incoming collisions',()=>{
 const old=paper();old.sections[0].groups.push({id:'g2',questions:[question('3')]});
 const result=plan(old,paper(),{target:'I',after:'g1'});
 assert.deepEqual(result.sections[0].groups[0],old.sections[0].groups[0]);
 assert.equal(result.sections[0].groups[2].id,'g2');
 const all=result.sections[0].groups.flatMap(g=>g.questions.map(q=>q.id));
 assert.equal(all.length,new Set(all).size);assert.equal(result.sections[0].groups[1].prompt,'Shared passage');
});
test('replace is explicit, bounded, and does not mutate either input',()=>{
 const old=paper(),next=paper();next.sections[0].groups[0].questions=[question('new')];
 const result=plan(old,next,{replace:true});
 assert.equal(result.previous,2);assert.equal(result.total,1);assert.equal(old.sections[0].groups[0].questions.length,2);
 next.sections[0].groups[0].questions=Array.from({length:201},(_,i)=>question(String(i)));
 assert.throws(()=>plan(old,next,{replace:true}),/200/);
});
test('invalid placement or lost section instructions never silently alters a draft',()=>{
 assert.throws(()=>plan(paper(),paper(),{target:'deleted'}),/không còn/);
 assert.throws(()=>plan(paper(),paper(),{target:'I',after:'deleted'}),/thay đổi/);
 const incoming=paper();incoming.sections[0].instructions='Important instructions';
 assert.throws(()=>plan(paper(),incoming,{target:'I'}),/hướng dẫn/);
 assert.equal(plan(paper(),incoming).total,4);
});
test('drawing imports retain existing source code and block ambiguous drawing ids',()=>{
 const old=paper(),incoming=paper();
 old._tikz={'abcd-1':'original macro'};incoming._tikz={'dcba-1':'incoming macro'};
 assert.deepEqual(plan(old,incoming).drawings,{'abcd-1':'original macro','dcba-1':'incoming macro'});
 incoming._tikz={'abcd-1':'same name, different preamble'};
 assert.throws(()=>plan(old,incoming),/trùng/);
 assert.deepEqual(old._tikz,{'abcd-1':'original macro'});
 assert.deepEqual(plan(old,incoming,{replace:true}).drawings,incoming._tikz);
});
test('section limit is checked before making any change',()=>{
 const old=paper();old.sections=Array.from({length:24},(_,i)=>({...paper().sections[0],id:'P'+i}));
 assert.throws(()=>plan(old,paper()),/24 phần/);
 assert.equal(plan(old,paper(),{target:'P0'}).sections.length,24);
});
