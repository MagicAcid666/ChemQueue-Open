// Read-only comparison. The task submission and automatic selection paths
// never consume this result or change the currently selected account.
(() => {
 'use strict';
 const metrics=[
  ['wait','总等待'],['queue','普通排队'],['hold','用户挂起'],['dependency','依赖等待'],
  ['other','其他阻塞'],['run','运行时间'],['total','排队＋运行']
 ];
 const maxAge=5*60*1000;
 function duration(seconds){
  if(!Number.isFinite(seconds)||seconds<0)return '—';
  if(seconds>0&&seconds<1)return '＜1秒';
  const s=Math.round(seconds);
  if(s<60)return s+'秒';
  if(s<3600)return Math.floor(s/60)+'分'+(s%60?s%60+'秒':'');
  const m=Math.round(seconds/60);
  return Math.floor(m/60)+'时'+(m%60?m%60+'分':'');
 }
 const date=sec=>sec?new Date(sec*1000).toLocaleDateString('zh-CN'):'—';
 const range=s=>s.p25===s.p75?duration(s.p25):`${duration(s.p25)} – ${duration(s.p75)}`;
 const spec=r=>`${esc(r.cores??'—')} 核 / ${r.gib==null?'内存未记录':esc(r.gib)+' GiB'}`;

 // Reuse the same single-node and swap rules as the resource calculator.
 // A stale, incomplete or inconsistent snapshot cannot support a suggestion.
 function capacityNow(user){
  const s=servers[user],at=s?.nodesAt||s?.last,age=Date.now()-at;
  if(s?.busy)return {label:'更新中'};
  if(!s?.online||s.error)return {label:'未连接'};
  if(!at||!Number.isFinite(age)||age<0||age>=maxAge)return {label:'请在资源试算中刷新节点'};
  const [cores,gib]=accountResources[user];
  const nodes=(s.nodes||[]).filter(n=>Number.isInteger(n.total)&&Number.isInteger(n.free)&&
    [n.memFree,n.memTotal,n.physical].every(Number.isFinite)&&n.memFree<=n.memTotal);
  const {fit,rows,missing}=estimateSlots(nodes,cores,gib);
  if(!fit.length)return {label:!rows.length||missing?'节点数据不完整':'暂无节点满足默认规格'};
  return {label:`${fit.length} 台符合估算 · ${timeString(at)}`,expires:maxAge-age};
 }

 function advice(d,availability){
  const accounts=queueUsers();
  if(accounts.length<2)return '<div id="timingAdvice" hidden></div>';
  const ready=accounts.every(user=>availability[user].expires);
  const matched=d.group&&d.groups.some(g=>g.id===d.group);
  const comparable=accounts.every(user=>{
   const [cores,gib]=accountResources[user]||[];
   return d.rows.some(r=>r.user===user&&r.cores===cores&&r.gib===gib&&r.total.n>=5);
  });
  const historical=accounts.length>=2&&d.resource==='default'&&matched&&comparable&&accounts.includes(d.recommend);
  const suggest=historical&&ready;
  let message=d.reason;
  if(!d.rows.some(r=>r.n))message='当前筛选下没有可用的正常结束记录。'+(d.excluded.length?'可在下方查看未计入的原因。':'');
  else if(d.resource==='all')message=(d.totals.default?'切换到默认规格并选择同类任务后可检查选机条件。':'暂无默认规格样本。')+'不同资源规格分别统计，仅供查阅。';
  else if(!matched)message=d.groups.length?'请选择同一程序、计算类型、方法和相近规模的任务，再比较服务器。':'历史记录缺少可识别的同类任务信息。';
  else if(!comparable)message='各服务器需至少 5 个同类、无阻塞且排队和运行时间完整的任务。';
  else if(historical&&!ready)message=accounts.filter(u=>!availability[u].expires).map(u=>u+' '+availability[u].label).join('，')+'。请先核对资源。';
  const title=suggest?`同类任务可优先考虑 ${esc(d.recommend)}`:'暂不能预测';
  return `<div id="timingAdvice" role="status" class="${suggest?'timing-positive':''}">
   ${icon(suggest?'ChartSpline':'Timer')}<div><strong>${d.demo?'离线演示 · ':''}${title}</strong>
   <span>${esc(message)}${suggest?' 实际启动时间由调度器决定。':''}</span></div></div>`;
 }

 function sample(r,scale,grouped){
  if(!r.n)return `<p class="timing-none">${r.cores?spec(r)+' · ':''}暂无符合条件的记录</p>`;
  const split=r.queue.n||r.hold.n||r.dependency.n||r.other.n;
  const rows=metrics.map(([key,label])=>{
   if(!split&&key!=='wait'&&key!=='run')return '';
   const stat=r[key],pct=scale?stat.p50*100/scale:0;
   const bar=stat.n&&pct>0?`<i aria-hidden="true" style="--portion:${pct}%"></i>`:'';
   return `<tr data-metric="${key}"><th scope="row">${label}</th><td>${esc(stat.n)}</td>
    <td><b>${duration(stat.p50)}</b>${bar}</td><td>${range(stat)}</td></tr>`;
  }).join('');
  const err=r.backtest,details=[];
  if(!split)details.push('无普通排队、用户挂起、依赖等待或其他阻塞的分段记录。');
  if(r.estimated)details.push(`${esc(r.estimated)} 项运行时间按日志时间估算。`);
  if(err.n)details.push(`回测 ${esc(err.n)} 项 · 绝对误差中位数 ${duration(err.p50)} · P90 ${duration(err.p90)}<br>误差中间 50%　${range(err)}`);
  else if(grouped)details.push('回测暂无可用样本。');
  else if(r.total.n)details.push('选择同类任务后可查看回测误差。');
  return `<section class="timing-sample">
   <div class="timing-meta"><b>${spec(r)}</b><span>${esc(r.n)} 项 · ${date(r.start)} – ${date(r.end)}</span></div>
   <table aria-label="${esc(r.user)} · ${spec(r)} 历史耗时"><thead><tr>
    <th>阶段</th><th>样本</th><th>中位数</th><th>中间 50%</th></tr></thead><tbody>${rows}</tbody></table>
   ${details.length?`<div class="timing-test">${details.join('<br>')}</div>`:''}
   </section>`;
 }

 function cards(d){
  const scale=Math.max(0,...d.rows.flatMap(r=>metrics.map(([key])=>r[key].p50||0)));
  return `<div id="timingCards">${queueUsers().map(user=>{
   const rows=d.rows.filter(r=>r.user===user);
   return `<article class="timing-server" data-timing-user="${user}">
    <div class="timing-host">${tag(user)}<b>${schedulerName(user)}</b><span></span></div>
    ${rows.map(r=>sample(r,scale,d.group)).join('')}</article>`;
  }).join('')}</div>`;
 }

 function notes(d){
  const excluded=d.excluded.map(e=>esc(e.reason)+' '+esc(e.n)+' 项').join('，');
  return `<p class="timing-caption">仅统计已离队且正常结束的任务。横条按中位数等比例显示，区间为 P25–P75。缺少记录显示“—”。</p>
   <details class="timing-notes"><summary>统计口径和回测方法${excluded?' · 查看未计入的记录':''}</summary>
    ${excluded?`<p>未计入本次统计的记录包括${excluded}。</p>`:''}
    <p>总等待从提交算到开始运行，可能包括挂起、依赖和其他阻塞。各阶段根据队列采样估算。旧记录的提交时间按本机时区解析，可能只有总等待。</p>
    <p>普通排队只计无阻塞且等待记录完整的任务。排队＋运行取每个此类任务的排队与运行时间之和。各项样本数可能不同，不能直接相加各项中位数。</p>
    <p>回测用任务提交前已完成的至少 3 个同类任务的中位数估计排队＋运行，再统计与实际值的绝对误差。P90 为绝对误差的第 90 百分位。</p>
    <p>各 计算服务器按各自默认规格统计，各需至少 5 个同类完整样本、2 个提交日和 2 次回测，且最近 30 天内有完整样本。排名前两台的合计耗时区间须无重叠，中位数差距须超过各自的回测误差 P90。</p>
    <p>各服务器须在线，5 分钟内的节点数据须能容纳各自的默认任务。选机提示不会更改提交账号。</p>
    <p>本机统计时间　${esc(fmtDate(d.asOf))}</p>
   </details>`;
 }

 // A background refresh may finish while this dialog is open. Re-evaluate
 // the resource check from the new snapshot without re-reading history.
 let session;
 window.refreshTimingAvailability=()=>session?.update();
 window.openTiming=function(){
  session?.dispose();
  show(modal,'历史耗时对比',`<div class="timing-filters">
    <label>时间范围<select class="field" id="timingDays"><option value="7">近 7 天</option><option value="30">近 30 天</option><option value="90" selected>近 90 天</option></select></label>
    <label>资源规格<select class="field" id="timingResource"><option value="default">默认规格</option><option value="all">全部规格</option></select></label>
    <label>同类任务<select class="field" id="timingGroup" disabled><option value="">全部任务</option></select></label></div>
    <p id="timingSelection" hidden></p><div id="timingResult"></div>`,
    `<button class="link" id="timingRefresh">${icon('RefreshCw')}刷新统计</button>
     <button class="btn" id="timingUsage">资源复盘</button>
     <button class="btn" id="timingSlots">${icon('Chip')}资源试算</button><button class="btn" data-close>关闭</button>`,'wide timing-view');
  const days=$('#timingDays'),resource=$('#timingResource'),group=$('#timingGroup'),out=$('#timingResult'),selection=$('#timingSelection');
  let revision=0,timer,data;
  const active=()=>modal.open&&out.isConnected;
  // show() also replaces dialogs without dispatching a close event.
  const observer=new MutationObserver(()=>{if(!active())dispose()});
  observer.observe(modal,{childList:true,attributes:true,attributeFilter:['open']});
  function dispose(){
   observer.disconnect();
   clearTimeout(timer);
   if(session?.dispose===dispose)session=null;
  }
  session={update,dispose};
  function update(){
   clearTimeout(timer);
   if(!active()||!data)return;
   const d=data;
   const availability={};
   for(const user of queueUsers()){
    const state=availability[user]=capacityNow(user);
    out.querySelector(`[data-timing-user="${user}"] .timing-host span:last-child`).textContent=
      d.resource==='default'?state.label:servers[user]?.online?'已连接':'未连接';
   }
   out.querySelector('#timingAdvice').outerHTML=advice(d,availability);
   const expires=Object.values(availability).map(v=>v.expires).filter(Boolean);
   if(d.resource==='default'&&expires.length)timer=setTimeout(update,Math.min(...expires)+1);
  }
  async function load(mode,filter=''){
   const version=++revision;
   clearTimeout(timer);
   data=null;
   group.disabled=true;
   selection.hidden=true;
   out.innerHTML=`<p class="note" role="status">${spin()} 读取本机历史记录…</p>`;
   try{
    const d=await api('timingStats',{days:days.value,resource:mode,group:filter});
    if(!active()||revision!==version)return;
    resource.options[0].textContent=`默认规格 · ${d.totals.default} 项`;
    resource.options[1].textContent=`全部规格 · ${d.totals.all} 项`;
    resource.value=d.resource;
    group.innerHTML='<option value="">全部任务</option>'+d.groups.map(g=>
     `<option value="${esc(g.id)}">${esc(g.label)} · ${esc(g.n)} 项</option>`).join('');
    group.value=d.group;
    group.disabled=!d.groups.length;
    group.title=group.selectedOptions[0]?.textContent||'';
    selection.textContent=d.groups.find(g=>g.id===d.group)?.label||'';
    selection.hidden=!d.group;
    out.innerHTML='<div id="timingAdvice"></div>'+cards(d)+notes(d);
    data=d;
    update();
   }catch(e){
    if(!active()||revision!==version)return;
    data=null;
    group.value='';
    out.innerHTML=`<p class="error" role="alert">暂不能预测。${esc(e.message)} 可重试刷新统计或使用资源试算。</p>`;
   }
  }
  days.onchange=resource.onchange=()=>load(resource.value);
  group.onchange=$('#timingRefresh').onclick=()=>load(resource.value,group.value);
  $('#timingSlots').onclick=()=>openSlotEstimate();
  $('#timingUsage').onclick=()=>window.openUsage({days:days.value,fromTiming:true});
  days.focus({preventScroll:true});
  load('auto');
 };
})();
