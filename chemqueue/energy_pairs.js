/* On-demand stage import. A selection never changes the user's graph before review. */
(()=>{
'use strict';
const stages=['opt','freq','sp'];
const fmt=(v,n=9)=>Number.isFinite(v)?v.toFixed(n):'—';
const option=(v,t,selected=false)=>`<option value="${v}"${selected?' selected':''}>${esc(t)}</option>`;
const method=r=>r.method+'/'+r.basis;
const sourceName=s=>s.name+(s.job?' · '+s.job.user+' / '+s.job.id:'');
const tagState=k=>k==='ts'?'过渡态':'稳定态';
const standard=k=>({atm:'1 atm',M:'1 mol/L'}[k]||'未声明标准态');
const match=(a,b)=>a&&b&&a.user===b.user&&a.id===b.id&&a.runKey===b.runKey;
// Old plans predate the per-mode evidence in the pair's provenance digest.
// Upgrade in place only after all three files and the same archive match.
function sameSource(old,fresh){
 if(!old.pair||!fresh.pair)return false;
 if(old.pair.provenance===fresh.pair.provenance)return true;
 if(old.vibration||!fresh.vibration||old.name!==fresh.name||old.origin!==fresh.origin||
    old.pair.target!==fresh.pair.target||old.fingerprint!==fresh.fingerprint)return false;
 if((old.job||fresh.job)&&!match(old.job,fresh.job))return false;
 if(['batch','workdir','manifest','folder'].some(k=>old.pair.remote?.[k]!==fresh.pair.remote?.[k]))return false;
 return stages.every(k=>old.pair[k].sha256===fresh.pair[k].sha256&&old.pair[k].name===fresh.pair[k].name);
}
function evidence(s,open=false){
 const p=s.pair,f=p.freq,sp=p.sp;
 return `<div class="ep-evidence">
  <div class="ep-level"><b>频率</b><span>${esc(method(f))}</span><small>${esc(f.solvent)} · ${esc(f.dispersion)}</small></div>
  <div class="ep-level"><b>单点</b><span>${esc(method(sp))}</span><small>${esc(sp.solvent)} · ${esc(sp.dispersion)}</small></div>
  <div class="ep-calc">
   <span>E 单点<b>${fmt(sp.energy)}</b></span><i>+</i>
   <span>G 频率 − E 频率<b>${fmt(f.gibbs-f.energy)}</b></span><i>=</i>
   <span>G 组合 / Eh<b>${fmt(s.gibbs)}</b></span>
  </div>
  <div class="ep-meta">E 频率 ${fmt(f.energy)}　G 频率 ${fmt(f.gibbs)} Eh</div>
  <div class="ep-meta">${esc(s.composition)} · 电荷 ${esc(s.charge)} · 多重度 ${esc(s.multiplicity)} · ${s.imaginary.length} 个虚频 · 最大偏差 ${fmt(p.deviation,5)} Å</div>
  <div class="ep-meta">${esc(f.temperature)} K · ${f.pressure==null?'未报告压力':'压力 '+esc(f.pressure)+' atm'} · ${standard(s.manual?.standard||f.standard)}${s.manual?.standard?'（人工确认）':''} · ${esc(f.thermal)}</div>
  <details ${open?'open':''}><summary>${p.remote?'导入时已核对远程归档':'本地文件摘要'} · SHA-256</summary>
  ${p.remote?`<small>批次 #${esc(p.remote.batch)} · ${esc(p.remote.workdir)}</small><code>清单 ${esc(p.remote.manifest)}</code>`:
  '<small>根据本地三份日志计算，未对照服务器清单。</small>'}
  ${stages.map(k=>`<small>${esc(p[k].name)}</small><code>${esc(p[k].sha256)}</code>`).join('')}
  </details></div>`;
}
function groups(files){
 const map=new Map();
 for(const file of files){
  const m=/^(.+)\.(opt|freq|sp)\.log$/i.exec(file.name);
  if(!m)throw Error('未识别 '+file.name+'。请选择同名前缀的 .opt.log、.freq.log、.sp.log。');
  if(!file.size||file.size>48*1024**2)throw Error(file.name+' 为空或超过 48 MiB。');
  if(!map.has(m[1]))map.set(m[1],{name:m[1],files:{}});
  const entry=map.get(m[1]),key=m[2].toLowerCase();
  if(entry.files[key])throw Error('同名阶段有多份，无法确定来源 · '+file.name);
  entry.files[key]=file;
 }
 return [...map.values()];
}
async function upload(group,live,read64){
 const missing=stages.filter(k=>!group.files[k]);
 if(missing.length)throw Error('缺少 '+missing.map(k=>group.name+'.'+k+'.log').join('、'));
 let token='';
 try{
  for(const stage of stages){
   const file=group.files[stage];
   for(let i=0;i<file.size;i+=1048576){
    if(!live())throw Error('已中止读取。');
    const chunk=await read64(file.slice(i,i+1048576));
    if(!live())throw Error('已中止读取。');
    const result=await api('energyPairUpload',{name:file.name,size:String(file.size),offset:String(i),token,chunk});
    if(result.source)return result.source;
    token=result.token;
   }
  }
  throw Error('未读到完整配对。');
 }catch(e){if(token)await api('energyPairUpload',{token,abort:'1'}).catch(()=>{});throw e}
}
const fetchRemote=async ref=>{
 const {batch,folder,user,id,runKey,manifest}=ref;
 return (await api('energyPairRemote',{batch,folder,user,id,runKey,...(manifest?{manifest}:{})})).source;
};
function open({incoming,steps,read64,apply,sources}){
 show(promptBox,'频率与单点配对',`<section id="epRoot">
  <div class="ep-intro"><b>G 组合 = E 单点 + (G 频率 − E 频率)</b><p>逐个核对优化收敛、振动模式、元素顺序和电荷自旋。三步结构对齐后最大偏差须 ≤ 0.02 Å。</p></div>
  <div class="ep-bar"><button class="btn small" id="epBrowse">${icon('FolderOpen')}本地三步日志</button>
   <input type="file" multiple hidden accept=".log" id="epFiles">
   <button class="btn small" id="epFrom">${icon('Server')}已归档作业</button></div>
  <section hidden id="epRemote"></section>
  <p class="ep-meta" id="epNotice" role="status">一次最多核对 32 组。每组选择同名前缀的 .opt.log、.freq.log、.sp.log，单份上限 48 MiB。</p>
  <div id="epPairs"></div>
  <p class="ep-meta">请核对每个状态的归属。已填写的位置不会被覆盖，也可选择“仅加入来源”再编辑组分或构象。标准态缺失时需按原计算确认，换算至 1 mol/L 请用图表中的标准态选项。</p>
 </section>`,cancel+'<button class="btn primary" id="epUse" disabled>确认并绘图</button>','wide ep-window');
 const root=$('#epRoot'),list=$('#epPairs'),notice=$('#epNotice'),chooser=$('#epFiles'),panel=$('#epRemote'),ok=$('#epUse');
 const live=()=>root.isConnected&&modal.open&&promptBox.open;
 const entries=[],used=new Set(steps.flatMap((s,i)=>s.parts.some(p=>p.members.length)?[String(i)]:[]));
 let busy=false;
 function pending(value){
  busy=value;
  for(const b of [$('#epBrowse'),$('#epFrom'),$('#epRead')])if(b)b.disabled=value;
  list.inert=value;
  ok.disabled=value||!entries.length;
 }
 function problem(text){
  const p=document.createElement('p');p.className='en-bad';p.textContent=text;list.append(p);
 }
 function append(source){
  const p=source.pair;
  const existing=Object.values(sources).find(s=>sameSource(s,source));
  const upgrading=existing&&!existing.vibration&&source.vibration;
  if(existing?.manual)source.manual={...existing.manual};
  if(entries.some(x=>x.src.pair.provenance===p.provenance))throw Error('这组日志已在列表中。');
  const conflict=Object.values(sources).find(s=>s.pair&&match(s.job,source.job)&&!sameSource(s,source));
  if(conflict)throw Error('同一作业的记录已变化，请先在计算来源中核对，不能覆盖原值。');
  const choices=steps.flatMap((s,i)=>s.kind===p.target&&!used.has(String(i))?[i]:[]);
  const label=source.name.split(/[_ .-]/)[0].toUpperCase();
  const assigned=new Set(entries.map(x=>x.select.value));
  const suggested=choices.find(i=>!assigned.has(String(i))&&steps[i].name.toUpperCase()===label)??
    choices.find(i=>!assigned.has(String(i)));
  const card=document.createElement('article');card.className='ep-card';
  card.innerHTML=`<div class="ep-name"><b>${esc(sourceName(source))}</b><span>${tagState(p.target)} · 已核验</span></div>
    ${upgrading?'<p class="ep-meta">三份日志摘要均与旧方案一致。确认后将为原来源补齐频率表。</p>':''}
    ${evidence(source)}
    ${source.warnings.filter(w=>!w.includes('原文未明确')).map(w=>`<p class="ep-meta">${esc(w)}</p>`).join('')}
    <div class="ep-dest"><label>放入当前通道<select class="field" data-ep-slot>
    ${option('',upgrading?'补齐原来源':'仅加入来源')+choices.map(i=>option(i,(i+1)+' · '+steps[i].name,!upgrading&&i===suggested)).join('')}</select></label>
    ${!source.standard?`<label>确认原始标准态<select class="field" data-ep-standard>${option('','暂不确认 · ΔG 留空')+option('atm','1 atm',source.manual?.standard==='atm')+option('M','1 mol/L',source.manual?.standard==='M')}</select></label>`:''}
    <button class="link" data-ep-remove>移除</button></div>`;
  const x={src:source,select:card.querySelector('[data-ep-slot]'),standard:card.querySelector('[data-ep-standard]')};
  entries.push(x);list.append(card);
  card.querySelector('[data-ep-remove]').onclick=()=>{entries.splice(entries.indexOf(x),1);card.remove();pending(false)};
 }
 async function load(items,local){
  if(busy||!items.length)return;
  if(items.length>32){fail(promptBox,Error('一次最多核对 32 组，请分批选择。'));return}
  pending(true);promptBox.querySelector('.error').textContent='';
  let errors=0;
  for(const [i,it] of items.entries()){
   if(!live())return;
   notice.textContent=`正在核对 ${i+1} / ${items.length} · ${it.name||it.file||it.id}${local?'':'，从服务器只读核对日志与清单…'}`;
   try{
    const src=local?await upload(it,live,read64):await fetchRemote(it);
    if(!live())return;
    append(src);
   }catch(e){
    if(!live())return;
    errors++;problem((it.name||it.file||it.id)+' · '+e.message);
   }
  }
  if(live()){
   notice.textContent=`本次通过 ${items.length-errors} / ${items.length} 组${errors?'。未通过的组不会加入。原方案保留导入时的数据。':'。请确认状态位置与标准态。'}`;
   pending(false);
  }
 }
 $('#epBrowse').onclick=()=>chooser.click();
 chooser.onchange=()=>{
  const files=[...chooser.files];chooser.value='';
  if(!files.length)return;
  try{load(groups(files),true)}catch(e){fail(promptBox,e)}
 };
 $('#epFrom').onclick=async()=>{
  if(!panel.hidden){panel.hidden=true;return}
  pending(true);panel.hidden=false;panel.textContent='读取本机已结束的多步批次…';
  try{
   const data=await api('energyPairList');
   if(!live())return;
   if(!data.rows.length){panel.textContent='没有已离队、正常结束且包含单点的多步批次。可先刷新控制台，或使用本地三步日志。';return}
   panel.innerHTML=`<div>${data.rows.map((r,i)=>`<label><input type="checkbox" data-ep-job="${i}"><span>${esc(r.file)} · ${esc(r.project)}<small>#${esc(r.batch)}　${esc(r.user)} / ${esc(r.id)} · ${tagState(r.target)}</small></span></label>`).join('')}</div>
   <button class="btn small" id="epRead">核对勾选的作业</button>${data.more?' 最近 256 项。更早的请从批次详情进入。':''}`;
   $('#epRead').onclick=()=>{
    const selected=[...panel.querySelectorAll('input:checked')].map(el=>data.rows[+el.dataset.epJob]);
    if(!selected.length)return fail(promptBox,Error('请勾选已结束的作业。'));
    panel.hidden=true;load(selected,false);
   };
  }catch(e){if(live())panel.textContent=e.message}
  finally{if(live())pending(false)}
 };
 ok.onclick=async()=>{
  if(busy)return;
  try{
   const taken=new Set();
   const chosen=entries.map(x=>{
    const slot=x.select.value;
    if(slot&&taken.has(slot))throw Error('每个位置只能放入一组。其他构象请先选“仅加入来源”，再从组分编辑器添加。');
    if(slot)taken.add(slot);
    const src={...x.src,manual:{...x.src.manual}};
    if(x.standard){
     delete src.manual.standard;
     if(x.standard.value)src.manual.standard=x.standard.value;
    }
    return {src,slot};
   });
   pending(true);
   await apply(chosen,live);
   if(live())promptBox.close();
  }catch(e){if(live()){pending(false);fail(promptBox,e)}}
 };
 if(incoming)load([incoming],false);
}
window.energyPairs={open,evidence,sameSource};
})();

