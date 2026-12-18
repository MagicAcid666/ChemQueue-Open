// Read-only reaction profiles. File contents are parsed on loopback and never enter a saved plan.
(()=>{
'use strict';
const node=(name,kind='min')=>({name,kind,parts:[]});
const channel=i=>({name:'通道 '+String.fromCharCode(65+i),steps:[node('R'),node('TS','ts'),node('P')]});
const fresh=()=>({sources:{},plan:{title:'反应能量剖面',unit:'kcal/mol',standard:'native',reference:[0,0],temperatures:[],channels:[channel(0)]}});
const fmt=(x,n=2)=>Number.isFinite(x)?x.toFixed(n):'—';
const opt=(x,label,y)=>`<option value="${esc(x)}" ${String(x)===String(y)?'selected':''}>${esc(label)}</option>`;
const button=(id,label,style='')=>`<button id="en${id}" class="btn small ${style}">${label}</button>`;
const options=(obj,x)=>Object.entries(obj).map(([v,t])=>opt(v,t,x)).join('');
const field=(id,l,v)=>`<label>${l}<input class="field" maxlength="80" value="${esc(v)}" id="en${id}"></label>`;
const select=(id,l,o)=>`<label>${l}<select class="field" id="en${id}">${o}</select></label>`;
const fields={standard:'原始标准态',pressure:'压力 / atm',temperature:'温度 / K',charge:'电荷',multiplicity:'多重度',method:'方法',basis:'基组',solvent:'溶剂模型',dispersion:'色散修正',thermal:'热校正'};
const standards={'':'待核实',atm:'1 atm',M:'1 mol/L'};
const numeric=['pressure','temperature','charge','multiplicity'];
const summary=s=>s.name+(s.pair?' · 组合':'')+(s.job?' · '+s.job.user+' / '+s.job.id:'');
const same=(a,b)=>a&&b&&a.user===b.user&&a.id===b.id&&(a.runKey||'')===(b.runKey||'');
const member=id=>({id,deg:1});
const part=id=>({count:1,members:id?[member(id)]:[]});
const used=p=>[...new Set(p.channels.flatMap(c=>c.steps.flatMap(s=>s.parts.flatMap(q=>q.members.map(m=>m.id)))))];
const validName=x=>typeof x==='string'&&x.length<=120;
const download=(ext,body,mime)=>{
 const a=document.createElement('a');
 a.href=URL.createObjectURL(new Blob([body],{type:mime+';charset=utf-8'}));
 a.download='ChemQueue-反应路径.'+ext;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),8000);
};
const file64=file=>new Promise((ok,no)=>{
 const rd=new FileReader();rd.onload=()=>ok(rd.result.split(',')[1]);rd.onerror=()=>no(Error('读取失败'));rd.readAsDataURL(file);
});
const geometryFiles=new Map();
async function local(file){
 if(!file.size||file.size>48*1024**2||!/\.(out|log|gout)$/i.test(file.name))throw Error('请选择 48 MiB 以内的非空日志。');
 let token='';
 try{
  for(let i=0;i<file.size;i+=1048576){
   const chunk=await file64(file.slice(i,i+1048576));
   const d=await api('energyUpload',{chunk,token,offset:String(i),name:file.name,size:String(file.size)});
   if(d.source){
    geometryFiles.set(d.source.fingerprint,file);
    if(geometryFiles.size>40)geometryFiles.delete(geometryFiles.keys().next().value);
    return d.source;
   }
   token=d.token;
  }
  throw Error('日志不完整');
 }catch(e){if(token)await api('energyUpload',{token,abort:'1'}).catch(()=>{});throw e}
}
const compute=(sources,plan)=>api('energyCompute',{sources:JSON.stringify(sources),plan:JSON.stringify(plan)});
let draft=null,priorConform=null;
window.hasEnergyDraft=()=>!!draft&&(used(draft.plan).length>0||Object.keys(draft.sources).length>0);
window.openEnergy=async function(jobs=[],incoming=null,fromConform=null){
 let data=draft||fresh(),{sources,plan}=data,ci=0,si=0,metric='G',ti=-1,revision=0,busy=false;
 let graph=null,result=null,root=null,example=false,previous=null,notice='',focusId='';
 let tutorialRestore=null;
 const cur=()=>plan.channels[ci],step=()=>cur().steps[si];
 let confirmedFor=plan.qh?.competition.confirmed?basis():'';
 function basis(){
  const starts=plan.channels.map(c=>c.steps.slice(0,2));
  const ids=used({channels:starts.map(steps=>({steps}))});
  return JSON.stringify([starts,plan.standard,ids.map(id=>[id,sources[id]?.fingerprint,sources[id]?.vibration?.evidence,sources[id]?.manual])]);
 }
 const view=()=>ti<0?result:result?.scan[ti];
 const message=t=>{notice=t;if(root?.isConnected)root.querySelector('#enMsg').textContent=t};
 const bind=(id,fn)=>{$('#en'+id).onclick=fn};
 const alive=()=>root?.isConnected&&modal.open;
 const put=(src)=>{
  const ids=Object.keys(sources);
  const old=ids.find(k=>!sources[k].pair&&(same(sources[k].job,src.job)||src.fingerprint&&src.fingerprint===sources[k].fingerprint));
  if(old){
   const prev=sources[old];
   if(src.vibration&&prev.fingerprint===src.fingerprint&&!prev.vibration){
    const manual=Object.fromEntries(Object.entries(prev.manual||{}).filter(([k])=>src[k]==null||src[k]===''));
    sources[old]={...src,manual,name:prev.name,...(prev.job?{job:prev.job,origin:prev.origin}:{})};
   }
   return old;
  }
  if(ids.length>=256)throw Error('来源已达 256 项，请移除未使用的来源。');
  const key='s'+crypto.randomUUID();
  sources[key]=src;return key;
 };
 const selection=jobs.filter(j=>!j.active&&j.flag==='normal'&&j.report?.path);
 async function archive(){
  const incoming=selection.filter(j=>!Object.values(sources).some(s=>same(s.job,j))).slice(0,256-Object.keys(sources).length);
  if(!incoming.length)return 0;
  const list=Object.fromEntries(incoming.map((j,i)=>['j'+i,{user:j.user,id:j.id,runKey:j.runKey||''}]));
  const rows=(await api('energyArchive',{jobs:JSON.stringify(list)})).sources;
  for(const s of Object.values(rows))put(s);
  return Object.keys(rows).length;
 }
 function pairs(ref=null){
  const original=cur();
  window.energyPairs.open({steps:original.steps,incoming:ref,sources,read64:file64,apply:async(items,live)=>{
   const next=structuredClone(data),selected=next.plan.channels[ci];
   let assigned=0,first=-1,lastId='';
   for(const {src,slot} of items){
     const prev=Object.keys(next.sources).find(id=>window.energyPairs.sameSource(next.sources[id],src));
    const id=prev||'s'+crypto.randomUUID();
    if(prev&&used(plan).includes(id)&&src.manual?.standard!==sources[id].manual?.standard)
     throw Error('该来源已用于路径，请先在原能级中核对标准态。');
    next.sources[id]=src;lastId=id;
    if(slot!==''){
     const state=selected.steps[Number(slot)];
     if(!state||state.kind!==src.pair.target||state.parts.some(p=>p.members.length))
      throw Error('状态已变化，请重新选择空白位置。');
     state.parts=[part(id)];assigned++;
     if(first<0)first=Number(slot);
    }
   }
   if(Object.keys(next.sources).length>256)throw Error('已超过 256 个来源，请移除未使用的来源。');
   const checked=Object.fromEntries(used(next.plan).map(id=>[id,next.sources[id]]));
   await compute(checked,next.plan);
   if(!live()||!alive()||cur()!==original)return;
   data=draft=next;({plan,sources}=next);focusId=lastId;
   if(first>=0)si=first;
   metric='G';ti=-1;
   const missing=items.some(({src})=>!(src.standard||src.manual?.standard));
   message(`核对 ${items.length} 组，已放入 ${assigned} 个状态。${missing?'原始标准态未确认的组不显示 ΔG，请在计算来源中核实。':'点击能级可查看配对依据。'}`);
   render();
  }});
 }
 function mount(){
  show(modal,'反应路径与能垒',`<div id="enApp">
   <div class="en-tools">${button('Sources','计算来源')}${button('Local',icon('FolderOpen')+'本地日志')}
    ${button('Pair','频率＋单点配对')}${button('Read','补读所用日志')}${button('Example','教学示例')}${button('Conform','构象叠合')}${button('Restore','撤销构象应用')}<span class="en-spacer"></span>
    ${button('Lineage','结果追溯')}
    ${button('New','新建')}${button('Load','打开方案')}${button('Save','保存方案')}${button('CSV','CSV')}${button('SVG',icon('Download')+'SVG','primary')}${button('Sensitivity','敏感性')}${button('Review',icon('ShieldCheck')+'导出复核包')}
    <input id="enFiles" hidden type="file" multiple accept=".log,.out,.gout"><input id="enFile" hidden type="file" accept=".json">
   </div><div id="enMsg" role="status"></div>
   <div class="en-split"><section id="enEdit"></section><section id="enRight">
    <div id="enOptions"></div><div id="enAnalysis"></div><div id="enPlot"></div><div id="enTable"></div>
   </section></div></div>`,'','en-window');
  root=$('#enApp');
  bind('Sources',()=>detail());
  bind('Local',()=>$('#enFiles').click());
  bind('Pair',()=>pairs());
  bind('Conform',()=>openSet(0));
  bind('Lineage',()=>trace([ci,si]));
  bind('Restore',()=>confirmReplace('恢复应用构象筛选前的能垒方案？应用后对当前图的编辑也会撤销。',()=>{
   const old=example?tutorialRestore:priorConform;
   if(example)tutorialRestore=null;else priorConform=null;
   if(!old)return;
   swap(old.data,old.example);ti=old.ti;metric=old.metric;
   message('已恢复应用前的方案。');render();
  }));
  $('#enFiles').onchange=e=>{
   const files=[...e.target.files];e.target.value='';
   if(files.length)batch(files,async file=>{focusId=put(await local(file))},true);
  };
  bind('Read',()=>{
   const ids=unread();
   if(ids.some(k=>Object.keys(sources[k].manual||{}).length))confirmReplace('补读后请重新核实所选摘要中的人工补充信息。',()=>batch(ids,read,true));
   else batch(ids,read,true);
  });
  bind('Load',()=>$('#enFile').click());
  $('#enFile').onchange=async e=>{
   const file=e.target.files[0];e.target.value='';
   if(file)run(async()=>{
    if(file.size>2*1024**2)throw Error('方案应小于 2 MiB。');
    const x=JSON.parse(await file.text());
    if(x.format!=='ChemQueue.energy.1'||!validName(x.plan?.title)||typeof x.example!=='boolean'
     ||!Array.isArray(x.plan?.temperatures)||!Array.isArray(x.plan.reference)||!Array.isArray(x.plan.channels)
     ||!x.plan.channels.every(c=>validName(c.name)&&c.steps.every(s=>validName(s.name)&&Array.isArray(s.parts)&&s.parts.every(q=>Array.isArray(q.members))))
     ||!Object.entries(x.sources).every(([k,s])=>/^[a-zA-Z0-9_-]+$/.test(k)&&!Object.hasOwn(Object.prototype,k)&&typeof s.name==='string'&&s.name.length<=512&&(!s.job||['user','id','runKey'].every(v=>typeof s.job[v]==='string'))))
      throw Error('无法识别路径方案。');
    const checked=await compute(x.sources,x.plan);
     if(checked.qh){
      x.plan.qh=checked.qh.config;
      if(x.plan.channels.some(c=>c.steps.slice(0,2).some(s=>s.parts.some(p=>p.members.some(m=>m.deg==null)))))
       x.plan.qh.competition.confirmed=false;
     }
    x.plan.channels=checked.channels.map(c=>({name:c.name,steps:c.steps.map(s=>({name:s.name,kind:s.kind,parts:s.parts.map(q=>({count:q.count,members:q.members.map(({id,deg})=>({id,deg}))}))}))}));
    Object.assign(x.plan,{unit:checked.unit,standard:checked.standard,reference:checked.reference});
    if(!alive())return;
    confirmReplace('打开方案将替换当前编辑内容。方案中的数值来自本地文件，请与原始日志核对。',()=>{
     const tutorial=x.example||Object.values(x.sources).some(v=>v.origin==='教学示例');
     if(!tutorial)priorConform=null;
     tutorialRestore=null;
     swap({plan:x.plan,sources:x.sources,imported:true},tutorial);
     metric=x.metric==='E'?'E':'G';
     if(!plan.qh&&Number.isInteger(x.ti)&&x.ti>=0&&x.ti<plan.temperatures.length)ti=x.ti;
     message('已载入本地方案。请核对来源后使用。');render();
    });
   });
  };
  bind('Sensitivity',()=>window.openSensitivity(structuredClone({
   sources:Object.fromEntries(used(plan).map(k=>[k,sources[k]])),plan,example,imported:!!data.imported,ti})));
  bind('Review',()=>{
   const chosen=Object.fromEntries(used(plan).map(k=>[k,sources[k]]));
   window.openReview({kind:'energy',sources:JSON.stringify(chosen),plan:JSON.stringify(plan),metric,
    ti:String(ti),example:example?'1':'0',imported:data.imported?'1':'0'});
  });
  bind('Save',()=>{
   const chosen=Object.fromEntries(used(plan).map(k=>[k,sources[k]]));
   const saved=JSON.stringify({format:'ChemQueue.energy.1',sources:chosen,plan,example,metric,ti});
   if(new Blob([saved]).size>2*1024**2)return message('方案超过 2 MiB，请减少来源或通道后再保存。');
   download('json',saved,'application/json');
   message('已导出方案。只包含路径引用的来源、核对信息和显示设置。');
  });
  bind('CSV',()=>{if(result)download('csv',window.energyCSV(result,sources,plan,example),'text/csv')});
  bind('SVG',()=>{if(graph)download('svg',graph.serialize(),'image/svg+xml')});
  bind('New',()=>confirmReplace('清空路径和计算来源？已导出的文件会保留。',()=>{priorConform=tutorialRestore=null;swap(fresh(),false);message('已新建空白方案。');render()}));
  bind('Example',()=>run(async()=>{
   if(example){tutorialRestore=null;swap(previous||draft||fresh(),false);message('已返回自己的路径。')}
   else{const x=await api('energyExample');if(!alive())return;swap(x,true);message('教学示例使用模拟能量。点击能级可查看来源，退出示例可恢复原路径。')}
  }));
  render();
 }
 function swap(x,tutorial){
  if(tutorial&&!example)previous=data;
  example=tutorial;data=x;({plan,sources}=x);
  confirmedFor=plan.qh?.competition.confirmed?basis():'';
  if(!example)draft=data;
  ci=si=0;ti=-1;metric='G';focusId='';result=null;graph=null;
 }
 function confirmReplace(text,cb){
  show(promptBox,'替换路径方案',`<p>${esc(text)}</p>`,cancel+button('Replace','确认替换','primary'));
  bind('Replace',()=>{promptBox.close();cb()});
 }
 function controls(){
  for(const b of root.querySelectorAll('.en-tools button'))b.disabled=busy;
  $('#enLocal').disabled=busy||example;
  $('#enPair').disabled=busy||example;
  $('#enRead').disabled=busy||!unread().length||demo;
  $('#enSave').disabled=busy||!result;
  $('#enSVG').disabled=busy||!graph;
  $('#enReview').disabled=busy||!graph;
  $('#enSensitivity').disabled=busy||!result||!used(plan).length;
  $('#enRestore').hidden=!(example?tutorialRestore:priorConform);
  $('#enLineage').disabled=busy||!result||!used(plan).length;
  $('#enCSV').disabled=busy||!result;
  $('#enSources').textContent='计算来源 · '+Object.keys(sources).length;
  $('#enExample').textContent=example?'退出示例':'教学示例';
  $('#enRead').textContent='补读所用日志'+(unread().length?' · '+unread().length:'');
  for(const sel of ['#enEdit','#enOptions','#enAnalysis','#enTable','#enPlot'])$(sel).inert=busy;
  message(notice);
 }
 async function run(fn,done){
  if(busy)return;
  busy=true;controls();
  try{await fn()}catch(e){message(e.message||String(e))}
  finally{busy=false;if(alive()){render();if(done&&!promptBox.open)done()}}
 }
 const unread=()=>used(plan).filter(k=>sources[k]?.origin==='作业摘要'&&sources[k].job);
 async function read(k){
  const j=sources[k].job;
  const r=await api('energyRead',{user:j.user,id:j.id,runKey:j.runKey});
  sources[k]=r.source;focusId=k;
 }
 function batch(items,get,open){
  if(!items.length)return;
  run(async()=>{
   let num=0,errors=[];
   for(const v of items){
    if(!alive())break;
    message(`正在读取 ${num+errors.length+1} / ${items.length}…`);
    try{await get(v);num++}catch(e){errors.push((v.name||sources[v]?.name||'日志')+' · '+e.message)}
   }
   message(`读取完成 ${num} / ${items.length}。`+(errors.length?errors.slice(0,3).join('　'):'请在计算来源中核实标准态和频率。'));
  },()=>{if(open&&focusId)detail([focusId])});
 }

 function trace(point){
  const chosen=Object.fromEntries(used(plan).map(k=>[k,sources[k]]));
  return window.openLineage({kind:'energy',sources:JSON.stringify(chosen),plan:JSON.stringify(plan),metric,
   ti:String(ti),example:example?'1':'0',imported:data.imported?'1':'0'},point);
 }
 function detail(picked=[],subtitle='',focus=null){
  const ids=Object.keys(sources), all=[...new Set([...picked,...ids])];
  let current=all.includes(picked[0]||focusId)?picked[0]||focusId:all[0];
  const picker=all.map(k=>opt(k,(picked.includes(k)?'● ':'')+summary(sources[k]),current)).join('');
  show(promptBox,subtitle||'计算来源',`<div class="en-detail">
   ${picked.length?'<p class="en-note">● 标出当前能级所用来源。</p>':''}
   ${focus?button('TraceStep','结果追溯与变更检查'):''}
   ${all.length?select('Pick','选择记录',picker):'<p>暂无可用来源。可从本地导入日志，或先在项目页选择正常结束的作业。</p>'}
   <div id="enRecord"></div></div>`,cancel+button('AddArchive','添加当前筛选的作业')+button('Apply','保存核对','primary'),'en-source');
  $('#enAddArchive').hidden=example||!selection.length;
  if(focus)bind('TraceStep',()=>trace(focus));
  bind('AddArchive',()=>{promptBox.close();run(async()=>{const n=await archive();message('新增 '+n+' 份作业摘要。共用、冲突或已载入的日志已跳过。')},()=>detail())});
  $('#enApply').hidden=!all.length||example;
  if(!all.length)return;
  $('#enPick').onchange=e=>{current=e.target.value;draw()};
  function draw(){
   const s=sources[current],m=s.manual||{},r={...s,...m},j=s.job;focusId=current;
   const pair=(l,v)=>`<div><small>${l}</small><strong>${esc(v??'—')}</strong></div>`;
   const missing=Object.keys(fields).filter(k=>s[k]==null||s[k]==='');
   $('#enApply').disabled=!missing.length;
   $('#enRecord').innerHTML=`<div class="en-flex"><strong>${esc(s.origin)}</strong>
    ${j?button('Job','查看原作业')+(!demo&&!s.pair?button('One','补读完整日志'):''):''}
    ${!example&&!used(plan).includes(current)?button('Remove','移除来源'):''}</div>
    ${s.pair?window.energyPairs.evidence(s,true):''}
     ${window.energyQH.source(result?.qh?.sources[current])}
    <div class="en-facts">${pair('组成',s.composition)}${pair('程序',s.program)}${pair('能量类型',s.energyKind)}
    ${pair('E / Eh',fmt(s.energy,9))}${pair('G / Eh',fmt(s.gibbs,9))}${pair('H / Eh',fmt(s.enthalpy,9))}
    ${pair('频率',s.freqOK?'已核实':'未核实')}${pair('虚频 / cm⁻¹',s.imaginary?.length?s.imaginary.join('，'):s.freqOK?'无':'—')}
    ${Object.entries(fields).filter(([k])=>!missing.includes(k)).map(([k,l])=>pair(l,k==='standard'?standards[r[k]]:r[k])).join('')}</div>
    ${s.issue?`<p class="en-bad">${esc(s.issue)}</p>`:''}
    ${(s.warnings||[]).map(t=>`<p class="en-note">${esc(t)}</p>`).join('')}
    ${missing.length&&!example?`<h3>人工核实</h3><p class="en-note">只补充有依据的缺项。不确定请留空。原始压力不等于自由能标准态声明。</p>
     <div class="en-manual">${missing.map(k=>k==='standard'?select('M'+k,fields[k],options(standards,m[k]||'')):field('M'+k,fields[k],m[k]??'')).join('')}</div>`:''}`;
   if($('#enRemove'))bind('Remove',()=>{delete sources[current];focusId='';promptBox.close();render();detail()});
   if($('#enOne'))bind('One',()=>{
    promptBox.close();
    if(Object.keys(m).length)confirmReplace('重新读取会移除这条记录的人工补充信息，读取后请再次核实。',()=>batch([current],read,true));
    else batch([current],read,true);
   });
   if(j)bind('Job',async()=>{
    try{
     const opening=$('#enJob');
     const job=(await api('archive')).rows.find(v=>same(j,v));
     if(!job)throw Error('本机未找到相同账号、编号与批次的原作业。');
     if(!promptBox.open||$('#enJob')!==opening||current!==focusId)return;
     promptBox.close();recordedJob(job);
     modal.querySelector('.dlgfoot').insertAdjacentHTML('beforeend',button('Back','返回反应路径','primary'));
     bind('Back',mount);
    }catch(e){fail(promptBox,e)}
   });
   bind('Apply',async()=>{
    const manual={};
    for(const k of missing){
     const value=$('#enM'+k).value.trim();
     if(!value)continue;
     if(numeric.includes(k)&&!Number.isFinite(Number(value)))return fail(promptBox,Error('请填写有效数字。'));
     manual[k]=numeric.includes(k)?Number(value):value;
    }
    try{
     const key=current;
     const picker=$('#enPick');
     await compute({[key]:{...s,manual}},fresh().plan);
     if(!promptBox.open||s!==sources[current]||$('#enPick')!==picker)return;
     s.manual=manual;promptBox.close();message('已记录人工核对的条件。原日志保持不变。');render();
    }catch(e){fail(promptBox,e)}
   });
  }
  draw();
 }
 function openSet(pi){
  const group=step().parts[pi];
  if(!group?.members.length)return window.openConform();
  if(group.members.length>20)return message('请先缩小当前组分至 20 个构象以内。');
  const picked=Object.fromEntries(used(plan).map(k=>[k,sources[k]]));
  const rows=group.members.map(m=>sources[m.id]);
  const files=rows.map(s=>geometryFiles.get(s.pair?.freq?.sha256||s.fingerprint)).filter(Boolean);
  window.openConform({base:{plan:structuredClone(plan),sources:structuredClone(picked),position:[ci,si,pi],ti},
   example,files,jobs:rows.map(s=>s.job).filter(Boolean),apply:next=>{
    if(!alive()||step().parts[pi]!==group)throw Error('原方案已变化，请重新打开。');
    const snapshot={data:structuredClone(data),example,ti,metric};
    if(example)tutorialRestore=snapshot;else priorConform=snapshot;
    data={...data,plan:next.plan,sources:{...sources,...next.sources}};
    ({plan,sources}=data);if(!example)draft=data;
    confirmedFor=plan.qh?.competition?.confirmed?basis():'';
    message('已同步当前组分及使用同一构象集合的状态。原始来源仍保留，可撤销应用。');
    render();
   }});
 }
 function editor(){
  const c=cur(),s=step(),chs=plan.channels,entry=Object.entries(sources);
  const strip=c.steps.map((v,i)=>`<button class="en-step ${v.kind}" data-s="${i}" aria-pressed="${i===si}" title="${esc(v.name)}">${esc(v.name||'状态 '+(i+1))}${v.kind==='ts'?' ‡':''}</button>`).join('<span aria-hidden="true">›</span>');
  const pick=(q,m)=>'<option value="">选择计算来源…</option>'+entry.map(([id,x])=>opt(id,summary(x)+(x.issue?' · 需复核':''),m?.id)).join('');
  $('#enEdit').innerHTML=`<div class="en-row">${field('Channel','通道名称',c.name)}${select('ChannelPick','切换通道',chs.map((v,i)=>opt(i,(i+1)+' / '+chs.length,ci)).join(''))}</div>
   <div class="en-flex">${button('AddChannel','＋ 通道')}${button('Copy','复制通道')}${button('DelChannel','删除')}</div>
   <div class="en-path">${strip}</div>
   <div class="en-flex">${button('Min','＋ 稳定态')}${button('TS','＋ 过渡态')}</div>
   <div class="en-line"></div>
   <div class="en-row">${field('Step','当前状态',s.name)}${select('Kind','驻点类型',options({min:'稳定态',ts:'过渡态'},s.kind))}</div>
   <div class="en-flex">${button('Prev','← 前移')}${button('Next','后移 →')}${button('Delete','删除状态')}</div>
   <div class="en-parts">${(s.parts.length?s.parts:[part()]).map((q,i)=>`<div class="en-part">
     <div class="en-flex"><b>组分 ${i+1}</b><span class="en-spacer"></span><label>计量 × <input aria-label="计量系数" type="number" min="1" max="999" class="field" data-count="${i}" value="${esc(q.count)}"></label>
     ${q.members.length?`<button class="link" data-conform="${i}">叠合</button>`:''}
     <button class="link" data-delpart="${i}" ${s.parts.length?'':'disabled'}>移除</button></div>
     ${[...q.members,null].map((m,k)=>`<div class="en-member">
      <select class="field" aria-label="组分 ${i+1} ${m?'构象 '+(k+1):'添加构象'}" data-src="${i}:${k}">
       ${pick(q,m).replace('选择计算来源…',!m&&k?'＋ 添加构象…':'选择计算来源…')}</select>
       ${m?`<button class="link" data-show="${m.id}">核对</button>
       <div class="en-sub"><label>简并度 <input class="field" type="number" min="1" max="100000" data-deg="${i}:${k}" value="${esc(m.deg)}"></label>
       <span data-weight="${i}:${k}"></span><button class="link" data-drop="${i}:${k}">移除</button></div>`:''}</div>`).join('')}
     </div>`).join('')}</div>
   <div class="en-flex">${button('AddPart','＋ 添加组分')}${button('Zero','设为零点')}</div>
   <p class="en-note">不同分子分成多个组分求和。同一组分的多条记录按构象处理，E 取最低值，G 按简并度作玻尔兹曼加权。</p>`;
  const on=(k,fn)=>{$('#en'+k).onchange=e=>{fn(e.target.value);render()}};
  on('Channel',v=>c.name=v.trim()||'通道 '+(ci+1));on('Step',v=>s.name=v.trim()||'状态 '+(si+1));
  on('ChannelPick',v=>{ci=+v;si=0});on('Kind',v=>s.kind=v);
  // Retain the same reference object through reordering and deletions.
  function alter(fn){
   const [a,b]=plan.reference,old=chs[a],ref=old.steps[b];
   fn();
   plan.reference=chs.includes(old)&&old.steps.includes(ref)?[chs.indexOf(old),old.steps.indexOf(ref)]:[0,0];
   if(!chs.includes(old)||!old.steps.includes(ref))message('原零点已删除，已改用首通道首态。');
   render();
  }
  function add(copy){
   const next=channel(chs.length);
   if(copy)next.steps=structuredClone(c.steps);
   if(plan.qh)plan.qh.competition.degeneracies.push(null);
   chs.push(next);ci=chs.length-1;si=0;render();
  }
  bind('AddChannel',()=>add(false));bind('Copy',()=>add(true));
  $('#enCopy').disabled=$('#enAddChannel').disabled=chs.length>=6;
  $('#enDelChannel').disabled=chs.length===1;
  bind('DelChannel',()=>confirmReplace('删除当前通道？',()=>alter(()=>{
   if(plan.qh)plan.qh.competition.degeneracies.splice(ci,1);
   chs.splice(ci,1);ci=Math.max(0,ci-1);si=0;
  })));
  $('#enEdit').querySelectorAll('[data-s]').forEach(el=>el.onclick=()=>{si=+el.dataset.s;editor();weights()});
  for(const [id,kind] of [['Min','min'],['TS','ts']]){
   bind(id,()=>alter(()=>{c.steps.splice(++si,0,node(kind==='ts'?'TS'+si:'INT'+si,kind))}));
   $('#en'+id).disabled=c.steps.length>=18;
  }
  function move(n){alter(()=>{c.steps.splice(si,1);si+=n;c.steps.splice(si,0,s)})}
  bind('Prev',()=>move(-1));bind('Next',()=>move(1));
  $('#enPrev').disabled=si===0;$('#enNext').disabled=si===c.steps.length-1;
  $('#enDelete').disabled=c.steps.length===1;
  bind('Delete',()=>alter(()=>{c.steps.splice(si,1);si=Math.min(si,c.steps.length-1)}));
  bind('AddPart',()=>{if(!s.parts.length)s.parts.push(part());s.parts.push(part());render()});
  $('#enAddPart').disabled=s.parts.length>=32;
  bind('Zero',()=>{plan.reference=[ci,si];render()});
  const box=$('.en-parts');
  const idx=v=>v.split(':').map(Number);
  box.onclick=e=>{
   const d=e.target.dataset;
   if(d.conform!=null)return openSet(+d.conform);
   if(d.show)return detail([d.show]);
   if(d.delpart!=null)s.parts.splice(+d.delpart,1);
   else if(d.drop){const [i,k]=idx(d.drop);s.parts[i].members.splice(k,1)}
   else return;
   render();
  };
  box.onchange=e=>{
   const d=e.target.dataset,v=e.target.value;
   if(!s.parts.length)s.parts.push(part());
   if(d.count!=null)s.parts[+d.count].count=Number(v);
   if(d.deg){const [i,k]=idx(d.deg);s.parts[i].members[k].deg=Number(v)}
   if(d.src){
    const [i,k]=idx(d.src),ms=s.parts[i].members;
    if(!v)ms.splice(k,1);
    else if(ms.some((m,j)=>j!==k&&m.id===v))message('同一构象请只选一次，如有简并请填写简并度。');
    else{ms[k]=member(v);focusId=v}
   }
   render();
  };
 }

 function settings(){
  const refs=plan.channels.map((c,i)=>c.steps.map((s,j)=>opt(i+':'+j,c.name+' · '+s.name,plan.reference.join(':'))).join('')).join('');
  $('#enOptions').innerHTML=`<div class="en-opts">
   ${select('Metric','纵轴',options({G:'ΔG',E:'ΔE'},metric))}
   ${select('Unit','单位',['kcal/mol','kJ/mol','Eh'].map(u=>opt(u,u,plan.unit)).join(''))}
   ${select('Ref','共同零点',refs)}
   ${select('Standard','自由能标准态',options({native:'原标准态','1M':'换算至 1 mol/L'},plan.standard))}
   </div><div class="en-opts sub">${field('Title','图题',plan.title)}
   ${field('Temps','温度扫描 / K',plan.temperatures.join(', '))}
   ${select('Temp','当前温度',opt(-1,'原始温度',ti)+plan.temperatures.map((v,i)=>opt(i,v+' K · 估算',ti)).join(''))}</div>
   <div class="en-flex qh-mode">${button('QH',plan.qh?'校正设置':'低频校正与选择性')}
   <span>${plan.qh?'当前显示原温度下的校正结果':'按完整频率表校正自由能，比较竞争通道'}</span>
   ${plan.qh?'<button class="link" id="enQHOff">关闭校正</button>':''}</div>`;
  $('#enTemps').disabled=$('#enTemp').disabled=!!plan.qh;
  bind('QH',()=>window.energyQH.configure(plan,example,cfg=>{
   plan.qh=cfg;ti=-1;metric='G';
   confirmedFor=cfg.competition.confirmed?basis():'';
   render();
  }));
  if(plan.qh)bind('QHOff',()=>{delete plan.qh;confirmedFor='';ti=-1;render()});
  $('#enTemps').placeholder='例如 273, 298, 323';
  $('#enTemps').maxLength=360;
  $('#enMetric').onchange=e=>{metric=e.target.value;draw()};
  $('#enRef').onchange=e=>{plan.reference=e.target.value.split(':').map(Number);render()};
  $('#enUnit').onchange=e=>{plan.unit=e.target.value;render()};
  $('#enTitle').onchange=e=>{plan.title=e.target.value.trim()||'反应能量剖面';draw()};
  $('#enStandard').onchange=e=>{plan.standard=e.target.value;render()};
  $('#enTemps').onchange=e=>{
   const v=e.target.value.trim(),ts=v?v.split(/[,，、\s]+/).map(Number):[];
   if(ts.length>31||new Set(ts).size!==ts.length||ts.some(t=>!Number.isFinite(t)||t<1||t>5000)){
    e.target.value=plan.temperatures.join(', ');message('温度需为 1 至 5000 K，用逗号分隔，最多 31 个不同的温度。');return;
   }
   plan.temperatures=ts;ti=ts.length?0:-1;render();
  };
  $('#enTemp').onchange=e=>{ti=Number(e.target.value);draw()};
 }
 function weights(){
  for(const x of root.querySelectorAll('[data-weight]')){
   const [i,k]=x.dataset.weight.split(':');
   const w=view()?.channels[ci].steps[si].parts[i]?.members[k]?.weight;
   x.textContent=Number.isFinite(w)?'占比 '+fmt(w*100,1)+'%':'占比待核实';
  }
 }
 function draw(){
  if(!alive()||!result)return;
  const v=view(),n=plan.unit==='Eh'?6:2,channels=v.channels;
  const label=metric==='G'?'自由能':'电子能';
  const sourcesHere=used(plan).map(k=>sources[k]);
  const ref=channels[plan.reference[0]].steps[plan.reference[1]];
  const base=ref.parts[0]?.members[0]?.id,src=sources[base];
  const st=plan.standard==='1M'?'1 mol/L':standards[src?.manual?.standard||src?.standard]||'原标准态';
  const subtitle=[example?'教学示例 · 模拟数据':'',data.imported?'本地方案':'',label,
   metric==='G'&&v.mixedTemperatures?'多温度 · 请逐步核对':metric==='G'&&v.temperature?v.temperature+' K · '+st:'',
   ti>=0&&metric==='G'?'定 H、S 近似':'',
   metric==='G'&&result.qh?'Truhlar '+plan.qh.cutoff+' cm⁻¹ · 缩放 '+plan.qh.scale:'',
   sourcesHere.some(s=>s.pair)?(metric==='G'?'单点能 + 频率热校正':'单点能'):'',
   sourcesHere.some(s=>s.origin==='作业摘要')?'含未复核摘要':'',
   sourcesHere.some(s=>Object.keys(s.manual||{}).length)?'含人工核对条件':''].filter(Boolean).join('　');
  function choose(i,j,open=true){
   ci=i;si=j;editor();weights();
   const ids=step().parts.flatMap(q=>q.members.map(m=>m.id));
   if(open&&ids.length)detail([...new Set(ids)],cur().name+' · '+step().name,[i,j]);
  }
  const paths=channels.map(c=>({name:c.name,steps:c.steps.map(s=>({name:s.name,kind:s.kind,value:s['delta'+metric],barrier:s['forward'+metric]}))}));
  $('#enAnalysis').innerHTML=window.energyQH.render(result,sources);
  for(const b of root.querySelectorAll('[data-qsource]'))b.onclick=()=>detail([b.dataset.qsource]);
  graph=null;
  const plot=$('#enPlot');
  if(paths.some(c=>c.steps.some(s=>Number.isFinite(s.value)))){
   graph=window.energyGraph({channels:paths,metric,unit:plan.unit,reference:plan.reference,title:plan.title,subtitle,precision:n,onSelect:choose});
   graph.svg.style.setProperty('--en-width',graph.svg.getAttribute('width')+'px');
   plot.replaceChildren(graph.svg);
  }else{
   const none=!used(plan).length;
   plot.innerHTML=`<div class="en-blank">${icon(none?'Workflow':'Activity')}<h3>${none?'建立第一条反应路径':'暂时无法绘制 Δ'+metric}</h3>
    <p>${none?'选择状态，为每个组分指定计算来源。<br>可先打开教学示例，查看两条竞争路径。':esc(v.issues.join(' ')||'请查看下表的核对原因。')}</p>
    ${none?button('Start',Object.keys(sources).length?'核对计算来源':'选择本地日志','primary'):metric==='G'&&channels.some(c=>c.steps.some(s=>Number.isFinite(s.deltaE)))?button('UseE','查看 ΔE','primary'):''}</div>`;
   if($('#enStart'))bind('Start',()=>Object.keys(sources).length?detail():$('#enFiles').click());
   if($('#enUseE'))bind('UseE',()=>{metric='E';$('#enMetric').value='E';draw()});
  }
  const msgs=[...new Set([...result.warnings,...v.warnings,...v.issues])];
  const rows=channels.map((c,i)=>c.steps.map((s,j)=>{
   const warn=[...new Set([...s.issues,...s.warnings])];
   const keys=['deltaE','deltaG','forward'+metric,'reverse'+metric];
   function cell(key){
    const value=fmt(s[key],n);
    return s.baseline&&key.endsWith('G')&&Number.isFinite(s.baseline[key])?
     `<small class="qh-old">${fmt(s.baseline[key],n)} → </small>${value}`:value;
   }
   return `<tr data-row="${i}:${j}" class="${s.kind}"><td>${esc(c.name)}</td><td><button class="link" data-focus="${i}:${j}">${esc(s.name)}${s.kind==='ts'?' ‡':''}</button></td>
    ${keys.map((key,k)=>`<td class="${k===(metric==='G'?1:0)?'en-highlight':''}">${cell(key)}</td>`).join('')}
    <td>${warn.length?`<details><summary>${s.issues.length?'复核':'提示'} · ${warn.length}</summary>${warn.map(w=>'<p>'+esc(w)+'</p>').join('')}</details>`:'<span class="en-good">可比</span>'}</td></tr>`;
  }).join('')).join('');
  $('#enTable').innerHTML=`<div class="en-caption">${graph?'点击能级查看来源。':''}${result.qh?'自由能列按校正前 → 校正后显示。':''}正向与逆向能垒分别相对紧邻的前、后稳定态计算。单位 ${esc(plan.unit)}</div>
   ${msgs.map(x=>`<div class="en-note">${esc(x)}</div>`).join('')}
   <div class="en-scroll"><table><thead><tr><th>通道</th><th>状态</th><th>ΔE</th><th>ΔG</th><th>正向 Δ${metric}‡</th><th>逆向 Δ${metric}‡</th><th>核对</th></tr></thead><tbody>${rows}</tbody></table></div>
   <p class="en-note">虚频数用于筛查。请结合过渡态振动方向及 IRC 端点确认连接关系。保存方案可继续编辑，文件含计算数值及作业标识，不含日志正文。</p>`;
  for(const b of root.querySelectorAll('[data-focus]'))b.onclick=()=>choose(...b.dataset.focus.split(':').map(Number),false);
  controls();weights();
 }
 async function render(){
  if(!alive())return;
  const id=++revision;
  if(plan.qh?.competition.confirmed&&basis()!==confirmedFor){
   plan.qh.competition.confirmed=false;confirmedFor='';
   message('起点、过渡态或计算条件已改变，请重新确认竞争通道假设。');
  }
  $('#enAnalysis').replaceChildren();
  result=null;graph=null;
  settings();editor();controls();
  $('#enPlot').innerHTML='<div class="en-caption">正在核对来源与参考态…</div>';
  $('#enTable').replaceChildren();
  try{
   const selected=Object.fromEntries(used(plan).map(k=>[k,sources[k]]));
   const r=await compute(selected,plan);
   if(!alive()||revision!==id)return;
   result=r;draw();
  }catch(e){
   if(alive()&&revision===id){
    $('#enPlot').innerHTML=`<p class="en-bad">${esc(e.message)}</p>`;
    graph=null;result=null;controls();
   }
  }
 }
 const first=!draft;
 if(fromConform){
  const snapshot={data:structuredClone(data),example:false,ti:-1,metric:'G'};
  if(fromConform.example)tutorialRestore=snapshot;else priorConform=snapshot;
  swap(fromConform.data,fromConform.example);
  metric=fromConform.metric;
 }else draft=data;
 mount();
 if(fromConform){message('已载入保留的构象、简并度和筛选记录。可点「撤销构象应用」恢复原方案。');return}
 if(incoming){pairs(incoming);return}
 if(first&&selection.length)await run(async()=>{
  const n=await archive();
  message(`已载入 ${n} 份正常结束的作业摘要。${n<selection.length?'已跳过共用、变更或超出 256 项的记录。':''}选好组分后可补读完整日志。`);
 });
 else message(first?'请从本地导入日志，或打开教学示例。':'已恢复本次会话的路径。在“计算来源”中可添加当前筛选的作业。');
};
})();

