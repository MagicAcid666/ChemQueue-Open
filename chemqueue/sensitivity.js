(()=>{
'use strict';
let memo;
const safe=x=>esc(String(x??''));
const format=(v,places=3)=>Number.isFinite(v)?v.toFixed(places):'—';
const percent=v=>v==null?'—':format(v*100,2)+'%';
function choices({plan,sources}){
 const opts=[],seen=new Set();
 const parts=plan.channels.flatMap(c=>c.steps.flatMap(s=>s.parts));
 parts.forEach((p,part)=>{
  if(p.members.length<2)return;
  const key=JSON.stringify(p.members.map(m=>[m.id,m.deg]).sort());
  if(seen.has(key))return;
  seen.add(key);
  p.members.forEach(m=>opts.push({part,id:m.id,label:`组分 ${part+1} · ${sources[m.id].name}`}));
 });
 return opts;
}
function scheme(x){
 const {ti,plan}=x.snapshot;
 const t=x.temperature==null?'温度待核对':x.temperature+' K';
 if(ti>=0)return '定 H、S 近似 · '+t;
 if(plan.qh)return `Truhlar ${plan.qh.cutoff??100} cm⁻¹ × ${plan.qh.scale??1} · ${t}`;
 return '原始热化学 · '+t;
}
const change=(x,y)=>x.barrier==null||y.barrier==null?null:x.barrier-y.barrier;
function exportTable(cases){
 const quote=window.energyCSV.cell;
 const rows=[['方案序号','变化','处理方式','单位','通道序号','通道','首步 ΔG‡','相对基准','相对最低 ΔΔG‡','路径简并度','分支 0–1','优势通道','缺失说明']];
 cases.forEach((c,k)=>c.rows.forEach((r,i)=>rows.push([k+1,c.label,scheme(c),c.unit,i+1,r.name,r.barrier,change(r,cases[0].rows[i]),r.delta,r.deg,r.share,c.leader==null?'':c.leader===i?'是':'否',r.issue||c.issue])));
 const uri=URL.createObjectURL(new Blob(['\ufeff'+rows.map(r=>r.map(quote).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'}));
 const a=document.createElement('a');a.href=uri;a.download='ChemQueue-能垒与选择性.csv';a.click();
 setTimeout(()=>URL.revokeObjectURL(uri),30000);
}
window.openSensitivity=snapshot=>{
 if($('#snRoot'))return;
 const box=document.createElement('dialog');document.body.append(box);
 box.onclose=()=>box.remove();
 const base=JSON.stringify(snapshot),{plan,ti}=snapshot;
 const omissions=choices(snapshot),old=plan.qh?.competition;
 const same=memo?.base===base;
 const state=same?memo:{base,confirmed:false,cases:[]};
 const cases=state.cases;
 const opts=[
  ['cutoff','低频阈值',ti<0],
  ['native','关闭低频校正',plan.qh&&(plan.qh.scale??1)===1],
  ['temperature','定 H、S 温度估算',!plan.qh],
  ['omit','排除一个构象',omissions.length],
  ['sp','变更单点级别',!snapshot.example&&Object.values(snapshot.sources).every(s=>s.pair)]
 ];
 const degrees=plan.channels.map((c,i)=>old?.degeneracies?.[i]??1).join(' / ');
 show(box,'能垒与选择性敏感性',`<div id="snRoot">
  <div class="sn-heading"><strong>基准已冻结</strong><b>${safe(plan.title||'未命名能垒图')}</b>
  <span>${snapshot.example?'教学示例 · ':snapshot.imported?'导入方案 · ':''}${plan.channels.length} 条通道 · ${Object.keys(snapshot.sources).length} 份来源</span></div>
  <div class="sn-note">每列从基准单独改变一个条件。仅比较各通道第一步的正向自由能垒。返回改图后再打开会冻结新基准。</div>
  <div class="sn-controls"><select class="field" aria-label="改变条件" id="snKind">${opts.map(([k,t,ok])=>`<option value="${k}" ${ok?'':'disabled'}>${t}</option>`).join('')}</select>
   <div id="snField"></div><button class="btn primary" id="snAdd">加入对比</button>
   <button class="btn" id="snReset">只留基准</button></div>
  <div id="snHint" class="sn-note"></div>
  ${old?.confirmed||plan.channels.length<2?'':`<label class="sn-confirm"><input id="snConfirm" type="checkbox">已核实同一起点、首步竞争且前因子相同，路径简并度按通道顺序取 ${degrees}。加入对比后锁定。</label>`}
  <div id="snMessage" role="alert"></div><div id="snGrid"></div>
  <div class="sn-note">Δ 为相对各自基准的变化，ΔΔG‡ 相对本列最低能垒。分支按路径简并度与 Boltzmann 因子归一化，取决于首步竞争、等前因子的假设。方案间差异不代表统计置信区间。</div>
 </div>`,`<button class="btn" id="snCSV" title="包含本地通道名，分享前请核对">导出比较 CSV</button>${cancel}`,'sn-dialog');
 const confirm=$('#snConfirm'),kind=$('#snKind'),add=$('#snAdd'),reset=$('#snReset'),csv=$('#snCSV');
 if(confirm)confirm.checked=state.confirmed;
 const message=t=>{if(box.open)$('#snMessage').textContent=t};
 const field=()=>{
  const k=kind.value;
  $('#snField').innerHTML=k==='omit'?`<select aria-label="排除的构象" id="snOmit" class="field">${omissions.map((m,i)=>`<option value="${i}">${safe(m.label)}</option>`).join('')}</select>`:
   k==='sp'?'<input id="snOther" class="field" type="file" aria-label="配对方案" accept=".json">':
   k==='native'?'<span>使用原始热化学</span>':`<input type="number" class="field" id="snValue" aria-label="条件值" min="1" max="${k==='cutoff'?500:5000}" step="any" value="${k==='cutoff'?(plan.qh?.cutoff===50?100:50):350}"><span>${k==='cutoff'?'cm⁻¹':'K'}</span>`;
  $('#snHint').textContent={
   cutoff:'按原温度和完整频率表重算，阈值 1–500 cm⁻¹。温度近似需先回能垒图关闭低频校正。',
   native:'去掉低频熵校正，保持原温度、构象权重算法和路径简并度。',
   temperature:'仅按 H、S 不变估算并重新加权，未重算频率或热容。不能叠加原温度的低频校正。',
   omit:'会在构象及简并度完全相同的所有组分同步排除。原方案保持不变。',
   sp:'选择另一份已配对的能垒方案 JSON。两套方案引用的每一组 OPT、FREQ 及角色必须一一匹配。'
  }[k];
  message('');
 };
 function request(c){
  const {sources,plan,ti,example,imported}=c.snapshot;
  return {kind:'energy',sources:JSON.stringify(sources),plan:JSON.stringify(plan),metric:'G',ti:String(ti),
          example:example?'1':'0',imported:imported?'1':'0',comparison:JSON.stringify({kind:c.kind,config:c.config})};
 }
 function render(){
  const first=cases[0];
  if(!first)return;
  const n=first.unit==='Eh'?7:3;
  const cell=(c,k,r,i)=>{
   const d=change(r,first.rows[i]);
   const bar=r.share==null?'':`<span class="sn-bar"><i style="width:${r.share*100}%"></i></span>`;
   return `<td class="${!k?'sn-baseline':''}"><span class="sn-n">${format(r.barrier,n)}</span>
    <span class="sn-d">Δ ${d>0?'+':''}${format(d,n)}</span><div>ΔΔG‡ ${format(r.delta,n)}</div>
    <div class="sn-track">${bar}<b>${percent(r.share)}</b></div>${r.issue?`<small>${safe(r.issue)}</small>`:''}</td>`;
  };
  const winner=(c,k)=>{
   if(c.issue)return `<span class="sn-warn">${safe(c.issue)}</span>`;
   const flip=c.leader!=null&&first.leader!=null&&c.leader!==first.leader;
   const suffix=!k?'':flip?' · 已反转':first.leader==null?'':' · 未变';
   return c.leader==null?'并列':`<b class="${flip?'sn-warn':'sn-best'}">${safe(c.rows[c.leader].name)}${suffix}</b>`;
  };
  const scroller=$('#snGrid');
  scroller.innerHTML=`<div class="sn-scroll"><table><thead><tr><th>首步 ΔG‡<small>${safe(first.unit)}</small></th>
    ${cases.map((c,k)=>`<th class="${k?'':'sn-baseline'}">${k?`<button class="sn-remove" aria-label="移除第 ${k+1} 列" data-sn-del="${k}">×</button>`:''}
     ${safe(c.label)}<small>${safe(scheme(c))}</small></th>`).join('')}</tr></thead><tbody>
   ${first.rows.map((r,i)=>`<tr><th>${safe(r.name)}<small>路径简并度 ${r.deg??'待核对'}</small></th>
     ${cases.map((c,k)=>cell(c,k,c.rows[i],i)).join('')}</tr>`).join('')}
   <tr><th>优势通道</th>${cases.map((c,k)=>`<td>${winner(c,k)}</td>`).join('')}</tr>
   <tr><th>独立核对</th>${cases.map((c,k)=>`<td><button class="btn small" data-sn-trace="${k}">追溯</button> <button class="btn small" data-sn-review="${k}">复核包</button></td>`).join('')}</tr>
   </tbody></table></div>`;
  scroller.querySelectorAll('[data-sn-del]').forEach(b=>b.onclick=()=>{cases.splice(+b.dataset.snDel,1);render();lock(false)});
  scroller.querySelectorAll('[data-sn-trace]').forEach(b=>b.onclick=()=>{
    const c=cases[+b.dataset.snTrace];window.openLineage(request(c),[0,c.rows.length&&c.snapshot.plan.channels[0].steps.length>1?1:0]);
  });
  scroller.querySelectorAll('[data-sn-review]').forEach(b=>b.onclick=()=>{
   const c=cases[+b.dataset.snReview];
   window.openReview(request(c));
  });
 }
 function lock(busy){
  add.disabled=busy||!cases.length||cases.length>=9;
  reset.disabled=busy||cases.length<2;csv.disabled=busy||!cases.length;
  if(confirm)confirm.disabled=busy||cases.length>1;
  kind.disabled=busy;$('#snField').inert=busy;$('#snGrid').inert=busy;
 }
 async function run(initial=false){
  lock(true);message('');
  try{
   const k=initial?'base':kind.value,change={kind:k};
   const body={base,confirmed:confirm?.checked?'1':'0'};
   if(k==='temperature'||k==='cutoff')change.value=$('#snValue').valueAsNumber;
   if(k==='omit'){
    const {part,id}=omissions[+$('#snOmit').value];Object.assign(change,{part,id});
   }
   if(k==='sp'){
    const file=$('#snOther').files[0];
    if(!file||file.size>2*1024**2)throw Error('请选择不超过 2 MiB 的能垒方案。');
    body.other=await file.text();
   }
   body.change=JSON.stringify(change);
   if(new Blob([JSON.stringify(body)]).size>3*1024**2-64)throw Error('方案合计超过本机请求大小，请精简无关来源或状态。');
   const c=await api('sensitivityCase',body);
   if(!box.open)return;
   if(initial){cases.splice(0,cases.length,c);state.confirmed=!!confirm?.checked;memo=state}
   else{
    if(cases.some(v=>JSON.stringify(v.snapshot)===JSON.stringify(c.snapshot)))throw Error('此方案已在对比表中。');
    cases.push(c);
   }
   render();
   if(!initial){const s=$('#snGrid .sn-scroll');s.scrollLeft=s.scrollWidth}
  }catch(e){if(box.open){if(confirm)confirm.checked=state.confirmed;message(e.message)}}
  finally{if(box.open)lock(false)}
 }
 if(confirm)confirm.onchange=()=>run(true);
 kind.onchange=field;add.onclick=()=>run();csv.onclick=()=>exportTable(cases);
 reset.onclick=()=>{cases.splice(1);render();lock(false);message('')};
 field();
 if(same){render();lock(false)}else run(true);
};
})();

