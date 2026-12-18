// Transition-state verification. Geometry lives in the current panel only.
(()=>{
'use strict';
const names={reactant:'反应物',guess:'TS 初猜',ts:'优化 TS',product:'产物',forward:'正向 IRC',reverse:'反向 IRC',optForward:'正向末点优化',optReverse:'反向末点优化'};
const order=Object.keys(names),kind={form:'成键',break:'断键'},paths=['forward','reverse'];
const freqTargets={frequency:'ts',frequencyF:'optForward',frequencyR:'optReverse'};
const baseKey=role=>roles[freqTargets[role]]?.key||'';
const mm={manual:'手动',identity:'同序',auto:'自动',ambiguous:'有歧义',unavailable:'无法映射'};
const title=r=>names[r]||'结构',stage=s=>({ok:'符合',warn:'复核',bad:'不符'}[s]||'复核');
const fmt=(v,n=3)=>Number.isFinite(v)?Number(v).toFixed(n):'—';
const numAtoms=a=>(a||[]).map((row,i)=>`<option value="${i+1}">${i+1} · ${esc(row[0])}</option>`).join('');
const distance=(a,b)=>Math.hypot(...a.map((v,k)=>v-b[k]));
let roles={},bonds=[],maps={},current='ts',result=null,warnings=[],dispose=()=>{};
const educational=()=>Object.values(roles).some(v=>v.example);
const keys=items=>Object.fromEntries(Object.entries(items).map(([k,v])=>[k,v.key]));
const ids=items=>Object.values(keys(items));
const discard=async items=>{if(ids(items).length)await api('pathDiscard',{keys:JSON.stringify(ids(items))}).catch(()=>{})};
const b64=file=>new Promise((resolve,reject)=>{
 const rd=new FileReader();
 rd.onload=()=>resolve(rd.result.split(',')[1]);rd.onerror=()=>reject(Error('文件读取失败。'));rd.readAsDataURL(file);
});
async function upload(file,role,progress){
 if(!file?.size||file.size>48*1024**2)throw Error('请选择 48 MiB 以内的非空计算文件。');
 let token='';
 try{
  for(let offset=0;offset<file.size;offset+=1048576){
   const chunk=await b64(file.slice(offset,offset+1048576));
   progress('读取本机文件 · '+Math.round(offset/file.size*100)+'%');
   const r=await api('pathUpload',{name:file.name,size:String(file.size),role,base:baseKey(role),offset:String(offset),chunk,token});
   if(r.roles)return r;
   token=r.token;
  }
  throw Error('文件传输不完整。');
 }catch(e){
  if(token)await api('pathUpload',{token,abort:'1'}).catch(()=>{});
  throw e;
 }
}
const badgeFor=(k,d)=>{
 if(!d)return '待载入';
 if(paths.includes(k))return (d.frames?.length||1)+' 帧 · '+(d.complete?'路径完整':'待核实');
 if(['ts','optForward','optReverse'].includes(k)){
  const count=d.reportedImaginary?`TSFlow 报告 ${d.reportedImaginary.length} 虚频，另有 ${d.imaginary.length-d.reportedImaginary.length} 负频`:(d.imaginary?.length||0)+' 虚频';
  return (d.optimized?'已优化':'优化待核实')+' · '+(d.freqOK?count:'频率待核实');
 }
 return d.atoms.length+' 原子';
};
const cell=(a,i)=>a?.[i-1]?.[0]?a[i-1][0]+i:String(i);
const pair=b=>cell(roles.ts?.atoms,b.a)+'–'+cell(roles.ts?.atoms,b.b);
const help='导入同一反应的结构与日志。上方编号采用优化 TS 的原子顺序，距离单位为 Å。';
function makeReport(){
 if(!result)return;
 const r=result,lines=['ChemQueue · 过渡态验证与 IRC 端点分析'+(educational()?' · 教学示意':''),new Date().toLocaleString('zh-CN'),r.title,r.summary,''];
 for(const k of order){
  const d=roles[k];lines.push(title(k)+'　'+(d?.label||'未载入')+'　'+badgeFor(k,d));
  if(d?.imaginary?.length)lines.push('全部负频 cm⁻¹　'+d.imaginary.map(n=>fmt(n,2)).join('，'));
  if(d?.reportedImaginary?.length)lines.push('TSFlow 报告虚频 cm⁻¹　'+d.reportedImaginary.map(n=>fmt(n,2)).join('，'));
  if(d?.notes?.length)lines.push(...d.notes);
  const m=r.mappings[k];if(m)lines.push('映射　'+(mm[m.method]||m.method)+'　'+(m.order||[]).join(' ')+'　'+m.detail);
 }
 lines.push(...warnings,...r.warnings,'','核验依据',...r.checks.map(c=>[stage(c.status),c.label,c.detail].join('　')));
 for(const c of r.comparisons)lines.push([title(c.role),title(c.target),'RMSD '+fmt(c.rmsd)+' Å',c.detail].join('　'));
 for(const b of r.bonds)lines.push('',kind[b.kind]+' '+pair(b)+'　'+b.detail,...order.map(k=>title(k)+'　'+fmt(b.distances[k])+' Å'));
 lines.push('','用于初筛。请复核方法、势能面、原子对应和立体化学。');
 const link=document.createElement('a');link.download='ChemQueue-过渡态验证.txt';
 link.href=URL.createObjectURL(new Blob(['\ufeff'+lines.join('\r\n')],{type:'text/plain;charset=utf-8'}));link.click();setTimeout(()=>URL.revokeObjectURL(link.href),15000);
}

window.openTransition=async function(seed={}){
 dispose();
 show(modal,'过渡态验证与 IRC 端点',`<div id="pv">
  <div class="pv-top">
   <select id="pvRole" class="field" aria-label="结构用途">${Object.entries({...names,irc:'双向 IRC · 自动分向',frequency:'补充 TS 频率',frequencyF:'补充正向末点频率',frequencyR:'补充反向末点频率'}).map(([k,n])=>`<option value="${k}">${n}</option>`).join('')}</select>
   <input type="file" id="pvFile" accept=".xyz,.gjf,.com,.txt,.log,.out,.gout" hidden>
   <button id="pvLocal" class="btn small primary">${icon('FolderOpen')}选文件</button>
   <button id="pvSaved" class="btn small">${icon('Layers')}作业日志</button>
   <button id="pvFlow" class="btn small" ${demo?'disabled':''}>TSFlow</button>
   <button id="pvExample" class="link">教学示例</button>
   <button id="pvWavePath" class="link">比较波函数</button>
   <button id="pvClear" class="link">清空</button>
  </div><div id="pvLive" role="status" hidden></div>
  <div id="pvFlag"></div>
  <div class="pv-main"><aside id="pvRail"></aside><div id="pvView"></div><div id="pvPairs"></div></div>
  <section id="pvProof"></section>
  <details class="pv-help"><summary>文件、编号与检查范围</summary>
   <p>先载入 TS 优化与频率日志。有独立频率计算时选“补充 TS 频率”，将按元素顺序和刚体对齐核对。反应物与产物请分别提供包含全体系的单个结构。初猜仅供对照。</p>
   <p>支持单帧 XYZ、Gaussian 笛卡尔 GJF / COM、Gaussian 和 ORCA 日志，最多 512 个原子、48 MiB。Gaussian IRC 可载入双向文件或两份单向文件，ORCA 可分别载入 XYZ 轨迹。仅有 XYZ 时无法核实路径收敛。末点优化应使用另行优化及频率计算后的日志。</p>
   <p>在优化 TS 视图点击两个原子设置预期键。映射表从 1 开始，按 TS 的顺序列出目标结构中的原子号。虚频位移的正负号可整体翻转，正向 IRC 不一定通向产物。结果供初筛，请复核计算级别、溶剂、电子态与立体化学。</p>
   <p>载入内容仅在本机当前面板内使用，关闭对话框后可继续。清空、刷新页面或退出后需重新载入。不会自动提交计算。</p>
  </details></div>`,
  `<span id="pvFoot" class="muted"></span><button class="link" id="pvExport">${icon('Download')}导出核验记录</button><button class="btn" data-close>关闭</button>`,'pv-window');
 const root=$('#pv'),role=$('#pvRole'),live=$('#pvLive'),rail=$('#pvRail'),viewBox=$('#pvView'),pairs=$('#pvPairs'),proof=$('#pvProof'),flag=$('#pvFlag');
 let viewer,observer,position=null,first=0,busy=false,active=true,showIds=true,revision=0;
 const alive=()=>active&&root.isConnected&&modal.open;
 const mutation=new MutationObserver(()=>{if(!alive())cleanup()});
 mutation.observe(modal,{childList:true,attributes:true,attributeFilter:['open']});
 function stop(){viewer?.stop();observer?.disconnect();viewer=null}
 function cleanup(){stop();active=false;mutation.disconnect()}
 dispose=cleanup;
 function message(msg,error=false){if(!alive())return;live.hidden=!msg;live.textContent=msg;live.className=error?'pv-bad':''}
 function lock(on){
  busy=on;
  root.querySelectorAll('.pv-top button,.pv-top select,#pvRail button,#pvPairs button,#pvProof button,#pvRemote').forEach(b=>{
   if(on){if(!b.disabled)b.dataset.locked='1';b.disabled=true}
   else if(b.dataset.locked){delete b.dataset.locked;b.disabled=false}
  });
  $('#pvExport').disabled=on||!result;
 }
 const selected=()=>roles[current];
 const mapped=(k,i)=>k==='ts'?i:result?.mappings?.[k]?.order?.[i-1];
 const frame=()=>selected()?.frames?.[position]?.atoms||selected()?.atoms;
 function focusRole(k){
  role.value=k;current=k;first=0;position=null;
  renderRail();renderPairs();renderView();
 }
 function renderRail(){
  rail.innerHTML=order.map((k,i)=>{
   const h=roles[k];
   return (i===0||i===4?`<div class="pv-eyebrow">${i?'IRC 与末点':'反应结构'} <span>${order.slice(i,i+4).filter(r=>roles[r]).length} / 4</span></div>`:'')+
    `<div class="pv-item ${k===current?'pv-on':''}"><button data-pv-role="${k}" title="${esc(h?.label||'选择用途，再点选文件')}">
     <span><i class="${h?'pv-filled':''}"></i>${title(k)}</span><small>${badgeFor(k,h)}</small></button>
     ${h?`<button class="pv-remove" data-pv-remove="${k}" aria-label="移除${title(k)}">${icon('X')}</button>`:''}</div>`;
  }).join('');
  rail.querySelectorAll('[data-pv-role]').forEach(b=>b.onclick=()=>focusRole(b.dataset.pvRole));
  rail.querySelectorAll('[data-pv-remove]').forEach(b=>b.onclick=async()=>{
   const k=b.dataset.pvRemove;
   if(busy)return;
   discard({[k]:roles[k]});delete roles[k];delete maps[k];
   if(k==='ts'){maps={};bonds=[]}
   if(!Object.keys(roles).length)warnings=[];
   focusRole(k);await check();
  });
 }
 function renderView(preserve=false){
  const camera=preserve?viewer?.snapshot():null;
  stop();
  const d=selected();
  if(!d){
   viewBox.innerHTML=`<div class="pv-placeholder">${icon('Workflow')}<h3>载入${title(current)}</h3>
   <p>${current==='ts'?'从优化和频率日志开始，在三维结构上选取成键或断键原子。':paths.includes(current)?'选择单向 IRC 日志或该方向的 XYZ。也可以在上方选择双向 IRC 自动分向。':'选择对应的结构或计算日志。'}</p>
   <button class="btn" id="pvPick">${icon('FolderOpen')}选择本机文件</button>
   ${!Object.keys(roles).length?'<button class="link" id="pvLearn">先看看教学示例</button>':''}</div>`;
   $('#pvPick').onclick=()=>{if(!busy){role.value=current;$('#pvFile').click()}};
   if($('#pvLearn'))$('#pvLearn').onclick=()=>$('#pvExample').click();return;
  }
  const frames=d.frames||[],modes=d.modes||[],many=frames.length>1;
  if(position==null)position=frames.length-1;
  markChart();
  let atoms=frame();
  const label=title(current),freq=d.imaginary||[];
  viewBox.innerHTML=`<div class="pv-figure-head"><b>${label}</b><span>${atoms.length} 原子</span>
    <label><input id="pvIds" type="checkbox" ${showIds?'checked':''}> 编号</label>
    <button class="link" data-xyz>XYZ</button><button id="pvEs" class="link">发往 ES</button></div>
    <div class="pv-stage"><canvas data-geometry tabindex="0" aria-label="${label}三维结构，拖动旋转，滚轮缩放"></canvas>
    <div class="pv-zoom"><button data-zoom="in" aria-label="放大">＋</button><button data-zoom="out" aria-label="缩小">−</button><button data-zoom="reset">复位</button></div></div>
    ${modes.length?`<div class="pv-motion">
     <select class="field" data-mode aria-label="振动模式">${modes.map((m,i)=>`<option value="${i}">${fmt(m.frequency,2)} cm⁻¹</option>`).join('')}</select>
     <button class="btn small primary" data-play>播放振动</button>
     <label>振幅<input type="range" min="0" max="50" value="20" data-ampl></label></div>`:freq.length?`<div class="pv-note">虚频 ${freq.slice(0,8).map(x=>fmt(x,1)).join('，')} cm⁻¹，缺少对应位移</div>`:''}
    ${many?`<div class="pv-motion"><b>点 ${frames[position].point??position}</b><input type="range" aria-label="IRC 轨迹点" id="pvFrame" min="0" max="${frames.length-1}" value="${position}"><span>${position+1} / ${frames.length} 帧</span></div>`:''}
    <p class="pv-source" title="${esc(d.label)}">${esc(d.label)}</p>
    ${d.method?`<small>${esc(d.method)}</small>`:''}
    ${(d.notes||[]).map(n=>`<div class="pv-note">${esc(n)}</div>`).join('')}`;
  $('#pvEs').onclick=async e=>{
   const b=e.currentTarget;b.disabled=true;
   try{
    const xyz=[atoms.length,'ChemQueue '+current,...atoms.map(a=>a.join(' '))].join('\n')+'\n';
    const r=await api('esStructure',{name:'TS-'+current,xyz});message(r.message||'已发送到 ES。');
   }catch(err){message(err.message,true)}finally{b.disabled=false}
  };
  function overlay({g,pts,xyz,w,h}){
   const chosen=new Set();
   g.save();g.font='600 12px Segoe UI';g.textAlign='center';g.lineJoin='round';
   for(const [i,b] of bonds.entries()){
    const x=mapped(current,b.a)-1,y=mapped(current,b.b)-1,p=pts[x],q=pts[y];
    if(!p||!q)continue;
    chosen.add(x);chosen.add(y);
    const m=pairs.querySelector('[data-pv-length="'+i+'"]');
    if(m)m.textContent=fmt(distance(xyz[x],xyz[y]))+' Å';
    g.beginPath();g.moveTo(p.x,p.y);g.lineTo(q.x,q.y);
    g.strokeStyle=b.kind==='form'?'#009c81':'#e47c3c';g.lineWidth=3;g.setLineDash([6,4]);g.stroke();g.setLineDash([]);
   }
   const labels=[];
   pts.forEach((p,i)=>{
    if(i===first-1&&current==='ts'){
     g.beginPath();g.arc(p.x,p.y,p.r+3,0,Math.PI*2);g.strokeStyle='#008c78';g.lineWidth=2;g.stroke();
    }
    if(!showIds||pts.length>80&&!chosen.has(i)&&i!==first-1)return;
    const label=p.s+(i+1),pad=g.measureText(label).width/2+2;
    const proposed=[[p.x,p.y-p.r-3],[p.x,p.y+p.r+12],[p.x+p.r+pad,p.y+4],[p.x-p.r-pad,p.y+4]];
    const spot=proposed.find(([x,y])=>x>=pad&&x<=w-pad&&y>=12&&y<h-2&&
      !labels.some(([u,v,r])=>Math.abs(x-u)<pad+r&&Math.abs(y-v)<14));
    if(!spot)return;
    const [x,y]=spot;labels.push([x,y,pad]);
    g.lineWidth=3;g.strokeStyle='#fff';g.strokeText(label,x,y);g.fillStyle='#163b38';g.fillText(label,x,y);
   });
   g.restore();
  }
  const pick=i=>{
   if(busy||current!=='ts')return;
   if(!first){first=i;$('#pvA').value=String(i);viewer.draw();return}
   if(first===i){first=0;viewer.draw();return}
   $('#pvB').value=String(i);first=0;$('#pvAdd').click();
  };
  viewer=window.chemMolecule(viewBox,{coordinates:atoms,modes,path:current,overlay,pick},camera);
  observer=new ResizeObserver(()=>viewer?.draw());observer.observe(viewBox);
  $('#pvIds').onchange=e=>{showIds=e.target.checked;viewer.draw()};
  if(many)$('#pvFrame').oninput=e=>{
   position=Number(e.target.value);
   const slider=e.target,viewpoint=viewer.snapshot();
   slider.previousElementSibling.textContent='点 '+(frames[position].point??position);
   slider.nextElementSibling.textContent=(position+1)+' / '+frames.length+' 帧';
   atoms=frame();viewer.stop();
   // Replace only the drawing surface so a continuous drag keeps pointer capture.
   const canvas=viewBox.querySelector('canvas');
   canvas.replaceWith(canvas.cloneNode(false));
   viewer=window.chemMolecule(viewBox,{coordinates:atoms,modes,path:current,overlay,pick},viewpoint);
   markChart();
  };
 }

 function pathChart(b){
  const frames=selected()?.frames;
  const x=mapped(current,b.a)-1,y=mapped(current,b.b)-1;
  if(!frames||frames.length<2||!frames[0].atoms[x]||!frames[0].atoms[y])return '';
  const ds=frames.map(f=>distance(f.atoms[x].slice(1),f.atoms[y].slice(1)));
  const low=Math.min(...ds),high=Math.max(...ds),scale=Math.max(.05,high-low);
  const points=ds.map((d,i)=>[4+232*i/(ds.length-1),24-38*(d-(low+high)/2)/scale]);
  return `<div class="pv-spark ${b.kind}"><svg viewBox="0 0 240 48" aria-label="${esc(pair(b))} 随路径帧的键长变化">
   <path d="M4 44 H236" fill="none" stroke="var(--rule)"/>
   <polyline points="${points.map(p=>p.join(',')).join(' ')}" stroke="currentColor" stroke-width="2" fill="none"/>
   <circle r="3.7" fill="currentColor"/></svg>
   <small>首帧 ${fmt(ds[0])} Å</small><small>末帧 ${fmt(ds.at(-1))} Å</small></div>`;
 }
 function markChart(){
  for(const el of pairs.querySelectorAll('.pv-spark')){
   const pts=el.querySelector('polyline').points;
   if(position==null||position<0||position>=pts.length)continue;
   const marker=el.querySelector('circle'),pt=pts.getItem(position);
   marker.setAttribute('cx',pt.x);marker.setAttribute('cy',pt.y);
  }
 }
 function renderPairs(){
  const list=roles.ts?.atoms;
  pairs.innerHTML=`<div class="pv-eyebrow">预期键变化 <span>Å</span></div>
    ${list?`<div class="pv-bond-form">
     <select id="pvKind" class="field" aria-label="键变化类型"><option value="form">成键</option><option value="break">断键</option></select>
     <select id="pvA" class="field" aria-label="原子一">${numAtoms(list)}</select>
     <select id="pvB" class="field" aria-label="原子二">${numAtoms(list)}</select>
     <button id="pvAdd" class="btn small" aria-label="添加预期键">${icon('Plus')}</button></div>
     <p>按 TS 编号添加。查看优化 TS 时，也可依次点选两个原子。</p>`:'<p>载入优化 TS 后可标记预期成键、断键，并在播放虚频时跟踪键长。</p>'}
   ${bonds.map((b,i)=>`<div class="pv-bond ${b.kind}"><span>${kind[b.kind]}</span><b>${esc(pair(b))}</b><strong data-pv-length="${i}">—</strong>
    <button data-pv-drop="${i}" aria-label="删除第 ${i+1} 组键">${icon('X')}</button></div>${pathChart(b)}`).join('')}
   <div id="pvEndpoints"><div class="pv-eyebrow">端点归属 <span>RMSD · Å</span></div>
   <table><thead><tr><th>结构</th><th>反应物</th><th>产物</th></tr></thead><tbody>
   ${['forward','optForward','reverse','optReverse'].map(k=>`<tr><th>${title(k).replace('末点','')}</th>${['reactant','product'].map(t=>{
    const item=result?.comparisons.find(c=>c.role===k&&c.target===t);
    return `<td class="${item?.status==='ok'?'pv-ok':''}" title="${esc(item?.detail||'缺少结构')}">${fmt(item?.rmsd)}</td>`
   }).join('')}</tr>`).join('')}</tbody></table></div>
   <p>${result?.orientation==='forward'?'正向偏向产物，反向偏向反应物。':result?.orientation==='reverse'?'反向偏向产物，正向偏向反应物。':'方向待核对。原始末点与独立优化结果分开检查。'}</p>`;
  if(list){
   $('#pvB').selectedIndex=Math.min(1,list.length-1);
   $('#pvAdd').onclick=()=>{
    if(busy)return;
    const a=+$('#pvA').value,b=+$('#pvB').value;
    if(a===b||bonds.some(x=>[x.a,x.b].includes(a)&&[x.a,x.b].includes(b)))return message('请选两个不同的原子，并移除重复键对。',true);
    if(bonds.length>=64)return message('已达 64 组键对上限。',true);
    first=0;bonds.push({a,b,kind:$('#pvKind').value});check()
   };
  }
  pairs.querySelectorAll('[data-pv-drop]').forEach(b=>b.onclick=()=>{bonds.splice(+b.dataset.pvDrop,1);check()});
 }
 function renderProof(){
  if(!result){proof.innerHTML='';return}
  const r=result;
  const mapping=Object.keys(r.mappings).filter(k=>k!=='ts');
  const changes=r.bonds.map(b=>`<tr><th>${kind[b.kind]} ${esc(pair(b))}</th>
   ${order.map(k=>`<td>${fmt(b.distances[k])}</td>`).join('')}<td class="pv-${b.status}">${esc(b.detail)}</td></tr>`).join('');
  const mapsHTML=mapping.map(k=>{
    const m=r.mappings[k];
    return `<div class="pv-map">
      <b>${title(k)} · ${mm[m.method]||'待核实'}</b><span>${esc(m.detail)}</span>
      <input aria-label="${title(k)}原子顺序" class="field" value="${esc((maps[k]||m.order||[]).join(' '))}" maxlength="3000">
      <button class="link" data-map="${k}">应用</button><button class="link" data-auto="${k}">还原</button></div>`
  }).join('');
  proof.innerHTML=`${changes?`<details open><summary>键长对照 · Å</summary><div class="scroll"><table>
   <thead><tr><th>原子对</th>${order.map(k=>`<th>${title(k)}</th>`).join('')}<th>振动核对</th></tr></thead><tbody>${changes}</tbody>
   </table></div></details>`:''}
   ${mapping.length?`<details id="pvMapping" ${mapping.some(k=>['ambiguous','unavailable'].includes(r.mappings[k].method))?'open':''}><summary>原子映射 · 核对或调整</summary>
   <p>依次填写 TS 第 1、2、3… 个原子在目标文件里的编号，以空格分隔。例如 2 1 3 表示前两个原子位置对调。请特别核对同元素互换和对称原子。</p>${mapsHTML}</details>`:''}
   <details id="pvChecks" open><summary>逐项核验 · ${r.checks.filter(c=>c.status==='ok').length} / ${r.checks.length} 符合</summary>
    ${[...warnings,...r.warnings].map(w=>`<p class="pv-warn">${esc(w)}</p>`).join('')}
    <div class="pv-checks">${r.checks.map(c=>`<div><b class="pv-${c.status}">${stage(c.status)}</b><strong>${esc(c.label)}</strong><span>${esc(c.detail)}</span></div>`).join('')}</div>
    ${r.comparisons.length?`<details><summary>端点与两侧目标结构的比较依据</summary>${r.comparisons.map(c=>`<p>${title(c.role)} → ${title(c.target)}　${fmt(c.rmsd)} Å　${esc(c.detail)}</p>`).join('')}</details>`:''}
   </details>`;
  proof.querySelectorAll('[data-map]').forEach(b=>b.onclick=()=>{
   const k=b.dataset.map,field=b.parentNode.querySelector('input');
   const values=field.value.trim().split(/[\s,，]+/).map(Number);
   if(values.length!==roles.ts.atoms.length||new Set(values).size!==values.length||
    values.some((v,i)=>!Number.isInteger(v)||roles[k].atoms[v-1]?.[0]!==roles.ts.atoms[i][0])){
    message('映射编号需逐个对应 TS 的元素，不能缺少或重复。',true);field.focus();return;
   }
   maps[k]=values;check(true);
  });
  proof.querySelectorAll('[data-auto]').forEach(b=>b.onclick=()=>{delete maps[b.dataset.auto];check(true)});
 }
 function banner(){
  const r=result;
  flag.className='pv-flag '+(r?.status||'');
  flag.innerHTML=`${icon(r?.status==='match'?'ShieldCheck':'Activity')}<b>${educational()?'教学示意 · ':''}${esc(r?.title||'等待载入')}</b><span>${esc(r?.summary||help)}</span>`;
 }
 async function check(keep=false){
  const version=++revision;
  message('');result=null;first=0;
  flag.innerHTML=spin()+' 核对结构与计算证据…';
  lock(true);
  try{
   if(Object.keys(roles).length){
    const res=await api('pathCheck',{keys:JSON.stringify(keys(roles)),bonds:JSON.stringify(bonds),maps:JSON.stringify(maps)});
    if(!alive()||version!==revision)return;
    result=res;
   }
  }catch(e){message(e.message,true)}
  finally{
   if(alive()&&version===revision){
    lock(false);banner();renderRail();renderPairs();renderView();renderProof();
    if(keep&&$('#pvMapping'))$('#pvMapping').open=true;
    $('#pvFoot').textContent=educational()?'教学示意 · 非计算结果':'本机核验 · 不提交计算';
   }
  }
 }
 async function load(request,replace=false){
  if(busy||!alive())return;
  lock(true);message('正在读取并核对文件…');
  try{
   const data=await request();
   if(!alive()){await discard(data.roles||{});return}
   const fresh=data.roles||{};
   if(!Object.keys(fresh).length)throw Error('未找到可载入的结构。');
   const clear=replace||educational();
   if(fresh.guess?.initial&&!clear&&roles.guess&&!roles.guess.initial){
    await discard({guess:fresh.guess});delete fresh.guess;
   }
   const changedTS=!!fresh.ts&&role.value!=='frequency';
   if(clear||changedTS){maps={};bonds=data.bonds||[];warnings=[]}
   const removed={};
   for(const [k,d] of Object.entries(roles)){
    if(clear||fresh[k]||(changedTS&&d.initial)){
     removed[k]=d;delete roles[k];delete maps[k];
    }
   }
   await discard(removed);
   Object.assign(roles,fresh);
   warnings.push(...(data.warnings||[]));
   current=fresh.ts?'ts':Object.keys(fresh)[0];role.value=current;position=null;
   $('#pvRemote')?.remove();
   await check();
  }catch(e){if(alive()){lock(false);message(e.message,true)}}
 }
 function chooseSource(flow){
  if(busy)return;
  show(promptBox,flow?'选择本机 TSFlow 记录':'选择已离队的作业日志',
   `<p class="note">${flow?(freqTargets[role.value]?'本次仅补充所选结构的独立频率。':'载入已完成的 TS 搜索或频率计算，会替换当前整组结构。'):'本次载入到 '+esc(role.selectedOptions[0].textContent)+'。仅列已离队、有明确日志路径的记录。'}</p><input id="pvSearch" class="field" placeholder="搜索编号、名称或账号"><div id="pvOptions">${spin()} 正在读取…</div>`,cancel,'pv-sources');
  const box=$('#pvOptions');
  (async()=>{
   const items=flow?await api('pathSources'):(seed.jobs||(await api('archive')).rows).filter(j=>!j.active&&j.report?.path&&/\.(out|log|gout)$/i.test(j.report.path));
   if(!box.isConnected||!promptBox.open)return;
   const search=$('#pvSearch');
   const draw=()=>{
    const rows=items.map((j,i)=>{
     const sub=flow?(j.calculation==='transition_state_search'?'过渡态搜索':'频率计算')+' · '+j.id.slice(0,8):
      j.user+' · '+j.id+' · '+(j.report.imaginary?.length??'—')+' 个虚频';
     if(!(j.name+' '+folders.taskName(j)+' '+sub).toLowerCase().includes(search.value.trim().toLowerCase()))return '';
     return `<button data-choice="${i}" ${!flow&&(demo||!servers[j.user]?.online)?'disabled':''}><b>${esc(folders.taskName(j))}</b><small>${esc(sub)}</small></button>`
    }).join('');
    box.innerHTML=rows||'<p class="note">没有可用记录。可以选择本机文件。</p>';
    box.querySelectorAll('[data-choice]').forEach(b=>b.onclick=()=>{
     const j=items[+b.dataset.choice];promptBox.close();
     if(flow)load(()=>api('pathFlow',{id:j.id,role:role.value,base:baseKey(role.value)}),!freqTargets[role.value]);
     else load(()=>api('pathRemote',{role:role.value,user:j.user,path:j.report.path,id:j.id,runKey:j.runKey||'',base:baseKey(role.value)}));
    });
   };
   search.oninput=draw;draw();
  })().catch(e=>{if(box.isConnected)box.textContent=e.message});
 }
 function replaceWithExample(){
  if(Object.keys(roles).length&&!educational()){
   show(promptBox,'换用教学示例','示例将替换面板里已载入的结构和键对，源文件会保留。',cancel+'<button class="btn primary" id="pvReplace">换用示例</button>');
   $('#pvReplace').onclick=()=>{promptBox.close();load(()=>api('pathExample'),true)};
  }else load(()=>api('pathExample'),true);
 }
 role.onchange=()=>{
  if(names[role.value])focusRole(role.value);
  else if(freqTargets[role.value]&&!roles[freqTargets[role.value]])message('请先载入对应的优化结果，再补充频率。',true);
 };
 $('#pvLocal').onclick=()=>$('#pvFile').click();
 $('#pvFile').onchange=e=>{
  const file=e.target.files[0];e.target.value='';
  if(file)load(()=>upload(file,role.value,message));
 };
 $('#pvExample').onclick=replaceWithExample;
 $('#pvClear').onclick=()=>{
   const old=roles;roles={};maps={};bonds=[];warnings=[];current='ts';position=null;role.value='ts';
   discard(old).then(()=>{if(alive())check()});
 };
 $('#pvWavePath').onclick=()=>{
   if(busy)return;
   if(!roles.ts||!result||educational())return message('请先载入实际 TS 结构并核对原子编号。',true);
   const orderMap=Object.fromEntries(Object.entries(result.mappings).map(([k,v])=>[k,v.order||[]]));
   window.openWavePath(null,{keys:keys(roles),maps:orderMap,pairs:bonds.map(b=>[b.a,b.b])});
 };
 $('#pvExport').onclick=makeReport;
 $('#pvSaved').disabled=demo;
 $('#pvSaved').onclick=()=>chooseSource(false);
 $('#pvFlow').onclick=()=>chooseSource(true);
 if(seed.path&&!demo){
  root.querySelector('.pv-top').insertAdjacentHTML('afterend',`<button class="link" id="pvRemote">${icon('Download')}按所选用途载入 · ${esc(seed.user)} · ${esc(seed.path.split('/').pop())}</button>`);
  $('#pvRemote').onclick=()=>load(()=>api('pathRemote',{role:role.value,user:seed.user,path:seed.path,base:baseKey(role.value),
    ...(seed.job?{id:seed.job.id,runKey:seed.job.runKey||''}:{})}));
 }
 role.value=current;
 if(seed.flow)await load(()=>api('pathFlow',{id:seed.flow}),true);
 else await check();
};
})();

