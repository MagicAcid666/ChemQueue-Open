/* One failed, receipt-bound SP. A signed-off draft is consumed exactly once. */
(()=>{
'use strict';
window.openContinuation=function(batch,item,settings,status){
 if(!hasQueue(settings.user))return toast('仅原调度器 连接可提交续算。');
 const spec=JSON.parse(settings.pipeline);
 const failed=status.steps.find(s=>s.key==='sp');
 const back=()=>window.showPipeline(batch,item,settings);
 show(promptBox,'从单点续算 · '+item.file,`<section id="rcPanel">
  <div class="dp-head">${tag(settings.user)} <b>${esc(item.id)}</b> · 原批次 #${esc(batch)}
   <span class="muted">${failed.state==='FAILED'?'单点失败 · '+esc(failed.reason):'单点中断，需核实退出状态'}</span></div>
  <div class="rc-path">${[['结构优化','复用'],['频率核验','复用'],['单点能','重新计算'],['归档','重新生成']].map(([title,label],i)=>
  `<div><small>${i+1}　${title}</small><b>${label}</b></div>`).join('')}</div>
  <div class="rc-fields">
   <label>单点方法 / 基组及选项<input id="rcSp" class="field mono" spellcheck="false" maxlength="200" value="${esc(spec.sp)}"></label>
   <label>时限 / 小时<input id="rcHours" class="field" type="number" min="1" max="999" value="${esc(settings.hours)}"></label>
  </div>
  <p class="note">沿用 ${esc(settings.cores)} 核、${esc(settings.memory)} GiB、${esc(settings.queue||'默认队列')} 和原 Gaussian 程序。优化输入、频率路线和驻点类型锁定。更换单点方法后请核对整条反应路径的理论级别。</p>
  <div id="rcNote" role="status">先核对原作业离队状态、阶段记录和文件摘要。预览不会提交作业。</div>
  <div id="rcPreview"></div></section>`,
  '<button class="btn" id="rcBack">返回进度</button><button class="btn" id="rcReview">核对并预览</button><button class="btn primary" id="rcSend" disabled>确认提交单点</button>',
  'wide dp-window rc-window');
 const root=$('#rcPanel'),sp=$('#rcSp'),hours=$('#rcHours'),preview=$('#rcPreview'),note=$('#rcNote');
 const check=$('#rcReview'),send=$('#rcSend'),exit=$('#rcBack');
 let draft=null,running=false;
 const here=()=>root.isConnected&&promptBox.open&&modal.open;
 const values=()=>({sp:sp.value.trim(),hours:hours.value});
 const info=(message,problem=false)=>{note.textContent=message;note.classList.toggle('rc-issue',problem)};
 function lock(on){
  running=on;
  exit.disabled=check.disabled=sp.disabled=hours.disabled=on;
  send.disabled=on||!draft;
 }
 function reset(){
  draft=null;preview.replaceChildren();send.disabled=true;check.textContent='核对并预览';
  info('单点设置已变化，请重新核对并预览。');
 }
 sp.oninput=hours.oninput=reset;
 exit.onclick=back;
 check.onclick=async()=>{
  if(running||!here())return;
  reset();
  const v=values();
  if(!v.sp||!/^[1-9]\d{0,2}$/.test(v.hours))return info('请填写单点方法与基组，时限为 1 至 999 小时。',true);
  lock(true);info('正在读取原进度并逐份核对输入、日志和检查点，文件较大时需要一些时间…');
  try{
   const p=await api('continuePreview',{batch,folder:item.folder,...status.job,statusSha256:status.statusSha256,...v});
   if(!here())return;
   if(p.source.user!==status.job.user||p.source.id!==status.job.id||p.source.runKey!==status.job.runKey||
      p.continuation.folder!==item.folder||p.folder===item.folder||!p.confirm||p.hours!==v.hours||
      JSON.parse(p.pipeline).sp!==v.sp)throw Error('预览与所选作业不一致，请返回阶段进度重新核对。');
   const changed=p.oldSp.trim()!==v.sp,delay=p.oldHours!==p.hours;
   const folder=p.parent.replace(/\/+$/,'')+'/'+p.folder;
   preview.innerHTML=`<div class="rc-summary">
    <div><small>原单点</small><b>${esc(p.oldSp)}</b><span>${esc(p.oldHours)} 小时</span></div>
    <div><small>本次单点</small><b>${esc(v.sp)}</b><span>${esc(v.hours)} 小时</span></div></div>
    ${!changed&&!delay?'<p class="warn">路线和时限未调整。请确认原来的失败原因已排除。</p>':''}
    <div class="rc-facts"><b>新目录</b><code>${esc(folder)}</code>
    <b>复用文件</b><span>6 份文件已核对 SHA-256，服务器内复制日志与检查点约 ${esc(bytes(p.bytes))}。原目录保留。</span>
    <b>并发限制</b><span>${p.limit?'与原批次共享 '+esc(p.limit)+' 个名额，提交前再次核对。':'原批次未设并发上限。'}</span></div>
    <details><summary>单点输入对照 · ${esc(p.stages[2].input)}</summary>
     <small>原输入</small><pre>${esc(p.before)}</pre><small>新输入</small><pre>${esc(p.stages[2].content)}</pre></details>
    <details><summary>复用依据 · SHA-256</summary>
     <pre>${Object.entries(p.continuation.hashes).map(([name,hash])=>esc(name+'  '+hash)).join('\n')}</pre></details>
    <details><summary>调度及执行脚本</summary><pre>${esc(p.script)}</pre><pre>${esc(p.runner)}</pre></details>`;
   draft={confirm:p.confirm,folder:p.folder,...v};
   info('核对通过 · 仅提交 1 个 作业，执行单点和归档。请在 15 分钟内确认。');
   check.textContent='重新核对';
  }catch(e){if(here())info(e.message,true)}
  finally{if(here())lock(false)}
 };
 send.onclick=async()=>{
  if(!here()||running||!draft)return;
  const v=values(),p=draft;
  if(p.sp!==v.sp||p.hours!==v.hours)return reset();
  draft=null;lock(true);
  info('正在核对并复制文件，随后投递单点。关闭面板不会撤回已经发送的请求。');
  try{
   const r=await api('continueSubmit',{confirm:p.confirm});
   if(r.folder!==p.folder||r.user!==settings.user||!r.batch||!r.id)throw Error('未能确认回执，请在批次记录中核对。');
   if(here()){
    promptBox.close();window.openBatches(r.batch);
   }
   toast('单点续算已受理 · '+r.user+' · '+r.id);
   if(!servers[r.user].busy)refresh(r.user);
  }catch(e){
   if(here()){
    info(e.message,true);
    preview.replaceChildren();
    exit.disabled=false;
    check.disabled=false;
    check.textContent='查看批次记录';
    check.onclick=()=>{promptBox.close();window.openBatches()};
   }else toast(e.message);
  }
 };
};
})();
