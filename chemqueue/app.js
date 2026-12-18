'use strict';
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const icon=(name,cls='')=>`<svg aria-hidden="true" class="i ${cls}" viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-linecap="round" stroke-linejoin="round">${ICONS[name]||''}</svg>`;
document.querySelectorAll('[data-i]').forEach(i=>i.outerHTML=icon(i.dataset.i));
const key=location.hash.slice(1)||sessionStorage.getItem('chemqueueOpenKey');
if(location.hash){sessionStorage.setItem('chemqueueOpenKey',key);history.replaceState(null,'','/')}
const labels={running:'运行中',queued:'排队中',held:'已挂起',other:'其他',exiting:'退出中',completed:'已完成'};
const colors={running:'#12ad88',queued:'#f4aa3e',held:'#9383de',other:'#a0abbe'};
const ops={tsSubmit:'本地计算',tsCancel:'取消本地计算',upload:'上传文件',formchk:'转换检查点',submitBatch:'批量提交',continueSubmit:'单点续算',batchResolve:'确认未发出',submit:'提交任务',hold:'挂起任务',release:'解除挂起',delete:'取消任务'};
const translates={
 'No matching log yet':'还没有匹配的日志。可以查看标准输出，或在工作目录中选择日志。',
 'Log missing or unreadable. PBS may copy it after the job ends.':'暂时读不到这个文件。PBS 可能在作业结束后才复制标准输出和错误文件。',
 'Choose an existing directory owned by this account.':'请选择该账号拥有的目录。',
 'Choose a visible file or directory owned by this account.':'请输入该账号拥有的文件或目录路径。隐藏文件和私密文件不会显示。',
 'Select a PBS or shell script owned by this account.':'请选择该账号拥有的 PBS 或 Shell 脚本。',
 'Choose a log or calculation output file.':'请选择计算日志或输出文件。',
 'Choose a log in a directory owned by this account.':'请选择该账号目录中的日志。',
 'Job state changed or does not allow this action':'当前任务状态已改变或不允许该操作，请刷新队列。',
 'Incomplete qstat -f output. Refresh the queue.':'PBS 返回的作业详情不完整，已保留原有记录。请稍后刷新。',
 'Job not found or not owned by this account':'该任务已离开队列或不属于当前账号。',
 'Job outside monitoring scope':'该作业不在当前监控范围，请刷新后核对目录。',
 'Only user holds can be released':'只能解除用户设置的挂起。',
 'PBS script not found or inaccessible':'未找到脚本或没有读取权限。',
 'Expected a regular script owned by this account':'请选择此账号拥有的常规脚本文件。',
 'Hidden paths and parent traversal are not allowed.':'不支持隐藏路径和 .. 路径。'
};
let hosts={},users=[],profiles=Object.create(null),servers=Object.create(null),demo=false,view='home',scope='',page=1,sortBy='',desc=false,current=[],interval,toastTimer,search='',statusFilter='';
const modal=$('#modal'),promptBox=$('#promptBox');
let pageSize=12,onlyStars=false;
let accountResources={};
const timeString=ts=>new Date(ts).toLocaleTimeString('zh-CN',{hour12:false});
const unit=(mb,lowerBound=false)=>{
 if(mb==null)return '—';
 const gib=mb/1024;
 return (lowerBound?Math.floor(gib*10)/10:gib).toLocaleString('zh-CN',{maximumFractionDigits:1});
};
const bytes=n=>n==null?'—':n<1024?n+' B':n<1048576?(n/1024).toFixed(1)+' KB':(n/1048576).toFixed(1)+' MB';
const badge=(s,label=labels[s])=>`<span class="status ${s}"><i class="dot"></i>${esc(label)}</span>`;
const alternate=u=>users.indexOf(u)%2===1;
const tag=u=>`<span class="tag ${alternate(u)?'alt':''}">${esc(u)}</span>`;
const isPBS=u=>profiles[u]?.scheduler==='pbs';
const hasQueue=u=>isPBS(u)||profiles[u]?.scheduler==='slurm';
const queueUsers=()=>users.filter(hasQueue);
const schedulerName=u=>({pbs:'PBS',slurm:'Slurm',files:'仅文件'})[profiles[u]?.scheduler]||'未配置';
function connectionText(u){
 const p=profiles[u];
 if(!p)return String(u);
 const host=p.host.includes(':')?'['+p.host+']':p.host;
 return p.username+'@'+host+':'+p.port;
}
const isSlurm=u=>profiles[u]?.scheduler==='slurm';
function limitsText(u){
 if(isSlurm(u))return 'Slurm · sbatch 提交、scontrol 挂起或释放、scancel 取消，实际权限以集群为准。';
 return hasQueue(u)?'可监控队列、提交和管理作业、传输文件。':'仅浏览和传输文件，不查询队列或提交作业。';
}
function jobActions(j){
 if(!hasQueue(j.user))return [];
 const a=[];
 if(isSlurm(j.user)){
  if(!j.runKey||!j.workdir||!j.submittedAt||!/^[0-9]+(?:_[0-9]+)?$/.test(j.id))return a;
  if(j.rawState==='PENDING'&&!j.holdTypes)a.push('hold');
  if(j.rawState==='PENDING'&&j.holdTypes==='u')a.push('release');
  if(['PENDING','CONFIGURING','RUNNING','SUSPENDED','STOPPED','RESIZING','REQUEUED'].includes(j.rawState))a.push('delete');
 }else{
  if(['Q','W'].includes(j.rawState))a.push('hold');
  if(j.rawState==='H'&&j.holdTypes==='u')a.push('release');
  if(['R','B','Q','W','H','S','U'].includes(j.rawState))a.push('delete');
 }
 return a;
}
const schedulerCommand=(u,op)=>(isSlurm(u)?{submit:'sbatch',delete:'scancel',hold:'scontrol hold',release:'scontrol release'}:{submit:'qsub',delete:'qdel',hold:'qhold',release:'qrls'})[op];
function switchSetup(){
 if(!demo&&key)window.open('/setup#'+key,'_blank','noopener,noreferrer');
}
function submissionTarget(){
 const target=queueTarget();
 return target||online().find(hasQueue)||queueUsers()[0]||'';
}
function updateActions(){
 const target=queueTarget(), allowed=target?hasQueue(target):users.some(hasQueue);
 for(const b of document.querySelectorAll('#home [data-do="new"],#upload')){
  b.disabled=!allowed;
  b.title=allowed?'提交作业':'请选择 PBS 或 Slurm 连接';
  b.hidden=!users.some(hasQueue);
 }
 $('#deps').hidden=!users.some(hasQueue);
 $('#deps').disabled=!allowed;
 $('#estimateSlots').hidden=!users.some(hasQueue);
 $('#scopeHint').hidden=!target||hasQueue(target);
 $('#scopeHint').textContent=target&&!hasQueue(target)?limitsText(target):'';
}
const spin=()=>icon('LoaderCircle','spin');
const empty=(title,i='Inbox')=>`<div class="empty">${icon(i)}${esc(title)}</div>`;
const all=()=>users.flatMap(u=>servers[u].jobs);
const norm=j=>['running','queued','held'].includes(j.state)?j.state:'other';
const online=()=>users.filter(u=>servers[u].online);
const jobDir=j=>j.workdir||j.stdout?.slice(0,j.stdout.lastIndexOf('/'))||'~';
// PBS spool files are useful for diagnosing the launcher. A real calculation
// log may itself have a stem such as "sample.o12", so keep its final suffix.
function pbsOutputSuffix(path){
 if(!path||/\.(?:log|gout|out|orcaout|output)$/i.test(path))return null;
 return /\.([oe])(\d+)(?:\[\d*\])?(?:[-._][\w.-]+)?$/i.exec(path);
}
function pbsOutputLabel(path){
 const suffix=pbsOutputSuffix(path);
 return !suffix?'':suffix[1].toLowerCase()==='e'?'PBS 错误输出':'PBS 标准输出';
}
// A folder chosen on the combined queue still identifies one account.
// Keep the original tab intact so clearing the folder restores its defaults.
const queueTarget=()=>scope||folders.account('queue');
const selected=()=> (view==='home'?queueTarget():view==='archive'?folders.account('archive'):'')||scope||online()[0]||users[0];
const stateBadge=j=>badge(j.state,j.state==='held'&&j.holdTypes==='s'?'系统挂起':j.state==='held'&&j.holdTypes==='u'?'用户挂起':j.state==='other'?'状态 '+j.rawState:labels[j.state]);
function toast(s){clearTimeout(toastTimer);$('#toast').textContent=s;$('#toast').hidden=false;toastTimer=setTimeout(()=>$('#toast').hidden=true,4500)}
async function api(op,body={}){
 let r;try{r=await fetch('/api',{method:'POST',headers:{'Content-Type':'application/json','X-Lab-Key':key||''},body:JSON.stringify({op,...body})})}
 catch{throw Error('无法连接本机面板。请检查启动窗口是否还在运行。')}
 if(r.status===403)throw Error('当前标签页没有访问权限。请从桌面快捷方式启动面板。');
 if(!r.ok)throw Error('请求失败，请刷新后确认。');
 const d=await r.json();
 if(d.error){const e=Error(translates[d.error]||d.error);e.reason=d.error;e.login=d.login;e.notSent=d.notSent===true;throw e}
 return d.data;
}
function show(box,title,body,foot='',cls=''){
 box.className=cls;
 box.innerHTML=`<div class="dlghead"><h2>${esc(title)}</h2><button class="icon" data-close aria-label="关闭">${icon('X')}</button></div><div class="dlgbody">${body}<div class="error"></div></div>${foot?`<div class="dlgfoot">${foot}</div>`:''}`;
 if(!box.open)box.showModal();
}
const cancel='<button class="btn" data-close>返回</button>';
const fail=(box,e)=>{box.querySelector('.error').textContent=e.message||String(e)};
const serverOptions=(u,onlyOnline=false,onlyQueue=false)=>(onlyOnline?online():users)
 .filter(v=>!onlyQueue||hasQueue(v)).map(v=>`<option value="${esc(v)}" ${u===v?'selected':''}>${esc(v)} · ${schedulerName(v)} · ${esc(connectionText(v))}</option>`).join('');
