/* Local batch history, reconciliation and recovery. */
(()=>{
  'use strict';
  const cls='wide b-dialog b-history';
  const close='<button class="btn" data-close>关闭</button>';
  const isCurrent=b=>b.isConnected&&modal.open;
  const available=i=>!i.moved&&['waiting','unsent'].includes(i.state);
  const remote=(s,i)=>s.parent.replace(/\/+$/,'')+'/'+i.folder;
  function problem(e){
    fail(modal,e);modal.querySelector('.error').scrollIntoView({block:'nearest'});
  }

  function history(data,offset){
    const rows=data.rows.map(b=>`<button class="bh-row" data-batch="${esc(b.id)}">
      <span>${tag(b.user)} <b>#${esc(b.id)}　${esc(b.project||b.file)}</b>
      <small>${fmtDate(b.ts)} · ${b.total} 项${b.project?' · '+esc(b.file):''}${b.total>1?' 等':''}</small></span>
      <span class="bh-counts"><span class="success">已受理 ${b.accepted}</span>
        ${b.unknown?`<span class="failure">待核对 ${b.unknown}</span>`:''}
        ${b.continuation?'<b>单点续算</b>':b.pipeline?'<b>多步</b>':''}${b.scheduled&&!b.continuation?'<b>调度</b>':''}
        ${b.available?`<b>${b.continuation?'未发出':b.scheduled?'未投递':'可恢复'} ${b.available}</b>`:''}
        ${b.total>b.unknown+b.available+b.accepted?'<span class="muted">已转新批次</span>':''}
      </span>${icon('ChevronRight')}</button>`).join('');
    const pager=offset||data.more?`<button id="bhPrev" class="btn small" ${offset?'':'disabled'}>上一页</button>
      <span class="muted">第 ${1+offset/20} 页</span><button id="bhNext" class="btn small" ${data.more?'':'disabled'}>下一页</button>`:'';
    show(modal,'批次记录',
      `<div class="b-hint">${demo?'演示记录仅在本次运行中保留。':'本机仅保存文件名、内容摘要、提交设置和结果。'}恢复时需重新选择原输入并确认。结果未知的任务不会重发。</div>`+
      (rows||empty('暂无批次记录，确认批量提交后会显示在这里。')),pager+close,cls);
    for(const b of modal.querySelectorAll('[data-batch]'))b.onclick=()=>openBatches(b.dataset.batch,offset);
    if(pager){
      $('#bhPrev').onclick=()=>openBatches('',offset-20);
      $('#bhNext').onclick=()=>openBatches('',offset+20);
    }
  }

  function detail(data,offset,checked){
    const {settings:s,items,id}=data;
    const accessible=hasQueue(s.user);
    const restore=!accessible||data.managed||s.continuation?[]:items.filter(available),unknown=items.filter(i=>i.state==='unknown');
    const unlinked=items.filter(i=>i.unlinked);
    const head=`<div class="row">${tag(s.user)} <b>${esc(s.project||'未指定项目')}</b><span class="muted right">${fmtDate(data.ts)}</span></div>
      <div class="b-hint">${s.cores} 核 · ${s.memory} GiB · ${s.hours} 小时 · ${esc(s.queue||'默认队列')} · ${esc(s.executable)} · ${s.sync==='0'?'保留原资源':'同步资源'}
      ${s.retryOf?' · 重算来源 '+esc(s.retryOf.user+' '+s.retryOf.id):''}</div>`;
    const warning=(accessible?'':'<div class="warn">未配置原 计算服务器。当前只能查看本机批次记录。</div>')+(unknown.length?`<div class="warn">${unknown.length} 项结果未知，可能正在提交或已被调度器受理。核对时按账号和唯一工作目录匹配作业。未找到记录时请检查远程目录，切勿直接重发。</div>`:'')+
      (unlinked.length?`<div class="warn">${unlinked.length} 份已受理的回执尚未关联本机作业。请核对账号、编号和目录，不要重新提交。</div>`:'');
    const list=items.map((i,n)=>{
      const action=i.moved?`<button class="link" data-moved="${i.moved}">转至批次 #${i.moved}</button>`:
        i.state==='accepted'?`<button class="link" data-bjob="${n}">已受理 · ${esc(i.id)}${i.unlinked?' · 待关联':''} ${icon('ChevronRight')}</button>`:
        i.state==='unknown'?`<b class="failure">结果未知</b>${accessible&&servers[s.user]?.online?`<button class="link" data-bdir="${n}">检查目录</button>${i.proof?`<button class="link" data-resolve="${n}">确认未发出</button>`:''}`:''}`:
        data.managed?'<b>等待投递</b>':'<b>未发出</b>';
      const progress=accessible&&s.pipeline&&i.state==='accepted'?`<button class="link" data-stage-item="${n}">阶段进度</button>`:'';
      return `<div class="bh-row"><span><b>${n+1}. ${esc(i.file)}</b><small class="mono">${esc(remote(s,i))}</small></span><span class="bh-counts">${progress}${action}</span></div>`;
    }).join('');
    const foot=`<button class="link" id="bhList">${icon('ChevronLeft')}批次记录</button>
      <button class="btn" id="bhUsage">${icon('Chip')}资源复盘</button>
      ${accessible&&(unknown.length||unlinked.length)?`<button class="btn" id="bhCheck">${unlinked.length?'核对回执':'核对未知项'}</button>`:''}
      ${restore.length?`<button class="btn primary" id="bhResume">恢复未发出 · ${restore.length}</button>`:close}`;
    show(modal,'批次 #'+id,head+warning+(checked?`<p class="note" role="status">${esc(checked)}${unknown.length||unlinked.length?'':'已找到匹配记录。'}</p>`:'')+list+
      (restore.length?'<p class="b-hint">未发出指尚未调用提交命令，远程目录可能已有文件。可只选择部分原文件，系统会核对文件名和内容。重新预览并确认后才会在新目录提交。</p><input type="file" multiple accept=".gjf,.com" id="bhFiles" hidden>':''),foot,cls);
    $('#bhList').onclick=()=>openBatches('',offset);
    $('#bhUsage').hidden=!accessible;
    $('#bhUsage').onclick=()=>window.openUsage({batch:String(id),offset});
    if(s.continuation){
      const ref=s.continuation;
      modal.querySelector('.dlgbody').insertAdjacentHTML('afterbegin',`<div class="rc-start"><span>单点续算 · 已保留原目录${ref.limit?' · 共享并发上限 '+esc(ref.limit):''}
       ${items.some(available)?' · 未发出项请回原批次的阶段进度重新核对。':''}</span>
       <button class="btn small" id="rcParent">原批次 #${esc(ref.batch)}</button></div>`);
      $('#rcParent').onclick=()=>openBatches(ref.batch,offset);
    }else if(accessible&&s.schedule){
      const cfg=JSON.parse(s.schedule);
      $('#bhList').insertAdjacentHTML('afterend',`<button id="bhDispatch" class="btn">并发调度</button>`);
      $('#bhDispatch').onclick=()=>openDispatch(id);
      modal.querySelector('.dlgbody').insertAdjacentHTML('afterbegin',`<p class="note">本批在队 ≤ ${cfg.limit} · 每轮 ≤ ${cfg.burst} · 前序 ${cfg.predecessors.length} 项。${data.managed?'接下来的输入已由本机会话管理。':restore.length?'需重新选择原文件，核实在队作业后再恢复。':''}</p>`);
    }
    for(const el of modal.querySelectorAll('[data-stage-item]'))el.onclick=()=>window.showPipeline(id,items[+el.dataset.stageItem],s);
    for(const b of modal.querySelectorAll('[data-moved]'))b.onclick=()=>openBatches(b.dataset.moved,offset);
    for(const b of modal.querySelectorAll('[data-bdir]'))b.onclick=()=>{
      modal.close();go('files',s.user,remote(s,items[b.dataset.bdir]));
    };
    for(const b of modal.querySelectorAll('[data-resolve]'))b.onclick=()=>{
      const item=items[b.dataset.resolve];
      show(promptBox,'确认未发出',`<div class="row">${tag(s.user)} <b>批次 #${esc(id)} · ${esc(item.file)}</b></div>
        <p class="note break"><code>${esc(remote(s,item))}</code></p>
        <p class="warn">队列中查不到作业也可能是作业已经结束。误判可能导致重复计算。无法确认时请返回，保留未知状态。</p>
        <p class="note">只更新本机回执并记入操作记录，不会重发、取消作业或删除文件。关联调度可能继续投递后续输入。</p>
        <label><input type="checkbox" id="bhVerified"> 我已核对远程目录和提交记录，确认未被调度器受理</label>
        <label class="fieldlabel">输入末级目录名确认<input id="bhFolder" class="field mono" autocomplete="off" placeholder="${esc(item.folder)}"></label>`,
        cancel+'<button class="btn danger" disabled id="bhResolve">标记未发出</button>');
      const go=$('#bhResolve'),input=$('#bhFolder'),verified=$('#bhVerified');
      input.oninput=verified.onchange=()=>{go.disabled=!verified.checked||input.value.trim()!==item.folder};
      go.onclick=async()=>{
        if(go.disabled||!verified.checked||input.value.trim()!==item.folder)return;
        lockBox(promptBox,true);go.disabled=input.disabled=verified.disabled=true;
        go.innerHTML=spin()+' 核对队列';
        try{
          await api('batchResolve',{batch:id,user:s.user,folder:item.folder,proof:item.proof,confirm:input.value.trim(),reviewed:'unsent'});
          promptBox.close();toast('已记录未发出，未重新提交');openBatches(id,offset);
        }catch(e){
          fail(promptBox,e);go.textContent='返回并重新核对';go.disabled=false;
          go.onclick=()=>{promptBox.close();openBatches(id,offset)};
        }finally{lockBox(promptBox,false)}
      };
    };
    for(const b of modal.querySelectorAll('[data-bjob]'))b.onclick=async()=>{
      b.disabled=true;
      try{
        const j=await api('batchJob',{batch:id,folder:items[b.dataset.bjob].folder});
        if(!isCurrent(b))return;
        const live=j.active&&servers[j.user]?.online&&all().some(k=>keyFor(k)===keyFor(j)&&k.runKey===j.runKey);
        if(live)details(j,false);else recordedJob(j);
        modal.querySelector('.dlgfoot').insertAdjacentHTML('afterbegin',`<button class="link" id="bhBack">${icon('ChevronLeft')}批次 #${esc(id)}</button>`);
        $('#bhBack').onclick=()=>openBatches(id,offset);
      }catch(e){if(isCurrent(b))problem(e)}
      finally{b.disabled=false}
    };
    const check=$('#bhCheck');
    if(check)check.onclick=async()=>{
      const server=servers[s.user];
      check.disabled=true;check.innerHTML=spin()+' 核对中';
      const query=server.mode!=='off'&&!server.busy;
      if(query)await refresh(s.user);
      if(!isCurrent(check))return;
      const status=query&&server.online?'已刷新队列并核对本机记录。':'队列暂时无法刷新，本次仅核对本机记录。';
      openBatches(id,offset,status);
    };
    const picker=$('#bhFiles');
    if(!picker)return;
    $('#bhResume').onclick=()=>{
      if(!servers[s.user]?.online)return problem(Error('请先连接原账号 '+s.user+'，再恢复批次。'));
      picker.click();
    };
    picker.onchange=()=>{
      const chosen=Array.from(picker.files);picker.value='';
      if(!chosen.length)return;
      const names=new Set(restore.map(i=>i.file)),bad=chosen.find(f=>!names.has(f.name));
      if(bad)return problem(Error(bad.name+' 不在可恢复的未发出项中。请只选择上方标记为未发出的原文件。'));
      if(new Set(chosen.map(f=>f.name)).size!==chosen.length)return problem(Error('原文件不能重复选择。'));
      const files=restore.map(i=>chosen.find(f=>f.name===i.file)).filter(Boolean);
      window.batchSubmit(files,false,{user:s.user,project:s.project,retryOf:s.retryOf,restore:data});
    };
  }

  async function openBatches(batch='',offset=0,checked=''){
    show(modal,'批次记录',`<div id="bhLoading">${spin()} 读取本机记录…</div>`,close,cls);
    const root=$('#bhLoading');
    try{
      const data=batch?await api('batchDetail',{batch,check:checked?'1':'0'}):await api('batchHistory',{offset:String(offset)});
      if(!isCurrent(root))return;
      if(batch)detail(data,offset,checked);else history(data,offset);
    }catch(e){if(isCurrent(root)){root.hidden=true;problem(e)}}
  }
  window.openBatches=openBatches;
})();
