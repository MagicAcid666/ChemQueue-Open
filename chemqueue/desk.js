
'use strict';
const picked=new Set(),keyFor=j=>j.user+'/'+j.id,grab=()=>all().filter(j=>picked.has(keyFor(j)));
let prefs={},archiveRows=[],archiveProject='',archiveFilter='',archiveText='',trendDays=1,alertTimer,viewTimer;
const fmtDate=sec=>sec?new Date(sec*1000).toLocaleString('zh-CN',{hour12:false}):'—';
const num=x=>x==null?'—':Number(x).toFixed(6);
const jobStatus={normal:'正常结束',error:'异常终止',stall:'日志停滞',oscillating:'可能振荡',unknown:'待核实'};
function displayFlag(j){
 const f=j.flag;
 if(jobStatus[f])return badge({normal:'running',error:'bad',stall:'queued',oscillating:'queued',unknown:'other'}[f],jobStatus[f]);
 return stateBadge(j);
}
function queueState(j){
 const message=jobStatus[j.flag];
 return stateBadge(j)+(message?`<small class="log-note ${j.flag==='error'?'failure':''}" title="日志诊断与队列状态分开显示">日志 · ${esc(message)}</small>`:'');
}
function syncPicks(){
 const rows=grab(),bar=$('#multibar');
 const filtered=new Set(current.map(keyFor));
 const hidden=rows.filter(j=>!filtered.has(keyFor(j)));
 bar.hidden=!rows.length;
 bar.innerHTML=`<b>已选 ${rows.length} 项</b>${hidden.length?`<span>含筛选外 ${hidden.length} 项</span><button class="link" id="keepVisible">只保留筛选内</button>`:''}<button class="link" id="multiManage">批量管理</button><button class="link" id="assign">归入项目</button><button class="link right" id="cancelPicks">清空选择</button>`;
 if(hidden.length)$('#keepVisible').onclick=()=>{hidden.forEach(j=>picked.delete(keyFor(j)));renderTable()};
 $('#multiManage').hidden=!rows.some(j=>hasQueue(j.user));
 $('#multiManage').onclick=()=>window.batchManage(grab());
 $('#assign').onclick=()=>assign(grab());
 $('#cancelPicks').onclick=()=>{picked.clear();renderTable()};
 const items=[...document.querySelectorAll('[data-pick]')];
 const head=$('#allPicks');
 if(head){
   head.checked=!!items.length&&items.every(b=>b.checked);
   head.indeterminate=!head.checked&&items.some(b=>b.checked);
   head.onchange=()=>{for(const b of items){b.checked=head.checked;b.checked?picked.add(b.dataset.pick):picked.delete(b.dataset.pick)}syncPicks()};
 }
}
function applyTheme(){
 document.body.classList.toggle('dark',!!prefs.dark);
 $('#theme').innerHTML=icon(prefs.dark?'Sun':'Moon');
 document.querySelector('meta[name="color-scheme"]').content=prefs.dark?'dark':'light';
}
async function saveOptions(obj){
 prefs=await api('prefs',obj);applyTheme();
}
function deskStart(p){
 prefs=p;pageSize=p.pageSize||12;applyTheme();$('#period').value=String(p.period);
 folders.init(p);
 refreshAlertButton();
 $('#period').onchange=()=>{resetTimer();saveOptions({period:$('#period').value}).catch(e=>toast(e.message))};
 $('#theme').onclick=()=>saveOptions({dark:String(!prefs.dark)}).catch(e=>toast(e.message));
 $('#options').onclick=settings;
 $('#upload').onclick=()=>{
  const user=queueTarget();
  if(user&&!servers[user]?.online)return accountSettings(user);
  window.batchSubmit([],false,{user});
 };
 $('#deps').onclick=()=>dependencies(submissionTarget());
 $('#bell').onclick=()=>notices(true);
 $('#dpOverview').onclick=()=>window.openDispatch();
 clearInterval(alertTimer);alertTimer=setInterval(()=>notices(false),18000);notices(false);
 window.addEventListener('batchDone',()=>{picked.clear();renderTable()});
 document.addEventListener('dragover',e=>e.preventDefault());
 document.addEventListener('drop',e=>e.preventDefault());
 document.addEventListener('click',e=>{const a=e.target.closest('a[href]');if(a&&(!a.download||!a.href.startsWith('blob:')))e.preventDefault()},true);
}
async function notices(open){
 try{
  const watch=folders.revision();
  const res=await api('notices',open?{read:'true'}:{});
  if(watch!==folders.revision())return;
  window.dispatchSummary(res.dispatch);
  $('#unread').hidden=!res.count;$('#unread').textContent=Math.min(99,res.count);
  if(open&&!modal.open)drawNotices(res.rows);
 }catch(e){if(open)toast(e.message)}
}
function checkSetting(id,on,title,desc,disabled=false){
 return `<label class="toggleRow"><span><b>${title}</b><small>${desc}</small></span><input id="${id}" type="checkbox" ${on?'checked':''} ${disabled?'disabled':''}></label>`
}
async function settings(){
 try{
  prefs=await api('settings');
  show(modal,'设置',`<div class="settings">
  ${demo?'':`<div class="toggleRow"><span><b>服务器设置</b><small>管理 SSH 账号、调度方式和默认资源。重启后生效。</small></span><button class="btn small" data-do="setup">打开设置</button></div>
  <div class="row profileRow"><select class="field" aria-label="检测服务器" id="probeAccount">${serverOptions(selected())}</select><button type="button" class="btn small" id="probeNow">检测连接</button></div><p class="note" id="testResult" role="status"></p>`}
  ${checkSetting('autoStart',prefs.startup,'开机自启',demo?'演示模式不更改启动项':prefs.desktop?'登录 Windows 后启动并收进托盘':'浏览器模式不提供开机自启',demo||!prefs.desktop)}
  ${checkSetting('systemNotify',prefs.notify,'任务提醒',prefs.desktop?'正常结束、异常、停滞和离开队列时发送托盘提醒':'当前使用浏览器模式，可在通知中心查看提醒')}
  ${checkSetting('starLogs',prefs.starLogs!==false,'自动下载星标日志','仅保存星标作业离队后的 .log 文件到结果下载目录。完成或失败时在通知中心提醒。',demo)}
  <div class="toggleRow"><span><b>文件夹监控</b><small id="fdRuleHint">${folders.hint()}</small></span><button class="btn small" id="fdManage">${icon('FolderTree')}管理</button></div>
  <label class="toggleRow"><span><b>日志停滞阈值</b><small>单位为分钟。长时间无输出仅提示复核。</small></span><input type="number" class="field" id="stall" min="5" max="1440" value="${prefs.stall}"></label>
  <div class="toggleRow"><span><b>结果下载目录</b><small id="folderPath">${esc(prefs.folder||(demo?'离线演示不写入文件':'未设置'))}</small></span><button class="btn small" id="chooseFolder" ${demo?'disabled':''}>选择目录</button></div>
  <div class="toggleRow"><span><b>本地记录备份与恢复</b><small>${demo?'仅操作演示记录，与正式数据分开。':'备份作业、星标、模板与快照，恢复前先核对。'}</small></span><button class="btn small" id="backupOpen" aria-label="打开本地记录备份与恢复">${icon('HardDrive')}打开</button></div>
  <div class="toggleRow"><span><b>手机查看</b><small>共享作业编号、状态、时长和资源统计，服务器用临时编号。8 小时后失效。</small></span><button id="phone" class="btn small">${icon('Smartphone')} 配对</button></div>
  <p class="note">本地记录包含项目名、任务元数据、结果摘要及操作记录。${prefs.desktop?'关闭窗口后请从系统托盘退出程序。':'点电源按钮可立即退出。'}手动刷新模式暂停后台队列采集。</p>
  </div>`,`<button class="btn" id="testNotification">测试通知</button><button class="btn primary" id="savePrefs">保存设置</button>`);
  if(!demo){
   const select=$('#probeAccount'),result=$('#testResult');
   select.onchange=()=>{result.className='note';result.textContent=''};
   $('#probeNow').onclick=async e=>{
    const u=select.value;
    if(servers[u].mode==='off'){result.textContent='请先在控制台登录 '+u+'，再检测连接。';return}
    select.disabled=true;
    try{await probeConnection(u,e.currentTarget,result)}finally{select.disabled=false}
   };
  }
  $('#testNotification').onclick=async e=>{await api('testNotice');e.target.textContent='已发出测试';notices(false)};
  $('#savePrefs').onclick=async()=>{
    try{const obj={stall:$('#stall').value,notify:String($('#systemNotify').checked),starLogs:String($('#starLogs').checked)};
     if($('#autoStart').checked!==prefs.startup)obj.startup=String($('#autoStart').checked);
     await saveOptions(obj);modal.close();toast('已保存设置')
    }catch(e){fail(modal,e)}
  };
  $('#chooseFolder').onclick=async()=>{try{prefs.folder=await api('folder');$('#folderPath').textContent=prefs.folder||'未设置'}catch(e){fail(modal,e)}};
  $('#phone').onclick=()=>phone();
  $('#fdManage').onclick=()=>folders.manage();
  $('#backupOpen').onclick=()=>window.openBackup();
 }catch(e){toast(e.message)}
}
async function phone(action,ip){
 try{
  const s=await api('phone',action?{action,ip:ip||''}:{});
  const live=!!s.link;
  show(promptBox,'手机只读查看',`<p class="muted">${live?'请用手机扫描二维码。服务器按本次共享的出现顺序编号，不显示账号别名。':'仅在你信任的专用网络或 VPN 中开启。手机与电脑需要网络互通，电脑须保持运行。'}</p>
  ${live?`<canvas id="qr" width="230" height="230"></canvas><code class="break">${esc(s.link)}</code><p class="note">有效期至 ${fmtDate(s.end)}，关闭配对后链接立即失效。</p>`:`<label class="fieldlabel">电脑的网络地址<select class="field" id="bind">${s.options.map(x=>`<option value="${x.ip}">${esc(x.name)} · ${x.ip}</option>`).join('')||'<option>未找到内网地址</option>'}</select></label>`}
  <p class="warn">${demo?'演示模式不会开启网络服务。':'此功能使用独立 HTTP 只读端口，链路本身不加密。仅在可信网络中使用，勿转发链接或映射到公网。不会自动更改防火墙。'}</p>`,
  `${cancel}<button id="togglePhone" class="btn ${live?'danger':'primary'}" ${demo||(!live&&!s.options.length)?'disabled':''}>${live?'关闭共享':'开启 8 小时'}</button>`);
  $('#togglePhone').onclick=()=>phone(live?'stop':'start',$('#bind')?.value);
  if(live){
   const qr=new LocalQR(0,0);qr.addData(s.link);qr.make();
   const n=qr.getModuleCount(),canvas=$('#qr'),k=6;canvas.width=canvas.height=(n+8)*k;
   const c=canvas.getContext('2d');c.fillStyle='white';c.fillRect(0,0,canvas.width,canvas.height);c.fillStyle='#13243a';
   for(let i=0;i<n;i++)for(let j=0;j<n;j++)if(qr.isDark(i,j))c.fillRect((j+4)*k,(i+4)*k,k,k);
  }
  $('#options').classList.toggle('sharing',live)
 }catch(e){fail(promptBox.open?promptBox:modal,e)}
}
function downloadResult(user,path,b,downloadName){
 return window.openFileDownload(user,path,b,downloadName)
}
function logActions(user,path,container,job=null){
 const area=document.createElement('div');area.className='row result-tools';
 const spool=pbsOutputLabel(path);
 area.innerHTML=`${spool?'':`<button class="btn small primary">${icon('FlaskConical')}计算分析与结构</button>`}<button class="btn small">${icon('Download')}下载</button>`;
 const linked=job&&[job.report?.path,job.batchLog].includes(path);
 if(!spool)area.firstElementChild.onclick=()=>window.chemView(user,path,linked?job:null);
 area.lastElementChild.onclick=e=>downloadResult(user,path,e.currentTarget);
 if(/\.(log|out)$/i.test(path)) {const b=document.createElement('button');b.className='btn small';b.textContent='用 ES 打开';b.onclick=()=>window.remoteES(user,path,b);area.append(b)}
 container.prepend(area)
}
function dependencies(u){
 const server=servers[u],jobs=server.online?server.jobs:[],map=new Map(jobs.map(j=>[j.id,j])),edges=new Map(),roots=new Set(),children=new Set();
 const shortIds=new Map();
 for(const j of jobs){
   const id=j.id.split('.')[0];
   shortIds.set(id,shortIds.has(id)?null:j.id);
 }
 const resolve=id=>map.has(id)?id:shortIds.get(id)||id;
 for(const j of jobs)for(const dep of (j.dependencies||'').split(',')){
   const [kind,...ids]=dep.trim().split(':');
   if(!/^(before|after)/.test(kind))continue;
   for(const id of ids.map(x=>x.trim()).filter(Boolean)){
    const [from,to]=kind.startsWith('before')?[j.id,resolve(id)]:[resolve(id),j.id];
    if(!edges.has(from))edges.set(from,new Map());edges.get(from).set(to,kind.replace('before','after'));
    roots.add(from);children.add(to)
   }
 }
 const paths=[],visited=new Set(),warnings=new Set();
 function walk(id,trail){
  if(paths.length>=150){warnings.add('依赖路径较多，仅显示前 150 条。');return}
  if(trail.length>=50&&edges.has(id)){
    // Leave this node unvisited so the next segment includes its outgoing edges.
    warnings.add('依赖链超过 50 层，已分段显示。');paths.push([...trail,id]);return
  }
  visited.add(id);
  if(trail.includes(id))warnings.add('存在循环依赖，已停止展开重复节点。');
  if(!edges.has(id)||trail.includes(id)){paths.push([...trail,id]);return}
  for(const child of edges.get(id).keys())walk(child,[...trail,id])
 }
 for(const r of roots)if(!children.has(r))walk(r,[]);
 for(const r of roots)if(!visited.has(r))walk(r,[]);
 function node(id){
   const j=map.get(id);
   const status=j?(j.state==='other'&&j.rawState?'状态 '+j.rawState:labels[j.state]||'未知'):'未知';
   return `<button class="depNode ${j?norm(j):'other'}" data-dep="${esc(id)}" ${j?'':'disabled'}><b>${esc(j?.name||'不在当前队列')}</b><small>${esc(id)} · ${esc(status)}</small></button>`
 }
 const message=server.online?'当前没有可显示的作业依赖。':server.busy?'账号连接中，请稍后重新打开依赖图。':'此账号未连接，请先连接服务器。';
 const note=warnings.size?`<p class="warn">${[...warnings].join(' ')}</p>`:'';
 show(modal,'任务依赖图',`<div class="row"><select id="depAccount" class="field">${serverOptions(u,false,true)}</select></div><p class="note">箭头从前序指向后续。afterany 等待前序结束，afterok 要求成功结束。点击节点查看详情。</p>${note}<div class="depPaths">${paths.map(path=>`<div class="depPath">${path.map((id,k)=>(k?`<span><small>${esc(edges.get(path[k-1]).get(id))}</small>⟶</span>`:'')+node(id)).join('')}</div>`).join('')||empty(message,'Workflow')}</div>`,'','wide');
 $('#depAccount').onchange=e=>dependencies(e.target.value);
 modal.querySelectorAll('[data-dep]').forEach(b=>b.onclick=()=>details(map.get(b.dataset.dep),false))
}

