'use strict';
(()=>{
 // Hartree energy (NIST CODATA 2022) x Avogadro constant, thermochemical kcal.
 const joules=4.359744722206e-18*6.02214076e23;
 const units={'kcal/mol':joules/4184,'kJ/mol':joules/1000,Eh:1};
 const finite=Number.isFinite, normText=x=>String(x||'').trim().replace(/\s+/g,' ').toLowerCase();
 const absolute=n=>finite(n)?n.toFixed(8):'—';
 const pathOf=j=>j.report?.path||j.batchLog||'';
 const modes=r=>r.hasFreq&&Array.isArray(r.imaginary)&&r.imaginary.every(x=>finite(x)&&x<0)?r.imaginary:null;
 const missing=r=>!r.composition||/(?:^| )X\d*(?: |$)/.test(r.composition);
 function source(j){
  const r=j.report||{};
  if(j.active)return '仍在队列';
  if(j.flag==='error'||r.status==='error')return '异常终止';
  if(j.flag!=='normal'||r.status!=='normal')return '待核实';
  if(!finite(r.energy)&&!finite(r.gibbs))return '未读到能量';
  if(!r.energyKind||!r.program)return '能量类型未知';
  return '';
 }
 function level(r){
  const route=normText(r.route);
  if(r.program==='ORCA')return route;
  // Keep known explicit basis sets and solvent specifications apart.
  const basis=route.match(/[\w()+-]\/([^\s]+)/)?.[1]||'';
  const solvent=route.match(/\bscrf\s*(?:=\s*(?:\([^)]*\)|\S+))?/)?.[0]||'';
  return [basis,solvent].filter(Boolean).join(' ');
 }
 function thermal(r){
  const q=r.quality||{},absent=[];
  if(q.mixed||q.modeIssue)return {note:'ΔG 条件或频率待核实'};
  const {temperature:t,pressure:p}=q;
  if([t,p].some(n=>n!=null&&(!finite(n)||n<=0)))return {note:'ΔG 温压异常'};
  if(t==null)absent.push('温度');
  if(p==null)absent.push('压力');
  let standard=String(q.standard||'').trim();
  if(/^1(?:\.0+)?\s*atm$/i.test(standard))standard='1 atm';
  if(/^1(?:\.0+)?\s*M$/.test(standard)||/^1(?:\.0+)?\s*mol\/l$/i.test(standard))standard='1 mol/L';
  if(!standard)absent.push('标准态');
  if(!q.thermal)absent.push('热校正方式');
  let scale='';
  if(r.program==='Gaussian'){
   const routes=[q.optRoute,r.route].filter(Boolean),values=new Set();
   for(const route of routes){
    const count=(route.match(/\bscale\b/gi)||[]).length;
    if(!count)continue;
    const m=route.match(/\bscale\s*=\s*([+]?(?:\d+\.?\d*|\.\d+)(?:[de][-+]?\d+)?)(?=$|[\s,)])/i);
    const n=m?Number(m[1].replace(/d/i,'e')):NaN;
    if(count!==1||!finite(n)||n<=0)return {note:'ΔG 缩放因子待核实'};
    values.add(n);
   }
   if(values.size>1)return {note:'ΔG 缩放因子不一致'};
   if(values.size)scale='Scale='+[...values][0];
   else if(!routes.length||routes.some(s=>s.length>=320))absent.push('缩放设置');
   else scale='Scale=1';
  }
  const key=JSON.stringify([t,p,standard,normText(q.thermal),scale]);
  const text=[t!=null?t+' K':'',p!=null?p+' atm':'',standard,q.thermal,scale].filter(Boolean).join(' · ');
  return {key,text,note:absent.length?'ΔG 缺少'+absent.join('、')+'，请核实':''};
 }
 function evaluate(jobs,checked,choice,unit,sort){
  const grouped=new Map(),pending=[];
  jobs.forEach((j,i)=>{
   const r=j.report||{},freq=modes(r),incomplete=missing(r);
   const issue=source(j)||(incomplete&&!checked?'组成待核对':'');
   const type=[r.program,r.energyKind,incomplete?'组成未知':r.composition,level(r)].filter(Boolean).join(' · ');
   const row={j,i,r,freq,type,issue};
   if(issue){pending.push(row);return}
   const id=normText(type);
   if(!grouped.has(id))grouped.set(id,[]);
   grouped.get(id).push(row);
  });
  const groups=[...grouped.values()].sort((a,b)=>b.length-a.length);
  const eligible=groups.flat(),ref=eligible.find(x=>String(x.i)===choice);
  const records=[];
  for(const [idx,group] of groups.entries()){
   const chosen=!ref||group.includes(ref);
   for(const x of group){
    x.group=idx+1;
    if(!chosen)x.issue='与参考分组不同';
    else if(group.length<2)x.issue='同组仅一项';
   }
   const thermalGroups=new Map();
   for(const x of group){
    if(!finite(x.r.gibbs))continue;
    const {key,text,note}=thermal(x.r);
    x.conditions=text;
    x.gNote=note;
    if(!key)continue;
    if(!thermalGroups.has(key))thermalGroups.set(key,{index:thermalGroups.size+1,rows:[]});
    const bin=thermalGroups.get(key);
    x.gGroup='G'+x.group+'.'+bin.index;
    x.gIndex=bin.index;
    bin.rows.push(x);
   }
   for(const [key,have] of [['energy',group.filter(x=>finite(x.r.energy))],
      ...Array.from(thermalGroups.values(),bin=>['gibbs',bin.rows])]){
    if(!chosen)continue;
    if(have.length<2||(ref&&!have.includes(ref))){
     if(key==='gibbs')for(const x of have){
      const reason=ref&&!have.includes(ref)?'与参考的 ΔG 条件不符或参考缺值':'ΔG 同条件仅一项';
      x.gNote=[x.gNote,reason].filter(Boolean).join(' · ');
     }
     continue;
    }
    const basis=ref||have.reduce((a,b)=>b.r[key]<a.r[key]?b:a);
    if(!finite(basis.r[key]))continue;
    for(const x of have){
     x[key]={value:(x.r[key]-basis.r[key])*units[unit],ref:basis.j};
    }
    const values=have.map(x=>x[key].value);
    const lo=values.reduce((a,b)=>Math.min(a,b),0),hi=values.reduce((a,b)=>Math.max(a,b),0);
    if(hi>lo)for(const x of have){
     const d=x[key];
     d.zero=100*(-lo)/(hi-lo);
     d.start=100*(Math.min(d.value,0)-lo)/(hi-lo);
     d.span=100*Math.abs(d.value)/(hi-lo);
    }
   }
   if(sort!=='original'){
    const score=x=>x[sort]?.value??Infinity;
    group.sort((a,b)=>(sort==='gibbs'?(a.gIndex??Infinity)-(b.gIndex??Infinity):0)||score(a)-score(b)||a.i-b.i);
   }
   records.push(...group);
  }
  records.push(...pending);
  return {records,eligible,groups,ref};
 }
 function download(records,unit){
  const header=['分组','项目','账号','作业 ID','任务','状态','计算程序','能量类型','元素组成','计算关键词','电子能 Eh','Gibbs 自由能 Eh',
   'ΔE '+unit,'电子能参考账号 / ID','ΔG '+unit,'自由能参考账号 / ID','虚频数','虚频 cm-1','末段解析','日志路径','说明','ΔG 分组','ΔG 条件'];
  const key=x=>x?keyFor(x.ref):'';
  const rows=records.map(({j,r,group,issue,energy,gibbs,freq,gGroup,gNote,conditions})=>[group,j.project,j.user,j.id,j.name,
   jobStatus[j.flag]||labels[j.state]||j.flag,r.program,r.energyKind,r.composition,r.route,finite(r.energy)?r.energy:null,
   finite(r.gibbs)?r.gibbs:null,energy?.value,key(energy),gibbs?.value,key(gibbs),freq?.length,freq,
   r.clipped?'是':'否',pathOf(j),[issue||(missing(r)?'组成未从日志确认':''),gNote].filter(Boolean).join(' · '),gGroup,conditions]);
  function cell(v){
   if(Array.isArray(v))return '"'+v.join(' ')+'"';
   let s=String(v??'');
   if(typeof v==='string'&&/^\s*[=+@-]/.test(v))s="'"+s;
   return '"'+s.replaceAll('"','""')+'"';
  }
  const csv=[header,...rows].map(row=>row.map(cell).join(',')).join('\r\n');
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob(['\uFEFF',csv],{type:'text/csv;charset=utf-8;'}));
  a.download='ChemQueue-结果对比.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
 }
 window.openComparison=function(jobs){
  if(!jobs?.length){toast('没有可对比的记录，请调整筛选条件。');return}
  show(modal,'计算结果对比',`<div id="cmpApp">
   <div class="cmp-actions">
    <label>相对能量单位<select class="field" id="cmpUnit"><option>kcal/mol</option><option>kJ/mol</option><option>Eh</option></select></label>
    <label>参考作业<select class="field" id="cmpRef"></select></label>
    <label>组内排序<select class="field" id="cmpOrder"><option value="gibbs">ΔG 从低到高</option><option value="energy">ΔE 从低到高</option><option value="original">原有顺序</option></select></label>
   </div>
   <div class="cmp-line"><span id="cmpCount"></span><button class="btn small" id="cmpRead">${icon('RefreshCw')}补读缺失信息</button></div>
   <div id="cmpSummary" class="muted"></div>
   <label id="cmpUnverified" hidden><input type="checkbox" id="cmpTrust">已人工核对组成，将组成未知的作业单独分组对比</label>
   <div id="cmpRows"></div>
   <p class="note">按程序、能量类型、元素组成及可识别的计算条件分组。ΔG 再按温压、标准态、热校正和可识别的缩放设置分组。条件同样缺失时仅供初筛。每列至少需要两项，色条仅在同组同列内可比。请另行核对电荷、自旋、方法、基组、溶剂和缺失条件。</p>
  </div>`,`<button class="btn" data-close>关闭</button><button class="btn" id="energyFromCompare">反应路径与能垒</button><button id="cmpExport" class="btn primary">${icon('Download')}导出对比 CSV</button>`,'cmp-dialog');
  $('#energyFromCompare').onclick=()=>window.openEnergy(jobs);
  const root=$('#cmpApp'),unit=$('#cmpUnit'),ref=$('#cmpRef'),order=$('#cmpOrder'),trust=$('#cmpTrust'),read=$('#cmpRead'),output=$('#cmpRows'),save=$('#cmpExport');
  const pathKey=j=>j.user+'\n'+pathOf(j);
  const duplicates=new Map();
  for(const j of (archiveRows.length?archiveRows:jobs))if(pathOf(j))duplicates.set(pathKey(j),(duplicates.get(pathKey(j))||0)+1);
  const blocked=j=>j.active?'仍在队列':!pathOf(j)?'无日志路径':!servers[j.user]?.online?'账号未连接':
   duplicates.get(pathKey(j))>1?'多条记录共用日志':'';
  const incomplete=j=>{
   const r=j.report||{};
   return j.flag!=='error'&&!blocked(j)&&(missing(r)||!r.program||!r.energyKind||!r.route||!finite(r.energy)||r.clipped||(r.hasFreq&&!finite(r.gibbs)));
  };
  const failures=new Map();
  let reading=false,done='';
  function draw(){
   if(!root.isConnected||!modal.open)return;
   const info=evaluate(jobs,trust.checked,ref.value,unit.value,order.value);
   const {records,eligible,groups}=info;
   ref.innerHTML='<option value="">各组 ΔE、ΔG 分别取最低值为零</option>'+eligible.map(x=>`<option value="${x.i}">${esc(folders.taskName(x.j))} · ${esc(x.j.user)} · ${esc(x.j.id)}</option>`).join('');
   ref.value=info.ref?String(info.ref.i):'';
   const number=n=>finite(n)?n.toFixed(unit.value==='Eh'?8:3):'—';
   const count=records.filter(x=>x.energy||x.gibbs).length;
   $('#cmpCount').textContent=`共 ${jobs.length} 项 · ${count} 项有相对值 · ${groups.length} 个分组`;
   const unread=jobs.filter(incomplete).length;
   read.disabled=reading||!unread;
   if(!reading)read.innerHTML=icon('RefreshCw')+`补读缺失信息 (${unread})`;
   read.title='依次读取已离队作业的日志，关闭窗口后停止后续读取。只更新本机摘要。';
   const unknown=eligible.concat(records.filter(x=>x.issue==='组成待核对')).some(x=>missing(x.r));
   $('#cmpUnverified').hidden=!unknown;
   $('#cmpSummary').textContent=[done,info.ref?'仅计算与参考作业同组且双方都有数据的差值。':'仅比较日志正常结束的离队作业，浅色标记对应参考值。',unknown?'部分日志未确认组成，请先补读。':'',count?'':'请勾选至少两项可比较的同组作业。'].filter(Boolean).join(' ');
   const relative=(x,key)=>{
    const d=x[key];
    if(!d)return '—';
    const base=d.ref===x.j;
    const bar=d.span==null?'':`<i class="cmp-range" aria-hidden="true" style="--zero:${d.zero}%;--start:${d.start}%;--span:${d.span}%"></i>`;
    return `<span class="cmp-delta${base?' cmp-base':''}" title="相对 ${esc(d.ref.name)} · ${esc(keyFor(d.ref))}">${number(d.value)}${base?' 基准':''}</span>${bar}`;
   };
   const rows=records.map(x=>{
    const {j,r,i,freq}=x,why=blocked(j);
    const freqLabel=freq?freq.length?freq.map(f=>f.toFixed(2)).join('，'):'0 个':'未读到';
    const hints=[x.issue||'正常结束',x.gGroup?'ΔG 组 '+x.gGroup:'',x.gNote,r.clipped?'末段解析':'',why&&why!==x.issue?why:''].filter(Boolean).join(' · ');
    return `<tr data-cmp-row="${i}"><td><b title="${esc(folders.taskHint(j))}">${esc(folders.taskName(j))}</b><small>${esc(j.user)} · ${esc(j.id)}</small></td>
     <td data-unit="电子能 · Eh">${absolute(r.energy)}</td><td data-unit="ΔE · ${unit.value}">${relative(x,'energy')}</td>
     <td data-unit="Gibbs · Eh">${absolute(r.gibbs)}</td><td data-unit="ΔG · ${unit.value}">${relative(x,'gibbs')}</td>
     <td data-unit="虚频 · cm⁻¹" class="cmp-freq${freq?.length?' failure':''}">${esc(freqLabel)}</td>
     <td><span>${esc(hints)}</span>${why?'':`<button class="link" data-cmp-read="${i}" ${reading?'disabled':''} title="${esc(pathOf(j))}">重读</button>`}
     ${failures.has(i)?`<small class="failure">${esc(failures.get(i))}</small>`:''}
     <details><summary>${x.group?'第 '+x.group+' 组':'未分组'} · 来源</summary><small>${esc(x.type)}<br>${esc(r.route||'计算关键词未知')}<br>${x.conditions?'ΔG · '+esc(x.conditions)+'<br>':''}${esc(pathOf(j)||'无日志路径')}</small></details></td></tr>`;
   });
   output.innerHTML=`<table><thead><tr><th>任务 / 账号</th><th>电子能 · Eh</th><th>ΔE · ${unit.value}</th><th>Gibbs · Eh</th><th>ΔG · ${unit.value}</th><th>虚频 · cm⁻¹</th><th>日志与分组</th></tr></thead><tbody>${rows.join('')}</tbody></table>`;
   save.onclick=()=>download(records,unit.value);
   save.disabled=reading;
  }
  async function refresh(indices){
   if(reading||!indices.length)return;
   reading=true;draw();
   let good=0;
   try{
    for(const [n,i] of indices.entries()){
     if(!root.isConnected||!modal.open)return;
     const j=jobs[i],path=pathOf(j);
     read.innerHTML=spin()+`读取 ${n+1} / ${indices.length}`;
     failures.delete(i);
     try{
      if(blocked(j))throw Error(blocked(j));
      const data=await api('analyze',{user:j.user,path,jobId:j.id,runKey:j.runKey||''});
      if(!root.isConnected||!modal.open)return;
      if(data.path!==path)throw Error('日志路径已改变，请核对。');
      const report={};
      for(const k of ['status','energy','zpe','zpeTotal','enthalpy','gibbs','imaginary','steps','diagnosis','oscillating','hasFreq','program','energyKind','mtime','size','clipped','path','route','composition','quality'])report[k]=data[k];
      j.report=report;
      j.flag=['normal','error'].includes(report.status)?report.status:'unknown';
      good++;
     }catch(e){failures.set(i,e.message)}
    }
    done=`已重读 ${good} 项，失败 ${indices.length-good} 项。`;
   }finally{
    reading=false;
    if(good)trust.checked=false;
    if(root.isConnected&&modal.open){
     draw();
     if(view==='archive'&&$('#archiveTable'))drawArchive();
    }
   }
  }
  read.onclick=()=>refresh(jobs.flatMap((j,i)=>incomplete(j)?[i]:[]));
  output.onclick=e=>{const b=e.target.closest('[data-cmp-read]');if(b)refresh([Number(b.dataset.cmpRead)])};
  ref.onchange=unit.onchange=trust.onchange=order.onchange=draw;
  draw();
 };
})();

