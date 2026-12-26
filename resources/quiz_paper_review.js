// AI updates the saved draft; the teacher reviews the complete paper once.
window.quizReview = ({root, data, element, action, api, message, paint, paintAll, place, ordinal, issueOf, open, edit, show, autoStart, autoQuestion, autoFinish, confirmWhole, viewWhole}) => {
    const ai = root.dataset.ai === '1';
    let filter = 'all', batch = null, logRows = [], logOpen = false, logError = '';
    const list = () => data.sections.flatMap(s => s.groups.flatMap(g => g.questions));
    const missing = q => q.kind !== 'ES' && (q.key == null || q.key === '' || (Array.isArray(q.key) && !q.key.length) || (typeof q.key === 'object' && !Object.keys(q.key).length));
    function face(q) {
        const p = place(q);
        const values = ['kind','body','options','targets','key','explanation','tolerance','import_issues','points','decimals','case_sensitive','partial'].map(k => q[k] ?? null);
        if (q.rule) values.push(q.rule);
        values.push([p?.section.instructions, p?.group.prompt, p?.group.audio].map(v => v ?? null));
        const stable = value => Array.isArray(value) ? value.map(stable) : value && typeof value === 'object' ? Object.keys(value).sort().map(key=>[key,stable(value[key])]) : value;
        const text = JSON.stringify(stable(values));
        let hash = 2166136261;
        for (let i = 0; i < text.length; i++) hash = Math.imul(hash ^ text.charCodeAt(i), 16777619) >>> 0;
        return hash.toString(16) + ':' + text.length;
    }
    // A question the AI could not be asked about counts as not done.
    const finding = q => q.ai_auto && !q.ai_auto.result.error && q.ai_auto.face === face(q) ? q.ai_auto : null;
    const uncertain = q => Boolean(finding(q) && !['agree','key_ok','none'].includes(finding(q).result.verdict));
    function sourceMissing(q) {
        const spot = place(q);
        const parts = [q.body, ...((q.options || []).map(option => option.text)), ...((q.targets || []).map(option => option.text)), spot?.group.prompt, spot?.section.instructions];
        return parts.some(value => /\[HÌNH |\[Cần bổ sung ảnh |\[ẢNH WORD CẦN SỬA\]/iu.test(value || '')) ||
            finding(q)?.result.issues?.some(issue => issue.field === 'image' && issue.severity === 'error');
    }
    function state(q) {
        if (sourceMissing(q)) return 'source';
        if (uncertain(q)) return 'suspect';
        if (issueOf(q) || missing(q)) return 'issue';
        if (q.kind === 'ES') return 'manual';
        if (finding(q)?.changed.length) return 'changed';
        if (finding(q)) return 'checked';
        return 'pending';
    }
    const labels = {changed:'AI đã chỉnh', checked:'AI đã kiểm', source:'Thiếu dữ liệu nguồn', suspect:'Cần rà kết quả AI', issue:'Cần hoàn thiện', manual:'Giáo viên chấm', pending:'Chưa chạy AI'};
    const visibleIssue = q => ['source', 'suspect', 'issue'].includes(state(q));
    const filters = [
        ['all','Tất cả',()=>true], ['suspect','Cần xử lý',visibleIssue], ['changed','AI đã chỉnh',q=>state(q)==='changed'],
        ['pending','Chưa chạy AI',q=>state(q)==='pending'], ['manual','Giáo viên chấm',q=>state(q)==='manual'],
    ];
    const visible = q => filters.find(f=>f[0]===filter)[2](q);
    async function logs(append = false) {
        logOpen = true;
        try {
            const result = await api(root.dataset.save, {action:'ai_history', ...(append && logRows.length ? {before:logRows.at(-1).id} : {})});
            logRows = append ? [...logRows,...result.entries] : result.entries;
            logError = '';
        } catch (error) { logError = error.message; }
        show();
    }
    async function runAll(retry = false, question = null) {
        if (batch) return;
        const queue = question ? [question] : retry ? list().filter(q=>uncertain(q) && !sourceMissing(q)) : list();
        if (!queue.length) return;
        batch = {total:queue.length, done:0, changed:0, stop:false};
        show();
        try {
            const run = await autoStart(), waiting = [...queue], failed = [];
            // A busy server is asked again; one odd question does not stop the paper.
            const one = async q => {
                for (let tries = 0; ; tries++) {
                    try { return await autoQuestion(q,run,retry || Boolean(question)); }
                    catch (error) {
                        if (tries >= 5 || batch.stop || !/đang bận|đang xử lý|nhiều việc/i.test(error.message)) throw error;
                        await new Promise(done => setTimeout(done, 2000 * (tries + 1)));
                    }
                }
            };
            const worker = async () => {
                while (waiting.length && !batch.stop) {
                    const q = waiting.shift();
                    try {
                        const result = await one(q);
                        if (result.changed?.length) batch.changed++;
                    } catch (error) {
                        failed.push(ordinal(q));
                        const wide = !error.question || /khóa AI|hạn mức|cổng OpenRouter|mô hình AI/i.test(error.message);
                        if ((wide || failed.length >= 3) && !batch.stop) {
                            batch.stop = true;
                            message(error.message + ' Các câu đã xong vẫn được lưu.',true);
                        }
                    }
                    batch.done++;
                    show();
                }
            };
            await Promise.all([worker(), worker(), worker()]);
            if (!batch.stop) message('Đã xử lý ' + (batch.done - failed.length) + ' câu, tự chỉnh ' + batch.changed + ' câu.' + (failed.length ? ' Chưa xong câu ' + failed.sort((a,b)=>a-b).join(', ') + '; chạy lại để thử tiếp.' : ' Xem lại toàn đề rồi xác nhận một lần.'), Boolean(failed.length));
        } catch (error) { message(error.message,true); }
        finally { batch = null; autoFinish(); if (logOpen) await logs(); show(); }
    }
    function choose(q) { if (!batch) open(q); }
    function summary(current) {
        const all=list(), checked=all.filter(finding).length, changed=all.filter(q=>finding(q)?.changed.length).length;
        const box=element('section',null,'pr-summary pr-whole');
        box.append(element('strong','AI hỗ trợ soạn đề'));
        const progress=element('progress');progress.max=all.length||1;progress.value=batch?batch.done:checked;
        progress.setAttribute('aria-label','Tiến độ AI hoàn thiện đề');box.append(progress);
        box.append(element('p',checked+'/'+all.length+' câu đã xử lý · '+changed+' câu đã chỉnh · '+all.filter(q=>visibleIssue(q)).length+' câu cần xử lý.','pr-auto-summary'));
        const tools=element('div',null,'paper-inline');
        if (batch) {
            tools.append(element('strong','Đang xử lý '+batch.done+'/'+batch.total),action(batch.stop?'Đang dừng…':'Dừng lại',()=>{batch.stop=true;show();},'pr-batch-stop'));
        } else {
            if (ai) {
                const reviewAll=action('AI tạo và kiểm đáp án toàn đề',()=>runAll(),'paper-primary');
                reviewAll.disabled=!all.length;
                tools.append(reviewAll);
                if(all.some(q=>uncertain(q) && !sourceMissing(q))) tools.append(action('AI thử lại câu cần rà',()=>runAll(true),'paper-quiet'));
            }
            tools.append(action('Xem toàn đề và đáp án',viewWhole),action('Nhật ký sửa đổi',()=>logs(),'paper-quiet'));
        }
        box.append(tools);
        box.append(element('p','AI lưu kết quả vào bản nháp. Xem lại toàn đề và đáp án trước khi giao.','pe-meta'));
        if (!batch && all.some(q=>q.ai_auto || q.import_issues?.length)) {
            const confirmation=element('label',null,'paper-check');
            const check=element('input');check.type='checkbox';
            confirmation.append(check,element('span','Tôi đã xem toàn bộ đề, đáp án và các lưu ý; đã sửa những chỗ cần thiết.'));
            const approve=action('Xác nhận đã xem lại toàn đề',async()=>{
                approve.disabled=true;
                try {await confirmWhole();await logs();}catch(error){message(error.message,true);approve.disabled=false;}
            },'paper-primary');
            approve.disabled=true;
            check.addEventListener('change',()=>{approve.disabled=!check.checked;});
            box.append(confirmation,approve);
            if (data._ai_review) box.append(element('p','Đã xác nhận toàn đề lúc '+new Date(data._ai_review.at).toLocaleString('vi-VN')+'. Chưa giao bài.','pr-verdict is-ok'));
        }
        const pick=element('div',null,'pe-scope');
        for(const [id,label,test] of filters) {
            const count=all.filter(test).length;
            if(!count&&id!=='all'&&id!==filter)continue;
            const button=action(label+' '+count,()=>{filter=id;const first=all.find(visible);if(first)choose(first);else show();});
            button.disabled=Boolean(batch);button.setAttribute('aria-pressed',filter===id);pick.append(button);
        }
        box.append(pick);
        const overview=element('div',null,'pr-overview');
        for(const q of all.filter(visible)) {
            const row=action(null,()=>choose(q),'pr-overview-row');row.disabled=Boolean(batch);
            row.append(element('b',String(ordinal(q))),element('span',String(q.body||'Câu chưa có nội dung').replace(/!\[[^\]]*\]\([^)]*\)/g,'[Hình]').slice(0,100)),element('small',labels[state(q)]||'Chưa chạy AI'));
            overview.append(row);
            // The reason stands under the question it belongs to.
            if(q===current){row.setAttribute('aria-current','true');overview.append(detail(q));}
        }
        box.append(overview);
        if(logOpen) box.append(historyPanel());
        return box;
    }
    function logPlace(ref) {
        if(!ref)return 'Toàn đề';
        const at=ref.indexOf('/');
        return at<0?ref:(data.sections.length>1?'Phần '+ref.slice(0,at)+' · ':'')+'Câu '+ref.slice(at+1);
    }
    function historyPanel() {
        const box=element('section',null,'pr-history');
        box.append(element('strong','Nhật ký trên máy chủ'),action('Ẩn nhật ký',()=>{logOpen=false;show();},'paper-quiet'));
        if(logError) box.append(element('p',logError,'paper-error'));
        if(!logRows.length) box.append(element('p','Chưa có lượt sửa AI.','pe-meta'));
        const fieldNames={source_text:'Nguồn đề và đề xuất định dạng',body:'Đề và ô trả lời',kind:'Dạng câu',key:'Đáp án',partial:'Điểm từng phần',explanation:'Lời giải'};
        for(const log of logRows) {
            const item=element('details');
            item.append(element('summary',new Date(log.at).toLocaleString('vi-VN')+' · '+log.user+' · '+logPlace(log.ref)+' · '+(log.action==='format_proposal'?'Đề xuất định dạng':log.action==='whole_review'?'Xác nhận toàn đề':Object.keys(log.changed||{}).length?'Đã tự chỉnh':['agree','key_ok','none'].includes(log.result?.verdict)?'Đáp án khớp':'Còn lưu ý')));
            const inside=element('div',null,'paper-expand');
            if(log.result) inside.append(element('p',[log.result.preparation,log.result.reasoning].filter(Boolean).join('\n')),element('small','Mô hình: '+(log.result.model||'Kiểm tra cấu trúc / API lỗi')+' · Chi phí: '+(log.result.cost == null ? 'Xem sổ usage (API chưa hoàn tất)' : log.result.cost+' USD')));
            for(const [field,delta] of Object.entries(log.changed||{})) {
                inside.append(element('strong',fieldNames[field]||field));
                const pair=element('div',null,'pr-log-diff');
                for(const [label,value] of [['Trước',delta.before],['Sau',delta.after]]) {
                    const cell=element('div');cell.append(element('b',label),element('pre',typeof value==='string'?value:JSON.stringify(value,null,2)));pair.append(cell);
                }
                inside.append(pair);
            }
            item.append(inside);box.append(item);
        }
        if(logRows.length && logRows.length%20===0)box.append(action('Xem nhật ký cũ hơn',()=>logs(true)));
        return box;
    }
    function detail(q) {
        const pane=element('div',null,'pr-detail');
        const head=element('header',null,'pr-head');head.append(element('strong','Câu '+ordinal(q)),element('span',labels[state(q)]||'Chưa chạy AI','pr-chip'));
        const editButton=action('Sửa câu này',()=>edit(q),'paper-quiet');editButton.disabled=Boolean(batch);head.append(editButton);
        if(ai) {
            const check=action('AI kiểm câu này',()=>runAll(false,q),'paper-quiet');
            check.disabled=Boolean(batch);
            head.append(check);
        }
        pane.append(head);
        if(issueOf(q))pane.append(element('p',issueOf(q),'paper-error'));
        const found=finding(q)?.result;
        if(found){
            if(uncertain(q)&&found.answer)pane.append(element('p','AI giải ra: '+found.answer+'. Đối chiếu với đáp án đang có.','pr-verdict'));
            else pane.append(element('p',found.preparation||{agree:'AI giải ra cùng đáp án.',key_ok:'Đáp án đúng.',none:'Nội dung đề ổn. Giáo viên chấm câu này.'}[found.verdict]||'AI chưa đủ căn cứ. Xem ghi chú dưới đây.','pr-verdict'));
            for(const issue of found.issues||[]) {
                const row=element('div',null,'pr-local');row.append(element('strong',issue.message));if(issue.suggestion)row.append(element('p',issue.suggestion));pane.append(row);
            }
            if(found.reasoning)pane.append(paint(element('div'),found.reasoning));
        }
        return pane;
    }
    function panel(q) {
        const pane=element('div',null,'pr-panel');pane.append(summary(q));
        if(q&&!visible(q))pane.append(detail(q));
        return pane;
    }
    return {state,visible,labels,start:(question=null)=>runAll(false,question),render(pane,q){const moved=window.quizReview.current!==q;window.quizReview.current=q;const top=pane.scrollTop;pane.replaceChildren(panel(q));pane.scrollTop=top;paintAll(pane);if(moved&&!batch)pane.querySelector('[aria-current]')?.scrollIntoView({block:'nearest'});}};
};