function donut(groups,n,user){
 let start=0;
 const parts=Object.entries(groups).map(([k,v])=>{
   if(!v)return '';
   const size=100*v/n,gap=n===v?0:Math.min(1.1,size*.2),offset=-start;
   start+=size;
   return `<circle cx="55" cy="55" r="48" pathLength="100" fill="none" stroke="${colors[k]}" stroke-width="10" stroke-dasharray="${size-gap} ${100-size+gap}" stroke-dashoffset="${offset}"/>`
 }).join('');
 return `<div class="ring"><svg viewBox="0 0 110 110"><circle cx="55" cy="55" r="48" fill="none" stroke="#edf1f7" stroke-width="10"/>${parts}</svg><div><b>${n}</b>${folders.summary(user)}</div></div>`
}
function metric(label,value,denom,fmt,tip){
 const partial=value.missing||denom.missing;
 const display=v=>v.total==null?'—':(v.missing?'≥':'')+fmt(v.total,!!v.missing);
 const ratio=!partial&&denom.total>0?Math.min(100,100*value.total/denom.total):0;
 const missing=[value.missing?value.missing+' 项未报'+value.field:'',denom.missing?denom.missing+' 项未报'+denom.field:''].filter(Boolean).join('，');
 return `<div title="${tip}${partial?'。'+missing+'，≥ 表示已上报部分的合计。':''}"><div class="values"><span>${label}</span><span><b class="num">${display(value)}</b><small> / ${display(denom)}</small></span></div>${partial?`<div class="missing-metric">${missing}</div>`:`<div class="track"><span style="width:${ratio}%"></span></div>`}</div>`;
}
function summary(u){
 const {jobs}=servers[u],groups={running:0,queued:0,held:0,other:0};
 jobs.forEach(j=>groups[norm(j)]++);
 const running=jobs.filter(j=>j.state==='running');
 const sum=(rows,k,field)=>{
   const known=rows.filter(j=>Number.isFinite(j[k]));
   return {field,missing:rows.length-known.length,total:rows.length&&!known.length?null:known.reduce((a,j)=>a+j[k],0)}
 };
 const legend=Object.keys(groups).filter(k=>k!=='other'||groups[k]>0).map(k=>`<button title="筛选 ${u} 的${labels[k]}任务" data-group="${k}" data-u="${u}"><i class="dot ${k}"></i>${labels[k]}<b>${groups[k]}</b></button>`).join('');
 const scopeTip=folders.countRules(u)?'仅统计监控范围内的作业。':'';
 return `<div class="summary">${donut(groups,jobs.length,u)}<div class="legend">${legend}</div><div class="resources">
 ${metric('核数 · 运行/总申请',sum(running,'cores','运行核数'),sum(jobs,'cores','申请核数'),String,scopeTip+'当前账号运行任务核数 / 全部任务申请核数（含排队和挂起）。服务器容量见下方空闲核数')}
 ${metric('内存 GiB',sum(running,'memory','用量'),sum(running,'requestedMemory','申请量'),unit,scopeTip+'运行任务的已上报内存 / 运行任务申请内存')}
 </div></div>`
}

