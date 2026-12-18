// Snapshot checks are intentionally local, per dialog and per source × stage.
(()=>{
'use strict';
const title=s=>s.channel+' · '+s.name;
const format=(x,n=5)=>Number.isFinite(x)?x.toFixed(n):'—';
const job=j=>[j.user,j.id,j.runKey||'无实例标识'].join(' / ');
const labels={temperature:'温度 / K',pressure:'压力 / atm',method:'方法',basis:'基组',standard:'原标准态',
 solvent:'溶剂模型',dispersion:'色散',thermal:'热校正',charge:'电荷',multiplicity:'自旋多重度',
 program:'程序',composition:'组成',energyKind:'能量类型',freqOK:'频率已核实',energy:'E / Eh',enthalpy:'H / Eh',gibbs:'G / Eh'};
const items=s=>s.parts.flatMap(p=>p.members.map(m=>m.id));
const list=a=>a.length?'<ul>'+a.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul>':'';
const summary=doc=>{
 const p=doc.params;
 const tags=[(doc.example?'教学 · ':'')+(doc.imported?'导入 · ':'')+'Δ'+p.metric+' / '+p.unit,
  '零点 '+p.zero,p.standard==='1M'?'统一到 1 mol/L':'原标准态',
  p.scan!=null?p.scan+' K · 定 H、S':p.method?p.method+' · '+p.cutoff+' cm⁻¹ × '+p.scale:'原始热化学'];
 return tags.map(x=>' <span>'+esc(x)+'</span>').join('');
};
function launch(request,position,matrix){
 // A separate native dialog keeps edits in the underlying source form intact.
 if($('#lnApp'))return;
 const box=document.createElement('dialog');
 document.body.append(box);
 box.addEventListener('close',()=>box.remove(),{once:true});
 show(box,'结果追溯与变更检查',`<div id="lnApp"><div id="lnTools"></div>
  <div class="ln-message" role="status" id="lnStatus"></div><div id="lnResult"></div></div>`,
  '<span class="ln-foot">仅本机 · SHA-256 核对只覆盖本次所选文件，不修改方案、日志或旧包。</span>'+cancel,'ln-dialog');
 const root=$('#lnApp'), checks=new Map();
 let data=null, selected='', busy=false;
 const alive=()=>box.open&&box.isConnected;
 const note=(s,bad=false)=>{if(alive()){const el=$('#lnStatus');el.textContent=s;el.classList.toggle('ln-warn',bad)}};
 async function run(msg,fn){
  if(busy)return;
  busy=true;note(msg);root.inert=true;lockBox(box,true);
  try{await fn()}catch(e){note(e.message||String(e),true)}
  finally{busy=false;root.inert=false;lockBox(box,false)}
 }
 const checkKey=(scope,id,stage,hash)=>JSON.stringify([scope,id,stage,hash]);
 function mismatched(row){
  return items(row).some(id=>Object.entries(data.doc.sources[id].files).some(([stage,file])=>
   checks.get(checkKey(matrix?data.base:'now',id,stage,file.sha256))===false));
 }
 function tools(){
  const {doc,history}=data, m=data.matrix;
  const old=$('#lnLabel')?.value??doc?.title??'';
  const options=history.map(h=>`<option value="${esc(h.id)}" ${(data.base||data.saved)===h.id?'selected':''}>
   ${esc(h.label)} · ${esc(fmtDate(h.at))}${h.hasZip?' · ZIP':''} · ${esc(h.id.slice(0,6))}</option>`).join('');
  $('#lnTools').innerHTML=`${matrix?`<div class="ln-matrix"><b>${esc(m.stage.toUpperCase())} · ${esc(job(m))}</b>
    ${m.conflict?'<p class="ln-warn">作业路径有冲突，请重查原始文件。</p>':''}
    ${!history.length?' <p>尚未核对。'+(!m.runKey?'缺少实例标识，不能仅按编号关联。':m.stage.startsWith('irc')?'IRC 步骤没有对应的能垒配对文件。':'暂无同一账号和作业实例的能级记录。请从能垒图保存对应快照。')+'</p>':''}
   </div>`:`<div class="ln-actions">
    <label>本机快照名<input id="lnLabel" maxlength="80" class="field" value="${esc(old)}" placeholder="如：优化后第一版"></label>
    <label>关联能垒复核包<select id="lnBundle" class="field" ${demo?'disabled':''}>
     <option value="none">暂不关联</option><option value="pick">选择旧 ZIP 并核对</option><option value="recent">核对最近导出的 ZIP</option></select></label>
    <button class="btn primary" id="lnSave">保存新快照</button>
   </div>`}
   ${history.length?`<div class="ln-actions ln-select">
    <label>${matrix?'关联快照':'旧快照'}<select id="lnBase" class="field">${options}</select></label>
    <button class="btn" id="lnCompare">${matrix?'查看关联能级':'与当前图对照'}</button>
   </div>`:matrix?'':'<p class="ln-muted">暂无快照。先保存本图，修改方案后再选旧快照对照。</p>'}`;
  if(!matrix)$('#lnSave').onclick=()=>run('正在重新计算并保存…',async()=>{
   const next=await api('lineageSave',{...request,label:$('#lnLabel').value,bundle:$('#lnBundle').value});
   if(!next)return note('已取消，未保存快照。');
   if(!alive())return;
   data=next;tools();showResult();
   note('已保存本机快照 · '+next.saved.slice(0,6)+'。核对状态仅在本窗口有效。');
  });
  if(history.length)$('#lnCompare').onclick=()=>run('正在按作业、步骤和摘要对照…',async()=>{
   const next=await api(matrix?'lineageMatrix':'lineageCompare',{...request,base:$('#lnBase').value});
   if(!alive())return;
   data=next;
   if(matrix)selected='';
   tools();showResult();note('');
  });
 }
 function zipInfo(){
  const doc=data.before||data.doc;
  if(!doc?.zip)return '';
  const f=doc.zip;
  return `<details class="ln-zip"><summary>${data.before?'旧快照':'已选快照'} · 已关联复核包 · ${esc(f.sha256.slice(0,14))}…</summary>
   <div>${esc(f.path)}</div><code>SHA-256 ${esc(f.sha256)}</code>
   <p>保存时已核对脱敏数值和来源记录，不证明文件作者或账号。整包上次核对 ${esc(fmtDate(f.at))}。</p>
   <button class="btn small" id="lnZip">重选 ZIP 核对整包</button></details>`;
 }
 function showResult(){
  const {doc,diff,matches}=data;
  if(!doc){$('#lnResult').innerHTML='';return}
  const rows=doc.levels.filter(s=>!matches||items(s).some(id=>Object.hasOwn(matches,id)));
  if(!rows.some(s=>s.key===selected))selected=(rows.find(s=>position&&s.pos.join()==position.join())||rows[0])?.key;
  const changed=diff?Object.keys(diff.affected).length:0;
  const header=data.history.find(v=>v.id===data.base);
  $('#lnResult').innerHTML=`<div class="ln-caps">${summary(doc)}</div>
   ${doc.imported?'<p class="ln-muted">导入记录按方案重算。请用原件核对来源和人工补全。</p>':''}
   ${header?`<div class="ln-comparison">
    <b>${esc(header.label)} · ${esc(header.id.slice(0,6))}</b>
    ${diff?`<span id="lnCount">${changed} 个能级需重查 · ${rows.length-changed} 个无差异 · 移除 ${diff.removed.length} 个</span>
      ${list(diff.params)}${list(diff.removed.map(s=>'已移除 · '+s))}`:' · '+rows.length+' 个关联能级'}</div>`:''}
   ${zipInfo()}
   <div class="ln-grid"><div id="lnLevels" role="group" aria-label="追溯能级"></div><section id="lnEvidence"></section></div>`;
  if($('#lnZip'))$('#lnZip').onclick=()=>run('请选择原 ZIP…',async()=>{
   const result=await api('lineageCheckZip',{base:data.base||data.saved,example:doc.example?'1':'0'});
   note(result?'已重新核对，整包 SHA-256 一致。':'已取消，未核对。');
  });
  function navigate(){
   const nav=$('#lnLevels'),scroll=nav.scrollTop;
   nav.innerHTML=rows.map(r=>{
    const fail=mismatched(r), changed=!!diff?.affected[r.key];
    const msg=fail?'原件不符':changed?'需重查':diff?'无差异':r.kind==='ts'?'过渡态':'稳定态';
    return `<button data-ln-level="${r.key}" aria-pressed="${selected===r.key}">
      <span>${esc(title(r))} <small>${r.pos[0]+1}.${r.pos[1]+1}</small></span><small>Δ${doc.params.metric} ${format(r.values['delta'+doc.params.metric],3)}</small>
      <b class="${fail||changed?'ln-warn':''}">${msg}</b></button>`;
   }).join('');
   nav.scrollTop=scroll;
   for(const b of nav.querySelectorAll('button'))b.onclick=()=>{
    selected=b.dataset.lnLevel;navigate();
   };
   const row=rows.find(r=>r.key===selected);
   if(!row)return;
   const old=data.before?.levels.find(r=>r.key===row.key);
   const delta=diff?.affected[row.key]||[];
   $('#lnEvidence').innerHTML=`<h3>${esc(title(row))}</h3>
    ${delta.length?`<div class="ln-deltas"><strong>旧图 → 当前图</strong>${list(delta)}</div>`:''}
    ${mismatched(row)?'<p class="ln-warn">所选文件与记录不符，请核对来源。当前图仍使用原记录。</p>':''}
    ${old?`<details class="ln-past"><summary>查看旧快照的来源与数值</summary>
      <div class="ln-caps">${summary(data.before)}</div>${evidence(old,data.before,data.base)}</details>`:''}
    ${evidence(row,doc,matrix?data.base:'now')}`;
   const panel=$('#lnEvidence');
   panel.scrollTop=0;
   for(const el of panel.querySelectorAll('[data-ln-check]')){
    el.onchange=()=>{
     const file=el.files[0];el.value='';
     if(!file)return;
     run('正在本机计算文件 SHA-256…',async()=>{
      if(!file.size||file.size>64*1024*1024)throw Error('原件核对支持 1 B 到 64 MiB 的日志。');
      const digest=await crypto.subtle.digest('SHA-256',await file.arrayBuffer());
      if(!alive())return;
      const sha=Array.from(new Uint8Array(digest),v=>v.toString(16).padStart(2,'0')).join('');
      const ok=sha===el.dataset.lnHash;
      checks.set(el.dataset.lnCheck,ok);
      const past=panel.querySelector('.ln-past')?.open, y=panel.scrollTop;
      navigate();
      if(past)panel.querySelector('.ln-past').open=true;
      panel.scrollTop=y;
      note(el.dataset.lnStage+' · '+file.name+' · SHA-256 '+(ok?'一致':'不符，实测 '+sha),!ok);
     });
    };
   }
  }
  navigate();
  const nav=$('#lnLevels'), active=nav.querySelector('[aria-pressed=true]');
  if(active)nav.scrollTop=active.offsetTop-nav.offsetTop;
 }
 function evidence(row,doc,scope){
  const {metric,unit}=doc.params, v=row.values;
  const values=['Δ'+metric+' '+format(v['delta'+metric]),'正向 '+format(v['forward'+metric]),'逆向 '+format(v['reverse'+metric])];
  return `<div class="ln-values">${esc(values.join('　·　')+' '+unit)}</div>
   ${row.parts.map((p,i)=>p.members.map((m,j)=>{
    const s=doc.sources[m.id], c=s.correction, manual=Object.entries(s.manual);
    const files=Object.entries(s.files).map(([stage,f])=>{
     const key=checkKey(scope,m.id,stage,f.sha256),ok=checks.get(key);
     return `<div class="ln-file"><b>${stage.toUpperCase()}</b><span>${esc(f.name)}</span>
      <span class="${ok===false?'ln-warn':ok?'ln-ok':'ln-muted'}">${ok===false?'原件不符':ok?'已核对':'尚未核对'}</span>
      <label class="btn small">选择原件<input type="file" accept=".out,.log,.gout" aria-label="核对 ${stage.toUpperCase()} 原件"
       data-ln-check="${esc(key)}" data-ln-stage="${stage.toUpperCase()}" data-ln-hash="${esc(f.sha256)}"></label>
      <code>${esc(f.sha256)}</code>
      ${f.method?`<small>${esc(f.method)} / ${esc(f.basis)} · E ${format(f.energy,9)} Eh</small>`:''}
     </div>`;
    }).join('');
    return `<article class="ln-source"><h4>组分 ${i+1} × ${p.count}　·　构象 ${j+1}　·　简并度 ${m.deg}</h4>
     <strong>${esc(s.label)}</strong> <span class="ln-muted">${esc(s.origin)}</span>
     ${s.job.user?'<div>'+esc(job(s.job))+'</div>':''}
     ${s.remote.workdir?`<details><summary>归档 · 批次 ${esc(s.remote.batch)}</summary>
      ${esc(s.remote.workdir)}<code>清单 ${esc(s.remote.manifest)}</code></details>`:''}
     ${data.matches&&Object.hasOwn(data.matches,m.id)?'<b>'+esc(data.matches[m.id])+'</b>':''}
     ${files||(doc.example?'<p class="ln-muted">教学模拟数值，无原始日志。</p>':'<p class="ln-muted">尚未核对 · 缺少原始日志 SHA-256。</p>')}
     <p>人工补全　${manual.length?manual.map(([k,x])=>esc(labels[k]||k)+' = '+esc(x)).join(' · '):'无'}</p>
     ${c?'<p>低频校正　'+(c.issue?esc(c.issue):'ΔG '+format(c.delta,9)+' Eh · '+esc(c.low.length)+' 个低频模式')+'</p>':''}
     <details><summary>计算条件与原始值</summary>
      ${list(Object.entries(s.fields).map(([k,x])=>(labels[k]||k)+'　'+(x===true?'是':x===false?'否':x??'—')))}</details>
    </article>`;
   }).join('')).join('')||'<p>此能级尚未选择来源。</p>'}`;
 }
 return run('正在整理证据…',async()=>{
  data=await api(matrix?'lineageMatrix':'lineageView',request);
  if(alive()){tools();showResult();note('')}
 });
}
window.openLineage=(request,position)=>launch(request,position,false);
window.matrixLineage=request=>launch(request,null,true);
})();

