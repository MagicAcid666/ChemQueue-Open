// Pending inputs stay in the dashboard process, not in this tab or SQLite.
(()=>{
'use strict';
const button=(act,label,primary=false)=>`<button class="btn small ${primary?'primary':''}" data-da="${act}">${label}</button>`;
const label={active:'调度中',paused:'已暂停',handoff:'等待交接',done:'已全部投递',stopped:'已停止',error:'需要核对'};
let timer;
window.dispatchSummary=s=>{
 const el=$('#dpOverview');
 if(!el||!s)return;
 el.hidden=!s.total;
 if(!s.total)return;
 const parts=[s.total+' 批',s.pending+' 项待投递'];
 if(s.inflight)parts.push(s.inflight+' 项投递中');
 if(s.paused)parts.push(s.paused+' 批已暂停');
 if(s.handoff)parts.push(s.handoff+' 批待交接');
 const line=parts.join(' · '),node=el.querySelector('span');
 if(node.textContent!==line)node.textContent=line;
 el.classList.toggle('attention',!!(s.paused||s.handoff));
};
window.startDispatch=async plans=>{
 let draft='';
 const submitting=$('#bStart'),payloads=plans.map(({plan})=>plan.receipt);
 try{
  for(const [i,{plan,input}] of plans.entries()){
   submitting.textContent=`正在本机核对 ${i+1} / ${plans.length}`;
   const r=await api('dispatchStage',{...input,confirm:plan.confirm,draft});
   draft=r.draft;
  }
  submitting.textContent='正在建立调度批次…';
  const r=await api('dispatchStart',{draft,receipts:JSON.stringify(payloads)});
  draft='';
  promptBox.close();window.openDispatch(r.batch);
 }catch(e){
  if(draft)await api('dispatchDrop',{draft}).catch(()=>{});
  submitting.textContent='重新核对并启动调度';
  throw Error(e.message+' 请先查看“操作记录 → 并发调度”，确认有无已启动的批次。');
 }
};
function card(r,pinned){
 const cfg=r.policy,done=['done','stopped','error'].includes(r.state);
 const deps=r.parents.map(p=>`<span class="dp-dep">${esc(p.user)} · ${esc(p.id)} · ${esc(p.name)}</span>`).join('');
 const bar=(r.accepted*100/r.total).toFixed(2);
 return `<article class="dp-row ${pinned?'dp-focus':''}" data-db="${r.id}">
  <div class="dp-head">${tag(r.user)}<b>#${r.id}　${esc(r.project||r.first)}</b>
   <span class="dp-state ${esc(r.state)}">${label[r.state]}</span></div>
  <div class="dp-fig"><div><b>${r.accepted} / ${r.total}</b>已受理</div><div><b>${done?'—':r.occupied+' / '+cfg.limit}</b>本批占用 / 上限</div><div><b>${cfg.burst}</b>每轮最多</div><div><b>${done?'—':r.pending}</b>待投递</div></div>
  <div class="dp-line"><i style="width:${bar}%"></i></div>
  ${!done&&r.inherited?`<p>含 ${r.inherited} 份关联批次作业占用或待核实。</p>`:''}
  ${deps?`<div class="dp-deps">前序条件 · ${cfg.condition==='normal'?'正常结束':'已离队'}　${deps}</div>`:''}
  <p>${esc(r.message)}${r.inflight?' 本次已发出的请求会继续核对回执。':''}</p>
  <div class="dp-actions"><small>${r.updated?'上次检查 '+fmtDate(r.updated):'本次会话'}${r.state==='active'&&!r.busy?' · 约 '+r.seconds+' 秒后复查':''}</small>
   ${r.state==='active'?button('pause','暂停')+(r.busy?'':button('check','立即检查')):''}
   ${r.state==='paused'&&!r.busy?button('resume','继续调度',true):''}
   ${r.state==='handoff'?button('handoff','核对交接',true):''}
   ${!done?button('stop','停止投递'):''}
   ${button('detail','批次详情')}</div></article>`;
}
window.openDispatch=function(pin=''){
 clearTimeout(timer);
 show(modal,'并发调度',`<section id="dpBox"><p class="note">上限按本批计算，排队、挂起和运行均占名额。每轮先读取最新队列，网络异常时等待重试。最小化到托盘可继续调度。</p>
  <div id="dpList">${spin()} 读取调度记录…</div></section>`,
  '<button id="dpBatches" class="btn">批次记录</button><button id="dpRefresh" class="btn">刷新状态</button><button class="btn primary" data-close>关闭</button>','wide dp-window');
 const root=$('#dpBox'),list=$('#dpList');
 const visible=()=>modal.open&&root.isConnected;
 let working=false,rows=[];
 async function redraw(){
  clearTimeout(timer);
  if(!visible()||working)return;
  working=true;
  try{
   const d=await api('dispatchList');
   if(!visible())return;
   window.dispatchSummary(d.dispatch);
   const scroll=modal.querySelector('.dlgbody'),at=scroll.scrollTop;
   const last=document.activeElement,focus=last?.dataset.da,id=last?.closest('[data-db]')?.dataset.db;
   rows=d.rows.sort((a,b)=>Number(b.id===pin)-Number(a.id===pin));
   list.innerHTML=(pin&&!rows.some(r=>r.id===pin)?'<p class="note">该批次不在本次调度会话中。请到批次记录核实剩余项。</p>':'')+
    (rows.map(r=>card(r,r.id===pin)).join('')||empty('本次会话暂无调度。在批量提交中展开并发与多步设置，勾选并发调度。','Workflow'))+
    '<p class="note">退出软件后不再自动投递，待发的输入从内存移除。重新打开“批次记录”可选择原输入恢复。暂停和停止均不会撤销已经提交的作业。</p>';
   if(id&&focus)list.querySelector(`[data-db="${id}"] [data-da="${focus}"]`)?.focus({preventScroll:true});
   scroll.scrollTop=at;
  }catch(e){if(visible())fail(modal,e)}
  finally{working=false;if(visible())timer=setTimeout(redraw,4000)}
 }
 async function action(r,act){
  if(!visible())return;
  clearTimeout(timer);
  try{
   await api('dispatchControl',{batch:r.id,action:act,bridge:r.bridge||''});
   if(visible())modal.querySelector('.error').textContent='';
  }catch(e){if(visible())fail(modal,e)}
  if(visible())redraw();
 }
 list.onclick=e=>{
  const b=e.target.closest('[data-da]');if(!b)return;
  const r=rows.find(x=>x.id===b.closest('[data-db]').dataset.db),act=b.dataset.da;
  if(act==='detail')return openBatches(r.id);
  if(act==='stop'||act==='handoff'){
   const stop=act==='stop';
   show(promptBox,stop?'停止批次 #'+r.id+' 的后续投递':'确认跨账号交接',stop?
    '<p>已经发出的请求和 作业继续执行。停止后待发输入会从内存清除，需要重新选择原文件才能恢复。</p>':
    `<p>以下前序已确认正常结束。请核对本地输入是否来自预期结果。</p>
     ${r.parents.map(p=>`<p>${tag(p.user)}　${esc(p.id)} · ${esc(p.name)}</p>`).join('')}
     <p>目标　${tag(r.user)}　<code>${esc(r.parent)}</code></p>
     <pre>${esc(r.files.slice(r.accepted).join('\n'))}</pre>
     <details id="dpInputs"><summary>查看实际待提交的输入</summary>
      <select class="field" aria-label="待交接输入" id="dpFile">${r.files.slice(r.accepted).map((f,k)=>`<option value="${k}">${esc(f)}</option>`).join('')}</select>
      <pre id="dpInputText"></pre></details>
     <p class="note">确认后会投递之前预览过的本地输入，不会跨服务器传输原始目录或检查点。</p>`,
    cancel+`<button class="btn ${stop?'danger':'primary'}" id="dpConfirm">${stop?'停止投递':'已核对文件和目标，继续'}</button>`);
   if(!stop){
    const target=$('#dpInputText'),sel=$('#dpFile');
    sel.onchange=async()=>{
     const index=sel.value;
     target.textContent='读取中…';
     try{
      const d=await api('handoffPreview',{batch:r.id,bridge:r.bridge,index});
      if(index!==sel.value)return;
      target.textContent=d.user+' · '+d.parent+'/'+d.folder+'\n\n'+(d.stages.length?
       d.stages.map(s=>s.input+'\n'+s.content).join('\n'):d.content);
     }catch(e){target.textContent=e.message}
    };
    $('#dpInputs').ontoggle=e=>{if(e.target.open)sel.onchange()};
   }
   $('#dpConfirm').onclick=()=>{promptBox.close();action(r,act)};
  }else{b.disabled=true;action(r,act)}
 };
 $('#dpRefresh').onclick=redraw;
 $('#dpBatches').onclick=()=>openBatches();
 redraw();
};

const stage={opt:'结构优化',freq:'频率核验',sp:'单点能',archive:'归档清单'};
const stages={OK:'已通过',RUNNING:'执行中',FAILED:'已中止',WAIT:'未开始'};
function stageTiming(step){
 const parts=[];
 if(step.duration!=null)parts.push('本步耗时 '+step.duration+' 秒');
 if(step.elapsed!=null)parts.push(step.state==='RUNNING'?'启动后第 '+step.elapsed+' 秒开始':'累计 '+step.elapsed+' 秒');
 if(step.reason)parts.push(step.reason);
 return parts.length?'<small>'+esc(parts.join(' · '))+'</small>':'';
}
window.showPipeline=async function(batch,item,settings){
 const plan=JSON.parse(settings.pipeline);
 show(promptBox,'多步计算 · '+item.file,'<div id="dpSteps"></div>',
  cancel+'<button class="btn" id="dpReload">刷新进度</button><button class="btn" id="dpOpen">工作目录</button><button class="btn primary" id="dpPair" hidden>用于能垒图</button>','wide dp-window');
 const area=$('#dpSteps'),btn=$('#dpReload');
 const dir=settings.parent.replace(/\/+$/,'')+'/'+item.folder;
 $('#dpOpen').onclick=()=>{promptBox.close();modal.close();go('files',settings.user,dir)};
 async function load(){
  btn.disabled=true;
  const pairButton=$('#dpPair');pairButton.hidden=true;
  area.innerHTML=spin()+' 正在读取阶段记录…';
  try{
   const data=await api('pipelineStatus',{batch,folder:item.folder});
   if(!area.isConnected)return;
   const failed=data.steps.findIndex(s=>s.state==='FAILED');
   if(!data.demo&&plan.end==='sp'&&data.steps.every(s=>s.state==='OK')&&data.job&&data.manifestSha256){
    pairButton.hidden=false;
    pairButton.onclick=()=>{
     promptBox.close();
     window.openEnergy([],{batch,folder:item.folder,file:item.file,...data.job,manifest:data.manifestSha256});
    };
   }
   area.innerHTML=`<div class="dp-head">${tag(settings.user)} <b>${esc(item.id)}</b> · ${plan.target==='ts'?'过渡态 · 1 个虚频':'稳定态 · 无虚频'}</div>
    <p class="note mono">${esc(data.workdir)}</p>
    ${data.demo?'<p class="warn">离线演示不运行 Gaussian。以下为计划顺序。</p>':''}
    ${data.continuation?`<p class="note">续算自批次 #${esc(data.continuation.batch)} · 复用优化和频率，重新计算单点并归档。</p>`:''}
    ${data.interrupted?'<p class="warn">最近一次队列刷新已找不到此作业，阶段记录不完整。请刷新控制台并核对日志，确认是否中途终止。</p>':''}
    ${data.steps.map((s,i)=>`<div class="dp-stage ${data.interrupted&&s.state==='RUNNING'?'INTERRUPTED':s.state}"><span>${i+1}</span>
      <div><b>${stage[s.key]}</b><small>${esc(plan[s.key]||({opt:'原始 Opt 输入',archive:'SHA-256 文件清单'}[s.key]))}</small>
      ${stageTiming(s)}</div>
      <strong>${s.reused&&s.state==='OK'?'已复用':failed>=0&&i>failed?'已跳过':data.interrupted&&s.state==='RUNNING'?'待核实':data.interrupted&&s.state==='WAIT'?'无记录':stages[s.state]}</strong></div>`).join('')}
    ${data.files.length?`<details><summary>归档清单 · ${data.files.length} 项</summary>
      <pre>${esc(data.files.map(f=>f.sha256+'  '+f.name).join('\n'))}</pre></details>`:''}
    <p class="note">从远程进度文件读取最后一次记录。若作业被强制终止，文件可能停在执行中，请同时核对队列和日志。归档清单记录生成时的摘要，文件仍在作业目录。</p>`;
   if(data.job&&Object.hasOwn(data,'pinned')){
    const action=document.createElement('div');action.className='rc-start';
    if(data.continueBatch){
     action.innerHTML=`<b>已有续算记录</b><button class="btn small" id="rcChild">查看批次 #${esc(data.continueBatch)}</button>`;
     action.querySelector('button').onclick=()=>{promptBox.close();window.openBatches(data.continueBatch)};
    }else if(!data.pinned)action.textContent='该批次没有新版分步摘要，请手工核对原始输入与检查点。';
    else if(data.active)action.textContent='原作业尚在队，请等它离队后刷新控制台和阶段进度。';
    else{
     action.innerHTML='<span>优化和频率已通过，可核对文件后只续算单点。</span><button class="btn primary small" id="rcStart">续算单点</button>';
     action.querySelector('button').onclick=()=>window.openContinuation(batch,item,settings,data);
    }
    area.appendChild(action);
   }
  }catch(e){area.textContent=e.message}
  finally{btn.disabled=false}
 }
 btn.onclick=load;await load();
};
})();