const nodeLabels={idle:'整机空闲',partial:'部分空闲',busy:'占用中',down:'不可用',unknown:'未知'};
function capacity(nodes){
 const count=k=>nodes.filter(n=>n.status===k).length;
 const active=nodes.filter(n=>!['down','unknown'].includes(n.status));
 const sum=k=>active.reduce((a,n)=>a+(n[k]||0),0);
 return {free:sum('free'),total:sum('total'),idle:count('idle'),part:count('partial'),busy:count('busy'),down:count('down'),unknown:count('unknown'),max:Math.max(0,...active.map(n=>n.free||0))};
}
function availability(u){
 const nodes=servers[u].nodes;
 const c=capacity(nodes);
 const tiles=nodes.map(n=>`<i class="tile ${n.status}" title="${esc(n.name)} · ${nodeLabels[n.status]}${n.free!=null&&n.status!=='down'?' · '+n.free+' / '+n.total+' 核空闲':''}"></i>`).join('');
 return `<div class="capacity"><div class="row"><span class="muted">${schedulerName(u)} 空闲</span>${c.total?`<b title="空闲核数 / 状态已知的在线总核数">${c.free} <small>/ ${c.total} 核</small></b><span class="divide"></span><span class="muted">整机空闲</span><b>${c.idle} <small>台</small></b><span class="peak" title="单节点可用的最大调度槽位数，不能把分散的空闲槽位合并分配给单节点任务">单机最多 <strong>${c.max}</strong> 核</span>`:'<span class="muted">暂无可用节点数据</span>'}
 <button data-nodes="${u}" class="right link">节点详情${icon('ChevronRight')}</button></div>
 <button class="tiles" data-nodes="${u}" aria-label="${u} 节点分布">${tiles}</button></div>`;
}
function nodesDialog(u,filter={min:'',sort:false}){
 const s=servers[u],nodes=s.nodes,c=capacity(nodes);
 const top=`<div class="row">${tag(u)}<span class="muted mono break">${esc(connectionText(u))}</span><button class="btn right small" id="nodesRefresh">${icon('RefreshCw')}刷新节点</button></div>`;
 const observed=nodes.length&&(s.nodesAt||s.last)?`<small class="muted">节点采集于 ${timeString(s.nodesAt||s.last)}</small>`:'';
 const summary=`<div class="node-stats">${[['空闲 / 在线核数',c.total?c.free+' / '+c.total:'—'],['单节点最多空闲',c.total?c.max+' 核':'—'],['整机空闲',c.idle+' 台'],['部分空闲',c.part+' 台'],['不可用',c.down+' 台']].map(([a,b])=>`<div><span class="muted">${a}</span><strong>${b}</strong></div>`).join('')}</div>`;
 const tips=`<p class="note">共 ${nodes.length} 台，${c.down} 台不可用，${c.unknown} 台状态未知。空闲核数按调度系统上报值统计。实际启动还取决于队列、内存、依赖和调度策略。内存末列是节点上报的系统可用量及总量，可能包含交换空间。</p>`;
 const table=`<div class="row nodetools"><label class="muted">单节点至少空闲 <input class="field" type="number" id="minfree" min="0" step="1" placeholder="0"> 核</label>
 <label class="right muted"><input type="checkbox" id="byfree"> 空闲核数优先</label></div>
 <div class="scroll nodetable"><table><thead><tr><th>节点</th><th>状态</th><th>空闲 / 总核数</th><th>负载</th><th>物理内存 GiB</th><th>可用 / 总量 GiB（含交换区）</th></tr></thead><tbody id="nodeRows"></tbody></table></div>`;
 show(modal,'节点资源',top+observed+(nodes.length?summary+table+tips:empty('暂未读到节点信息，可重试刷新。','Server')),'','wide node-window');
 const refreshButton=$('#nodesRefresh');
 const selection=()=>({min:$('#minfree')?.value??filter.min,sort:$('#byfree')?.checked??filter.sort});
 refreshButton.onclick=async()=>{
  refreshButton.disabled=true;refreshButton.innerHTML=spin()+'刷新中';
  try{
   const ns=await api('nodes',{user:u});
   if(!s.online)return;
   s.nodes=ns;s.nodesAt=Date.now();renderCards();
   if(modal.open&&refreshButton.isConnected){
    nodesDialog(u,selection());
   }
  }
  catch(e){
   s.nodes=[];s.nodesAt=null;renderCards();
   if(modal.open&&refreshButton.isConnected){
    nodesDialog(u,selection());
    fail(modal,e);
   }
  }
  finally{refreshButton.disabled=false;refreshButton.textContent='刷新节点'}
 };
 if(!nodes.length)return;
 function rows(){
  const min=Number($('#minfree').value);
  const matching=nodes.filter(n=>!min||n.free>=min);
  if($('#byfree').checked)matching.sort((a,b)=>(b.free??-1)-(a.free??-1));
  $('#nodeRows').innerHTML=matching.map(n=>`<tr><td class="mono">${esc(n.name)}</td><td title="${esc(n.state)}">${badge(n.status,nodeLabels[n.status])}</td><td><span class="node-n">${n.status==='down'||n.free==null?'—':n.free} <span class="muted">/ ${n.total??'—'}</span></span><span class="node-bar"><i style="width:${n.total?(100*(n.free||0)/n.total):0}%"></i></span></td><td>${n.load??'—'}</td><td>${unit(n.physical)}</td><td>${unit(n.memFree)} / ${unit(n.memTotal)}</td></tr>`).join('')||'<tr><td colspan="6" class="empty">当前没有符合条件的节点</td></tr>';
 }
 $('#minfree').value=filter.min;$('#byfree').checked=filter.sort;
 $('#minfree').oninput=rows;$('#byfree').onchange=rows;rows();
}

