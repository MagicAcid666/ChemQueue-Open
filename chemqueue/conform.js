(()=>{
'use strict';
const groups={R:'反应物 R',A:'TS · A',B:'TS · B',C:'TS · C',PA:'产物 A',PB:'产物 B',PC:'产物 C'};
const tags={candidate:'疑似重复',different:'不同构象',review:'待核对',incompatible:'条件不同'};
const decisions={left:'保留左侧',right:'保留右侧',keep:'均独立',later:'暂缓'};
const fmt=(n,d=3)=>Number.isFinite(n)?n.toFixed(d):'—';
const pct=n=>Number.isFinite(n)?fmt(n*100,2)+'%':'—';
const code=i=>'K'+String(i+1).padStart(2,'0');
const button=(id,text,p=false)=>`<button class="btn small ${p?'primary':''}" id="cf${id}">${text}</button>`;
const select=(choices,choice)=>Object.entries(choices).map(([k,s])=>`<option value="${k}" ${k===choice?'selected':''}>${s}</option>`).join('');
const cache=new Map();
const remember=item=>{
 cache.set(item.sha256,item);
 if(cache.size>40)cache.delete(cache.keys().next().value);
};
async function upload(file,live){
 if(!file.size||file.size>48*1024*1024)throw Error('请选择不超过 48 MiB 的非空文件。');
 let token='';
 try{
  for(let i=0;i<file.size;i+=1048576){
   if(!live())throw Error('已停止读取。');
   const chunk=await new Promise((ok,no)=>{
    const rd=new FileReader();rd.onload=()=>ok(rd.result.split(',')[1]);rd.onerror=()=>no(Error('文件读取失败'));
    rd.readAsDataURL(file.slice(i,i+1048576));
   });
   const p=await api('cfUpload',{chunk,token,offset:String(i),size:String(file.size),name:file.name});
   if(p.item)return p.item;
   token=p.token;
  }
  throw Error('文件不完整。');
 }catch(e){
  if(token)await api('cfUpload',{token,abort:'1'}).catch(()=>{});
  throw e;
 }
}
function save(record){
 const a=document.createElement('a');
 a.href=URL.createObjectURL(new Blob([JSON.stringify(record,null,2)],{type:'application/json'}));
 a.download='ChemQueue-构象筛选记录.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),3000);
}
window.openConform=function({jobs=[],base=null,apply=null,files=[],example=false}={}){
 const box=promptBox;
 const position=base?.position;
 const current=base&&base.plan.channels[position[0]].steps[position[1]];
 const members=current?.parts[position[2]].members;
 const signature=list=>JSON.stringify(list.map(m=>[m.id,m.deg??1]).sort(([a],[b])=>a.localeCompare(b)));
 const copies=base?base.plan.channels.flatMap(c=>c.steps.flatMap(s=>s.parts)).filter(p=>signature(p.members)===signature(members)).length:0;
 const expected=members?.map(m=>{
  const s=base.sources[m.id];
  const sha=(s.pair?[s.pair.freq.sha256,s.pair.opt.sha256]:[s.fingerprint]).filter(x=>/^[a-f0-9]{64}$/.test(x));
  const remote=s.pair?.remote;
  const stage=remote?{stage:'freq',batch:remote.batch,folder:remote.folder,manifest:remote.manifest,sha256:s.pair.freq.sha256}:null;
  const job=s.job?.user&&s.job.id&&(!s.pair||stage)?{...s.job,stage}:null;
  return {sha,deg:m.deg,name:s.name,job};
 });
 const missingFingerprint=expected?.some(e=>!e.sha.length);
 const paths=base?expected.map(e=>e.job).filter(Boolean):jobs.filter(j=>j?.user&&j.id&&!j.active&&j.flag==='normal'&&j.report?.path);
 let items=[],actions=[],history=[],threshold=.2,standard='',confirmed=false,focus='',
    result=null,view=null,busy=false,sim=example,tab='overlay',notices=[];
 const original=base?base.plan.channels[position[0]].name+' / '+current.name+' / 组分 '+(position[2]+1):'';
 show(box,'构象叠合与去重',`<div id="cfRoot">
  <div class="cf-line cf-head">
   <div id="cfCount"></div><span class="cf-gap"></span>
   ${paths.length&&!demo?button('Archive','读取项目日志 · '+paths.length):''}
   ${button('Local',icon('FolderOpen')+'本地文件',true)}
   ${!base?button('Example','教学示例'):''}
   ${button('Undo','撤销')}${button('Clear','清空')}
   <input type="file" id="cfFiles" hidden multiple accept=".log,.out,.gout,.xyz,.gjf,.com,.txt">
  </div>
  <div id="cfInfo" role="status"></div><div id="cfWarn"></div><div id="cfBody"></div>
 </div>`,`<span class="cf-gap" id="cfFoot"></span>${cancel}${button('Export','导出筛选记录')}${button('Apply',base?'应用到当前方案':'送入能垒图',true)}`,'cf-dialog');
 const root=$('#cfRoot'),body=$('#cfBody'),info=$('#cfInfo');
 const live=()=>root.isConnected&&box.open;
 const error=e=>{if(live()){fail(box,e);box.querySelector('.error').scrollIntoView({block:'nearest'})}};
 const link=(id,fn)=>{const b=$('#cf'+id);if(b)b.onclick=fn};
 const dispose=()=>{view?.destroy();view=null};
 box.addEventListener('close',dispose,{once:true});
 function status(){
  const n=result?Object.keys(result.excluded).length:0;
  $('#cfCount').innerHTML=items.length?`<b>保留 ${items.length-n} / ${items.length}</b>　<span>${n} 份已排除</span>${sim?'<em>教学示例 · 模拟能量</em>':''}`:'<b>从同一物种的末态结构开始</b>';
  $('#cfUndo').disabled=busy||!history.length;
  $('#cfClear').disabled=busy||!items.length;
  $('#cfExport').disabled=busy||!result;
  $('#cfApply').disabled=busy||!result?.final;
  $('#cfFoot').textContent=base?'将同步更新 '+copies+' 处相同构象集合':sim?'示例与个人方案分开':'原始文件保持不变';
  if($('#cfExample'))$('#cfExample').disabled=busy||sim;
  $('#cfLocal').disabled=busy||sim||!!missingFingerprint;
  if($('#cfArchive'))$('#cfArchive').disabled=busy||sim||!!missingFingerprint;
 }
 function snapshot(){
  return {items:items.slice(),actions:actions.slice(),threshold,standard,confirmed,focus,sim,notices:notices.slice(),tab};
 }
 function restore(s){
  ({items,actions,threshold,standard,confirmed,focus,sim,notices,tab}=s);
 }
 function payload(){
  return {items:items.map(x=>base?{...x,source:undefined}:x),base,threshold,standard,confirmed,actions};
 }
 async function run(fn,log=true){
  if(busy||!live())return;
  const old=snapshot(),previous=result;
  busy=true;status();root.inert=true;
  box.querySelector('.error').textContent='';
  info.textContent='正在核对结构与计算条件…';
  let err=null;
  try{
   await fn();
   if(!live())return;
   const complete=!expected||expected.every((entry,i)=>items.some(x=>x.linkedIndex===i&&entry.sha.includes(x.sha256)));
   if(expected&&complete)items=items.slice().sort((a,b)=>a.linkedIndex-b.linkedIndex);
   result=complete&&items.length?await api('cfAnalyze',{data:JSON.stringify(payload())}):null;
   if(!live())return;
   await render();
   if(log){history.push(old);if(history.length>32)history.shift()}
  }catch(e){
   if(live()){restore(old);result=previous;err=e;await render().catch(()=>{})}
  }finally{
   if(live()){root.inert=false;busy=false;status();info.textContent='';if(err)error(err)}
  }
 }
 function reset(){items=[];actions=[];threshold=.2;standard='';confirmed=false;focus='';notices=[];sim=example;tab='overlay'}
 function attach(item){
  if(expected){
   if(!expected.some(e=>e.sha.includes(item.sha256)))throw Error('指纹不属于当前组分，未加载。');
   // A shared stage can describe several pair entries. Retain the individual
   // source names and degeneracies, then let the server check double-counting.
   expected.forEach((e,i)=>{
    if(!e.sha.includes(item.sha256)||items.some(x=>x.linkedIndex===i))return;
    items=[...items,{...item,name:e.name,linkedIndex:i,deg:e.deg??1,slot:item.role==='ts'?'A':'R'}];
   });
   remember(item);
   return;
  }
  if(items.length>=20)throw Error('最多同时比较 20 份结构。');
  remember(item);
  items=[...items,{...item,deg:1,slot:item.role==='ts'?'A':'R'}];
 }
 async function read(list,remote=false){
  notices=[];
  for(const [i,x] of list.entries()){
   if(!live())return;
   if(items.length>=20){notices.push('已达 20 份上限，其余文件未读取。');break}
   info.textContent=`正在读取 ${i+1} / ${list.length} · ${x.name||x.id}`;
   try{
    const item=remote?(await api('cfArchive',{user:x.user,id:x.id,runKey:x.runKey||'',...(base&&x.stage||{})})).item:await upload(x,live);
    attach(item);
   }catch(e){notices.push((x.name||x.id)+' · '+e.message)}
  }
  confirmed=false;
 }
 link('Local',()=>$('#cfFiles').click());
 $('#cfFiles').onchange=e=>{
  const list=[...e.target.files];e.target.value='';if(list.length)run(()=>read(list));
 };
 link('Archive',()=>run(()=>read(paths,true)));
 link('Example',()=>run(async()=>{
  const rows=await api('cfExample');reset();sim=true;items=rows;
  for(const x of rows)remember(x);
 }));
 link('Clear',()=>run(reset));
 link('Undo',()=>run(()=>restore(history.pop()),false));
 link('Export',()=>{if(result)save(result.record)});
 link('Apply',async()=>{
  if(!result?.final||busy)return;
  if(!base&&!sim&&window.hasEnergyDraft()&&!$('#cfReplace')?.checked){
   $('#cfReplaceBox').hidden=false;$('#cfReplaceBox').scrollIntoView({block:'nearest'});return;
  }
  try{
   if(apply){apply(result.final);box.close()}
   else{
    const metric=result.stats[1].levels.some(x=>x.delta!=null)?'G':'E';
    box.close();await window.openEnergy([],null,{data:result.final,example:sim,metric});
   }
  }catch(e){error(e)}
 });
 function optionRows(){
  const before=result?.stats[0]?.weights,after=result?.stats[1]?.weights;
  return `<div class="cf-table"><table><thead><tr><th>编号 · 计算来源</th><th>位置</th><th>简并度</th><th>G / Eh</th><th>原权重</th><th>现权重</th><th>保留代表</th><th></th></tr></thead><tbody>${items.map((x,i)=>{
   const removed=result?.excluded[i]!=null;
   const s=base?base.sources[members[i].id]:x.source;
   return `<tr class="${removed?'cf-out':''}">
    <td><b>${code(i)}</b> ${esc(x.name)}<small>${x.atoms.length} 原子 · ${esc(s?[s.method,s.basis,s.temperature?s.temperature+' K':'',s.standard||s.manual?.standard||standard||'标准态待核实'].filter(Boolean).join(' / '):'仅结构')}</small>
      <details><summary>来源与提示</summary><code>${esc(x.sha256)}</code>${x.notes.map(n=>`<p>${esc(n)}</p>`).join('')}</details></td>
    <td>${base?esc(current.name):`<select aria-label="${code(i)} 位置" class="field" data-cf-slot="${i}">${select(groups,x.slot)}</select>`}</td>
    <td><input aria-label="${code(i)} 简并度" class="field" type="number" min="1" max="100000" data-cf-deg="${i}" value="${x.deg}"></td>
    <td>${fmt(s?.gibbs,7)}</td><td>${pct(before?.[i])}</td><td><b>${pct(after?.[i])}</b></td>
    <td>${removed?'→ '+code(result.excluded[i]):code(i)}</td>
    <td>${base?'':`<button class="link" data-cf-drop="${i}">移出</button>`}</td></tr>`;
  }).join('')}</tbody></table></div>`;
 }

 function stats(){
  const [before,after]=result.stats;
  if(!after)return '<p class="cf-muted">暂未计算热力学权重，请查看上方提示。</p>';
  const digits=result.unit==='Eh'?7:3;
  const cells=(...xs)=>xs.map(n=>`<td>${fmt(n,digits)}</td>`).join('');
  const rows=after.levels.map((x,i)=>{
   const pre=before.levels[i];
   return `<tr><td>${esc('通道 '+(x.ci+1)+' · '+x.name)}</td>
    ${cells(pre.delta,x.delta,pre.barrier,x.barrier)}
    <td>${fmt(pre.g,8)}</td><td>${fmt(x.g,8)}</td></tr>`;
  });
  const issues=[...new Set(after.levels.flatMap(s=>s.issues))];
  const n=result.final?.plan.channels.length||0;
  return `<div class="cf-line"><h3>自由能与首步分支</h3><span class="cf-muted">${esc(result.unit)} · ${after.temperature?fmt(after.temperature,2)+' K':'按各来源温度'}${base?.plan.qh?' · 低频校正后':''}</span></div>
    <div class="cf-table"><table><thead><tr><th>状态</th><th>原 ΔG</th><th>现 ΔG</th><th>原 ΔG‡</th><th>现 ΔG‡</th><th>原 G / Eh</th><th>现 G / Eh</th></tr></thead>
    <tbody>${rows.join('')}</tbody></table></div>
    <p class="cf-muted">ΔG 相对方案零点，ΔG‡ 为相邻前向能垒。缺值表示不适用或依据不足。</p>
    ${n>1?`<label class="cf-consent"><input type="checkbox" id="cfConfirm" ${confirmed?'checked':''}> 已确认通道共用反应物、首步竞争、前因子相同，${base?.plan.qh?'沿用方案的路径简并度':'各路径简并度均为 1'}。分支估计不能直接视为实验产率。</label>
    ${confirmed?`<div class="cf-shares">${Array.from({length:n},(_,i)=>`<div>通道 ${i+1}　${pct(before.shares[i])} → <b>${pct(after.shares[i])}</b></div>`).join('')}</div>
     <p class="cf-muted">${esc(after.block||before.block||'')}</p>`:''}`:''}
    ${issues.length?`<details><summary>需要核对 · ${issues.length} 条</summary>${issues.map(t=>`<p>${esc(t)}</p>`).join('')}</details>`:''}`;
 }
 function entry(){
  return `<div class="cf-blank"><div>${icon('Layers')}</div><h3>${base?'按原始日志指纹匹配构象':'叠合末态结构，核对重复计算'}</h3>
   <p>${base?esc(original)+(missingFingerprint?'。作业摘要缺少原件指纹，请先返回能垒图点击「补读所用日志」。':'。请载入当前组分的原始日志。远程配对读取已核验的频率日志，本地可选择优化或频率日志。'):'选择 Gaussian / ORCA 日志，或导入 XYZ、GJF、COM 只做结构比较。每次最多 20 份，每份不超过 48 MiB。'}</p>
   ${base?expected.map(e=>`<p>${items.some(x=>e.sha.includes(x.sha256))?'✓ 已匹配':'待载入'}　${esc(e.name)} · ${esc(e.sha[0]?.slice(0,12)||'无指纹，请先补读所用日志')}</p>`).join(''):
   `<p>先指定反应位置，再看重原子位移与关键二面角。只有你确认后，才会调整构象权重。</p>${button('Try','试一试 · 丁烷构象示例')}`}
  </div>`;
 }
 const key=p=>p.a+':'+p.b;
 const active=p=>actions.find(d=>key(d)===key(p));
 function switchTab(t){
  tab=t;
  $('#cfOver').hidden=t!=='overlay';
  $('#cfReport').hidden=t!=='stats';
  for(const b of root.querySelectorAll('[data-cf-tab]'))b.setAttribute('aria-pressed',String(b.dataset.cfTab===tab));
  if(t==='overlay')view?.draw?.();
 }
 async function render(){
  dispose();
  const warn=$('#cfWarn');
  warn.innerHTML=[...notices,result?.issue].filter(Boolean).map(t=>`<p>${esc(t)}</p>`).join('');
  if(!result){
   body.innerHTML=entry();link('Try',()=>$('#cfExample').click());return;
  }
  const pairs=[...result.pairs].sort((a,b)=>Number(b.status==='candidate')-Number(a.status==='candidate'));
  const currentPair=pairs.find(p=>key(p)===focus)||pairs[0];
  const hasGaps=items.some((x,i)=>{
    const s=base?base.sources[members[i].id]:x.source;
    return s?.gibbs!=null&&!s.standard&&!s.manual?.standard;
  });
  if(!currentPair)tab='stats';
  body.innerHTML=`<div class="cf-line cf-switch">
    <button data-cf-tab="overlay" ${currentPair?'':'disabled'}>叠合核对 · ${pairs.filter(p=>p.status==='candidate').length} 对候选</button>
    <button data-cf-tab="stats">构象权重与能垒</button><span class="cf-gap"></span>
    <label>重原子 RMSD ≤ <input class="field" id="cfThreshold" type="number" min="0.01" max="0.5" step="0.01" value="${threshold}"> Å</label>
   </div>
   <section id="cfOver">
    <div class="cf-line"><label class="cf-pair-label">同组配对
      <select class="field" id="cfSelect">${pairs.map(p=>`<option value="${key(p)}" ${p===currentPair?'selected':''}>${code(p.a)} ↔ ${code(p.b)} · ${tags[p.status]} · ${fmt(p.rmsd)} Å ${active(p)?' · '+decisions[active(p).action]:''}</option>`).join('')}</select></label>
      <span id="cfFlag"></span><span class="cf-gap"></span>${button('Next','下一对')}</div>
    <div id="cfView"></div><div id="cfMetrics"></div><div id="cfMap"></div>
    <div class="cf-line cf-actions">${button('Left','保留左侧',true)}${button('Right','保留右侧',true)}${button('Keep','均独立') }${button('Later','暂缓')}
    <select class="field" aria-label="排除原因" id="cfReason"><option value="geometry">重复几何</option><option value="retry">重复计算</option></select>
    <span id="cfDecision"></span></div>
   </section>
   <section id="cfReport"><div id="cfStats">${stats()}</div></section>
   <div class="cf-line cf-team"><h3>构象集合</h3>
   <span class="cf-muted">${base?esc(original):'同位置内比较，R 为各通道共用起点'}</span>
   ${hasGaps?`<label>缺失标准态 <select class="field" id="cfStandard">${select({'':'待核实',atm:'确认 1 atm',M:'确认 1 mol/L'},standard)}</select></label>`:''}</div>
   ${result.clusters.length?`<div class="cf-chips" id="cfClusters">组内两两符合阈值，点击核对 ${result.clusters.map((g,k)=>`<button data-group-pair="${g[0]}:${g[1]}">候选组 ${k+1} · ${g.map(code).join(' / ')}</button>`).join('')}</div>`:''}
   ${optionRows()}
   <p class="cf-muted">权重按同一组分计算，简并度须按物理含义填写。排除只影响此方案。编号对应原导入顺序，坐标和原名不写入筛选记录。</p>
   <label id="cfReplaceBox" class="warn" hidden><input type="checkbox" id="cfReplace"> 已确认用筛选后的构象创建新图，替换当前草稿。可在能垒页撤销。请再次点击「送入能垒图」。</label>`;
  root.querySelectorAll('[data-cf-tab]').forEach(b=>b.onclick=()=>switchTab(b.dataset.cfTab));
  switchTab(tab);
  if($('#cfConfirm'))$('#cfConfirm').onchange=e=>run(()=>{confirmed=e.target.checked});
  $('#cfThreshold').onchange=e=>run(()=>{threshold=Number(e.target.value)});
  if($('#cfStandard'))$('#cfStandard').onchange=e=>run(()=>{standard=e.target.value;confirmed=false});
  for(const b of root.querySelectorAll('[data-cf-deg],[data-cf-slot]'))b.onchange=()=>run(()=>{
    const slot=b.dataset.cfSlot!=null,i=Number(b.dataset.cfSlot??b.dataset.cfDeg);
    if(slot&&actions.some(a=>a.a===i||a.b===i))throw Error('请先撤销涉及此构象的选择。');
    items[i]={...items[i],...(slot?{slot:b.value}:{deg:Number(b.value)})};
    if(slot)focus='';
    confirmed=false;
  });
  for(const b of root.querySelectorAll('[data-cf-drop]'))b.onclick=()=>run(()=>{
   const i=Number(b.dataset.cfDrop);
   items.splice(i,1);
   actions=actions.filter(d=>d.a!==i&&d.b!==i).map(d=>({...d,a:d.a>i?d.a-1:d.a,b:d.b>i?d.b-1:d.b}));
   focus='';confirmed=false;
  });
  if(!currentPair)return;
  const picker=$('#cfSelect');
  for(const chip of root.querySelectorAll('[data-group-pair]'))chip.onclick=()=>run(()=>{
   focus=chip.dataset.groupPair;tab='overlay';
  },false).then(()=>{if(live())$('#cfSelect')?.scrollIntoView({block:'nearest'})});
  picker.onchange=()=>run(()=>{focus=picker.value},false);
  link('Next',()=>run(()=>{focus=key(pairs[(pairs.indexOf(currentPair)+1)%pairs.length])},false));
  $('#cfNext').disabled=pairs.length<2;
  const {a,b}=currentPair;focus=key(currentPair);
  const d=await api('cfPair',{data:JSON.stringify({...payload(),detail:[a,b]})});
  if(!live()||!picker.isConnected)return;
  const action=active(d);
  $('#cfFlag').innerHTML=`<span class="cf-badge ${d.status}">${tags[d.status]}${d.provisional?' · 仅按编号预览':''}</span>`;
  const names=[a,b].map(i=>code(i)+' · '+items[i].name);
  view=window.conformView($('#cfView'),items[a].atoms,d,names);
  $('#cfMetrics').innerHTML=`<div class="cf-facts">${[['重原子 RMSD',d.rmsd],['重原子最大位移',d.max],['氢最大位移',d.hydrogen],['ΔE',d.de],['ΔG',d.dg]].map(([s,n],i)=>`<div><small>${s}</small><b>${fmt(n,i<3?4:3)}</b> ${i<3?'Å':'kcal/mol'}</div>`).join('')}</div>
     <p>${esc(d.reason)} <span class="cf-muted">能量差按右减左，使用原始能量。</span></p>`;
  $('#cfMap').innerHTML=d.order.length?`<details><summary>原子映射 · ${d.order.length} 个原子　关键二面角 · ${d.dihedrals.length} 个${d.dihedrals.length?'　最大变化 '+fmt(d.dihedrals[0].delta,1)+'°':''}　反射拟合 ${fmt(d.mirror)} Å</summary>
   <div class="cf-chips">${d.dihedrals.map(t=>`<button data-mark="${t.ids.join(',')}">${t.ids.join('–')}　${fmt(t.a,1)}° → ${fmt(t.b,1)}°</button>`).join('')}</div>
   <div class="cf-chips">${d.order.map((k,i)=>`<button data-mark="${i+1}">${items[a].atoms[i][0]}${i+1} → ${k}</button>`).join('')}</div></details>`:'';
  for(const chip of root.querySelectorAll('[data-mark]'))chip.onclick=()=>view.highlight(chip.dataset.mark.split(',').map(Number));
  $('#cfDecision').textContent=action?'已选 · '+decisions[action.action]:'尚未排除';
  $('#cfReason').hidden=d.same||d.status!=='candidate';
  if(!d.same&&action?.why)$('#cfReason').value=action.why;
  for(const act of ['left','right','keep','later']){
   const id=act[0].toUpperCase()+act.slice(1);
   const exclude=act==='left'||act==='right';
   $('#cf'+id).disabled=exclude?d.status!=='candidate':(d.same||d.status==='incompatible')&&act==='keep';
   link(id,()=>run(()=>{
    const why=d.same?'repeat':$('#cfReason').value||'geometry';
    actions=[...actions.filter(x=>key(x)!==focus),{a,b,action:act,why}];
    confirmed=false;
   }));
  }
 }
 status();
 run(async()=>{
  if(!expected||missingFingerprint)return;
  if(expected.length>20)throw Error('当前组分超过 20 份结构。');
  if(example){
   const sample=await api('cfExample');
   for(const x of sample)remember(x);
   if(expected.some(e=>!e.sha.some(hash=>cache.has(hash))))
    notices.push('此示例没有可叠合的配套坐标。请从「项目与结果」打开「构象叠合与去重」体验丁烷示例。');
  }
  for(const x of expected){
   const found=x.sha.map(k=>cache.get(k)).find(Boolean);
   if(found)attach(found);
  }
  if(items.length<expected.length&&files.length)await read(files);
 },false);
};
})();