let unfiled=false,namedProjects=new Set(),goals={},archiveMarked=new Set();
async function assign(jobs=[],project=''){
 try{
  const model=await api('archive');
  show(modal,jobs.length?'归入项目':project?'编辑项目计划':'新建项目',`<label class="fieldlabel">项目名称<input id="projectName" class="field" maxlength="80" list="knownProjects" value="${esc(project)}" ${project?'readonly':''} placeholder="选择已有项目或输入新名称"><datalist id="knownProjects">${(model.named??Object.keys(model.goals)).map(k=>`<option value="${esc(k)}">`).join('')}</datalist></label>
  <label class="fieldlabel">计划总任务数<input class="field" type="number" min="0" id="goal" value="${project?model.goals[project]:''}" placeholder="留空保留已有计划"></label>
  <p class="note">${jobs.length?'将选中的 '+jobs.length+' 项任务在本机分组。':'可在任务列表或结果表中勾选任务并归入项目。'}计划为 0 时按实际任务数统计。</p>`,cancel+'<button class="btn primary" id="saveProject">保存</button>');
  $('#saveProject').onclick=async()=>{
   try{
    const name=$('#projectName').value.trim();
    await api('project',{name,goal:$('#goal').value,members:JSON.stringify(jobs.map(j=>[j.user,j.id]))});
    const moved=new Set(jobs.map(keyFor));for(const j of all())if(moved.has(keyFor(j)))j.project=name;
    modal.close();picked.clear();archiveMarked.clear();unfiled=false;folders.reset('archive');archiveProject=name;archiveFilter=archiveText='';archiveSearch.reset();go('archive')
   }catch(e){fail(modal,e)}
  }
 }catch(e){toast(e.message)}
}
function csvFile(rows){
 const cols=['项目','账号','作业 ID','任务名称','原作业名','状态','最后观察时间','核数','运行时长','计算程序','能量类型','电子能 Eh','零点校正 Eh','电子能含零点校正 Eh','焓 Eh','Gibbs 自由能 Eh','虚频数','虚频 cm-1','诊断','工作目录','日志','末段解析'];
 const lines=rows.map(j=>{
   const r=j.report||{};
   const modes=r.hasFreq&&Array.isArray(r.imaginary)&&r.imaginary.every(Number.isFinite)?r.imaginary:null;
   return [j.project,j.user,j.id,folders.taskName(j),j.name,jobStatus[j.flag]||labels[j.state],fmtDate(j.seen),j.cores,j.elapsed,r.program,r.energyKind,r.energy,r.zpe,r.zpeTotal,r.enthalpy,r.gibbs,modes?modes.length:'',modes,r.diagnosis,j.workdir,r.path,r.clipped?'是':'否']
 });
 const cell=x=>{
   if(Array.isArray(x)&&x.every(Number.isFinite))return '"'+x.join(' ')+'"';
   let v=String(x??'');if(typeof x==='string'&&/^\s*[+=@-]/.test(v))v="'"+v;
   return '"'+v.replaceAll('"','""')+'"'
 };
 const spool=new Blob(['\uFEFF'+[cols,...lines].map(row=>row.map(cell).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8;'});
 const now=new Date(),day=[now.getFullYear(),now.getMonth()+1,now.getDate()].map(n=>String(n).padStart(2,'0')).join('-');
 const link=document.createElement('a');link.href=URL.createObjectURL(spool);link.download='ChemQueue-'+day+'.csv';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),5000)
}
let archiveRequest=0;
async function archive(update=false){
 const ticket=++archiveRequest,watch=folders.revision();
 const pane=$('#archive');
 const keepFilters=update&&$('#archiveTable');
 if(!keepFilters)pane.innerHTML=empty('正在加载本地记录…','Layers');
 try{
  const data=await api('archive');
  if(ticket!==archiveRequest||watch!==folders.revision())return;
  const rows=data.rows.filter(folders.monitored);
  // A recycled PBS ID must never inherit a selection for another run.
  reconcilePicks(archiveRows,rows,archiveMarked);
  goals=data.goals;archiveRows=rows;
  namedProjects=new Set(data.named??Object.keys(goals));
  if(!namedProjects.has(archiveProject))archiveProject='';
  if(keepFilters?.isConnected&&!!$('#archiveFilter option[value=restored]')===rows.some(j=>j.restoredHistory))return drawArchive();
  pane.innerHTML=`<div class="title"><h1>项目与结果</h1><span class="stamp">本机归档 · 从首次采集起</span><div class="right"><button class="btn" id="newProject">${icon('FolderPlus')}新建项目</button><button class="btn primary" id="exportResults">${icon('Download')}导出 CSV</button></div></div>
  <div class="projectWrap"><aside class="panel" id="projects"></aside><div class="panel project-body">
    <div id="projectSummary"></div><div class="archiveTools row">
    <label class="search">${icon('Search')}<input id="archiveText" type="search" maxlength="240" aria-label="搜索历史作业" placeholder="搜索任务、编号、方法或诊断" value="${esc(archiveText)}"></label>
    ${archiveSearch.account()}
    <label class="filter btn"><select id="archiveFilter"><option value="">全部记录</option><option value="starred">星标任务</option><option value="live">最近在队列</option><option value="gone">已离队</option><option value="normal">正常结束</option><option value="error">异常终止</option><option value="unknown">待核实</option><option value="ts">一个虚频</option></select>${icon('ChevronDown')}</label>
    <button class="btn small" id="arToggle" aria-controls="arFields">${icon('SlidersHorizontal')}<span>高级搜索</span></button>
    </div>
    <div class="archive-group row">
    ${folders.controls('archive')}
    <span id="analysisScope" class="muted"></span>
    <button class="btn small right" id="archiveMove" disabled>归入项目</button></div>
    <div id="fdArchive" class="fd-active" hidden></div>
    ${archiveSearch.panel()}
    <div class="archive-actions row">
     <button id="matrixFromArchive" class="btn small">${icon('LayoutDashboard')}完成矩阵</button>
     <button id="compareJobs" class="btn small">${icon('ChartNoAxesCombined')}结果对比</button>
     <button id="energyFromArchive" class="btn small">${icon('Activity')}反应路径与能垒</button>
     <button id="conformFromArchive" class="btn small">${icon('Layers')}构象叠合与去重</button>
    <button id="pathFromArchive" class="btn small">${icon('Workflow')}过渡态验证</button>
    <button id="reviewHub" class="btn small">${icon('ShieldCheck')}校验复核包</button>
     <button id="qualityJobs" class="btn small">${icon('ShieldCheck')}结果质检</button>
     <button id="rescueLocal" class="btn small">${icon('Activity')}异常助手</button>
     <button id="packJobs" class="btn small primary">${icon('FolderCheck')}项目归档</button>
    </div>
    <div id="archiveTable" class="scroll"></div><p class="note">完成率仅统计日志确认正常结束的任务。虚频数供初筛，过渡态还需检查振动方向。能量单位为 Eh。打开分析可读取更长的日志并更新摘要。</p></div></div>`;
  $('#archiveFilter').value=archiveFilter;
  $('#archiveFilter').onchange=e=>{archiveFilter=e.target.value;drawArchive()};
  $('#archiveText').oninput=e=>{archiveText=e.target.value;drawArchive()};
  archiveSearch.bind();
  $('#newProject').onclick=()=>assign();
  drawArchive()
 }catch(e){if(ticket===archiveRequest&&watch===folders.revision()){
  if(keepFilters)toast(e.message);else pane.innerHTML=empty(e.message)
 }}
}
// Only explicitly linked retries count as one target in a project's progress.
// Each submission remains independently selectable and exportable.
function projectOutcomes(group){
 const key=j=>JSON.stringify([j.user,j.id,j.runKey||'']);
 const index=new Map(group.map(j=>[key(j),j])),outcomes=new Map();
 const priority=j=>j.flag==='normal'?4:j.active?3:j.flag==='unknown'?2:1;
 for(const job of group){
  let root=job;
  const seen=new Set();
  while(root.retryOf&&index.has(key(root.retryOf))&&!seen.has(root)){
   seen.add(root);root=index.get(key(root.retryOf));
  }
  const id=key(root),other=outcomes.get(id);
  if(!other||priority(job)>priority(other))outcomes.set(id,job);
 }
 return [...outcomes.values()]
}
function drawArchive(){
 const loose=archiveRows.filter(j=>!namedProjects.has(j.project));
 const group=unfiled?loose:archiveProject?archiveRows.filter(j=>j.project===archiveProject):archiveRows;
 const search=archiveSearch.query(archiveText,archiveFilter);
 const visible=folders.filter('archive',group.filter(j=>!archiveFilter||(archiveFilter==='starred'?j.starred:archiveFilter==='live'?j.active:archiveFilter==='gone'?!j.active&&!(j.restoredHistory&&j.flag==='unknown'):archiveFilter==='restored'?j.restoredHistory:archiveFilter==='ts'?j.report?.imaginary?.length===1:archiveFilter===j.flag))
 .filter(search.match));
 search.summary(visible.length,group.length);
 const visibleKeys=new Set(visible.map(keyFor));
 for(const key of archiveMarked)if(!visibleKeys.has(key))archiveMarked.delete(key);
 $('#archiveMove').onclick=()=>assign(archiveMarked.size?visible.filter(j=>archiveMarked.has(keyFor(j))):folders.has('archive')?visible:[]);
 const selection=()=>archiveMarked.size?visible.filter(j=>archiveMarked.has(keyFor(j))):visible;
 $('#matrixFromArchive').onclick=()=>window.openMatrix(archiveProject,archiveMarked.size?selection():[]);
 $('#compareJobs').onclick=()=>window.openComparison(selection());
 $('#energyFromArchive').onclick=()=>window.openEnergy(selection());
 $('#conformFromArchive').onclick=()=>window.openConform({jobs:archiveMarked.size?selection():[]});
 $('#qualityJobs').onclick=()=>window.openQuality(selection());
 $('#pathFromArchive').onclick=()=>window.openTransition({jobs:selection()});
 $('#reviewHub').onclick=()=>window.openReview();
 $('#packJobs').onclick=()=>window.openPackJobs(selection(),archiveProject);
 $('#rescueLocal').onclick=()=>{
  const picked=selection();
  if(picked.length===1)return openRescue(picked[0]);
  const failed=picked.filter(j=>j.flag==='error');
  if(!failed.length)return openRescue();
  show(modal,'选择异常作业',`<div class="row"><span class="muted">${failed.length} 项异常终止</span>
   <button class="link right" id="rescueFromFile">${icon('Upload')}使用本地文件</button></div>
   <div class="failure-list">${failed.map((j,i)=>`<button data-diagnose="${i}">${tag(j.user)}
    <span><b>${esc(folders.taskName(j))}</b><small>${esc(j.id)} · ${esc(j.report?.diagnosis||'待排查')}</small></span>${icon('ChevronRight')}</button>`).join('')}</div>`,
   '<button class="btn" data-close>关闭</button>','wide');
  $('#rescueFromFile').onclick=()=>openRescue();
  for(const btn of modal.querySelectorAll('[data-diagnose]'))btn.onclick=()=>openRescue(failed[Number(btn.dataset.diagnose)]);
 };
 const targets=projectOutcomes(group);
 const good=targets.filter(j=>j.flag==='normal').length,bad=targets.filter(j=>j.flag==='error').length;
 const size=Math.max(targets.length,archiveProject?goals[archiveProject]:0),pct=size?Math.round(good/size*100):0;
 const counts=Object.create(null);for(const j of archiveRows)counts[j.project]=(counts[j.project]||0)+1;
 const projectButton=(name,label,count,kind,active,extra='')=>`<button data-project="${esc(name)}" ${extra} title="${esc(label)}" class="${active?'selected':''}">${icon(kind)}<span>${esc(label)}</span><small>${count}</small></button>`;
  $('#projects').innerHTML=projectButton('','全部项目',archiveRows.length,'Layers',!unfiled&&!archiveProject)
   +projectButton('','未归类',loose.length,'Folder',unfiled,'data-unfiled')
   +'<div class="my-heading">我的项目</div>'
   +([...namedProjects].map(name=>projectButton(name,name,counts[name]||0,'Folder',name===archiveProject)).join('')||
     '<div class="my-tip">新建项目，或按文件夹筛选后将任务归入项目。</div>');
  $('#projects').querySelectorAll('button').forEach(b=>b.onclick=()=>{folders.reset('archive');unfiled=b.hasAttribute('data-unfiled');archiveProject=b.dataset.project;archiveMarked.clear();drawArchive()});
  $('#projectSummary').innerHTML=`<div class="row"><h2>${esc(unfiled?'未归类':archiveProject||'全部项目')}</h2>${archiveProject?'<button class="link" id="editGoal">调整计划</button>':''}<strong class="right">${pct}%</strong></div>
 <div class="track"><span style="width:${pct}%"></span></div><div class="row muted"><span>正常结束 ${good} / ${size}</span><span>异常 ${bad}</span><span>待核实 ${targets.filter(j=>j.flag==='unknown').length}</span><span class="right">${targets.length<group.length?'已合并 '+(group.length-targets.length)+' 次重算 · ':''}显示 ${visible.length} 项</span></div>`;
 if($('#editGoal'))$('#editGoal').onclick=()=>assign([],archiveProject);
 $('#exportResults').onclick=()=>csvFile(visible);
 $('#archiveTable').innerHTML=visible.length?`<table><thead><tr><th><input type="checkbox" id="archiveAll" title="全选筛选结果"></th><th>任务 / 账号</th><th>状态</th><th>电子能</th><th>Gibbs 自由能</th><th>虚频数</th><th>最后记录</th><th>分析</th></tr></thead>
 <tbody>${visible.map((j,k)=>{
 const r=j.report||{};
 const recheck=servers[j.user]?.online&&canRediscoverLog(j);
 const resultAction=pbsOutputLabel(r.path)||recheck
   ?`<button class="link" data-arc-info="${k}">${recheck?'核对日志':'PBS 输出'}</button>`
   :r.path?`<button class="link" data-analysis="${k}">打开</button>`:`<button class="link" data-where="${k}">目录</button>`;
 return `<tr><td><input type="checkbox" data-arc="${k}" ${archiveMarked.has(keyFor(j))?'checked':''}></td><td><div class="job-title">${starButton(j,'archive')}<b class="jobname" title="${esc(folders.taskHint(j))}">${esc(folders.taskName(j))}</b></div>${folders.label(j)}<small>${esc(j.user)} · ${esc(j.id)}</small>${j.retryOf||j.autoLog?.saved||j.autoLog?.error?`<button class="link" data-arc-info="${k}">${[j.retryOf?'重算来源':'',j.autoLog?.saved?'日志已下载':j.autoLog?.error?'日志下载提示':''].filter(Boolean).join(' · ')}</button>`:''}${search.evidence(j)}</td>
 <td title="${esc(r.diagnosis)}">${displayFlag(j)}</td><td class="mono" title="${esc(r.energyKind)}">${num(r.energy)}</td><td class="mono">${num(r.gibbs)}</td>
 <td title="${esc(r.imaginary?.join(', '))}">${r.hasFreq?r.imaginary.length:'—'}</td><td class="muted">${fmtDate(j.seen)}</td><td>${j.flag==='error'?`<button class="link rescue-link" data-rescue="${k}">排查</button>`:''}${resultAction}</td></tr>`}).join('')}</tbody></table>`:empty('暂无匹配的任务。');
 const checked=()=>{
  $('#analysisScope').textContent=archiveMarked.size?'已选 '+archiveMarked.size+' 项':'当前筛选 · '+visible.length+' 项';
  $('#compareJobs').disabled=!visible.length;
  $('#qualityJobs').disabled=!visible.length;
  const b=$('#archiveMove');const folderGroup=!archiveMarked.size&&folders.has('archive')&&visible.length;
  b.disabled=!archiveMarked.size&&!folderGroup;b.textContent=folderGroup?'归入项目 ('+visible.length+')':'归入项目'+(archiveMarked.size?' ('+archiveMarked.size+')':'');
  b.title=folderGroup?'将此目录中符合当前筛选条件的任务归入项目':'勾选任务，或先按文件夹筛选';
  if($('#archiveAll')){
    $('#archiveAll').checked=visible.every(j=>archiveMarked.has(keyFor(j)));
    $('#archiveAll').indeterminate=archiveMarked.size>0&&archiveMarked.size<visible.length;
  }
  window.bindArchiveTidy?.(visible.filter(j=>archiveMarked.has(keyFor(j))),archiveProject,group);
 };
 checked();
 for(const b of $('#archiveTable').querySelectorAll('[data-arc-info]'))b.onclick=()=>recordedJob(visible[Number(b.dataset.arcInfo)]);
 if($('#archiveAll'))$('#archiveAll').onchange=e=>{for(const j of visible)e.target.checked?archiveMarked.add(keyFor(j)):archiveMarked.delete(keyFor(j));drawArchive()};
 $('#archiveTable').querySelectorAll('[data-arc]').forEach(b=>b.onchange=()=>{const k=keyFor(visible[Number(b.dataset.arc)]);b.checked?archiveMarked.add(k):archiveMarked.delete(k);checked()});
 $('#archiveTable').querySelectorAll('[data-analysis]').forEach(b=>b.onclick=()=>{const j=visible[Number(b.dataset.analysis)];if(!servers[j.user]?.online)return accountSettings(j.user);window.chemView(j.user,j.report.path,j);modal.addEventListener('close',()=>{if(view==='archive')archive()},{once:true})});
 $('#archiveTable').querySelectorAll('[data-where]').forEach(b=>b.onclick=()=>{const j=visible[Number(b.dataset.where)];go('files',j.user,jobDir(j))});
 for(const b of $('#archiveTable').querySelectorAll('[data-rescue]'))b.onclick=()=>openRescue(visible[Number(b.dataset.rescue)]);
}
function prettySize(x){return x>=2**40?(x/2**40).toFixed(2)+' TiB':(x/2**30).toFixed(1)+' GiB'}
const chartMetrics=new Map();
let trendRevision=0;
async function trends(){
 const revision=++trendRevision;
 const host=$('#trends');
 host.innerHTML=`<div class="title"><h1>资源趋势</h1><div class="right"><button class="btn" id="usageFromTrends">${icon('Chip')}资源复盘</button><button class="btn" id="timingFromTrends">${icon('ChartSpline')}${queueUsers().length>1?'历史耗时对比':'历史耗时'}</button><button class="btn" id="refreshCharts">${icon('RefreshCw')}刷新</button><label class="filter btn"><select id="days"><option value="1">过去 24 小时</option><option value="7">过去 7 天</option></select>${icon('ChevronDown')}</label></div></div>
  <div id="charts" class="cards"></div><p class="note">曲线按采集时间绘制，指标未上报或长时间未采集时会断开。空闲核数来自调度器。磁盘显示登录节点的文件系统容量，多个路径可能共用同一磁盘，实际个人配额请以服务器为准。</p>`;
 $('#days').value=String(trendDays);$('#days').onchange=e=>{trendDays=Number(e.target.value);trends()};
 $('#usageFromTrends').onclick=()=>window.openUsage();
 $('#usageFromTrends').hidden=!users.some(hasQueue);
 $('#timingFromTrends').hidden=!users.some(hasQueue);
 $('#timingFromTrends').onclick=()=>window.openTiming();
 $('#refreshCharts').onclick=async e=>{e.currentTarget.disabled=true;await reload();trends()};
 try{
 const rows=await api('trends',{days:String(trendDays)});
 if(view!=='trends'||revision!==trendRevision)return;
 $('#charts').innerHTML=users.map((u,k)=>{
  const list=rows.filter(p=>p.u===u),s=servers[u],last=list.at(-1);
  const disks=(s.online?s.disks||[]:[]).map(d=>`<div class="disk"><div class="row">${icon('HardDrive')}<span class="mono">${esc(d.path)}</span><span class="right muted">剩余 ${prettySize(d.free)} / ${prettySize(d.total)}</span></div><div class="track"><span style="width:${d.total?Math.round(d.free/d.total*100):0}%;background:${d.free<d.total*.1?'#e69943':'#17ad8a'}"></span></div></div>`).join('');
  return `<div class="card chartcard ${k%2?'alt':''}"><div class="row"><div class="server">${icon('Server')}</div><h2>${esc(u)}</h2>${badge(s.online?'running':'other',s.online?'已连接':s.busy?'连接中':'离线')}<span class="right muted">${last?fmtDate(last.t):''}</span></div>
  <div class="row chartTools"><label class="filter btn"><select id="metric${k}"><option value="free">集群空闲核数</option><option value="jobs">我的任务数</option><option value="used">我的内存占用 GiB</option></select>${icon('ChevronDown')}</label><b class="right" id="chartLabel${k}"></b></div>
  <div id="plot${k}" class="plot"></div><h3>磁盘可用空间</h3>${disks||'<p class="note">连接后显示文件系统容量</p>'}</div>`
 }).join('');
 users.forEach((u,k)=>{
  const list=rows.filter(p=>p.u===u);
  const select=$('#metric'+k);
  if(!hasQueue(u)){$('#plot'+k).hidden=true;select.closest('.chartTools').hidden=true;return}
  select.value=chartMetrics.get(u)||'free';
  const render=()=>{chartMetrics.set(u,select.value);chart(list,select.value,k)};
  select.onchange=render;render()
 })
 }catch(e){if(view==='trends'&&revision===trendRevision)host.innerHTML=empty(e.message)}
}
function chart(list,field,k){
 const el=$('#plot'+k),label=$('#chartLabel'+k),latest=list.at(-1);
 const gap=demo?4000:600,segments=[];
 let high=0,prev=null;
 label.textContent='';el.onpointermove=el.onpointerleave=null;
 // Keep gaps in the measurements, including a single missing minute.
 for(const p of list){
  if(!Number.isFinite(p[field])){prev=null;continue}
  if(!prev||p.t-prev.t>gap)segments.push([]);
  segments.at(-1).push(p);prev=p;
  high=Math.max(high,p[field],field==='free'?(p.capacity||0):0);
 }
 if(!segments.length){
  if(latest)label.textContent=fmtDate(latest.t)+' · 未上报';
  el.innerHTML=empty('此时间范围内暂无该指标的数据。','ChartSpline');return
 }
 const to=Math.floor(Date.now()/1000),duration=trendDays*86400,from=to-duration;
 const step=Math.max(field==='used'?0.01:1,high/4),scale=10**Math.floor(Math.log10(step));
 const tick=scale*([1,1.5,2,2.5,3,4,5,6,8,10].find(n=>n*scale>=step)??10);
 const max=4*(field==='used'?tick:Math.ceil(tick));
 const x=t=>42+456*(t-from)/duration,y=v=>184-166*v/max,c=k?'var(--lilac)':'var(--blue)';
 const traces=[],areas=[],dots=[];
 for(const run of segments){
  const first=x(run[0].t).toFixed(2);
  if(run.length===1){
   dots.push(`<circle cx="${first}" cy="${y(run[0][field]).toFixed(2)}" r="2.6" fill="${c}"/>`);continue
  }
  const trace=run.map((p,i)=>(i?'L':'M')+x(p.t).toFixed(2)+','+y(p[field]).toFixed(2)).join(' ');
  traces.push(trace);areas.push(trace+' V184 H'+first+' Z');
 }
 const ticks=[0,1,2,3,4].map(i=>{
   const line=184-i*41.5;
   return `<path d="M42 ${line} H500" stroke="var(--rule)"/><text x="35" y="${line+4}" text-anchor="end">${+(max*i/4).toFixed(3)}</text>`
 }).join('');
 const dates=[0,1,2,3,4].map(i=>{
   const t=new Date((from+duration*i/4)*1000);
   return `<text x="${42+114*i}" y="207" text-anchor="middle">${trendDays===1?timeString(t).slice(0,5):(t.getMonth()+1)+'/'+t.getDate()}</text>`
 }).join('');
 const metric={free:'集群空闲核数',jobs:'我的任务数',used:'我的内存占用 GiB'}[field];
 el.innerHTML=`<svg viewBox="0 0 530 220" fill="currentColor" font-size="11" role="img" aria-label="${metric}趋势">
  <defs><linearGradient id="chartFill${k}" x1="0" y1="18" x2="0" y2="184" gradientUnits="userSpaceOnUse"><stop stop-color="${c}" stop-opacity=".19"/><stop offset="1" stop-color="${c}" stop-opacity=".025"/></linearGradient></defs>
  ${ticks}${dates}<path d="${areas.join(' ')}" fill="url(#chartFill${k})"/>
  <path class="trace" d="${traces.join(' ')}" stroke="${c}" fill="none" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
  <g class="samples">${dots.join('')}</g>
  <line y1="18" y2="184" stroke="${c}" stroke-dasharray="3 3" opacity=".5"/><circle class="marker" r="4" fill="${c}" stroke="var(--bg)" stroke-width="1.5"/></svg>`;
 const line=el.querySelector('line'),dot=el.querySelector('.marker');
 function marker(p){
  ['x1','x2'].forEach(a=>line.setAttribute(a,x(p.t)));
  const known=Number.isFinite(p[field]);
  dot.setAttribute('visibility',known?'visible':'hidden');
  if(known){dot.setAttribute('cx',x(p.t));dot.setAttribute('cy',y(p[field]))}
  const value=known?p[field]+(field==='free'&&p.capacity!=null?' / '+p.capacity:''):p.gap?'无采集记录':'未上报';
  label.textContent=fmtDate(p.t)+' · '+value
 }
 marker(latest);
 el.onpointermove=e=>{
  const rect=el.getBoundingClientRect();
  if(!rect.width)return;
  const at=from+Math.max(0,Math.min(1,((e.clientX-rect.left)/rect.width*530-42)/456))*duration;
  let lo=0,hi=list.length-1;
  while(lo<hi){const mid=(lo+hi)>>1;if(list[mid].t<at)lo=mid+1;else hi=mid}
  const p=lo&&at-list[lo-1].t<list[lo].t-at?list[lo-1]:list[lo];
  const tolerance=Math.max(gap/2,3*duration*530/(456*rect.width));
  marker(Math.abs(p.t-at)>tolerance?{t:at,gap:true}:p)
 };
 el.onpointerleave=()=>marker(latest);
}