function renderCards(){
 window.refreshTimingAvailability?.();
 $('#cards').innerHTML=users.map((u,i)=>{
   const s=servers[u],st=s.online?badge('running','已连接'):s.busy?badge('other','连接中'):s.error?badge('queued','连接异常'):badge('other','待登录');
   const off=`<div class="summary off"><span class="muted break">${s.busy?spin()+' 正在连接…':esc(s.error||limitsText(u))}</span>${s.busy?'':`<button class="btn small" data-auth="${esc(u)}">${icon('Unplug')}连接服务器</button>`}</div>`;
   const observed=s.online&&s.last?`<span class="observed" title="该账号的采集时间"> · ${s.nodesAt?'队列 ':''}${timeString(s.last)}${s.nodesAt?' · 节点 '+timeString(s.nodesAt):''}${s.busy?' 更新中':''}</span>`:'';
   const inside=!s.online?off:!hasQueue(u)?
    `<div class="summary off"><span class="muted">${limitsText(u)}</span><button class="btn small" data-files="${esc(u)}">${icon('FolderOpen')}远程文件</button></div>`:
    summary(u)+availability(u);
   return `<article class="card ${i%2?'alt':''}"><div class="cardtop"><div class="server">${icon('Server')}</div><div><div class="account"><strong>${esc(u)}</strong><span class="profile-kind">${schedulerName(u)}</span>${st}</div><div class="addr mono">${esc(connectionText(u))}${observed}</div></div>${demo?'':`<button class="icon" data-auth="${esc(u)}" title="${esc(u)} 连接设置" aria-label="${esc(u)} 连接设置">${icon('Settings2')}</button>`}</div>${inside}</article>`
 }).join('');
 const times=online().map(u=>servers[u].last);
 const busy=users.some(u=>servers[u].busy);
 $('#stamp').textContent=busy?'正在更新…':times.length?'最近更新 '+timeString(Math.max(...times)):'';
 $('#reload').disabled=busy;
 $('#estimateSlots').disabled=busy||!users.some(hasQueue);
 $('#reload svg').classList.toggle('spin',busy);
}
function reconcilePicks(previous,jobs,marks){
 if(!marks.size)return;
 const next=new Map(jobs.map(j=>[keyFor(j),j]));
 for(const prev of previous){
  const k=keyFor(prev),updated=next.get(k);
  if(!updated||prev.name!==updated.name||prev.workdir!==updated.workdir||prev.runKey!==updated.runKey||
     (prev.submitted&&updated.submitted&&prev.submitted!==updated.submitted))marks.delete(k);
 }
}
function replaceJobs(s,jobs){
 reconcilePicks(s.jobs,jobs,picked);
 s.jobs=jobs;
}
async function refresh(u,force=false,kind='manual'){
 const s=servers[u];if((s.mode==='off'&&!force)||s.busy)return;
 s.busy=true;renderCards();
 try{
  let snapshot=await api('snapshot',{user:u,kind});
  if(!await folders.acceptSnapshot(snapshot)){
   // A scope change can overtake an in-flight request. Retry once.
   snapshot=await api('snapshot',{user:u,kind});
   if(!await folders.acceptSnapshot(snapshot)){toast('文件夹监控规则已变化，请再刷新队列。');return}
  }
  replaceJobs(s,snapshot.jobs.filter(folders.monitored));s.nodes=snapshot.nodes;s.nodesAt=snapshot.nodesObserved&&s.nodes.length?snapshot.nodesObserved*1000:null;s.disks=snapshot.disks||[];s.online=true;s.last=(snapshot.observed||Date.now()/1000)*1000;s.error=''
 }
 catch(e){replaceJobs(s,[]);s.nodes=[];s.nodesAt=null;s.online=false;s.error=e.message;if(e.login&&s.mode!=='key')s.mode='off'}
 finally{
  s.busy=false;renderCards();renderTable();
  // Resume only the currently open account and path. Never replace the
  // address input while the user is typing or reload a healthy listing.
  if(view==='files'&&fileView?.user===u&&(fileView.waiting||!s.online))fileView.load();
 }
}
const reload=(kind='manual')=>Promise.all(users.map(u=>refresh(u,false,kind)));
// Count from the end of a refresh. A slow account can otherwise still be
// inside the server cache window when the next fixed interval fires.
function resetTimer(retry=false){
 clearTimeout(interval);interval=null;
 const t=Number($('#period').value);
 if(!t)return;
 const id=interval=setTimeout(async()=>{
   if(promptBox.open||modal.open||users.some(u=>servers[u].busy)){resetTimer(true);return}
   try{await reload('auto');if(view==='trends')trends()}
   finally{if(interval===id)resetTimer()}
 },retry?1000:t*1000);
}
async function probeConnection(u,button,result){
 if(!result||button.disabled)return;
 button.disabled=true;
 result.className='note';result.textContent='正在核对 SSH 连接和调度命令…';
 try{
  const r=await api('probe',{user:u});
  const commands=Object.entries(r.commands||{}).filter(([,v])=>v===true).map(([name])=>name);
  if(!result.isConnected)return;
  result.className=r.available?'note':'warn';
  result.textContent=u+' · '+(r.available?'SSH 正常，'+schedulerName(u)+' 可用。':'SSH 正常，缺少所选调度系统的必要命令。请核对服务器设置。')+
   (hasQueue(u)&&commands.length?' 检测到 '+commands.join('、')+'。':'')+(r.available?' '+limitsText(u):'');
 }catch(e){if(result.isConnected){result.className='warn';result.textContent=e.message}}
 finally{button.disabled=false}
}
function accountSettings(u){
 if(demo)return;
 if(!servers[u])return toast('服务器配置已变更，请核对连接。');
 const s=servers[u],mode=s.mode==='off'?profiles[u].authMode:s.mode;
 show(modal,'连接服务器',`<div class="row profileRow">${tag(u)}<span class="profile-kind">${schedulerName(u)}</span><button type="button" class="link right" data-do="setup">服务器设置</button></div>
 <div class="note mono break">${esc(connectionText(u))}</div>
 <p class="note">${limitsText(u)} 使用本机已核验的 SSH 主机密钥。默认仅在本次运行中保留登录信息以便重连。</p>
 <div class="row"><button class="btn small" id="probeServer" type="button" ${s.mode==='off'?'disabled':''}>检测连接</button><span class="muted">${s.mode==='off'?'先登录，再检测所选调度系统。':'只读检查，不提交作业。'}</span></div>
 <p id="probeResult" class="note" role="status"></p>
 <form id="loginForm"><label class="fieldlabel">登录方式<select class="field" id="method"><option value="password">账号密码</option><option value="key">本机 SSH 密钥</option><option value="keyBuiltin">内置 SSH 密钥</option></select></label>
 <p id="sshTip" class="note" hidden></p><label class="fieldlabel" id="pwlabel">密码<input class="field" id="pw" type="password" autocomplete="off" placeholder="输入 ${esc(profiles[u].username)} 的密码"></label><label class="row" id="keep"><input type="checkbox" id="remember">保存在 Windows 凭据管理器中。自动连接需在服务器设置中开启。</label><div id="saved" class="note"></div></form>`,
 `<button class="btn" data-close>返回</button><button class="btn" id="disconnect" ${s.mode==='off'?'hidden':''}>断开连接</button><button class="btn primary" id="login" form="loginForm">连接</button>`);
 const method=$('#method'),pw=$('#pw'),probe=$('#probeServer'),remember=$('#remember'),disconnect=$('#disconnect');
 method.value=['key','keyBuiltin'].includes(mode)?mode:'password';
 probe.onclick=()=>probeConnection(u,probe,$('#probeResult'));
 modal.addEventListener('close',()=>{pw.value=''},{once:true});
 api('settings').then(x=>{if(x.remembered.includes(u)&&pw.isConnected){const saved=$('#saved');saved.innerHTML='已保存 Windows 凭据。 <button type="button" class="link" id="forget">删除保存的密码</button>';$('#forget').onclick=async()=>{try{await api('forget',{user:u});saved.textContent='已删除保存的密码。'}catch(e){if(pw.isConnected)fail(modal,e)}}}}).catch(e=>{if(pw.isConnected)fail(modal,e)});
 method.onchange=()=>{
  const password=method.value==='password';
  $('#keep').hidden=!password||!prefs.vaultAvailable;
  $('#sshTip').hidden=password;
  $('#sshTip').textContent=method.value==='keyBuiltin'?'内置客户端会复用 SSH 连接。填了私钥路径时只用该文件，留空时尝试代理与默认私钥。':'使用系统 OpenSSH 直连，不读取别名和跳板。若终端能登录而这里超时，可试「内置 SSH 密钥」。';
  $('#pwlabel').hidden=!password;pw.disabled=!password;pw.required=password;
  if(password)pw.focus();else{pw.value='';remember.checked=false}
 };
 method.onchange();
 disconnect.onclick=async()=>{
  try{await api('logout',{user:u});replaceJobs(s,[]);Object.assign(s,{online:false,mode:'off',error:''});modal.close();renderTable();renderCards();if(view==='files')go('home')}catch(e){fail(modal,e)}
 };
 $('#loginForm').onsubmit=async ev=>{
  ev.preventDefault();const b=$('#login');if(b.disabled)return;
  if(s.busy)return fail(modal,Error('正在刷新，请稍后连接。'));
  b.disabled=probe.disabled=disconnect.disabled=true;b.innerHTML=spin()+'连接中';
  let authenticated=false;
  try{const req=api('login',{user:u,mode:method.value,password:method.value==='password'?pw.value:'',remember:String(!!prefs.vaultAvailable&&method.value==='password'&&remember.checked)});pw.value='';s.mode=await req;authenticated=true;if(b.isConnected)b.innerHTML=spin()+'认证通过，读取数据中';await refresh(u,true);
   if(!s.online)throw Error(s.error||'暂时无法连接');
   if(b.isConnected)modal.close();toast(u+' 已连接')
  }catch(e){
   if(e.login||!authenticated){replaceJobs(s,[]);Object.assign(s,{online:false,mode:'off',error:e.message});renderTable();renderCards()}
   if(b.isConnected)fail(modal,e)
  }finally{
   probe.disabled=disconnect.hidden=s.mode==='off';
   b.disabled=disconnect.disabled=false;b.textContent='连接'
  }
 };
}

