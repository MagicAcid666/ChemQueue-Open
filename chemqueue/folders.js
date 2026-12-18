// Queue and project filters narrow the current view. Monitoring rules are
// separate, per account and applied by the service even when the page is closed.
const folders=(()=>{
 'use strict';
 const filters={queue:null,archive:null};
 // Keep both lists. Only the selected list on this account is effective.
 let rules={},includes={},modes={},version=0;
 const modeNames={include:'只监控指定文件夹',exclude:'屏蔽指定文件夹'};
 const only=user=>modes[user]==='include';
 const pathsFor=user=>(only(user)?includes:rules)[user]||[];
 const has=view=>!!filters[view];
 const account=view=>filters[view]?.user||'';
 const reset=view=>{filters[view]=null};
 const revision=()=>version;
 const inTree=(dir,parent)=>dir===parent||(!!parent&&dir.startsWith(parent==='/'?'/':parent+'/'));
 const ignored=(user,path)=>{
  const match=!!path&&pathsFor(user).some(parent=>inTree(path,parent));
  return only(user)?!match:match;
 };
 // Keep job location fallback and PBS host prefixes in sync with pbs.py.
 // For manually entered rules reject .. instead of silently changing scope.
 function canonical(path,pbs=false){
  if(typeof path!=='string')return '';
  if(pbs)path=path.replace(/^[^/:\s]+:(?=\/)/,'');
  if(!path.startsWith('/')||/[\x00-\x1f\x7f]/.test(path))return '';
  const parts=[];
  for(const part of path.split('/')){
   if(part==='..'){if(!pbs)return '';parts.pop()}
   else if(part&&part!=='.')parts.push(part);
  }
  return '/'+parts.join('/');
 }
 function locationOf(j){
  const root=canonical(j.workdir,true);
  if(root)return root;
  for(const file of [j.stdout,j.batchLog,j.path,j.report?.path]){
   const path=canonical(file,true);
   if(path)return path.slice(0,path.lastIndexOf('/'))||'/';
  }
  return '';
 }
 // Presentation only. Scheduler names and paths still identify the original job.
 const taskName=j=>locationOf(j).split('/').pop()||j.name||j.id||'未命名';
 const taskHint=j=>[locationOf(j),'原作业名 · '+(j.name||'—'),j.id].filter(Boolean).join('\n');
 const monitored=j=>!ignored(j.user,locationOf(j));
 const suggestRule=(user,path)=>path?.indexOf('/',1)>0&&!path.endsWith('/'+user);
 const countRules=user=>user?pathsFor(user).length:users.reduce((sum,u)=>sum+pathsFor(u).length,0);
 function hint(){
  if(!countRules())return '按账号选择只监控或屏蔽指定文件夹，包含子目录。';
  return users.map(u=>u+' '+(countRules(u)?(only(u)?'只监控 ':'屏蔽 ')+countRules(u)+' 个目录':'全部监控')).join(' · ');
 }
 function summary(u){
  const n=countRules(u);
  return n?`<span title="此账号${only(u)?'只监控':'已屏蔽'} ${n} 个目录及其子目录。调度器空闲情况仍按所有任务计算。">${only(u)?'指定目录':'监控中'}</span>`:'<span>总任务</span>';
 }
 function controls(area){
  return `<button class="btn small fd-filter" data-folders="${area}" title="按工作目录筛选，或管理文件夹监控">${icon('FolderTree')}文件夹</button>`;
 }
 function init(p){
  rules=p.monitorFolders||{};includes=p.monitorIncludes||{};
  modes=p.monitorModes||{};version=p.monitorRevision||0;
  $('#deps').insertAdjacentHTML('beforebegin',controls('queue'));
  $('#filterInfo').insertAdjacentHTML('beforebegin','<div class="fd-active" id="fdQueue" hidden></div>');
  $('#clearFilters').addEventListener('click',()=>reset('queue'),true);
 }
 function label(j){
  const path=locationOf(j);
  if(!path)return '<span class="fd-unknown">目录未识别</span>';
  const parent=path.slice(0,path.lastIndexOf('/'))||'/';
  const sub=[parent,j.name&&j.name!==taskName(j)?j.name:''].filter(Boolean).join(' · ');
  return `<button class="fd-path" data-folder-key="${esc(keyFor(j))}" title="仅查看 ${esc(j.user)} · ${esc(path)}" aria-label="筛选目录 ${esc(j.user)} · ${esc(path)}">${icon('Folder')}<span><bdi dir="ltr">${esc(sub)}</bdi></span></button>`;
 }
 function select(area,item){
  filters[area]=item;
  if(area==='queue'){page=1;renderTable();if(view==='home')revealQueue()}
  else{drawArchive();$('#archiveTable').scrollTop=0}
 }
 function fromRow(button,key){
  const queue=!!button.closest('#body');
  const j=(queue?current:archiveRows).find(row=>keyFor(row)===key);
  if(j)select(queue?'queue':'archive',{user:j.user,path:locationOf(j),tree:false});
 }
 function filter(area,jobs){
  const selected=filters[area],queue=area==='queue';
  const bar=queue?$('#fdQueue'):$('#fdArchive'),btn=$('[data-folders="'+area+'"]');
  btn.setAttribute('aria-pressed',String(!!selected));
  btn.onclick=()=>chooser(area,jobs);
  bar.hidden=!selected;
  if(!selected){bar.replaceChildren();return jobs}
  const {user,path,tree}=selected;
  const hits=jobs.filter(j=>j.user===user&&(tree?inTree(locationOf(j),path):locationOf(j)===path));
  if(queue){
   const info=$('#filterInfo span');
   info.textContent=info.textContent.replace(/\d+ \/ \d+ 项$/,hits.length+' / '+(scope?servers[scope].jobs.length:all().length)+' 项');
  }
  const suggest=suggestRule(user,path),covered=only(user)&&!ignored(user,path);
  bar.innerHTML=`${tag(user)}<bdi>${esc(path||'目录未识别')}</bdi><b>${hits.length} 项</b>
    ${path?`<label><input type="checkbox" ${tree?'checked':''}>含子目录</label><button class="link" data-fd-open>打开目录</button>
     ${suggest&&!covered?'<button class="link" data-fd-include title="加入只监控列表，预览后确认">只监控指定文件夹…</button>':'<button class="link" data-fd-manage>文件夹监控</button>'}
     ${suggest&&!only(user)?'<button class="link" data-fd-mute>屏蔽此文件夹</button>':''}`:''}
    <button class="icon" data-fd-clear title="清除文件夹筛选" aria-label="清除文件夹筛选">${icon('X')}</button>`;
  bar.querySelector('[data-fd-clear]').onclick=()=>select(area,null);
  if(path){
   bar.querySelector('input').onchange=e=>select(area,{user,path,tree:e.target.checked});
   bar.querySelector('[data-fd-open]').onclick=()=>go('files',user,path);
   bar.querySelector('[data-fd-include]')?.addEventListener('click',()=>manage(user,path,'include'));
   bar.querySelector('[data-fd-mute]')?.addEventListener('click',()=>manage(user,path,'exclude'));
   bar.querySelector('[data-fd-manage]')?.addEventListener('click',()=>manage(user));
  }
  return hits;
 }
 // Offer intermediate project folders, including those without direct jobs.
 // Never infer an account home or a top-level directory as a recommendation.
 function groups(items,ancestors){
  const byUser=new Map();
  for(const {user,path,total} of items){
   if(!byUser.has(user))byUser.set(user,new Map());
   const rows=byUser.get(user);
   const row=rows.get(path)||{user,path,count:0,own:0};
   row.count+=total;row.own+=total;
   rows.set(path,row);
  }
  if(ancestors)for(const [user,rows] of byUser){
   for(const {path,own} of [...rows.values()]){
    if(!path||path==='/')continue;
    let suggest=true,parent=path.slice(0,path.lastIndexOf('/'));
    while(parent){
     if(!suggestRule(user,parent))suggest=false;
     if(suggest&&!rows.has(parent))rows.set(parent,{user,path:parent,count:0,own:0});
     if(rows.has(parent))rows.get(parent).count+=own;
     parent=parent.slice(0,parent.lastIndexOf('/'));
    }
    if(rows.has('/'))rows.get('/').count+=own;
   }
  }
  const collator=new Intl.Collator('zh-CN',{numeric:true});
  return [...byUser.values()].flatMap(rows=>[...rows.values()]).sort((a,b)=>
   users.indexOf(a.user)-users.indexOf(b.user)||b.count-a.count||collator.compare(a.path,b.path));
 }
 function picker(root,items,{tree,choose,fixed=false,already=[]}){
  root.innerHTML=`<div class="fd-row">
    <input type="search" class="field" aria-label="搜索完整目录" placeholder="搜索完整目录或账号" autocomplete="off">
    <label><input type="checkbox" ${tree?'checked':''}>含子目录</label></div>
    <div class="fd-totals muted"></div><div class="fd-list"></div>`;
  const q=root.querySelector('input[type=search]'),desc=root.querySelector('input[type=checkbox]'),list=root.querySelector('.fd-list');
  if(fixed)desc.parentElement.hidden=true;
  let paths;
  function find(){
   const word=q.value.trim().toLowerCase();
   const matches=paths.filter(({user,path})=>(user+' '+(path||'目录未识别')).toLowerCase().includes(word));
   const current=matches.slice(0,250);
   root.querySelector('.fd-totals').textContent=matches.length+' 个目录'+(matches.length>250?' · 仅显示前 250 项，请缩小搜索范围':'')+(desc.checked?' · 按包含下级的总数显示':' · 只统计当前目录');
   list.innerHTML=current.map(({user,path,count,own},i)=>`<button data-path-at="${i}">${tag(user)}
    <bdi>${esc(path||'目录未识别')}</bdi><small>${count} 项${count>own?' · 含下级':''}</small>${icon('ChevronRight')}</button>`).join('')||'<div class="note">没有匹配的目录。</div>';
   list.scrollTop=0;
   list.onclick=e=>{
    const row=e.target.closest('[data-path-at]');
    if(row){const {user,path}=current[+row.dataset.pathAt];choose({user,path,tree:desc.checked&&!!path})}
   };
  }
  desc.onchange=()=>{
   // Aggregate first. A parent stays selectable even if all its observed
   // jobs are under children that are already on the list.
   paths=groups(items,desc.checked).filter(({path})=>!already.some(d=>inTree(path,d)));
   find();
  };
  q.oninput=find;desc.onchange();
 }
 function chooser(area,jobs){
  const settingsUser=filters[area]?.user||(area==='queue'?scope:$('#arUser').value);
  show(modal,'按工作目录筛选',`<p class="note">按账号和完整路径区分同名目录。选择一行可筛选当前结果。勾选「含子目录」后可以选择上级目录。</p><div id="fdPicker"></div>`,
   `<button class="btn" id="fdPolicy">${icon('FolderTree')}文件夹监控${countRules()?' · '+countRules():''}</button>
    ${has(area)?'<button class="btn" id="fdReset">清除目录</button>':''}<button class="btn" data-close>返回</button>`,'fd-box');
  picker($('#fdPicker'),jobs.map(j=>({user:j.user,path:locationOf(j),total:1})),{tree:!!filters[area]?.tree,choose:item=>{modal.close();select(area,item)}});
  if($('#fdReset'))$('#fdReset').onclick=()=>{modal.close();select(area,null)};
  $('#fdPolicy').onclick=()=>manage(settingsUser||users[0]);
 }
 function install(state){
  if(state.revision<=version)return;
  rules=state.rules;includes=state.includes||{};modes=state.modes||{};version=state.revision;
  Object.assign(prefs,{monitorRevision:version,monitorFolders:rules,monitorIncludes:includes,monitorModes:modes});
  if($('#fdRuleHint'))$('#fdRuleHint').textContent=hint();
  for(const f of Object.keys(filters)){
   const x=filters[f];
   if(x&&ignored(x.user,x.path))reset(f);
  }
  for(const s of Object.values(servers))replaceJobs(s,s.jobs.filter(monitored));
  archiveRows=archiveRows.filter(monitored);
  const visible=new Set(archiveRows.map(keyFor));
  for(const id of archiveMarked)if(!visible.has(id))archiveMarked.delete(id);
  renderCards();renderTable();notices(false);
  if(view==='archive')archive();
  else $('#archive').replaceChildren();
  if(view==='trends')trends();
 }
 async function acceptSnapshot(snap){
  if(snap.monitorRevision==null)return !version;
  if(snap.monitorRevision>version)install(await api('folderRules'));
  return snap.monitorRevision===version;
 }

 async function manage(user,quick='',quickMode=''){
  if(promptBox.open)return;
  if(!user){
   const current=view==='archive'?filters.archive?.user||$('#arUser')?.value:
    view==='home'?filters.queue?.user:view==='files'?$('#fileUser')?.value:'';
   user=current||selected();
  }
  if(!servers[user])return toast('原服务器配置已移除，无法更改监控范围。');
  const box=promptBox;
  show(box,'文件夹监控','<div id="fdForm"></div>',`<button class="btn" data-close>取消</button><div id="fdAct"></div>`,'fd-box');
  const form=$('#fdForm'),actions=$('#fdAct'),msg=box.querySelector('.error');
  let state,mode,draft,busy=false;
  const savedMode=()=>state.modes?.[user]==='include'?'include':'exclude';
  const savedList=m=>(m==='include'?state.includes:state.rules)?.[user]||[];
  const alive=()=>box.open&&form.isConnected;
  function paint(body,footer){
   msg.textContent='';
   form.innerHTML=body;actions.innerHTML=footer;
   box.querySelector('.dlgbody').scrollTop=0;
  }
  async function request(op,b,then){
   if(busy)return;
   busy=true;
   form.inert=true;actions.inert=true;lockBox(box,true);
   msg.innerHTML=spin()+'正在核对…';
   try{
    const result=await api(op,b);
    msg.textContent='';
    if(alive())then(result);
   }catch(e){
    if(alive()){
     if(op==='folderApply')edit();
     fail(box,e);msg.scrollIntoView({block:'nearest'});
    }
   }finally{
    busy=false;
    if(form.isConnected){form.inert=false;actions.inert=false;lockBox(box,false)}
   }
  }
  // One preview always refers to a single list. Switching tabs retains both
  // local drafts until the user cancels or commits the current mode.
  let drafts;
  const edited=m=>JSON.stringify(drafts[m])!==JSON.stringify(savedList(m));
  const otherMode=()=>mode==='include'?'exclude':'include';
  function initDraft(initial=savedMode()){
   drafts={include:[...savedList('include')],exclude:[...savedList('exclude')]};
   switchMode(initial);
  }
  function switchMode(next){mode=next;draft=drafts[mode];edit()}
  function edit(){
   const include=mode==='include',pending=edited(mode)||mode!==savedMode();
   const dirty=pending||edited(otherMode()),canPreview=pending&&(!include||draft.length);
   const option=(m,text)=>`<label class="fd-option ${mode===m?'is-current':''}">
     <input type="radio" id="${m==='include'?'fdInclude':'fdExclude'}" name="fdMode" value="${m}" ${mode===m?'checked':''}>
     <span><b>${modeNames[m]}</b><small>${text}</small></span></label>`;
   const empty=include?'至少添加 1 个目录。要监控全部作业，请切换到屏蔽模式并清空屏蔽列表。':'列表为空，将监控此账号的全部作业。';
   const rows=draft.map((path,i)=>`<div class="fd-item">${icon(include?'FolderCheck':'FolderX')}<bdi>${esc(path)}</bdi>
    <button class="link" data-drop="${i}" aria-label="移除 ${esc(path)}">移除</button></div>`).join('');
   paint(`<div class="fd-line fd-account"><label for="fdUser">账号</label>
     <select class="field" id="fdUser" ${dirty?'disabled':''}>${users.map(u=>`<option ${u===user?'selected':''}>${esc(u)}</option>`).join('')}</select>
     <span class="muted">${dirty?'保存或重置后可切换账号':'按服务器分别设置'}</span>${dirty?'<button id="fdUndo" class="link">重置</button>':''}</div>
     <div class="fd-modes" role="radiogroup" aria-label="监控模式">
      ${option('include','隐藏列表外及目录不明的作业')}
      ${option('exclude','隐藏列表内的作业，保留目录不明的作业')}
     </div>
     <p class="fd-caption">均含子目录。两份列表分开保存，仅所选模式生效。</p>
     <div class="fd-line fd-input"><label for="fdPath">远程目录</label><button id="fdBrowse" class="link">${icon('FolderOpen')}从已有目录选择</button></div>
     <div class="fd-row"><textarea class="field" id="fdPath" rows="2" placeholder="输入完整路径，每行一个，例如 /work/项目名" autocomplete="off" spellcheck="false"></textarea><button class="btn" id="fdAdd">添加</button></div>
     <div class="fd-line fd-pending"><b>${include?'只监控以下目录':'屏蔽以下目录'} · ${draft.length}</b>
      ${draft.length>1?'<button id="fdClear" class="link">全部移除</button>':''}</div>
     <div class="fd-list fd-paths">${rows||`<p class="note">${empty}</p>`}</div>
     <p class="muted fd-bottom">目录区分大小写。监控范围外的作业暂停通知和星标日志自动下载，已有记录暂时隐藏。服务器作业和文件保留。</p>`,
     `<button class="btn primary" id="fdPreview" ${canPreview?'':'disabled'}>预览影响</button>`);
   const path=$('#fdPath');
   $('#fdUser').onchange=e=>{user=e.target.value;initDraft()};
   for(const radio of form.querySelectorAll('[name=fdMode]'))radio.onchange=()=>{
    switchMode(radio.value);
    $('#'+radio.id).focus({preventScroll:true});
   };
   $('#fdBrowse').onclick=()=>{
    const choices=state.choices.filter(j=>j.user===user&&suggestRule(user,j.path));
    paint(`<p class="note fd-note">选择 ${esc(user)} 的目录，连同子目录加入「${modeNames[mode]}」列表。这里只列出本机记录过的作业目录及其上级，其他目录请返回手动输入。</p><div id="fdKnown"></div>`,
     '<button class="btn" id="fdBack">返回编辑</button>');
    picker($('#fdKnown'),choices,{tree:true,fixed:true,already:draft,choose:item=>add([item.path])});
    $('#fdBack').onclick=edit;
   };
   path.oninput=()=>{
    msg.textContent='';
    const typing=!!path.value;
    $('#fdUser').disabled=typing||dirty;
    $('#fdPreview').disabled=typing||!canPreview;
    for(const b of form.querySelectorAll('[name=fdMode],#fdBrowse,[data-drop],#fdClear'))b.disabled=typing;
   };
   const addInput=()=>add(path.value.split(/\r?\n/).filter(s=>s.trim()!==''));
   path.onkeydown=e=>{if(e.key==='Enter'&&e.ctrlKey&&!e.isComposing){e.preventDefault();addInput()}};
   $('#fdAdd').onclick=addInput;
   for(const button of form.querySelectorAll('[data-drop]'))button.onclick=()=>{draft.splice(+button.dataset.drop,1);edit()};
   if($('#fdClear'))$('#fdClear').onclick=()=>{draft.length=0;edit()};
   if($('#fdUndo'))$('#fdUndo').onclick=()=>initDraft();
   $('#fdPreview').onclick=()=>request('folderPreview',{user,mode,paths:JSON.stringify(draft),revision:String(state.revision)},preview);
  }
  function add(values){
   const paths=values.map(p=>canonical(p));
   function invalid(message){fail(box,message);msg.scrollIntoView({block:'nearest'})}
   if(!paths.length||paths.some(p=>!p||p==='/'))return invalid('每行填写一个以 / 开头的绝对路径，不能包含 .. 或使用根目录。');
   // Validate every line first. Never leave a partially added paste.
   const fresh=[...new Set(paths)].filter(path=>!draft.some(p=>inTree(path,p)));
   if(!fresh.length)return invalid('目录已在列表中，或已由上级目录覆盖。');
   if(fresh.length+draft.length>128)return invalid('每份列表最多添加 128 个目录。');
   draft.push(...fresh);edit();
   form.querySelector('.fd-item:last-child')?.scrollIntoView({block:'nearest'});
  }
  function preview(data){
   if(data.mode!==mode)throw Error('监控模式已变化，请重新预览。');
   const include=mode==='include',original=savedList(mode),other=otherMode();
   const removed=original.filter(path=>!data.paths.includes(path));
   const list=(paths,title,active)=>paths.length?`<div class="fd-line"><b>${title} · ${paths.length}</b></div>
    <div class="fd-list fd-paths">${paths.map(path=>`<div class="fd-item">${icon(active?(include?'FolderCheck':'FolderX'):'Folder')}
     <bdi>${esc(path)}</bdi>${active&&!original.includes(path)?'<small>新增</small>':''}</div>`).join('')}</div>`:'';
   const prior=savedList(other).length;
   const switchInfo=mode!==savedMode()&&prior?`「${modeNames[other]}」的 ${prior} 条规则会保留，暂不生效。`:'';
   const skipped=edited(other)?`仅保存当前列表，另一模式未保存的修改将丢弃。`:'';
   const hidden=include?'列表外及目录不明的作业将隐藏。':data.paths.length?'只隐藏列表内的作业。':'将恢复监控此账号的全部作业。';
   const allHidden=data.keptActive+data.keptHistory===0&&data.active+data.history>0;
   const warning=allHidden?'全部作业':!data.keptActive&&data.active?'全部在队作业':'';
   paint(`<div class="fd-line fd-confirm">${tag(user)}<strong>${modeNames[mode]}</strong><span class="muted">${mode!==savedMode()?'切换模式':'更新列表'}</span></div>
    <table class="fd-metrics">
     <thead><tr><th>保存后</th><th>队列作业</th><th>历史作业</th></tr></thead>
     <tbody><tr class="fd-kept"><th scope="row">保留监控</th><td>${data.keptActive}</td><td>${data.keptHistory}</td></tr>
     <tr class="fd-hidden"><th scope="row">暂时隐藏</th><td>${data.active}</td><td>${data.history}</td></tr></tbody>
    </table>
    <p class="fd-caption">隐藏范围含 ${data.stars} 个星标作业、${data.notices} 条关联通知。${data.unknown?'目录不明的 '+data.unknown+' 个作业'+(include?'将隐藏。':'仍显示。'):''}
     <br>数量按本机已记录的状态估算，保存后刷新队列。</p>
    ${warning?`<p class="warn">保存后，此账号当前的${warning}都将隐藏。请再核对账号与目录。</p>`:''}
    ${list(data.paths,include?'只监控以下目录及子目录':'屏蔽以下目录及子目录',true)+list(removed,'从列表移除',false)}
    <p class="note fd-note">${hidden}${switchInfo}${skipped}已有记录和文件不会删除，调度器空闲资源仍按整台服务器统计。</p>
    ${data.changed?'':'<p class="warn">与当前规则一致，无需修改。</p>'}`,
    `<button class="btn" id="fdBack">返回编辑</button>${data.changed?'<button class="btn primary" id="fdSave">确认保存</button>':''}`);
   $('#fdBack').onclick=edit;
   if($('#fdSave'))$('#fdSave').onclick=()=>request('folderApply',{token:data.token,confirm:'monitor'},result=>{
    box.close();
    if($('#fdPicker')&&modal.open)modal.close();
    install(result);
    // install() immediately hides records outside the new scope. On a
    // wider scope their saved last state can be stale until PBS has been
    // polled. Reconcile the visible results again after that poll finishes.
    reload('manual').then(()=>{
     if(version!==result.revision)return;
     if(view==='archive')archive(true);
     if(view==='trends')trends();
     notices(false);
    });
    toast('已更新 '+user+' 的文件夹监控');
   });
  }
  await request('folderRules',{},result=>{
   state=result;install(state);initDraft(quickMode||savedMode());
   if(quick&&!draft.some(p=>inTree(quick,p)))add([quick]);
  });
 }
 return {taskName,taskHint,init,revision,acceptSnapshot,countRules,summary,monitored,filter,has,account,reset,label,fromRow,controls,manage,hint};
})();

