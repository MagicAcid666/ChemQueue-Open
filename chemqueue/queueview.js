'use strict';
// Queue and archive share the same local stars. Queue selection for batch
// actions is deliberately independent of this list.
const starPending=new Set();
function starButton(j,origin='queue'){
 const selected=!!j.starred,key=keyFor(j);
 const title=selected?'取消星标':'添加星标';
 return `<button class="star-job" data-star="${esc(key)}" data-origin="${origin}" title="${title}" aria-label="${title} · ${esc(folders.taskName(j))}" aria-pressed="${selected}" ${starPending.has(key)?'disabled':''}>${icon('Star')}</button>`;
}
async function toggleStar(j){
 const id=keyFor(j);
 if(starPending.has(id))return;
 starPending.add(id);
 const intended=!j.starred;
 try{
  const value=await api('star',{user:j.user,id:j.id,name:j.name||'',workdir:j.workdir||'',submitted:j.submitted||'',value:String(intended)});
  for(const item of [...all(),...archiveRows]){
   if(keyFor(item)===id&&item.name===j.name&&(item.submitted||'')===(j.submitted||'')&&(item.workdir||'')===(j.workdir||'')){item.starred=value;delete item.restoredStar}
  }
  if(value&&!demo&&prefs.starLogs!==false&&!j.autoLog?.saved){
   if(j.active!==false)toast('已加星标，离队后将自动下载匹配的 .log 日志');
   else if(/\.log$/i.test(j.report?.path||''))toast('已加星标，将核对并下载 .log 日志');
  }
 }catch(e){toast(e.message)}
 finally{
  starPending.delete(id);
  if(view==='archive'&&$('#archiveTable'))drawArchive();
  if(view==='home')renderTable();
 }
}
function matchesWords(j,words){
 if(!words.length||!words[0])return true;
 const haystack=[j.user,folders.taskName(j),j.name,j.id,j.node,j.queue,j.project,j.workdir,labels[j.state],jobStatus[j.flag],j.report?.program].join(' ').toLowerCase();
 return words.every(w=>haystack.includes(w));
}
function filterQueue(jobs){
 const inScope=jobs.filter(j=>!scope||j.user===scope);
 const star=$('#starFilter');
 star.setAttribute('aria-pressed',String(onlyStars));
 star.querySelector('b').textContent=inScope.filter(j=>j.starred).length;
 const words=search.split(/\s+/);
 const fields={system:j=>j.state==='held'&&j.holdTypes==='s',userheld:j=>j.state==='held'&&j.holdTypes==='u',
   completed:j=>j.state==='completed',warning:j=>['error','stall','oscillating'].includes(j.flag)};
 const keep=fields[statusFilter]||((j)=>!statusFilter||norm(j)===statusFilter);
 const hits=inScope.filter(j=>(!onlyStars||j.starred)&&keep(j)&&matchesWords(j,words));
 const info=$('#filterInfo');
 info.hidden=!(onlyStars||search||statusFilter);
 info.querySelector('span').textContent=[onlyStars?'星标任务':'',statusFilter?$('#status').selectedOptions[0]?.textContent:'',search?'“'+search+'”':'',hits.length+' / '+inScope.length+' 项'].filter(Boolean).join(' · ');
 return hits;
}
function revealQueue(){
 const block=$('#home .queue');
 if(block.getBoundingClientRect().top<0)block.scrollIntoView({block:'start'});
}
function queuePageSize(){
 return `<label class="filter btn per-page"><select aria-label="每页任务数" id="perPage">${[12,24,48,96,200].map(n=>`<option value="${n}" ${n===pageSize?'selected':''}>每页 ${n} 条</option>`).join('')}</select>${icon('ChevronDown')}</label>`;
}
$('#pages').addEventListener('change',async e=>{
 const control=e.target;
 if(control.id!=='perPage')return;
 const n=Number(control.value);
 if(![12,24,48,96,200].includes(n)||n===pageSize)return;
 control.disabled=true;
 try{
  await saveOptions({pageSize:String(n)});
  const previous=(page-1)*pageSize;
  pageSize=n;page=Math.floor(previous/n)+1;
  renderTable();if(view==='home')revealQueue();
 }catch(e){toast(e.message);control.value=pageSize;control.disabled=false}
});
$('#starFilter').onclick=()=>{onlyStars=!onlyStars;page=1;renderTable()};
$('#clearFilters').onclick=()=>{
 onlyStars=false;statusFilter=search='';page=1;
 $('#search').value='';$('#status').value='';renderTable();
};
document.addEventListener('keydown',e=>{
 if(e.isComposing||e.repeat||e.ctrlKey||e.metaKey||e.altKey||modal.open||promptBox.open||view!=='home')return;
 if(e.key==='/'&&!e.target.isContentEditable&&!e.target.closest('input,textarea,select')){
  e.preventDefault();$('#search').focus();$('#search').select();
 }
});

