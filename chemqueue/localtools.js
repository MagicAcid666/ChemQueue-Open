/* Local scientific applications. Only the local server can call their adapters. */
(()=>{
'use strict';
const calcNames={single_point:'单点能与力',geometry_optimization:'几何优化',frequency_analysis:'数值频率',transition_state_search:'过渡态精修'};
const stage={queued:['queued','排队中'],running:['running','运行中'],succeeded:['running','已执行'],failed:['bad','失败'],cancelled:['other','已取消']};
const water='3\nwater\nO   0.000000  0.000000  0.000000\nH   0.957200  0.000000  0.000000\nH  -0.239000  0.927000  0.000000\n';
const safeName=n=>String(n||'structure').split(/[/\\]/).at(-1).replace(/\.(?:out|log|gjf|com|xyz|gout)$/i,'').replace(/[^\p{L}\p{N}_-]+/gu,'_').slice(0,80)||'structure';
const dot=s=>badge(...(stage[s]||['other',s]));
const calc=v=>calcNames[v]||v||'—';
const ternary=b=>b==null?'—':b?'是':'否';
const back='<button class="btn" data-close>返回</button>';
const date=s=>s?new Date(s).toLocaleString('zh-CN',{hour12:false}):'—';
let status=null,es={},offset=0,serial=0,jobTimer,historyToken=0;
const getOptions=()=>status?.models?.filter(m=>m.available)||[];
const warning=(error,area)=>{
 const box=area?.open?area:promptBox.open?promptBox:modal.open?modal:null;
 if(box){const a=box.querySelector('.error');a.textContent=error.message||String(error);a.scrollIntoView({block:'nearest'})}
 else toast(error.message||String(error));
};
function action(button,fn,wait='处理中…'){
 if(!button||button.disabled)return;
 const text=button.innerHTML;
 button.disabled=true;button.textContent=wait;
 return Promise.resolve().then(fn).catch(e=>warning(e)).finally(()=>{if(button.isConnected){button.innerHTML=text;button.disabled=false}})
}
function download(name,text){
 const url=URL.createObjectURL(new Blob([text],{type:'text/plain;charset=utf-8'}));
 const a=document.createElement('a');a.download=name;a.href=url;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),15000)
}
async function handoff(op,fields={},button){
 return action(button,async()=>{
  const r=await api(op,fields);
  if(!r.cancelled){
   if(modal.open||promptBox.open){
    const dialog=promptBox.open?promptBox:modal;
    let p=dialog.querySelector('.esmsg');if(!p){p=document.createElement('div');p.className='esmsg note';dialog.querySelector('.dlgbody').prepend(p)}
    p.textContent=r.message+(r.path&&op!=='esOpen'?' '+r.path:'');p.scrollIntoView({block:'nearest'})
   }else toast(r.message);
  }
 },op==='esRemote'?'下载中…':'打开中…')
}
window.remoteES=(user,path,b)=>window.openFileDownload(user,path,b,/\.com$/i.test(path)?path.split('/').pop()+'.txt':'',true);
window.chemLinks=(el,d,user,path,job)=>{
 if(!el)return;
 el.hidden=false;
 el.innerHTML=`<button class="btn small" id="sendTs" ${d.coordinates?.length?'':'disabled'}>${icon('FlaskConical')}送入 TSFlow</button>
 <button class="btn small" id="sendEs" ${d.coordinates?.length?'':'disabled'}>ES 打开结构</button>
 ${/\.(log|out)$/i.test(path)?'<button class="link" id="esFull">ES 打开完整日志</button>':''}<span class="muted">取最近一帧完整坐标</span>`;
 const name=safeName(path),xyz=[String((d.coordinates||[]).length),name,...(d.coordinates||[]).map(a=>a.join(' '))].join('\n')+'\n';
 $('#sendTs').onclick=()=>startForm({name,xyz});
 $('#sendEs').onclick=e=>handoff('esStructure',{name,xyz},e.currentTarget);
 const ts=document.createElement('button');
 ts.className='btn small';ts.textContent='TS / IRC 验证';ts.id='pathFromChem';
 ts.onclick=()=>window.openTransition({user,path,job});
 el.prepend(ts);
 const scan=document.createElement('button');
 scan.className='btn small';scan.textContent='势能面扫描';scan.id='scanFromChem';
 scan.onclick=()=>window.openScan({user,path,job});
 el.append(scan);
 if(/\.(log|out|gout)$/i.test(path)&&d.program!=='ORCA'){
  const replay=document.createElement('button');
  replay.className='btn small';replay.textContent='优化轨迹回放';replay.id='trajectoryFromChem';
  replay.onclick=()=>window.openTrajectory({user,path,job});el.prepend(replay);
 }
 if($('#esFull'))$('#esFull').onclick=e=>window.remoteES(user,path,e.currentTarget);
};
async function jobs(){
 if(view!=='tools'||!status?.online)return;
 const el=$('#localRows');if(!el)return;
 const token=++historyToken;
 try{
  const res=await api('tsJobs',{offset:String(offset)});
  if(token!==historyToken||!el.isConnected)return;
  if(!res.items.length&&offset>0){offset=0;return jobs()}
  $('#tsCount').textContent=res.total;
  el.innerHTML=res.items.length?`<div class="scroll"><table><thead><tr><th>结构 / 编号</th><th>模型</th><th>计算类型</th><th>状态</th><th>能量 eV</th><th>收敛</th><th>创建时间</th><th>操作</th></tr></thead><tbody>
  ${res.items.map((j,i)=>`<tr><td><button class="jobname" data-tsjob="${i}" title="${esc(j.name)}">${esc(j.name)}</button><small class="mono" title="${esc(j.id)}">${esc(j.id.slice(0,8))}</small></td>
  <td>${esc(j.model)}</td><td>${esc(calc(j.calculation))}</td><td>${dot(j.status)}</td>
  <td class="mono">${num(j.energy)}</td><td>${ternary(j.converged)}</td><td class="muted">${date(j.created)}</td>
  <td><div class="actions"><button class="link" data-tsjob="${i}">${j.status==='succeeded'?'查看结果':'详情'}</button></div></td></tr>`).join('')}</tbody></table></div>
  <div class="pager">本机 TSFlow 历史 · 能量单位 eV<div class="right"><button id="tPrev" ${offset?'':'disabled'}>${icon('ChevronLeft')}</button>${offset/20+1} / ${Math.ceil(res.total/20)}<button id="tNext" ${offset+20>=res.total?'disabled':''}>${icon('ChevronRight')}</button></div></div>`:empty('本地还没有任务。','FlaskConical');
  el.querySelectorAll('[data-tsjob]').forEach(b=>b.onclick=()=>detail(res.items[Number(b.dataset.tsjob)].id));
  if($('#tPrev'))$('#tPrev').onclick=()=>{offset-=20;jobs()};
  if($('#tNext'))$('#tNext').onclick=()=>{offset+=20;jobs()};
 }catch(e){if(token===historyToken)el.innerHTML=empty(e.message)}
}
async function openTools(){
 const target=$('#tools'),token=++serial;
 clearInterval(jobTimer);
 target.innerHTML=`<div class="title"><h1>本地计算</h1><span class="stamp">${demo?'离线演示 · 不启动外部程序':'TSFlow · Ester Studio · Multiwfn · VMD'}</span><div class="right"><button class="btn" id="checkLocal">${icon('RefreshCw')}刷新</button><button class="btn primary" id="tsNew">${icon('Plus')}新建本地计算</button></div></div>
 <div class="cards" id="integrations"><div class="card">${spin()} 正在检测 TSFlow…</div><div class="card">${spin()} 正在检测 Ester Studio…</div></div>
 <div class="panel" id="tsqueue"><div class="row ts-title"><h3>TSFlow 任务</h3><span id="tsCount" class="count">—</span><span class="right muted" id="tsAuto"></span></div><div id="localRows"></div></div>`;
 $('#checkLocal').onclick=openTools;
 $('#checkLocal').insertAdjacentHTML('beforebegin',`<button class="btn" id="openWave" title="Multiwfn 分析与 VMD 可视化">${icon('Layers')}波函数分析</button>`);
 $('#openWave').onclick=()=>window.openWave();
 $('#checkLocal').insertAdjacentHTML('beforebegin',`<button class="btn" id="pathFromTools">${icon('Workflow')}过渡态验证</button>`);
 $('#pathFromTools').onclick=()=>window.openTransition();
 $('#pathFromTools').insertAdjacentHTML('afterend',`<button class="btn" id="scanFromLocal">${icon('ChartSpline')}势能面扫描</button>`);
 $('#scanFromLocal').onclick=()=>window.openScan();
 $('#checkLocal').insertAdjacentHTML('beforebegin',`<button class="btn" id="trajectoryFromLocal">${icon('ChartSpline')}优化轨迹回放</button>`);
 $('#trajectoryFromLocal').onclick=()=>window.openTrajectory();
 $('#tsNew').onclick=()=>startForm();
 try{
  const [t,e]=await Promise.all([api('tsStatus'),api('esStatus')]);
  if(token!==serial||view!=='tools')return;
  status=t;es=e;
  $('#integrations').innerHTML=`<article class="card toolcard"><div class="cardtop"><div class="server">${icon('FlaskConical')}</div><h2>TSFlow</h2>${badge(t.online&&t.worker?'running':'other',demo?'离线演示':t.online?(t.worker?'已连接':'仅查询'):'未连接')}</div>
  <p>${t.online?`已就绪 <strong>${getOptions().length}</strong> 个模型，可运行单点、优化和频率计算。过渡态精修需提供原子顺序一致的反应物、产物和 TS 初猜。`:esc(t.message)}</p>
  <div class="row"><button class="btn small" id="tsLaunch">${t.online?'打开接口文档':'重新连接'}</button><button class="link" id="tsModels" ${t.online?'':'disabled'}>模型目录 ${icon('ChevronRight')}</button></div></article>
  <article class="card alt toolcard"><div class="cardtop"><div class="server">${icon('Layers')}</div><h2>Ester Studio</h2>${badge(e.installed?'running':'other',demo?'离线演示':e.installed?'本机 '+e.version:'未找到')}</div>
  <p>请另装原版 ES，在其中建模或查看计算结果。将导出的 XYZ 或 Gaussian 输入带回本地计算，也可将输入文件送到服务器预览。</p>
  <div class="row"><button class="btn small" id="launchES">打开 ES</button><button class="btn small" id="pickES">选择项目或文件</button><button class="link" id="fromES">导入 ES 导出文件 ${icon('ChevronRight')}</button></div></article>`;
  $('#tsLaunch').onclick=e=>action(e.currentTarget,async()=>{
    if(t.online){await api('tsOpen');toast(demo?'离线演示未启动外部程序。':'已请求打开 TSFlow 接口文档。')}
    else if(view==='tools')await openTools()
  },'连接中…');
  $('#tsModels').onclick=()=>show(modal,'本机模型目录',`<p class="note">来自 TSFlow 当前模型目录。提交前请自行核对模型适用的元素、电荷、多重度和任务。</p>${t.models.map(m=>`<div class="mrow"><div class="row"><b>${esc(m.name)}</b>${badge(m.available?'running':'other',m.available?'可用':'未就绪')}</div><p class="muted">${esc(m.available?(m.capabilities||[]).map(calc).join(' · '):m.availability_reason||'不可用')}</p><small class="muted">${esc(m.note)}</small></div>`).join('')}`,'','wide');
  $('#launchES').onclick=e=>handoff('esOpen',{},e.currentTarget);
  $('#pickES').onclick=e=>handoff('esPick',{},e.currentTarget);
  $('#fromES').onclick=()=>importES();
  if(!t.online){$('#localRows').innerHTML=empty('启动本机 TSFlow 后显示任务。','FlaskConical');return}
  $('#tsAuto').textContent='每 15 秒更新';
  await jobs();
  if(token===serial)jobTimer=setInterval(()=>{if(view!=='tools'||token!==serial){clearInterval(jobTimer);return}if(!modal.open&&!document.hidden)jobs()},15000)
 }catch(e){$('#integrations').innerHTML=empty(e.message)}
}
window.openTools=openTools;
const editor=(id,title)=>`<div class="tsBlock"><div class="row"><b>${title}</b><button class="link right" data-src="${id}">${icon('FolderOpen')}从文件读取</button></div><textarea id="${id}" class="field mono" spellcheck="false" placeholder="原子数、注释行和元素坐标（Å）"></textarea></div>`;
const ext='.gjf,.com,.xyz,.log,.out,.gout';
async function readFile(file){
 const suffix=file.name.toLowerCase().split('.').at(-1);
 const isLog=['log','out','gout'].includes(suffix);
 if(!isLog&&file.size>800000)throw Error('输入文件过大，请选择单个结构。');
 const content=await (isLog?file.slice(-1600000):file).text();
 if(suffix==='xyz')return {xyz:content.trim()+'\n'};
 return api('readStructure',{name:file.name,content})
}
function importES(){
 show(modal,'导入 ES 导出文件',`<p class="note">选择从 Ester Studio 导出的单帧 XYZ、Gaussian 输入，或含完整坐标的 Gaussian / ORCA 日志。直接打开 .es 项目请用「选择项目或文件」。</p>
 <input class="lc-file" type="file" id="esImport" accept="${ext}"><div id="esPreview"></div>`,back);
 const picker=$('#esImport'),el=$('#esPreview');
 let pending=0;
 picker.onchange=()=>{
  const file=picker.files[0];
  ++pending;
  if(!file){el.replaceChildren();return}
  modal.querySelector('.error').textContent='';
  const gauss=users.some(hasQueue)&&/\.(gjf|com)$/i.test(file.name);
  el.innerHTML=`<p class="note">${esc(file.name)} · ${bytes(file.size)}</p><div class="row"><button class="btn primary" id="esToTs">读取到 TSFlow</button>${gauss?'<button class="btn" id="esToBatch">预览提交</button>':''}</div>`;
  // Both destinations share the same selection. A later file or destination
  // wins, and closing the import dialog cancels all pending transitions.
  const importTo=(read,next)=>e=>{
   const button=e.currentTarget,token=++pending;
   const current=()=>token===pending&&modal.open&&button.isConnected;
   action(button,async()=>{
    try{
     const data=await read();
     if(current())next(data);
    }catch(err){if(current())throw err}
   },'读取中…')
  };
  $('#esToTs').onclick=importTo(()=>readFile(file),src=>startForm({name:safeName(file.name),...src}));
  if(gauss)$('#esToBatch').onclick=importTo(()=>file.slice(0,262144).text(),text=>{
   // Preserve an ES export as-is only if every Link1 step already matches.
   const parts=text.split(/^[ \t]*--link1--[ \t]*\r?$/im);
   const match=Object.values(accountResources).find(([cores,mem])=>parts.every(section=>{
    const header=section.split(/^\s*#/m)[0];
    const cpus=[...header.matchAll(/^[ \t]*%nproc(?:shared)?\s*=\s*(\d+)\s*$/gim)];
    const memory=[...header.matchAll(/^[ \t]*%mem\s*=\s*(\d+)\s*gb\s*$/gim)];
    return cpus.length===1&&memory.length===1&&Number(cpus[0][1])===cores&&Number(memory[0][1])===mem;
   }));
   window.batchSubmit([file],match||false)
  })
 }
}

const tsc='transition_state_search';
function pairs(rows){
 return `<div class="tsPairs">${rows.map(([k,v])=>`<div><small>${esc(k)}</small><b>${esc(v??'—')}</b></div>`).join('')}</div>`
}
async function startForm(seed={}){
 show(modal,'新建本地计算',`<div id="tWaiting">${spin()} 检查本机模型…</div>`,back,'wide');
 const target=$('#tWaiting');
 try{
  const info=await api('tsStatus');
  if(!target.isConnected||!modal.open)return;
  status=info;
  if(!info.online||!info.worker){
   target.innerHTML=`<p class="note">${esc(info.online?'当前只提供查询，请先在 TSFlow 中启用工作进程。':info.message)}</p>${info.installed&&!info.online?'<button class="btn primary" id="tStart">重新连接</button>':''}`;
   if($('#tStart'))$('#tStart').onclick=e=>action(e.currentTarget,async()=>{if(target.isConnected&&modal.open)await startForm(seed)},'连接中…');
   return
  }
  show(modal,'新建本地计算',`<div class="tsGrid">
   <label>名称<input id="tName" class="field" maxlength="150" value="${esc(seed.name||'')}" placeholder="分子或课题名"></label>
   <label>计算类型<select class="field" id="tCalc">${Object.entries(calcNames).map(([k,v])=>`<option value="${k}">${v}</option>`).join('')}</select></label>
   <label>可用模型<select class="field" id="tModel"></select></label>
   <div class="tsGrid"><label>总电荷<input class="field" type="number" id="tCharge" value="${esc(seed.charge??0)}"></label><label>自旋多重度<input class="field" type="number" min="1" id="tSpin" value="${esc(seed.spin??1)}"></label></div>
   <label class="tOpt" hidden>最大力阈值（eV/Å）<input id="tForce" class="field" type="number" step=".01" min="0" value="0.05"></label>
   <label class="tOpt" hidden>最大步数<input id="tSteps" class="field" type="number" min="1" max="10000" value="100"></label></div>
   <p class="note" id="tHint"></p>
   <input type="file" accept="${ext}" id="tFile" hidden>
   ${editor('tXYZ','<span id="tSubject">分子坐标 · XYZ</span>')}
   <div id="tTransition" hidden><div class="note">反应物、产物、初猜须有相同的原子数和顺序，请人工核对同种元素的对应关系。</div>
   ${editor('tProduct','产物 · XYZ')}${editor('tGuess','TS 初猜 · XYZ')}
   <label class="row"><input type="checkbox" id="tIRC">执行 IRC 验证</label></div>
   <div class="row tsTip"><span id="tSource">XYZ 和日志仅导入坐标，请核对电荷与多重度。</span><button class="link right" id="tExample">填入水分子示例</button></div>`,
   back+'<button class="btn primary" id="tPlan">预览本地计算</button>','wide');
  $('#tXYZ').value=seed.xyz||'';
  const preview=$('#tPlan'),block=modal.querySelector('.dlgbody'),reads=new Map();
  let slot='tXYZ',preferred=seed.model,preparing=false;
  const current=()=>modal.open&&preview.isConnected;
  const previewState=()=>{
   preview.disabled=preparing||reads.size>0||!$('#tModel').value;
   preview.textContent=preparing?'正在预览…':reads.size?'正在读取结构…':'预览本地计算';
  };
  const models=()=>{
   const type=$('#tCalc').value,ts=type===tsc,charge=Number($('#tCharge').value),spin=Number($('#tSpin').value);
   $('#tTransition').hidden=!ts;$('#tSubject').textContent=ts?'反应物 · XYZ':'分子坐标 · XYZ';
   document.querySelectorAll('.tOpt').forEach(a=>a.hidden=!(ts||type==='geometry_optimization'));
   const selected=$('#tModel'),options=getOptions().filter(m=>m.capabilities.includes(type)&&m.supported_tasks?.includes('omol')
    &&(m.name!=='xtb-gfn2'||(charge===0&&spin===1)));
   selected.innerHTML=options.map(m=>`<option ${m.name===preferred?'selected':''} value="${esc(m.name)}">${esc(m.name)}</option>`).join('');
   const m=options.find(a=>a.name===selected.value);
   $('#tHint').textContent=m?(m.note||'已按计算类型筛选。请自行核对元素、电荷和多重度。'):'没有匹配的可用模型，请检查元素、电荷、多重度和计算类型。';
   previewState();
   $('#tIRC').disabled=!ts||!m?.capabilities.includes('irc');
   if($('#tIRC').disabled)$('#tIRC').checked=false;
   $('#tExample').hidden=!!$('#tXYZ').value.trim()||ts;
  };
  $('#tModel').onchange=e=>{preferred=e.target.value;models()};
  for(const id of ['tCalc','tCharge','tSpin'])$('#'+id).oninput=models;
  // A later file or a manual coordinate edit supersedes only that field's read.
  for(const id of ['tXYZ','tProduct','tGuess'])$('#'+id).oninput=()=>{
   reads.delete(id);
   if(id==='tXYZ')models();else previewState();
  };
  $('#tExample').onclick=()=>{reads.delete('tXYZ');$('#tName').value='water';$('#tXYZ').value=water;$('#tCharge').value='0';$('#tSpin').value='1';models()};
  document.querySelectorAll('[data-src]').forEach(b=>b.onclick=()=>{slot=b.dataset.src;$('#tFile').value='';$('#tFile').click()});
  $('#tFile').onchange=async e=>{
   const file=e.target.files[0],box=$('#'+slot);if(!file||preparing)return;
   const token={},name=$('#tName'),charge=$('#tCharge'),spin=$('#tSpin');
   const before=[name.value,charge.value,spin.value];
   reads.set(box.id,token);previewState();
   try{
    const src=await readFile(file);
    if(!current()||reads.get(box.id)!==token)return;
    box.value=src.xyz;
    if(box.id==='tXYZ'){
     if(name.value===before[0])name.value=safeName(file.name);
     if(src.charge!=null&&charge.value===before[1])charge.value=src.charge;
     if(src.spin!=null&&spin.value===before[2])spin.value=src.spin;
    }
    $('#tSource').textContent='已读取 '+file.name+'，请核对电荷与多重度。';
    modal.querySelector('.error').textContent='';models()
   }catch(err){if(current()&&reads.get(box.id)===token)warning(err,modal)}
   finally{if(reads.get(box.id)===token){reads.delete(box.id);if(current())previewState()}}
  };
  models();
  const formValues=()=>{
   const input=k=>$('#t'+k).value;
   const payload={name:input('Name'),model:input('Model'),calculation:input('Calc'),xyz:input('XYZ'),charge:input('Charge'),spin:input('Spin'),product:input('Product'),guess:input('Guess'),irc:String($('#tIRC').checked)};
   if(!$('.tOpt').hidden){payload.fmax=input('Force');payload.steps=input('Steps')}
   return payload;
  };
  preview.onclick=async()=>{
   if(!current()||preview.disabled)return;
   const payload=formValues();
   preparing=true;block.inert=true;previewState();
   block.querySelector('.error').textContent='';
   try{
    const p=await api('tsPrepare',payload);
    if(!current())return;
    if(JSON.stringify(payload)!==JSON.stringify(formValues()))throw Error('计算参数已变动，请重新预览。');
    const summary=[['任务名',p.name],['模型',p.model],['类型',calc(p.calculation)],['原子数',p.atoms],['总电荷',p.charge],['多重度',p.spin]];
    if(payload.steps)summary.push(['最大力 eV/Å',p.fmax],['最多步数',p.steps]);
    if(p.calculation===tsc)summary.push(['IRC',ternary(p.irc)]);
    show(promptBox,'确认本地计算',pairs(summary)+`<p class="note">${demo?'离线演示仅模拟排队。':'将提交到本机 TSFlow，使用本机计算资源。'}${esc(p.warning)}</p>`,back+'<button class="btn primary" id="tRun">确认提交</button>');
    $('#tRun').onclick=()=>mutate('tsSubmit',{...payload,confirm:p.confirm},'已提交本地任务');
   }catch(err){if(current())warning(err,modal)}
   finally{preparing=false;block.inert=false;if(current())previewState()}
  };
 }catch(e){warning(e)}
}
async function mutate(op,body,message){
 lockBox(promptBox,true);
 const button=promptBox.querySelector('.btn:not([data-close])');button.disabled=true;
 try{
  const r=await api(op,body);
  promptBox.close();modal.close();
  offset=0;go('tools');toast(message+' · '+r.id.slice(0,8))
 }catch(e){
  if(e.notSent){
   warning(Error(e.message+' 本次未执行。'),promptBox);
   button.disabled=false;
   button.textContent=op==='tsSubmit'?'重新预览':'刷新任务详情';
   button.onclick=()=>{
    promptBox.close();
    if(op==='tsSubmit')$('#tPlan').click();
    else detail(body.id)
   }
  }else uncertainAction(button,e,()=>{offset=0;go('tools')})
 }
 finally{lockBox(promptBox,false)}
}

async function detail(id){
 show(modal,'本地任务详情',`<div id="tFetching">${spin()} 正在读取 TSFlow…</div>`,back,'wide');
 const target=$('#tFetching');
 try{
  const d=await api('tsDetail',{id});
  if(!target.isConnected||!modal.open)return;
  const active=['queued','running'].includes(d.status),source={input:'初始结构',result:'计算结果结构',progress:'当前迭代结构'}[d.xyzSource];
  const fields=[['模型',d.model],['类型',calc(d.calculation)],['能量 eV',num(d.energy)],['优化步数',d.steps],['最大力 eV/Å',num(d.maxForce)],['收敛',ternary(d.converged)],['总电荷',d.charge],['自旋多重度',d.spin]];
  if(d.calculation===tsc)fields.push(['正向势垒 eV',num(d.barrier)],['势垒已验证',ternary(d.validated)],['IRC 通过',d.ircPerformed?ternary(d.irc):'未执行']);
  const freq=f=>f.map(x=>Number(x).toFixed(2)).join('，');
  const notes=[d.error,d.ircError,d.outcome,d.stage,...(Array.isArray(d.warnings)?d.warnings:[d.warnings])].filter(Boolean);
  show(modal,'本地任务详情',`<div class="row tsHead"><h2>${esc(d.name)}</h2>${dot(d.status)}<button class="link right" id="tRefresh">${icon('RefreshCw')}刷新</button></div>
   <p class="muted mono">${esc(id)}</p>${pairs(fields)}
   ${notes.map(w=>`<p class="note">${esc(w)}</p>`).join('')}
   ${d.frequencies.length||d.imaginary.length?`<p>虚频（cm⁻¹）　${freq(d.imaginary)||'未报告虚频'}</p><details class="tsModes"><summary>查看全部频率（${d.frequencies.length}）</summary>${freq(d.frequencies)}</details>`:''}
   ${d.xyz?`<div class="tsBlock"><div class="row"><b>${source} · XYZ</b><button id="tSave" class="link right">${icon('Download')}保存 XYZ</button></div><textarea class="field mono" readonly>${esc(d.xyz)}</textarea></div>`:''}
   <div class="note">已执行仅表示程序完成，仍需核对收敛、虚频及结构。能量单位为 eV，跨模型比较前请核对参考能量。</div>`,
   (active?'<button class="btn danger" id="tCancel">取消本地任务</button>':'')+
   (d.xyz?'<button class="btn" id="tEs">ES 打开结构</button><button class="btn" id="tAgain">沿用结构</button>':'')+
   (d.status==='succeeded'&&d.calculation!=='frequency_analysis'?'<button class="btn primary" id="tGjf">生成 Gaussian 输入</button>':''),'wide');
  $('#tRefresh').onclick=()=>detail(id);
  if(d.status==='succeeded'&&[tsc,'frequency_analysis'].includes(d.calculation)&&!demo){
   $('#tRefresh').insertAdjacentHTML('beforebegin','<button class="btn small" id="pathFromFlow">过渡态验证</button>');
   $('#pathFromFlow').onclick=()=>window.openTransition({flow:id});
  }
  if(d.xyz){
   const name=safeName(d.name);
   $('#tSave').onclick=()=>download(name+'.xyz',d.xyz);
   $('#tEs').onclick=e=>handoff('esStructure',{name,xyz:d.xyz},e.currentTarget);
   $('#tAgain').onclick=()=>startForm({name,xyz:d.xyz,spin:d.spin,charge:d.charge,model:d.model})
  }
  if($('#tGjf'))$('#tGjf').onclick=e=>{
   const b=e.currentTarget;
   action(b,async()=>{const g=await api('tsGaussian',{id});if(modal.open&&b.isConnected)gaussian(g,id)})
  };
  if(active)$('#tCancel').onclick=()=>{
   show(promptBox,'取消本地任务',`<b>${esc(d.name)}</b><p class="note">将取消本机 TSFlow 任务 ${esc(id)}。本次计算进度可能丢失。</p>`,back+'<button class="btn danger" id="tStop">确认取消</button>');
   $('#tStop').onclick=()=>mutate('tsCancel',{id,confirm:id},'已取消本地任务')
  }
 }catch(e){warning(e)}
}
function gaussian(g,id){
 show(modal,'Gaussian 输入预览',`<div class="row"><b>${esc(g.name)}</b><button class="link right" id="gSave">${icon('Download')}保存 GJF</button></div>
 <textarea id="gEdit" class="field mono" spellcheck="false">${esc(g.content)}</textarea>
 <p class="note">来自 TSFlow 的输入模板，可直接编辑。请核对方法、基组、电荷、多重度及资源要求。在下一步选择服务器并确认后才会提交。</p>`,
 '<button class="btn" id="gBack">返回结果</button><button class="btn" id="gEs">ES 打开输入</button><button class="btn primary" id="gBatch">预览提交</button>','wide');
 const content=()=>$('#gEdit').value.trimEnd()+'\n\n';
 $('#gBack').onclick=()=>detail(id);
 $('#gSave').onclick=()=>download(g.name,content());
 $('#gEs').onclick=e=>handoff('esInput',{name:g.name,content:content()},e.currentTarget);
 $('#gBatch').hidden=!users.some(hasQueue);
 $('#gBatch').onclick=()=>window.batchSubmit([new File([content()],g.name,{type:'text/plain'})])
}
})();

