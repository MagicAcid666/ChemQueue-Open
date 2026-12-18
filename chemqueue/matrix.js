/* Per-project computational plans. */
(()=>{
'use strict';
const stages={opt:'优化',freq:'频率',sp:'单点',ircF:'正向 IRC',ircR:'反向 IRC'};
const status={done:'已完成',queued:'在队',missing:'缺失',failed:'失败',review:'待核实',off:'未计划'};
const target={any:'待定',min:'稳定态',ts:'过渡态'};
const sign={done:'✓',queued:'◷',missing:'○',failed:'×',review:'?',off:'–'};
const stageKeys=Object.keys(stages);
const opt=(v,t,selected=false)=>`<option value="${esc(v)}"${selected?' selected':''}>${esc(t)}</option>`;
const pair=(j)=>[j.user,j.id,j.runKey||''].join('\n');
const noteState=(s)=>`<span class="mx-badge mx-${s}"><b aria-hidden="true">${sign[s]}</b>${status[s]}</span>`;
const descriptor=(job)=>job.user+' / '+job.id+' · '+folders.taskName(job);
const links=(j)=>[j.retryOf?'原作业 '+j.retryOf.user+' / '+j.retryOf.id:'',
 ...(j.retriedBy||[]).map(v=>'重算 '+v.user+' / '+v.id)].filter(Boolean).join('　');
const code=(n,k)=>n+'-'+k;
function csv(data,filtered,filter,lookup){
 const header=['项目','物种','构象','驻点','计算步骤','状态','选用作业','候选与重算','核对说明','数据类型'];
 const rows=[header];
 for(const i of filtered)for(const k of stageKeys){
  const r=data.plan.rows[i],c=data.rows[i].cells[k];
  if(filter?c.state!==filter:c.state==='off')continue;
  const j=lookup.get(c.chosen);
  const records=c.candidates.map(a=>[lookup.has(a.key)?descriptor(lookup.get(a.key)):a.label,status[a.state],a.reason].join(' · ')).join(' | ');
  rows.push([data.project,r.species,r.conf,target[r.target],stages[k],status[c.state],j?descriptor(j):'',records,c.reason,data.example?'教学示例':'本机记录']);
 }
 const quote=s=>{
  const t=String(s??'').replaceAll('"','""');
  return '"'+(/^[\s\uFEFF]*[=@+\-＝＋－＠]/.test(t)?"'":'')+t+'"';
 };
 const text='\uFEFF'+rows.map(row=>row.map(quote).join(',')).join('\r\n')+'\r\n';
 const a=document.createElement('a');
 a.href=URL.createObjectURL(new Blob([text],{type:'text/csv;charset=utf-8'}));
 a.download='ChemQueue-'+(data.example?'示例-':'')+(status[filter]||'项目完成')+'清单.csv';
 a.click();setTimeout(()=>URL.revokeObjectURL(a.href),8000);
 return rows.length-1;
}
window.openMatrix=async function(project='',selected=[]){
 const chosen=new Set(selected.map(pair));
 if(!project&&selected.length)project=selected[0].project;
 let model,lookup,filter='',search='',busy=false,original=project,rows=[];
 show(modal,'项目完成矩阵',`<section id="mxRoot">
  <div class="mx-top"><label>项目<select class="field" id="mxProject"></select></label>
   <button class="btn small" id="mxReload">${icon('RefreshCw')}刷新</button>
   <button class="btn small" id="mxExample">教学示例</button>
   <span class="mx-space"></span>
   <button class="btn small" id="mxSeed">${icon('FolderOpen')}从作业建行</button>
   <button class="btn small primary" id="mxAdd">${icon('Plus')}添加构象</button></div>
  <div id="mxStats"></div>
  <div class="mx-tools"><label class="search">${icon('Search')}<input id="mxFind" type="search" placeholder="物种、构象、作业名或 ID"></label>
   <span id="mxCount"></span><span class="mx-space"></span>
   <button id="mxCSV" class="btn small">${icon('Download')}导出清单</button></div>
  <div id="mxTable"></div><p id="mxNotice" role="status">正在读取本机项目…</p>
  <div class="mx-help">点单元格关联作业、核对进度或选用结果。计划按步骤统计，同一格的重算只计一次。刷新读取本机最近一次队列记录，补读由你发起。矩阵不会提交作业。</div>
 </section>`,'','wide mx-window');
 const root=$('#mxRoot');
 const live=()=>root.isConnected&&modal.open;
 const popup=()=>live()&&promptBox.open&&$('#mxPanel');
 const message=t=>{if(live())$('#mxNotice').textContent=t};
 const reset=()=>{filter=search='';$('#mxFind').value=''};
 function panel(title,html,foot=''){
  show(promptBox,title,'<section id="mxPanel">'+html+'</section>',cancel+foot,'wide mx-detail');
  promptBox.querySelector('.dlgbody').scrollTop=0;
 }
 async function run(work){
  if(busy||!live())return;
  busy=true;root.inert=true;
  const page=$('#mxPanel');
  if(page)page.inert=true;
  const buttons=page?[...promptBox.querySelectorAll('.dlgfoot .primary')]:[];
  for(const b of buttons)b.disabled=true;
  try{await work()}
  catch(e){
   if(live()){
    if(page&&page.isConnected&&popup())fail(promptBox,e);
    else {message(e.message);if(model)$('#mxProject').value=model.project}
   }
  }finally{
   busy=false;root.inert=false;
   if(page)page.inert=false;
   for(const b of buttons)b.disabled=false;
  }
 }
 function display(next,info=''){
  if(!live())return;
  model=next;lookup=new Map(model.jobs.map(j=>[j.key,j]));
  if(!model.example)original=model.project;
  const list=$('#mxProject');
  list.innerHTML=model.example?opt(model.project,'教学示例 · 模拟数据'):
    model.projects.map(p=>opt(p.name,p.name+' · '+p.jobs+' 项作业'+(p.planned?' · '+p.planned+' 步':''),p.name===model.project)).join('');
  list.disabled=!!model.example||!model.project;
  $('#mxExample').textContent=model.example?'退出示例':'教学示例';
  $('#mxReload').disabled=!!model.example;
  $('#mxSeed').hidden=$('#mxAdd').hidden=!!model.example;
  $('#mxAdd').disabled=!model.project;
  $('#mxSeed').disabled=!model.jobs.length;
  const n=model.jobs.filter(j=>chosen.has(pair(j))).length;
  $('#mxSeed').lastChild.textContent=n?'从勾选建行 · '+n:'从作业建行';
  draw();
  message(info||(model.example?'教学示例 · 共 11 步。R 的单点重算成功，TS 缺少反向 IRC，P 的单点仍在队。':
   !model.project?'请先在“项目与结果”中新建项目。':n?'已勾选本项目的 '+n+' 项作业，建行时只使用这些作业。':
   '当前项目有 '+model.jobs.length+' 项作业，计划与结果保存在本机。'));
 }
 async function reload(which,info,clear=false){
  const next=await api('matrixView',{project:which});
  if(!live())return;
  if(clear)reset();
  display(next,info);
 }
 function draw(){
  const counts=model.counts,pct=counts.total?Math.round(100*counts.done/counts.total):0;
  $('#mxStats').innerHTML=`<button class="mx-total" data-mx-filter="" aria-pressed="${!filter}">
    <span class="mx-dial" style="--pct:${pct}%"><strong>${pct}%</strong></span>
    <span>计划完成度<b>${counts.done} <small>/ ${counts.total} 步</small></b></span></button>`+
    ['done','queued','missing','failed','review'].map(s=>`<button data-mx-filter="${s}" class="mx-${s}" aria-pressed="${filter===s}"><span><i></i>${status[s]}</span><b>${counts[s]}</b></button>`).join('');
  for(const b of $('#mxStats').querySelectorAll('button'))b.onclick=()=>{
   filter=filter===b.dataset.mxFilter?'':b.dataset.mxFilter;draw();
  };
  let matching=0;
  rows=[];
  const terms=search.trim().toLowerCase().split(/\s+/);
  const body=model.rows.map(({cells},i)=>{
   const row=model.plan.rows[i];
   const values=Object.values(cells);
   const text=[row.species,row.conf,...values.flatMap(c=>c.candidates.map(c=>lookup.has(c.key)?descriptor(lookup.get(c.key)):c.label))].join(' ').toLowerCase();
   const hits=values.filter(c=>filter?c.state===filter:c.state!=='off').length;
   if(!hits||!terms.every(t=>text.includes(t)))return '';
   matching+=hits;rows.push(i);
   const done=values.filter(x=>x.state==='done').length;
   return `<tr><th scope="row"><div><b>${esc(row.species)}</b><small>${target[row.target]}</small></div><span>构象 ${esc(row.conf)}</span></th>
   ${stageKeys.map(k=>{
     const c=cells[k],count=c.candidates.length,a=c.state;
     return `<td><button data-mx-cell="${code(i,k)}" class="mx-cell mx-${a}${filter&&filter!==a?' mx-dim':''}" title="${esc(c.reason)}" aria-label="${esc(row.species+' '+row.conf+' '+stages[k]+' '+status[a])}">
     <b aria-hidden="true">${sign[a]}</b>${status[a]}${count>1?`<small>${count}</small>`:''}</button></td>`;
    }).join('')}<td><span class="mx-progress">${done} / ${row.stages.length}</span>${model.example?'':`<button class="link" data-mx-edit="${i}">编辑</button>`}</td></tr>`;
  }).join('');
  $('#mxCount').textContent=rows.length+' / '+model.rows.length+' 行 · '+(status[filter]||'全部计划')+' '+matching+' 步';
  $('#mxCSV').disabled=!matching;
  $('#mxCSV').lastChild.textContent=filter?'导出'+status[filter]+'清单':'导出清单';
  const holder=$('#mxTable');
  const scroll=[holder.scrollLeft,holder.scrollTop];
  holder.innerHTML=body?`<table><thead><tr><th>物种 / 构象</th>${Object.values(stages).map(s=>`<th>${s}</th>`).join('')}<th>进度</th></tr></thead><tbody>${body}</tbody></table>`:
   `<div class="mx-empty">${icon('LayoutDashboard')}<b>${model.rows.length?'没有符合条件的计划项':'还没有安排计算步骤'}</b>
    <p>${model.rows.length?'清除筛选可查看全部构象。':model.project?'可以先添加构象，或从已有作业生成草稿。':'请先在项目页新建项目。'}</p>
    ${model.rows.length?'<button class="link" id="mxReset">清除筛选</button>':model.project?'<button class="btn" id="mxStart">添加第一个构象</button>':''}</div>`;
  if($('#mxReset'))$('#mxReset').onclick=()=>{reset();draw()};
  if($('#mxStart'))$('#mxStart').onclick=()=>edit();
  for(const b of holder.querySelectorAll('[data-mx-edit]'))b.onclick=()=>edit(+b.dataset.mxEdit);
  for(const b of holder.querySelectorAll('[data-mx-cell]'))b.onclick=()=>{
   const [index,k]=b.dataset.mxCell.split('-');detail(+index,k);
  };
  holder.scrollTo(...scroll);
 }
 function request(plan){
  return {project:model.project,revision:model.revision,plan:JSON.stringify(plan)};
 }
 function save(plan,info,clear=false,back=null){
  if(model.example)return;
  run(async()=>{
   const next=await api('matrixSave',request(plan));
   if(!live())return;
   if(popup())promptBox.close();
   if(clear)reset();
   display(next,info+' · 已保存在本机');
   if(back)back();
  });
 }

 function edit(i){
  const r=model.plan.rows[i],initial=r||{species:'',conf:'01',target:'any',stages:stageKeys.slice(0,3)};
  panel(r?'编辑构象与计划':'添加构象',`<div class="mx-fields">
   <label>物种<input class="field" id="mxSpecies" maxlength="80" placeholder="例如 R、TS1、P" value="${esc(initial.species)}"></label>
   <label>构象<input class="field" id="mxConf" maxlength="${r?80:1200}" value="${esc(initial.conf)}"></label>
   <label>驻点类型<select class="field" id="mxTarget">${Object.entries(target).map(([v,t])=>opt(v,t,v===initial.target)).join('')}</select></label></div>
   <p class="note">${r?'修改驻点类型后将重新核对虚频数。':'同一物种可一次添加多个构象，例如 01, 02, 03。切换到过渡态会勾选双向 IRC。'}</p>
   <b>计划步骤</b><div class="mx-checks">${stageKeys.map(k=>`<label><input type="checkbox" data-stage="${k}" ${initial.stages.includes(k)?'checked':''}>${stages[k]}</label>`).join('')}</div>
   <p class="note">取消已关联的步骤会一并移除该格关联。编辑计划只影响本机矩阵，原作业和计算文件保留。</p>
   ${r?'<button class="link mx-remove" id="mxDelete">移除此行</button>':''}`,
   '<button class="btn primary" id="mxApply">保存计划</button>');
  if(!r)$('#mxTarget').onchange=e=>{
   for(const el of $('#mxPanel').querySelectorAll('[data-stage^=irc]'))el.checked=e.target.value==='ts';
  };
  $('#mxApply').onclick=()=>{
   const plan=structuredClone(model.plan);
   const names=r?[$('#mxConf').value.trim()]:$('#mxConf').value.split(/[,，]/).map(v=>v.trim());
   const keys=[...$('#mxPanel').querySelectorAll('[data-stage]:checked')].map(x=>x.dataset.stage);
   const species=$('#mxSpecies').value.trim(),target=$('#mxTarget').value;
   if(!species||names.some(n=>!n)||!keys.length)return fail(promptBox,Error('请填写物种、构象和至少一个计划步骤。'));
   if(r){
    const next=plan.rows[i];
    const lost=r.stages.filter(k=>!keys.includes(k)&&r.links[k]);
    Object.assign(next,{species,conf:names[0],target,stages:keys});
    for(const k of lost){delete next.links[k];delete next.picks[k]}
    if(lost.length)return confirm('取消 '+lost.map(k=>stages[k]).join('、')+' 及对应的作业关联？',plan);
   }else for(const conf of names)plan.rows.push({species,conf,target,stages:keys,links:{},picks:{}});
   save(plan,r?'计划已更新':'已添加 '+names.length+' 个构象',true);
  };
  if(r)$('#mxDelete').onclick=()=>{
   const plan=structuredClone(model.plan);plan.rows.splice(i,1);
   confirm('移除 '+r.species+' · '+r.conf+' 及其在矩阵中的全部关联？',plan);
  };
 }
 function confirm(question,plan){
  panel('确认调整计划',`<b>${esc(question)}</b><p class="note">原任务、计算文件和已归档记录都会保留。</p>`,
   '<button class="btn primary" id="mxConfirm">确认移除</button>');
  $('#mxConfirm').onclick=()=>save(plan,'已移除',true);
 }
 function seed(){
  const keys=model.jobs.filter(j=>chosen.has(pair(j))).map(j=>j.key);
  panel('从作业建行',`<b>${esc(model.project)} · ${keys.length?'本项目勾选的 '+keys.length:'本项目全部 '+model.jobs.length} 项作业</b>
   <p class="note">每个新构象默认安排优化、频率和单点。识别到 IRC 时增加相应方向。匹配步骤后缀的同名前缀会在草稿中合并，例如 A_opt 和 A_sp。已有的行不会改动。</p>
   <label>无法识别步骤的作业<select id="mxFallback" class="field">${opt('','暂时跳过')+stageKeys.map(k=>opt(k,'统一关联至'+stages[k])).join('')}</select></label>
   <div class="mx-checks"><label><input type="checkbox" id="mxBoth" checked>识别到过渡态或任一方向 IRC 时，计划双向 IRC</label></div>
   <p class="note">请检查名称相近的构象和同名作业。名称只用来生成建议，完成状态按计算证据核对。</p>
   <div id="mxPreview"></div>`,'<button class="btn primary" id="mxAccept" disabled>保存新行</button>');
  const area=$('#mxPreview'),ok=$('#mxAccept');
  let proposed,version=0;
  async function preview(){
   const fallback=$('#mxFallback').value,seq=++version,both=$('#mxBoth').checked?'1':'0';
   area.innerHTML=spin()+' 正在生成草稿…';ok.disabled=true;proposed=null;
   try{
    const res=await api('matrixSeed',{...request(model.plan),keys:JSON.stringify(keys),fallback,both});
    if(!area.isConnected||!popup()||seq!==version)return;
    const candidates=new Map(res.jobs.map(j=>[j.key,j]));
    const start=model.rows.length;
    area.innerHTML=`<p class="mx-hint">新增 ${res.rows.length-start} 行，跳过 ${res.skipped} 组未识别的作业。已关联的作业会自动略过。</p>`+
      res.plan.rows.slice(start).map((r,n)=>`<div class="mx-proposal"><b>${esc(r.species)} · ${esc(r.conf)}</b>
       ${r.stages.map(k=>`<small>${stages[k]}　${res.rows[n+start].cells[k].candidates.map(c=>esc(descriptor(candidates.get(c.key)))).join('，')||'缺失'}</small>`).join('')}</div>`).join('');
    if(res.rows.length>start){proposed=res.plan;ok.disabled=false}
   }catch(e){if(area.isConnected&&seq===version)area.textContent=e.message}
  }
  $('#mxFallback').onchange=$('#mxBoth').onchange=preview;
  ok.onclick=()=>{if(proposed)save(proposed,'已从作业建立构象',true)};
  preview();
 }
 async function openRecord(key){
  const project=model.project;
  const job=await api('matrixJob',{project,key});
  if(!popup())return;
  promptBox.close();recordedJob(job);
  const back=document.createElement('button');back.className='btn primary';back.textContent='返回矩阵';back.id='mxBack';
  back.onclick=()=>window.openMatrix(project,selected);
  modal.querySelector('.dlgfoot').prepend(back);
 }
 function detail(i,k){
  const r=model.plan.rows[i],cell=model.rows[i].cells[k];
  const title=r.species+' · '+r.conf+' ｜ '+stages[k];
  const linked=new Set(cell.candidates.map(c=>c.key));
  const card=c=>{
   const j=lookup.get(c.key);
   const type=j?descriptor(j):c.label;
   return `<article class="mx-card"><div>${noteState(c.state)}<strong>${esc(type)}</strong>
    ${cell.chosen===c.key?`<b class="mx-picked">${r.picks[k]?'已选用':'自动采用'}</b>`:''}</div>
    <p>${esc(c.reason)}</p>
    ${j?`<small>${esc(links(j))}</small><small>${esc(j.route)}</small>
     <small>${j.seen?'最后记录 '+esc(fmtDate(j.seen)):''}${j.checked?' · 阶段核对 '+esc(fmtDate(j.checked)):''}</small>`:''}
    ${model.example?'':`<div class="mx-ops">
     ${j?`<button class="link" data-mx-job="${c.key}">查看作业</button>
      <button class="link" data-mx-lineage="${c.key}">结果追溯</button>
      ${j.canCheck?`<button class="link" data-mx-check="${c.key}">${j.pipeline?'核对多步进度':'补读日志'}</button>`:''}
      ${j.pipeline?`<button class="link" data-mx-flow="${c.key}">阶段进度${k==='sp'&&!j.active&&c.state!=='done'?'与续算':''}</button>`:''}
      ${c.state==='done'&&r.picks[k]!==c.key?`<button class="btn small" data-mx-pick="${c.key}">采用此结果</button>`:''}`:''}
     ${r.picks[k]===c.key?'<button class="link" id="mxClearPick">取消指定</button>':''}
     <button class="link mx-remove" data-mx-drop="${c.key}">移除关联</button></div>`}</article>`;
  };
  panel(title,`<div class="mx-hint">${noteState(cell.state)} ${esc(cell.reason)}</div>
   <div id="mxCandidates">${cell.candidates.map(card).join('')}</div>
   ${model.example?'<p class="note">教学示例使用模拟作业。退出示例后可以编辑自己的计划。</p>':`
    <div class="mx-choose"><b>${cell.state==='off'?'添加此步骤或直接关联作业':'关联本项目作业'}</b>
    <p class="note">可跨账号选择。关联后同项目内明确关联的重算会一起显示。选用结果只决定本格的统计。</p>
    <div class="mx-tools"><input class="field" type="search" id="mxPickFind" placeholder="搜索名称、账号或作业 ID">
    <select class="field" id="mxAccount">${opt('','所有服务器')+users.map(u=>opt(u,u)).join('')}</select></div>
    <div id="mxOptions"></div></div>`}`,
    model.example?'':(cell.state==='off'?'<button class="btn" id="mxEnable">仅添加步骤</button>':'')+
    '<button class="btn primary" id="mxLink" disabled>保存关联</button>');
  if(model.example)return;
  function changed(fn,info){
   const next=structuredClone(model.plan),row=next.rows[i];
   if(!row.stages.includes(k))row.stages.push(k);
   fn(row);save(next,info,false,()=>detail(i,k));
  }
  if($('#mxEnable'))$('#mxEnable').onclick=()=>changed(()=>{},'已添加步骤');
  const selectedKeys=new Set(),linkBtn=$('#mxLink');
  function options(){
   const query=$('#mxPickFind').value.trim().toLowerCase(),user=$('#mxAccount').value;
   const matches=model.jobs.filter(j=>!linked.has(j.key)&&(!user||user===j.user)&&descriptor(j).toLowerCase().includes(query))
    .sort((a,b)=>Number(b.suggested.includes(k))-Number(a.suggested.includes(k)));
   $('#mxOptions').innerHTML=matches.map(j=>`<label><input type="checkbox" value="${j.key}" ${selectedKeys.has(j.key)?'checked':''}>
    <span>${esc(folders.taskName(j))}<small>${esc(j.user)} / ${esc(j.id)} · ${j.active?'在队':esc(jobStatus[j.flag]||'已离队')} ${j.retryOf?' · 重算':''}</small></span>
    <small>${j.suggested.map(t=>stages[t]).join('、')||'步骤待核实'}</small></label>`).join('')||
     '<p class="note">没有可添加的作业。可调整筛选，或先在项目页将作业归入此项目。</p>';
  }
  $('#mxPickFind').oninput=options;$('#mxAccount').onchange=options;
  $('#mxOptions').onchange=e=>{
   const el=e.target;
   if(el.checked)selectedKeys.add(el.value);else selectedKeys.delete(el.value);
   linkBtn.disabled=!selectedKeys.size;linkBtn.textContent='保存关联 · '+selectedKeys.size;
  };
  options();
  linkBtn.onclick=()=>changed(row=>row.links[k]=[...(row.links[k]||[]),...selectedKeys],'已关联作业');
  for(const b of $('#mxPanel').querySelectorAll('[data-mx-job]'))b.onclick=()=>run(()=>openRecord(b.dataset.mxJob));
  for(const b of $('#mxPanel').querySelectorAll('[data-mx-lineage]'))b.onclick=()=>window.matrixLineage(
   {project:model.project,key:b.dataset.mxLineage,stage:k});
  for(const b of $('#mxPanel').querySelectorAll('[data-mx-flow]'))b.onclick=()=>run(async()=>{
   const key=b.dataset.mxFlow;
   const job=await api('matrixJob',{project:model.project,key});
   if(!job.pipeline)throw Error('作业绑定已变化，请刷新矩阵。');
   const {batch,folder}=job.pipeline;
   const info=await api('batchDetail',{batch});
   const item=info.items.find(it=>it.folder===folder&&it.id===job.id);
   if(!item)throw Error('多步作业回执不符，请刷新。');
   if(popup()&&b.isConnected)await window.showPipeline(batch,item,info.settings);
  });
  for(const b of $('#mxPanel').querySelectorAll('[data-mx-check]'))b.onclick=()=>run(async()=>{
   const area=$('#mxPanel'),revision=model.revision;
   b.textContent='正在核对…';
   let err;
   try{await api('matrixCheck',{project:model.project,key:b.dataset.mxCheck})}catch(e){err=e}
   if(!live())return;
   await reload(model.project,err?err.message:'已重新核对作业');
   if(area.isConnected&&popup()){
    if(model.revision!==revision||!model.rows[i]){
     promptBox.close();message('计划已在另一窗口更新，请重新选择要核对的步骤。');return;
    }
    detail(i,k);
    if(err)fail(promptBox,err);
   }
  });
  for(const b of $('#mxPanel').querySelectorAll('[data-mx-pick]'))b.onclick=()=>changed(row=>{
   const key=b.dataset.mxPick;
   if(!row.links[k].includes(key))row.links[k].push(key);
   row.picks[k]=key;
  },'已指定结果');
  if($('#mxClearPick'))$('#mxClearPick').onclick=()=>changed(row=>delete row.picks[k],'已取消指定');
  for(const b of $('#mxPanel').querySelectorAll('[data-mx-drop]'))b.onclick=()=>{
   const key=b.dataset.mxDrop;
   const family=id=>lookup.get(id)?.family||id;
   const next=structuredClone(model.plan),row=next.rows[i];
   row.links[k]=row.links[k].filter(x=>family(x)!==family(key));
   if(!row.links[k].length)delete row.links[k];
   if(row.picks[k]&&family(row.picks[k])===family(key))delete row.picks[k];
   confirm('从本格移除这份作业及其重算记录的关联？',next);
  };
 }
 $('#mxFind').oninput=e=>{search=e.target.value;draw()};
 $('#mxReload').onclick=()=>run(()=>reload(original,'已刷新本机作业记录'));
 $('#mxProject').onchange=e=>run(()=>reload(e.target.value,'',true));
 $('#mxExample').onclick=()=>run(async()=>{
  if(model?.example)await reload(original,'已返回本机项目',true);
  else {const data=await api('matrixExample');if(live()){reset();display(data)}}
 });
 $('#mxAdd').onclick=()=>edit();
 $('#mxSeed').onclick=seed;
 $('#mxCSV').onclick=()=>{
  const n=csv(model,rows,filter,lookup);
  message('已导出 '+n+' 个计划项，仅含当前筛选的核对清单。');
 };
 await run(()=>reload(project));
};
})();