async function readOutput(user,job,explicit,origin=job){
 const ref=origin&&('runKey' in origin||origin.user)?{jobId:origin.id,runKey:origin.runKey||''}:{};
 if(explicit)return api('tail',{user,path:explicit,...ref});
 if(!job)throw Error('请先选择任务或输出路径。');
 const retry=['No matching log yet','Log missing or unreadable. PBS may copy it after the job ends.',
  'Choose a log or calculation output file.','Choose a log in a directory owned by this account.'];
 // A cached spool path must not prevent a fresh lookup of the calculation log.
 for(const path of new Set([job.batchLog,job.report?.path].filter(p=>p&&!pbsOutputLabel(p)))){
  try{return await api('tail',{user,path,...ref})}
  catch(e){if(e.login||!retry.includes(e.reason))throw e}
 }
 return api('joblog',{user,id:job.id,...ref});
}

const lastRequests=new Map();
function estimateSlots(nodes,cores,gib){
 const usable=nodes.filter(n=>['idle','partial','busy'].includes(n.status)&&n.total>0&&Number.isFinite(n.free)&&n.free>=0&&n.free<=n.total);
 const unknown=nodes.filter(n=>n.status==='unknown'||(n.status!=='down'&&!usable.includes(n))).length;
 const rows=usable.map(n=>{
  const ram=window.queueMemoryEstimate(n);
  const free=n.status==='busy'?0:n.free;
  const cpuFit=Math.floor(free/cores);
  const count=cpuFit===0?0:ram==null?null:Math.min(cpuFit,Math.floor(ram/(1024*gib)));
  return {name:n.name,free,ram,count};
 }).sort((a,b)=>(b.count??-1)-(a.count??-1)||b.free-a.free||a.name.localeCompare(b.name,'zh-CN',{numeric:true}));
 const fit=rows.filter(n=>n.count>0);
 return {fit,unknown,rows,missing:rows.filter(r=>r.count==null).length,
  maximum:rows.length?Math.max(...rows.map(n=>n.free)):null,
  free:rows.reduce((sum,r)=>sum+r.free,0),total:fit.reduce((sum,r)=>sum+r.count,0)};
}
function openSlotEstimate(fromNotice=null){
 const serversWithQueues=queueUsers();
 if(!serversWithQueues.length)return toast('仅文件模式不采集节点信息。');
 const slotPresets=serversWithQueues.map(u=>accountResources[u]);
 const active=online().filter(hasQueue);
 const target=hasQueue(queueTarget())?queueTarget():active.length===1?active[0]:'';
 const [c,m]=fromNotice||lastRequests.get(target)||accountResources[target]||slotPresets[0];
 show(modal,'单节点资源试算',`<div class="slot-form">
  <label>每项核数<input id="fitCpu" type="number" class="field" value="${c}" min="1" max="1024" step="1"></label>
  <label>每项内存 · GiB<input id="fitMem" type="number" class="field" value="${m}" min="1" max="8192" step="1"></label>
  <button class="btn" id="updateFit">${icon('RefreshCw')}刷新节点</button></div>
  <div class="slot-presets">${serversWithQueues.map((u,i)=>{
   const [cores,mem]=slotPresets[i];
   return `<button data-fit="${i}">${esc(u)} · ${cores} 核 / ${mem} GiB</button>`;
  }).join('')}</div>
  <div id="slotResults" aria-live="polite"></div>
  <section class="node-reminders">
   <div class="row">${icon('BellRing')}<b>单机空闲提醒</b><span class="muted right">按上方核数和内存设置</span></div>
   <div id="nodeAlertRows"></div>
   <small class="muted">首次满足时提醒，降到阈值以下又恢复时再次提醒。${prefs.period?'后台按自动刷新间隔检查。':'手动刷新模式下仅在刷新时检查。'}${prefs.notify?'':'托盘提醒已关闭，请查看通知中心。'}</small>
  </section>
  <p class="note">按每台在线节点的空闲核数和扣除交换区后的可用内存估算。每项须在同一台节点放下。只计入数据齐全的可用节点，实际启动还取决于队列限制、依赖与调度策略。</p>`,
  `<button class="link" id="timingFromSlots">${queueUsers().length>1?'历史耗时对比':'历史耗时'}</button><button class="btn" data-close>关闭</button>`,'wide slot-view');
 $('#timingFromSlots').onclick=()=>window.openTiming();
 $('#timingFromSlots').hidden=!users.some(hasQueue);
 const cpu=$('#fitCpu'),mem=$('#fitMem'),out=$('#slotResults'),refreshBtn=$('#updateFit');
 const failures=new Set();
 let saving=false;
 function renderAlerts(cores,gib,valid){
  $('#nodeAlertRows').innerHTML=serversWithQueues.map(u=>{
   const rule=prefs.nodeAlerts?.[u],same=rule&&rule.cores===cores&&rule.gib===gib;
   return `<div class="reminder-row">${tag(u)}<span class="muted">${rule?`${rule.cores} 核 / ${rule.gib} GiB`:'未开启'}</span>
   <div class="right">${same?'':`<button class="link" data-watch="${u}" ${!valid||saving?'disabled':''}>${rule?'更新条件':'开启提醒'}</button>`}
   ${rule?`<button class="link" data-unwatch="${u}" ${saving?'disabled':''}>关闭提醒</button>`:''}</div></div>`
  }).join('');
 }
 $('#nodeAlertRows').onclick=async e=>{
  const button=e.target.closest('button');
  if(!button||saving||button.disabled)return;
  const {watch,unwatch}=button.dataset,user=watch||unwatch;
  const args={user,enabled:String(!!watch),cores:String(cpu.valueAsNumber),gib:String(mem.valueAsNumber)};
  saving=true;render();
  try{
   prefs.nodeAlerts=await api('nodeAlert',args);
   refreshAlertButton();
   notices(false);
   toast(user+(watch?' 已开启空闲提醒':' 已关闭空闲提醒'));
  }catch(e){if(out.isConnected&&modal.open)fail(modal,e)}
  finally{saving=false;render()}
 };
 function render(){
  if(!out.isConnected||!modal.open)return;
  const cores=cpu.valueAsNumber,gib=mem.valueAsNumber;
  for(const b of modal.querySelectorAll('[data-fit]')){
   const [c,m]=slotPresets[Number(b.dataset.fit)];b.setAttribute('aria-pressed',String(c===cores&&m===gib));
  }
  const valid=/^\d+$/.test(cpu.value)&&/^\d+$/.test(mem.value)&&cpu.validity.valid&&mem.validity.valid;
  renderAlerts(cores,gib,valid);
  if(!valid){
   out.innerHTML='<div class="warn">请输入 1–1024 的整数核数，以及 1–8192 GiB 的整数内存。</div>';return
  }
  if(!fromNotice)lastRequests.set(target,[cores,gib]);
  out.innerHTML=serversWithQueues.map(u=>{
   const s=servers[u],nodes=s.nodes||[];
   const r=estimateSlots(nodes,cores,gib);
   const unavailable=failures.has(u)?'刷新失败，请重试':!s.online?(s.busy?'正在连接…':'账号未连接'):!nodes.length?'未收到节点数据':
     !r.rows.length?(r.unknown?'节点状态待核实':'没有在线节点'):'';
   const time=s.nodesAt||s.last;
   const uncertain=r.missing+r.unknown;
   let reason='';
   if(!r.total)reason=r.missing?'有节点满足核数，内存未上报':r.maximum<cores?
    (r.free>=cores?'空闲核数分散，单机核数不足':'单机空闲核数不足'):'可用内存不足';
   return `<article class="slot-result${alternate(u)?' alt':''}"><div class="row">${tag(u)}<small class="right">${!unavailable&&time?timeString(time):''}</small></div>
    ${unavailable?`<p class="muted">${unavailable}</p>`:`<div class="fit-score"><strong>${uncertain&&!r.total?'—':r.total}</strong> 项 <span>${r.fit.length} 台节点符合估算</span></div>
     <div class="fit-detail">共空闲 ${r.free} 核 · 单机最多 ${r.maximum} 核</div>
     ${reason?`<p class="fit-reason">${reason}</p>`:''}
     ${uncertain?`<div class="fit-detail">另有 ${uncertain} 台信息不完整，未计入。</div>`:''}
     <div class="fit-rows">${r.fit.map(n=>`<div><b>${esc(n.name)}</b><span>${n.free} 核 · ${unit(n.ram,true)} GiB</span><strong>${n.count} 项</strong></div>`).join('')}</div>`}</article>`;
  }).join('');
 }
 cpu.oninput=mem.oninput=render;
 for(const b of modal.querySelectorAll('[data-fit]'))b.onclick=()=>{
  [cpu.value,mem.value]=slotPresets[Number(b.dataset.fit)];render();
 };
 refreshBtn.onclick=async()=>{
  refreshBtn.disabled=true;refreshBtn.innerHTML=spin()+' 刷新中';
  await Promise.all(online().filter(hasQueue).map(async u=>{
   const s=servers[u];
   try{
    const nodes=await api('nodes',{user:u});
    if(!s.online)return;
    s.nodes=nodes;s.nodesAt=Date.now();failures.delete(u);
   }catch{s.nodes=[];s.nodesAt=null;failures.add(u)}
  }));
  renderCards();render();
  refreshBtn.disabled=false;refreshBtn.innerHTML=icon('RefreshCw')+'刷新节点';
 };
 render();
}
$('#estimateSlots').onclick=()=>openSlotEstimate();
function refreshAlertButton(){
 const btn=$('#estimateSlots'),active=Object.keys(prefs.nodeAlerts||{});
 btn.classList.toggle('alerts-on',!!active.length);
 btn.title=active.length?'已开启空闲提醒 · '+active.join('、'):'按单个任务的资源需求比较服务器，可设置空闲提醒';
}