const columns=[['name','任务名称'],['id','作业 ID'],['user','账号'],['state','状态'],['node','计算节点'],['cores','CPU 核数'],['memory','内存 GiB'],['elapsed','运行时长']];
function renderTable(){
 updateActions();
 const jobs=all();
 const scrollLeft=$('#scope').scrollLeft;
 $('#scope').innerHTML=['',...(queueUsers().length>1?queueUsers():[])].map(u=>`<button class="${u===scope?'on':''}" data-scope="${u}">${u||'全部任务'}<span class="count">${u?servers[u].online?servers[u].jobs.length:'–':jobs.length}</span></button>`).join('');
 $('#scope').scrollLeft=scrollLeft;
 $('#head').innerHTML='<tr><th class="pickcol"><input type="checkbox" id="allPicks" title="全选当前页" aria-label="全选当前页"></th>'+columns.map(([k,n])=>`<th><button data-sort="${k}" class="${sortBy===k?'sorted':''}">${n}${icon(sortBy===k?(desc?'ArrowDown':'ArrowUp'):'ArrowUpDown')}</button></th>`).join('')+'<th>操作</th></tr>';
 current=folders.filter('queue',filterQueue(jobs));
 if(sortBy)current.sort((a,b)=>{
  const x=sortBy==='name'?folders.taskName(a):a[sortBy],y=sortBy==='name'?folders.taskName(b):b[sortBy];
  if(x==null||x==='')return y==null||y===''?0:1;
  if(y==null||y==='')return -1;
  return (desc?-1:1)*(typeof x==='number'?x-y:String(x).localeCompare(y,'zh-CN',{numeric:true}));
 });
 const total=current.length,last=Math.max(1,Math.ceil(total/pageSize));page=Math.min(Math.max(1,page),last);
 const first=(page-1)*pageSize;
 $('#body').innerHTML=current.slice(first,first+pageSize).map((j,i)=>`<tr data-job="${first+i}" tabindex="0">
 <td class="pickcol"><input type="checkbox" aria-label="选择 ${esc(folders.taskName(j))}" data-pick="${esc(keyFor(j))}" ${picked.has(keyFor(j))?'checked':''}></td><td><div class="job-title">${starButton(j)}<span class="jobname" title="${esc(folders.taskHint(j))}">${esc(folders.taskName(j))}</span></div>${folders.label(j)}</td><td class="mono">${esc(j.id)}</td><td>${tag(j.user)}</td><td>${queueState(j)}</td>
 <td>${esc(j.node||'—')}</td><td>${j.cores??'—'}</td><td title="调度系统上报内存 / 申请内存（GiB）">${unit(j.memory)} <span class="muted">/ ${unit(j.requestedMemory)}</span></td><td class="mono">${esc(j.elapsed||'—')}</td>
 <td><div class="actions">${j.report?.path&&!pbsOutputLabel(j.report.path)?'<button class="link" data-chem>分析</button>':''}<button class="link" data-log>日志</button><button class="link">详情</button></div></td></tr>`).join('')||`<tr><td colspan="10">${empty(users.some(u=>servers[u].busy)?'正在加载任务…':!online().length?'请先连接服务器':scope&&!servers[scope].online?'此账号尚未连接':onlyStars?'没有匹配的星标任务，点任务旁的星号即可关注':search||statusFilter||folders.has('queue')?'没有符合条件的任务':folders.countRules(scope)?'监控范围内暂无任务':'队列中暂无任务')}</td></tr>`;
 syncPicks();const numbers=[];
 for(let n=Math.max(1,Math.min(page-2,last-4));n<=Math.min(last,Math.max(5,page+2));n++)numbers.push(n);
 $('#pages').innerHTML=!total?'':`<div class="pager">共 ${total} 个任务${queuePageSize()}<div class="right"><button data-page="${page-1}" aria-label="上一页" ${page===1?'disabled':''}>${icon('ChevronLeft')}</button>${numbers.map(n=>`<button data-page="${n}" class="${page===n?'on':''}">${n}</button>`).join('')}<button data-page="${page+1}" aria-label="下一页" ${page===last?'disabled':''}>${icon('ChevronRight')}</button></div></div>`;
}
function showLog(user,job,path,stored=null,origin=job){
 const choices=job?`<label class="filter btn"><select id="source" aria-label="选择输出"><option value="">计算日志</option><option value="stdout">标准输出</option><option value="stderr">错误输出</option></select>${icon('ChevronDown')}</label>`:'';
 const container=$('#logs');
 container.innerHTML=`<div class="loghead"><h3>输出预览</h3><div class="right">${choices}<button class="icon" id="read" title="刷新日志">${icon('RefreshCw')}</button></div></div><div id="content"></div>`;
 const content=$('#content'),src=$('#source'),read=$('#read');
 let count=0;
 async function update(){
  const n=++count;read.disabled=true;const p=src?job[src.value]:path;
  content.innerHTML=spin()+' 正在读取文件…';
  try{
   if(src&&src.value&&!p)throw Error('此任务没有对应的输出路径。');
   const data=await readOutput(user,job,p,origin);
   if(n!==count)return;
   const spool=pbsOutputLabel(data.path);
   if(src&&!src.value&&spool)throw Error('尚未匹配到计算日志。可在上方选择标准输出或错误输出排查，也可打开工作目录核对。');
   if(stored&&!demo&&((stored.path&&data.path!==stored.path)||
     (stored.size!=null&&data.size!==stored.size)||(stored.mtime&&Math.abs(stored.mtime-data.mtime)>1))){
    throw Error('历史日志已变化，可能已被后一次计算覆盖。请到远程文件核实。');
   }
   const matches=[...data.text.matchAll(/(?:SCF Done:\s+E\([^)]+\)\s*=\s*|FINAL SINGLE POINT ENERGY\s+)(-?\d+\.\d+)/gi)];
   const energy=!spool&&matches.length?` · 最近能量 ${esc(matches.at(-1)[1])} Eh`:'';
   content.innerHTML=`<div class="logpath mono">${esc(data.path)}</div><p class="muted">${spool?spool+' · ':''}${data.truncated?'末尾节选 · ':''}${bytes(data.size)} · ${new Date(data.mtime*1000).toLocaleString('zh-CN')}${energy}</p><pre tabindex="0">${esc(data.text)||'文件暂无内容'}</pre>`;
   logActions(user,data.path,content,origin);const pre=content.querySelector('pre');pre.scrollTop=pre.scrollHeight;
  }catch(e){if(n===count)content.innerHTML=`<div class="warn">${esc(e.message)}</div>`}
  finally{if(n===count)read.disabled=false}
 }
 if(src)src.onchange=update;read.onclick=update;update();
}
function details(j,showNow){
 const spool=pbsOutputLabel(j.report?.path);
 const predecessor=(j.dependencies||'').split(',').filter(s=>s.startsWith('afterany:')).map(s=>s.slice(9)).join('，');
 const hold=hasQueue(j.user)&&j.state==='held'&&j.holdTypes!=='u'?predecessor?'等待前序作业 '+predecessor+' 结束，之后由调度器处理。':'系统或管理员挂起，不能用当前账号解除。':'';
 const info=[['作业 ID',j.id],['队列',j.queue],['计算节点',j.node],['CPU 核数',j.cores],['运行时长',j.elapsed],['CPU 时间',j.cpuTime],['内存用量 / 申请',unit(j.memory)+' / '+unit(j.requestedMemory)+' GiB'],['提交时间',j.submitted],['工作目录',jobDir(j)],['作业依赖',j.dependencies],['原作业名',j.name]].map(([k,v],i)=>i===9&&!v?'':`<div class="${i>7?'full':''}"><span>${k}</span><code>${esc(v??'')||'—'}</code></div>`).join('');
 const actions=jobActions(j);
 show(modal,folders.taskName(j),`<div class="row">${tag(j.user)}<span class="profile-kind">${schedulerName(j.user)}</span>${stateBadge(j)}<button class="link right" id="openDir">${icon('FolderOpen')}工作目录</button></div>
 ${isSlurm(j.user)&&j.id.includes('+')?'<p class="note">异构组件可能影响整个作业，面板仅显示详情。</p>':''}
 ${hold||j.reason?`<div class="warn">${esc([hold,j.reason].filter(Boolean).join(' '))}</div>`:''}
 <div class="info">${info}</div>${j.report?.path?`<div class="note break">项目 · ${esc(j.project)}<br>${esc(j.report.diagnosis||'')}<br>${spool?spool+' · ':''}${esc(j.report.path)}</div>${spool?'':`<button id="analyzeJob" class="btn small primary">${icon('FlaskConical')}计算分析与结构</button>`}`:''}<div id="logs"><button class="btn small" id="fetchLog">${icon('FileText')}查看日志</button></div>`,
 actions.map(k=>`<button class="btn ${k==='delete'?'failure':''}" data-op="${k}">${ops[k]}</button>`).join('')+'<button class="btn" data-close>关闭</button>','drawer');
 $('#openDir').onclick=()=>{modal.close();go('files',j.user,jobDir(j))};
 modal.querySelectorAll('[data-op]').forEach(b=>b.onclick=()=>confirmAction(j.user,b.dataset.op,j.id,folders.taskName(j),j.runKey));
 if($('#analyzeJob'))$('#analyzeJob').onclick=()=>window.chemView(j.user,j.report.path,j);
 $('#fetchLog').onclick=()=>showLog(j.user,j);
 if(j.flag==='error')addRescueButton(j);
 if(showNow)showLog(j.user,j);
}
function confirmAction(user,op,target,name='',runKey=''){
 if(!hasQueue(user))return toast('请选择可管理作业的连接。');
 const del=op==='delete';
 const warning=schedulerCommand(user,op)+' · '+{delete:'运行中的计算可能立即终止，此操作无法撤销。',submit:'将在脚本所在目录提交。请确认脚本内容、输入文件和资源申请正确。',hold:'阻止排队任务开始运行。',release:'作业会重新等待调度。'}[op];
 show(promptBox,ops[op],`<div class="row">${tag(user)}<span class="mono muted">${esc(connectionText(user))}</span></div>
 <p class="note break">${esc(name)} <code>${esc(target)}</code></p><p class="warn">${demo?'离线演示，不会访问服务器。':warning}</p>${del?`<br><label class="fieldlabel">输入完整作业 ID 以确认<input id="checkId" autocomplete="off" class="field mono" placeholder="${esc(target)}"></label>`:''}`,
 `${cancel}<button class="btn ${del?'danger':'primary'}" id="execute" ${del?'disabled':''}>确认${ops[op]}</button>`);
 const button=$('#execute'),input=$('#checkId');
 if(del){input.oninput=()=>button.disabled=input.value.trim()!==target;input.focus()}
 button.onclick=async()=>{
   if(del&&input.value.trim()!==target)return;
   button.disabled=true;if(input)input.disabled=true;
   lockBox(promptBox,true);
   button.innerHTML=spin()+'执行中';
   try{
    const response=await api(op,{user,runKey,[op==='submit'?'path':'id']:target,confirm:del?input.value.trim():target});
    promptBox.close();modal.close();toast(op==='submit'?'已提交 · '+response:ops[op]+'请求已接受 · '+target);
    if(op==='submit'){folders.reset('queue');scope=user;onlyStars=false;statusFilter=search='';$('#status').value=$('#search').value='';page=1;go('home')}
   }catch(e){
    if(e.notSent){
     fail(promptBox,Error(e.message+' 本次未执行。请核对后再确认，或返回修改。'));
     button.textContent='确认'+ops[op];button.disabled=del;
     if(input){input.disabled=false;input.value='';input.focus()}
    }else{
     uncertainAction(button,e,()=>{
       folders.reset('queue');scope=user;onlyStars=false;search=statusFilter='';$('#status').value=$('#search').value='';page=1;
       go('home');refresh(user)
     })
    }
   }finally{lockBox(promptBox,false);await refresh(user)}
 };
}
function uncertainAction(button,e,inspect){
 fail(promptBox,Error(e.message+' 执行结果尚未确认，请先核对队列，避免重复操作。'));
 button.disabled=true;
 button.textContent='结果待核实';
 const check=document.createElement('button');
 check.className='btn';check.textContent='核对队列';check.id='checkQueue';
 check.onclick=()=>{promptBox.close();modal.close();inspect()};
 button.after(check)
}
function lockBox(box,locked){box.oncancel=locked?e=>e.preventDefault():null;box.querySelectorAll('[data-close]').forEach(b=>b.disabled=locked)}
function newJob(user=submissionTarget(),path=''){
 if(!hasQueue(user))return toast('请选择 PBS 或 Slurm 服务器提交。');
 if(!servers[user]?.online){accountSettings(user);return}
 show(modal,'提交任务',`<label class="fieldlabel">目标服务器<select class="field" id="submitAccount">${serverOptions(user,true,true)}</select></label>
 <label class="fieldlabel">服务器上的脚本路径<input class="field mono" autocomplete="off" id="script" placeholder="~/project/submit.${isSlurm(user)?'slurm':'pbs'}" value="${esc(path)}"></label>
 <button class="link" id="choose">${icon('FolderOpen')}浏览远程文件</button><p class="note">PBS 请选择 .pbs，Slurm 请选择 .slurm 或 .sbatch，也可使用对应的 .sh 脚本。工作目录为脚本所在目录。</p>`,
 cancel+'<button class="btn primary" id="next">核对提交</button>');
 const select=$('#submitAccount'),field=$('#script');
 select.onchange=()=>{field.value='';field.placeholder='~/project/submit.'+(isSlurm(select.value)?'slurm':'pbs')};
 $('#choose').onclick=()=>{modal.close();go('files',select.value,'~')};
 $('#next').onclick=()=>{const p=field.value.trim();if(!p)return fail(modal,Error('请输入脚本路径。'));confirmAction(select.value,'submit',p)};
}
let browseGeneration=0,fileView=null;
async function files(user,path){
 const panel=$('#filePanel'),upload=$('#fileUpload');
 $('#files [data-do="new"]').hidden=!hasQueue(user);
 window.rangeDownloads?.bind(user);
 panel.innerHTML=`<form class="browsetools"><label class="filter btn"><select id="fileUser" aria-label="服务器">${serverOptions(user)}</select>${icon('ChevronDown')}</label>
 <button class="icon" type="button" id="homedir" title="主目录">${icon('House')}</button><button class="icon" type="button" id="up" title="上级目录" disabled>${icon('ArrowUp')}</button><input aria-label="目录或文件路径" id="path" class="field mono" value="${esc(path)}"><button class="btn">前往</button></form>
 <div id="listing" class="muted"></div>`;
 $('#fileUser').onchange=e=>{folders.reset('queue');scope=e.target.value;page=1;files(scope,'~')};
 $('#homedir').onclick=()=>files(user,'~');
 panel.querySelector('form').onsubmit=e=>{e.preventDefault();const p=$('#path').value.trim();files(user,p||'~')};
 const list=$('#listing'),address=$('#path'),initial=address.value;
 let edited=false;
 address.oninput=()=>{edited=true;upload.disabled=true;upload.title='请先点「前往」确认目标目录'};
 list.className='';
 fileView={user,waiting:false,load:readListing};
 return readListing();
 async function readListing(){
  const token=++browseGeneration;
  upload.disabled=true;upload.onclick=null;upload.title='请先打开可用的远程目录';
  fileView.waiting=!servers[user].online;
  if(fileView.waiting){
   $('#up').disabled=true;
   list.innerHTML=servers[user].busy?empty('正在连接 '+user+'…','Server'):`<div class="empty"><button class="btn" data-auth="${user}">连接 ${user}</button></div>`;
   return
  }
  list.innerHTML=empty('正在读取目录…','FolderOpen');
  try{
   const data=await api('browse',{user,path,matchFile:'1'});
   if(token!==browseGeneration)return;
   if(!edited&&address.value===initial)address.value=data.path;
   $('#up').disabled=!data.parent;$('#up').onclick=()=>files(user,data.parent);
   const exact=data.items.length===1&&!data.items[0].dir&&data.items[0].path===data.path;
   const folder=exact?data.parent:data.path;
   if(!edited&&folder){
    upload.disabled=false;
    upload.title='上传到 '+user+' · '+folder;
    upload.onclick=()=>window.openFileUpload(user,folder,()=>{
     if(token===browseGeneration&&view==='files'&&!edited)return files(user,folder)
    });
   }
   list.innerHTML=`<div class="note">${data.truncated?'仅显示前 500 项，可在地址栏输入完整路径。':data.items.length+' 项 · 仅显示本账号拥有的非隐藏文件和目录'}</div>`+data.items.map((f,i)=>`<div class="file-row ${f.kind}" data-bytes="${Number(f.size)||0}">${icon({dir:'Folder',script:'FileCode2',file:'File',log:'FileText'}[f.kind])}<button class="fname" data-file="${i}" ${f.kind==='file'||(f.kind==='script'&&!hasQueue(user))?'disabled':''}>${esc(f.name)}</button><span class="muted">${bytes(f.size)}</span><time>${new Date(f.mtime*1000).toLocaleString('zh-CN',{hour12:false})}</time><div class="rightItem">${!f.dir&&hasQueue(user)&&/\.chk$/i.test(f.name)?`<button class="link" data-format="${i}" title="在原目录运行 formchk">转 .fchk</button>`:''}${!f.dir&&/\.(?:log|out|gjf|com|inp|xyz|fchk|mol|sdf|pdb|molden|hess)$/i.test(f.name)?`<button class="link" title="下载并用 Ester Studio 打开" data-esfile="${i}">ES</button>`:''}${!f.dir&&f.downloadName&&/\.(?:fchk|fch|cub|cube)$/i.test(f.name)?`<button class="link" data-wavefile="${i}" title="下载后使用 Multiwfn 或 VMD">波函数</button>`:''}${!f.dir&&f.downloadName?`<button class="link" title="下载为 ${esc(f.downloadName)}" data-download="${i}">下载</button>`:''}${f.kind==='file'||(f.kind==='script'&&!hasQueue(user))?'':`<button class="link" data-file="${i}">${{dir:'进入',script:'提交',log:'预览'}[f.kind]}</button>`}</div></div>`).join('');
   list.onclick=e=>{
     const wave=e.target.closest('[data-wavefile]');if(wave)return window.openFileDownload(user,data.items[Number(wave.dataset.wavefile)].path,wave,'',false,true);
     const fmt=e.target.closest('[data-format]');
     if(fmt)return window.openFormchk(user,data.items[Number(fmt.dataset.format)],()=>{
      if(token===browseGeneration&&view==='files'&&!edited)return files(user,folder)
     });
     const es=e.target.closest('[data-esfile]');if(es)return window.remoteES(user,data.items[Number(es.dataset.esfile)].path,es);
     const save=e.target.closest('[data-download]');
     if(save){const f=data.items[Number(save.dataset.download)];return downloadResult(user,f.path,save,f.downloadName)}
     const b=e.target.closest('[data-file]');if(!b)return;
     const f=data.items[Number(b.dataset.file)];
     if(f.dir)return files(user,f.path);
     if(f.kind==='script')return newJob(user,f.path);
     if(f.kind==='log'){show(modal,f.name,'<div id="logs"></div>','','wide');showLog(user,null,f.path)}
   };
  }catch(e){if(token===browseGeneration)list.innerHTML=empty(e.message,'FolderX')}
 }
}
async function records(){
 $('#batchRecords').onclick=()=>window.openBatches();
 $('#dispatchRecords').onclick=()=>window.openDispatch();
 const r=$('#records');r.innerHTML=empty('正在读取…','History');
 try{
  const items=await api('history');
  r.innerHTML=items.length?`<table><thead><tr><th>时间</th><th>账号</th><th>操作</th><th>目标</th><th>返回结果</th></tr></thead><tbody>${items.map(x=>`<tr><td>${fmtDate(x.time)}</td><td>${tag(x.user)}</td><td>${ops[x.op]}</td><td class="mono">${esc(x.target)}</td><td class="${x.ok?'success':'failure'}">${esc(x.result)}</td></tr>`).join('')}</tbody></table>`:empty('本次启动后还没有提交或更改任务。','History')
 }catch(e){r.innerHTML=empty(e.message)}
}
function go(tab,u=selected(),path='~'){
 if(tab==='files'&&!servers[u])return toast('原服务器配置已移除，请先在服务器设置中恢复连接。');
 view=tab;document.querySelectorAll('main>section').forEach(s=>s.hidden=s.id!==tab);
 document.querySelectorAll('[data-tab]').forEach(b=>b.classList.toggle('on',b.dataset.tab===tab));
 if(tab==='tools')window.openTools();if(tab==='archive')archive();if(tab==='trends')trends();if(tab==='files')files(u,path);if(tab==='history')records();if(tab==='home'){renderCards();renderTable()}
 window.scrollTo(0,0)
}
function quit(){
 show(promptBox,'退出 ChemQueue Open','关闭本机面板并断开 SSH 连接。服务器上已提交的作业会继续运行。',cancel+'<button class="btn primary" id="stop">退出程序</button>');
 $('#stop').onclick=async()=>{
   try{await api('quit');clearTimeout(interval);interval=null;clearInterval(alertTimer);sessionStorage.removeItem('chemqueueOpenKey');document.body.innerHTML=empty('面板已退出，可以关闭此标签页。','Power')}
   catch(e){fail(promptBox,e)}
 };
}
document.addEventListener('click',e=>{
 const b=e.target.closest('button'),d=b?.dataset;
 if(b?.disabled)return;
 if(b&&'close' in d)return b.closest('dialog').close();
 if(d?.tab)return go(d.tab);
 if(d?.do==='quit')return quit();
 if(d?.do==='new')return newJob(view==='files'?$('#fileUser')?.value:submissionTarget());
 if(d?.do==='setup')return switchSetup();
 if(d?.files)return go('files',d.files);
 if(d?.do==='reload')return reload();
 if(d?.auth)return accountSettings(d.auth);
 if(d?.nodes)return nodesDialog(d.nodes);
 if(d?.sort){desc=sortBy===d.sort?!desc:false;sortBy=d.sort;page=1;return renderTable()}
 if(d?.page){page=Number(d.page);renderTable();revealQueue();return}
 if(d&&'star' in d){const j=d.origin==='archive'?archiveRows.find(j=>keyFor(j)===d.star):current[Number(b.closest('[data-job]').dataset.job)];if(j&&keyFor(j)===d.star)toggleStar(j);return}
 if(d?.folderKey)return folders.fromRow(b,d.folderKey);
 if(d?.group){folders.reset('queue');onlyStars=false;scope=d.u;statusFilter=d.group;$('#status').value=statusFilter;$('#search').value=search='';page=1;return renderTable()}
 if(d&&'scope' in d){folders.reset('queue');scope=d.scope;page=1;return renderTable()}
 const cb=e.target.closest('[data-pick]');if(cb){cb.checked?picked.add(cb.dataset.pick):picked.delete(cb.dataset.pick);syncPicks();return}if(e.target.closest('.pickcol'))return;
 const tr=e.target.closest('[data-job]');if(tr){const j=current[Number(tr.dataset.job)];if(b&&'chem' in d)return window.chemView(j.user,j.report.path,j);details(j,!!b&&'log' in d)}
});
$('#body').onkeydown=e=>{if(e.key==='Enter'&&e.target.matches('tr'))e.target.click()};
$('#search').oninput=e=>{search=e.target.value.trim().toLowerCase();page=1;renderTable()};
$('#status').onchange=e=>{statusFilter=e.target.value;page=1;renderTable()};
$('#period').onchange=resetTimer;
function monitorBrowser(){
 // Each document holds a separate lease. A normal refresh takes over before
 // the backend's grace period expires. A lost tab times out without pagehide.
 let timer,tab;
 const ping=()=>api('presence',{tab,state:'alive'}).catch(()=>{});
 function start(){
  clearInterval(timer);
  tab=Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
  ping();timer=setInterval(ping,25000)
 }
 function signal(state){
  fetch('/api',{method:'POST',keepalive:true,headers:{'Content-Type':'application/json','X-Lab-Key':key||''},
    body:JSON.stringify({op:'presence',tab,state})}).catch(()=>{})
 }
 window.addEventListener('pagehide',()=>{clearInterval(timer);signal('left')});
 document.addEventListener('freeze',()=>signal('frozen'));
 document.addEventListener('resume',()=>signal('resumed'));
 window.addEventListener('pageshow',e=>{if(e.persisted)start()});
 document.addEventListener('visibilitychange',()=>{if(!document.hidden)ping()});
 const tip=document.createElement('div');tip.className='note';tip.id='browserMode';
 tip.textContent='浏览器模式 · 关闭最后一个面板标签页后将自动断开本机连接。服务器上的计算继续运行。';
 $('#banner').after(tip);
 start()
}
async function init(){
 try{
  const res=await api('init');demo=res.demo;hosts=res.hosts;accountResources=Object.create(null);users=Object.keys(hosts);$('#demo').hidden=!demo;
  for(const u of users){
   const profile=res.profiles?.[u];
   if(!/^[A-Za-z][A-Za-z0-9_-]{0,23}$/.test(u)||(!profile&&!demo))throw Error('服务器配置缺少有效别名或连接参数。');
   profiles[u]=profile||{id:u,username:u,host:hosts[u],port:22,scheduler:'pbs',authMode:'key'};
   accountResources[u]=res.resources?.[u]||[profile?.cores||1,profile?.memory||1];
  }
  document.body.dataset.servers=users.length;
  document.body.classList.toggle('fleet',users.length>4);
  $('#setupNav').hidden=demo;
  $('#serverTypes').textContent=[...new Set(users.map(schedulerName))].join(' / ')+(res.version?' · v'+res.version:'');
  $('#dispatchRecords').hidden=$('#batchRecords').hidden=!users.some(hasQueue);
  $('#home .queue').hidden=!users.some(hasQueue);
  if(res.browserManaged)monitorBrowser();
  users.forEach(u=>servers[u]={mode:res.modes[u],jobs:[],online:false,busy:false,error:''});
  deskStart(res.prefs);renderCards();renderTable();await reload('auto');resetTimer();
  if(view==='trends')trends();
 }catch(e){$('#banner').hidden=false;$('#banner').textContent=e.message}
}
window.addEventListener('DOMContentLoaded',init);