function addRescueButton(j){
 const info=modal.querySelector('.info');
 if(!info)return;
 info.insertAdjacentHTML('beforebegin',`<button class="btn small" id="rescueJob">${icon('Activity')}异常助手</button>`);
 $('#rescueJob').onclick=()=>openRescue(j);
}

// Keep the bell's own list and scroll position while opening a single job.
function drawNotices(rows,scroll=0,focus=''){
 const items=rows.map(x=>{
  const content=`<span><b>${esc(x.displayTitle||x.title)}</b><small>${fmtDate(x.ts)}</small><span class="notice-text muted">${esc(x.displayDetail||x.detail)}</span></span>`;
  if(!x.target)return `<div class="nline">${content}</div>`;
  return `<button class="nline" data-notice="${esc(x.id)}">${content}<span class="notice-link">${x.target==='capacity'?'查看资源':x.target==='active'?'查看作业':'查看结果'}${icon('ChevronRight')}</span></button>`;
 }).join('');
 show(modal,'通知中心',items||empty('暂无任务提醒。','Bell'),'','notice-list');
 const body=modal.querySelector('.dlgbody');
 window.bindNoticeTidy?.(rows,body);
 body.scrollTop=scroll;
 let pending=false;
 for(const b of body.querySelectorAll('[data-notice]')){
  if(b.dataset.notice===focus)b.focus({preventScroll:true});
  b.onclick=async()=>{
   if(pending)return;
   pending=true;
   const id=b.dataset.notice;
   b.setAttribute('aria-busy','true');
   try{
    const msg=rows.find(m=>String(m.id)===id);
    const j=msg?.target==='capacity'?null:await api('noticeJob',{id});
    if(!b.isConnected||!modal.open)return;
    const offset=body.scrollTop;
    const live=j?.active&&servers[j.user]?.online&&all().some(k=>keyFor(k)===keyFor(j)&&k.runKey===j.runKey);
    if(!j)openSlotEstimate([msg.cores,msg.gib]);
    else if(live)details(j,false);
    else recordedJob(j);
    const foot=modal.querySelector('.dlgfoot');
    foot.insertAdjacentHTML('afterbegin',`<button class="link" id="backToNotices">${icon('ChevronLeft')}通知中心</button>`);
    $('#backToNotices').onclick=()=>drawNotices(rows,offset,id);
    modal.querySelector('.dlghead button').focus({preventScroll:true});
   }catch(e){
    if(b.isConnected&&modal.open){
     const warning=modal.querySelector('.error');warning.textContent=e.message;warning.scrollIntoView({block:'nearest'});
    }
   }finally{b.removeAttribute('aria-busy');pending=false}
  };
 }
}
function canRediscoverLog(j){
 // Mirror logmatch.eligible for discoverability. The backend still checks
 // the original run, ownership, scope and metadata before changing history.
 const r=j.report||{};
 if(demo||!hasQueue(j.user)||(isSlurm(j.user)&&!j.started)||j.active!==false||!j.runKey||!j.id||!j.workdir||j.batchLog||j.restoredHistory||
    j.restoredStar||j.autoLog?.saved||r.sourceConflict||!(j.started||j.submittedAt))return false;
 if(!r.path)return j.flag==='unknown';
 return pbsOutputSuffix(r.path)?.[2]===j.id.split('.')[0]&&[j.stdout,j.stderr].includes(r.path)&&
   !!r.mtime&&r.size!=null;
}
const searchingLogs=new Map();
async function rediscoverLog(j,b){
 if(b.disabled||!servers[j.user]?.online||!canRediscoverLog(j))return;
 const ref={user:j.user,id:j.id,runKey:j.runKey},key=JSON.stringify(ref);
 const current=()=>modal.open&&b.isConnected;
 const back=modal.querySelector('#backToNotices');
 b.disabled=true;b.innerHTML=spin()+' 识别中';fail(modal,'');
 const request=searchingLogs.get(key)||api('rediscoverLog',ref);
 searchingLogs.set(key,request);
 try{
  const next=await request;
  if(!current())return;
  if(next?.user!==ref.user||next.id!==ref.id||next.runKey!==ref.runKey||next.active!==false)
   throw Error('作业记录已变化，请刷新后再试。');
  if(!next.report?.path||pbsOutputLabel(next.report.path)||next.report.sourceConflict)
   throw Error('暂时无法确认计算日志，请到工作目录核对。');
  const i=archiveRows.findIndex(row=>keyFor(row)===keyFor(j)&&row.runKey===j.runKey);
  if(i!==-1){
   archiveRows[i]=next;
   if(view==='archive'&&$('#archiveTable'))drawArchive();
  }
  recordedJob(next);
  if(back)modal.querySelector('.dlgfoot').prepend(back);
  modal.querySelector('.dlghead button').focus({preventScroll:true});
  toast('已识别计算日志');
 }catch(e){
  if(current())fail(modal,e);
 }finally{
  if(searchingLogs.get(key)===request)searchingLogs.delete(key);
  if(current()){b.disabled=false;b.textContent='重新识别日志'}
 }
}
function recordedJob(j){
 const r=j.report||{},path=r.path||j.batchLog,online=!!servers[j.user]?.online;
 const spool=pbsOutputLabel(path);
 const outputs=[...new Set([path,j.stdout,j.stderr].filter(pbsOutputLabel))];
 const recheck=online&&canRediscoverLog(j);
 const pairs=[['作业 ID',j.id],['项目',j.project],['提交时间',j.submitted],['最后记录',fmtDate(j.seen)],
   ['运行时长',j.elapsed],['计算程序',r.program],['电子能 · Eh',num(r.energy)],['Gibbs 自由能 · Eh',num(r.gibbs)],
   ['虚频 · cm⁻¹',r.hasFreq?(r.imaginary?.map(v=>Number(v).toFixed(2)).join('，')||'无'):'—'],['工作目录',jobDir(j)],['原作业名',j.name],[spool||'结果文件',path]];
 if(j.autoLog?.saved)pairs.push(['已下载日志',j.autoLog.saved]);
 if(j.autoLog?.error)pairs.push(['日志下载提示',j.autoLog.error]);
 if(j.retryOf)pairs.push(['原作业',j.retryOf.user+' · '+j.retryOf.id]);
 const info=pairs.map(([k,v],i)=>`<div class="${i>=8?'full':''}"><span>${k}</span><code>${esc(v)||'—'}</code></div>`).join('');
 show(modal,folders.taskName(j),`<div class="row">${tag(j.user)}${displayFlag(j)}<span class="right muted">${j.active?'最近一次记录':'已离队'}</span></div>
  ${r.diagnosis?`<p class="${j.flag==='error'?'warn':'note'}">${esc(r.diagnosis)}</p>`:''}
  <div class="info">${info}</div>
  ${spool||!path?'<p class="note">尚未匹配到计算日志。可在工作目录核对文件，调度器输出仅供排错。</p>':''}
  ${online?`<div class="row notice-ops">${path&&!spool?`<button id="analyzeJob" class="btn small primary">${icon('FlaskConical')}计算分析与结构</button><button class="btn small" id="fetchLog">查看日志</button>`:''}
    ${recheck?`<button class="btn small primary" id="rediscoverLog">${icon('RefreshCw')}重新识别日志</button>`:''}
    ${outputs.map((p,i)=>`<button class="btn small" data-spool="${i}">${pbsOutputLabel(p)}</button>`).join('')}
    <button class="btn small" id="openDir">${icon('FolderOpen')}工作目录</button></div><div id="logs"></div>`:
   '<p class="note">当前账号未连接，以上为本机记录。连接后可查看服务器文件。</p>'}`,
   '<button class="btn" data-close>关闭</button>','drawer');
 if(j.flag==='error')addRescueButton(j);
 if(!online)return;
 $('#openDir').onclick=()=>{modal.close();go('files',j.user,jobDir(j))};
 if(recheck)$('#rediscoverLog').onclick=e=>rediscoverLog(j,e.currentTarget);
 for(const b of modal.querySelectorAll('[data-spool]')){
  const p=outputs[Number(b.dataset.spool)];
  b.onclick=()=>showLog(j.user,null,p,!j.active&&r.path===p?r:null,j);
 }
 if(path&&!spool){
  $('#analyzeJob').onclick=()=>window.chemView(j.user,path,j);
  $('#fetchLog').onclick=()=>showLog(j.user,null,path,j.active?null:r,j);
 }
}
