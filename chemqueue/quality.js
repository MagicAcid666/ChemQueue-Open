(()=>{
 'use strict';
 const finite=Number.isFinite;
 const fields=[
  ['program','程序'],['method','方法'],['basis','基组'],['energyKind','能量类型'],['dispersion','色散关键词'],
  ['solvent','溶剂设置'],['temperature','温度 K'],['pressure','压力 atm'],['charge','电荷'],
  ['multiplicity','多重度'],['standard','标准态'],['thermal','热校正来源']
 ];
 const targets={auto:'自动识别',min:'极小值',ts:'过渡态'};
 const verdicts={issue:'需复核',pending:'待核实',clear:'未见异常线索'};
 const pathOf=j=>j.report?.path||j.batchLog||'';
 const normalize=s=>String(s??'').replace(/\s/g,'').toLowerCase();
 function autoTarget(route){
  if(/\b(?:irc|scan|neb|saddle)\b/i.test(route))return '';
  if(/\boptts\b|\bopt\s*(?:=\s*)?(?:\([^)]*\b|)(?:ts|qst[23])\b/i.test(route))return 'ts';
  return /\b(?:opt|tightopt|verytightopt|looseopt)\b/i.test(route)?'min':'';
 }
 function check(j,i,mode,blocked){
  const r=j.report||{},q=r.quality||{},issues=[],gaps=[];
  const status=j.active?'仍在队列':jobStatus[j.flag]||labels[j.state]||'待核实';
  const ok=!j.active&&j.flag==='normal'&&r.status==='normal'&&!r.sourceConflict;
  if(!ok){
   if(!r.sourceConflict&&!j.active&&(j.flag==='error'||r.status==='error'))issues.push('异常终止');
   else gaps.push(j.active?'仍在队列':'尚未确认正常结束');
  }
  if(blocked)gaps.push(blocked);
  if(r.clipped)gaps.push('只读到日志末段');
  else if(q.mixed)gaps.push('存在多步或多组条件，需核对所属计算段');
  else if(!q.v)gaps.push('旧摘要缺少质检信息');
  if(q.optRoute)gaps.push('优化与频率联算，需核对继承的条件');
  if(!blocked&&q.optimizationStopped)issues.push('日志提示优化未收敛');
  if(!blocked&&q.modeIssue)issues.push(q.modeIssue);
  if(q.modeCountOK&&!('modeIssue' in q))gaps.push('旧摘要需补读频率表');
  const reliable=ok&&!r.clipped&&!q.mixed&&!blocked&&!q.optimizationStopped;
  const target=mode==='auto'?(q.target??autoTarget(r.route||'')):mode;
  const imag=r.hasFreq&&Array.isArray(r.imaginary)&&r.imaginary.every(f=>finite(f)&&f<0)?r.imaginary:null;
  const complete=reliable&&q.modeCountOK===true&&q.modeIssue==='';
  if(!target)gaps.push('预期类型未指定');
  if(!imag)gaps.push('缺少频率段');
  else{
   if(!complete)gaps.push('频率完整性待核实');
   const needed=target==='ts'?1:0;
   if(target&&reliable&&(imag.length>needed||complete&&imag.length<needed))
    issues.push(`预期 ${needed} 个虚频，${complete?'读到':'已见'} ${imag.length} 个`);
  }
  const spin=finite(q.spin)?q.spin:null;
  const ideal=Number.isInteger(q.multiplicity)&&q.multiplicity>0?(q.multiplicity**2-1)/4:null;
  const spinFlag=reliable&&spin!==null&&ideal!==null&&Math.abs(spin-ideal)>.10000001;
  if(spinFlag)issues.push('⟨S²⟩ 偏离理论值');
  else if(spin===null||ideal===null)gaps.push('缺少 ⟨S²⟩ 或多重度');
  if(reliable&&q.changeCount)issues.push('疑似连接变化');
  else if(!Number.isInteger(q.changeCount))gaps.push(q.geometryNote||'首末连接待核对');
  const conditions={...q,program:r.program,energyKind:r.energyKind};
  const missing=fields.filter(([k])=>k!=='dispersion'&&!normalize(conditions[k])).map(([,name])=>name);
  if(missing.length)gaps.push('缺少'+missing.join('、'));
  if(/\b(?:gen(?:ecp)?|chkbasis)\b/i.test(q.basis||'')||/\b(?:read|check)\b/i.test(q.solvent||'')||r.route?.length>=320)
   gaps.push('自定义、继承或截断的关键词需核对');
  if(!finite(r.gibbs))gaps.push('未见 Gibbs 自由能');
  return {j,i,r,q,status,reliable,target,mode,imag,complete,spin,ideal,spinFlag,conditions,issues,gaps};
 }
 function compare(rows){
  const valid=rows.filter(x=>x.reliable),groups=new Map();
  const differs=fields.filter(([k])=>{
   const values=valid.map(x=>normalize(x.conditions[k]));
   return new Set(k==='dispersion'?values:values.filter(Boolean)).size>1;
  });
  for(const x of valid){
   const key=x.q.shape;
   if(!key)continue;
   if(!groups.has(key))groups.set(key,[]);
   groups.get(key).push(x);
  }
  for(const x of rows){
   const group=x.reliable?groups.get(x.q.shape):null;
   x.duplicates=group?.length>1?group:null;
   if(x.duplicates)x.issues.push('疑似重复构象');
   else if(!x.q.shape||!x.reliable)x.gaps.push('缺少可比末态构象');
   else if(groups.size<2)x.gaps.push('没有其他可比构象');
   x.diff=x.reliable?differs.filter(([k])=>k==='dispersion'||normalize(x.conditions[k])).map(([,name])=>name):[];
   if(x.diff.length)x.issues.push('条件不同 · '+x.diff.join('、'));
   if(valid.length<2||!x.reliable)x.gaps.push('无法进行整批条件核对');
   x.verdict=x.issues.length?'issue':x.gaps.length?'pending':'clear';
  }
  return differs.map(([,name])=>name);
 }
 function reference(x){return `${x.j.user} · ${x.j.id}`}
 function download(rows){
  const header=['项目','账号','作业 ID','任务','运行状态','质检','复核线索','待核实内容','预期类型','预期来源',
   '已读虚频数','已读虚频 cm⁻¹','频率数','预计频率数','频率总数与原子数相符','⟨S²⟩','理论值','湮灭后','连接变化数','连接变化示例',
   '疑似重复账号和作业 ID','条件差异',...fields.map(([,name])=>name),'计算关键词','联算优化关键词','Gibbs Eh','日志路径','末段解析','日志修改时间 Unix','日志字节数'];
  const data=rows.map(x=>[x.j.project,x.j.user,x.j.id,x.j.name,x.status,verdicts[x.verdict],x.issues.join('；'),x.gaps.join('；'),
   targets[x.target]||'待指定',x.mode==='auto'?'自动':'手动',x.imag?.length,x.imag?.join(' '),x.q.modes,
   x.q.expectedModes,x.complete?'是':'待核实',x.spin,x.ideal,x.q.spinAfter,x.q.changeCount,x.q.changes?.join('；'),
   x.duplicates?.filter(y=>y!==x).map(reference).join('；'),
   x.diff.join('、'),...fields.map(([k])=>x.conditions[k]),x.r.route,x.q.optRoute,x.r.gibbs,pathOf(x.j),x.r.clipped?'是':'否',x.r.mtime,x.r.size]);
  function cell(v){
   let s=String(v??'');
   if(typeof v==='string'&&/^\s*[=+@-]/.test(v))s="'"+s;
   return '"'+s.replaceAll('"','""')+'"';
  }
  const csv=[header,...data].map(r=>r.map(cell).join(',')).join('\r\n');
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob(['\uFEFF',csv],{type:'text/csv;charset=utf-8;'}));
  a.download='ChemQueue-结果质检.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
 }
 const options=chosen=>Object.entries(targets).map(([k,t])=>`<option value="${k}" ${k===chosen?'selected':''}>${t}</option>`).join('');
 const number=n=>finite(n)?n.toFixed(3):'—';
 const frequencyLabel=x=>x.imag?`${x.imag.length} 个${x.complete?'':' · 待核实'}`:'缺少频率段';
 function evidence(x,reading,reason){
  const {i,j,r,q,imag,diff,duplicates,issues,gaps}=x;
  const matches=duplicates?.filter(y=>y!==x)||[];
  const conditions=fields.map(([k,n])=>`<div ${diff.includes(n)?'class="qc-warn"':''}><dt>${n}</dt><dd>${esc(x.conditions[k]??'未读到')}</dd></div>`).join('');
  return `<td colspan="6">
    <div class="qc-heading">
     <b>${esc(folders.taskName(j))} · ${esc(reference(x))}</b>
     <label>该项预期 <select class="field" data-qc-mode="${i}">${options(x.mode)}</select></label>
     ${reason?`<span class="muted">${esc(reason)}</span>`:`<button class="link" data-qc-read="${i}" ${reading?'disabled':''}>重新提取</button>
      <button class="link" data-qc-view="${i}" ${reading?'disabled':''}>打开计算分析</button>`}
    </div>
    ${issues.length?`<p class="qc-warn">${esc(issues.join(' · '))}</p>`:''}
    ${gaps.length?`<p>待核实　${esc(gaps.join(' · '))}</p>`:''}
    <p>频率数 ${esc(q.modes??'—')} / 预计 ${esc(q.expectedModes??'—')}　虚频 ${esc(imag?.length?imag.join('，')+' cm⁻¹':frequencyLabel(x))}　⟨S²⟩ ${number(x.spin)}　理论值 ${number(x.ideal)}　湮灭后 ${number(q.spinAfter)}</p>
    ${q.changeCount===0?'<p>首末坐标未见明显连接变化</p>':''}
    ${q.changes?.length?`<p>首末距离（最多列 6 对）　${esc(q.changes.join('，'))}</p>`:''}
    ${matches.length?`<p>末态距离相近　${esc(matches.slice(0,12).map(y=>`${folders.taskName(y.j)}（${reference(y)}）`).join('，'))}${matches.length>12?' 等 '+matches.length+' 项':''}</p>`:''}
    <dl>${conditions}</dl>
    ${q.optRoute?`<p>优化段　${esc(q.optRoute)}</p>`:''}
    <p>${esc(r.route||'未读到计算关键词')}</p>
    <p class="muted">${esc(j.project)}　${esc(pathOf(j)||'没有日志路径')}${r.clipped?'　仅末段':''}</p>
   </td>`;
 }
 function tableRow(x,expanded,reading,reason,failure){
  const {i,j,target,spinFlag,issues,gaps}=x;
  return `<tr class="qc-job" data-qc-row="${i}">
   <td><b title="${esc(folders.taskHint(j))}">${esc(folders.taskName(j))}</b><small>${esc(reference(x))}</small></td>
   <td><span class="qc-${x.verdict}">${verdicts[x.verdict]}</span><small>${esc(x.status)}</small></td>
   <td>${targets[target]||'待指定'}<small>${frequencyLabel(x)}</small></td>
   <td class="${spinFlag?'qc-warn':''}">${number(x.spin)}<small>理论 ${number(x.ideal)}</small></td>
   <td><span class="${issues.length?'qc-warn':''}">${esc(issues.join(' · ')||gaps.slice(0,2).join(' · ')||'已查项目未见异常')}</span>
    ${gaps.length?`<small>${gaps.length} 项待核实</small>`:''}
    ${failure?`<small class="qc-warn">${esc(failure)}</small>`:''}</td>
   <td><button class="link" aria-expanded="${expanded}" aria-controls="qcDetail${i}" data-qc-toggle="${i}">${expanded?'收起':'证据'}</button></td>
  </tr><tr class="qc-evidence" id="qcDetail${i}" ${expanded?'':'hidden'}>${expanded?evidence(x,reading,reason):''}</tr>`;
 }
 window.openQuality=function(jobs){
  if(!jobs?.length){toast('请先选择要核查的计算记录。');return}
  show(modal,'计算结果批量质检',`<div id="qcApp">
   <div class="qc-heading">
    <label>整批预期<select class="field" id="qcMode">${options('auto')}</select></label>
    <label>查看<select class="field" id="qcFilter">
     <option value="">全部记录</option><option value="issue">需复核</option><option value="pending">待核实</option>
     <option value="freq">虚频异常或缺失</option><option value="spin">自旋偏离</option><option value="geometry">连接变化</option>
     <option value="repeat">疑似重复构象</option><option value="diff">计算条件不同</option>
    </select></label>
    <button class="btn small" id="qcConform">构象叠合与去重</button>
    <button class="btn small" id="qcRead"></button>
   </div>
   <div id="qcSummary" aria-live="polite"></div>
   <div id="qcConditions"></div>
   <div id="qcRows"></div>
   <details class="qc-help"><summary>初筛规则与局限</summary>
    <p>仅对来源明确、已正常结束且未截断的结果做整批筛查。多步日志仅支持可识别的 Gaussian 优化与频率联算。极小值预期 0 个虚频，过渡态预期 1 个，仍须核对振动方向和反应路径。自动识别依据优化关键词，展开证据可单独改预期。切换整批预期会重置单项设置。</p>
    <p>用多重度 M 计算理论 ⟨S²⟩ = (M²−1)/4。实际值优先取湮灭前读数，绝对偏差大于 0.10 时提示。缺失的读数需另行核实。</p>
    <p>对 2–200 原子的完整末态按元素对比较全部距离，取整到 0.05 Å。相同指纹只提示疑似重复，可能包含镜像或遗漏近似构象。首末坐标按原子序号对应。常见非金属原子间距离变化至少 0.30 Å，且跨过共价半径和的 1.18 与 1.38 倍时列为连接变化线索。</p>
    <p>计算条件按已读字段比较。缺少标准态、溶剂细节、自定义基组或热校正来源时请复核原文。补读依次读取已离队作业的计算日志，每项最多 6 MiB，仅更新本机摘要，关闭窗口会停止后续读取。</p>
   </details>
  </div>`,`<button class="btn" data-close>关闭</button><button class="btn primary" id="qcExport">${icon('Download')}导出质检 CSV</button>`,'qc-dialog');
  const root=$('#qcApp'),mode=$('#qcMode'),filter=$('#qcFilter'),read=$('#qcRead'),output=$('#qcRows'),save=$('#qcExport');
  const overrides=new Map(),expanded=new Set(),failures=new Map(),counts=new Map();
  for(const j of archiveRows.length?archiveRows:jobs){
   for(const p of new Set([j.batchLog,j.report?.path].filter(Boolean))){
    const k=j.user+'\n'+p;
    counts.set(k,(counts.get(k)||0)+1);
   }
  }
  const conflict=j=>j.report?.sourceConflict?'同路径日志已被替换，请核实来源':pbsOutputLabel(pathOf(j))?'仅有 PBS 输出，待核实计算日志':!pathOf(j)?'无日志路径':counts.get(j.user+'\n'+pathOf(j))>1?'多条记录共用日志':
   j.batchLog&&j.report?.path&&j.batchLog!==j.report.path?'与提交时的日志路径不一致':'';
  const blocked=j=>j.active?'仍在队列':conflict(j)||
   (!demo&&(!j.report?.mtime||j.report?.size==null)?'缺少原日志大小或修改时间':
    !servers[j.user]?.online?'账号未连接':'');
  const unread=j=>!blocked(j)&&(!j.report?.quality?.v||
   (j.report?.clipped||j.report?.quality?.modeCountOK&&j.report.quality.modeIssue===undefined)&&j.report?.size<=6*1024*1024);
  const filters={
   issue:x=>x.verdict==='issue',pending:x=>x.verdict==='pending',spin:x=>x.spinFlag,
   geometry:x=>x.reliable&&x.q.changeCount,repeat:x=>x.duplicates,diff:x=>x.diff.length,
   freq:x=>!x.complete||!x.imag||!x.target||x.imag.length!==(x.target==='ts'?1:0)
  };
  const live=()=>root.isConnected&&modal.open;
  let reading=false,message='',all=[];
  function draw(){
   if(!live())return;
   all=jobs.map((j,i)=>check(j,i,overrides.get(i)||mode.value,conflict(j)));
   const diff=compare(all),rows=filters[filter.value]?all.filter(filters[filter.value]):all;
   const counts=['issue','pending','clear'].map(k=>`${verdicts[k]} ${all.filter(x=>x.verdict===k).length}`).join('　');
   $('#qcSummary').textContent=`显示 ${rows.length} / ${all.length} 项　${counts}　${message}`;
   $('#qcConditions').textContent=diff.length?`整批条件差异　${diff.join('、')}。请先核实再比较 ΔG。`:
    '正常结束仅表示运行状态。请展开证据核对缺项、计算条件和虚频方向。';
   const n=jobs.filter(unread).length;
   read.disabled=reading||!n;
   read.innerHTML=icon('RefreshCw')+`补读缺失信息 (${n})`;
   read.title='依次读取来源可核实且可补全的日志，单项最多 6 MiB。';
   const html=rows.map(x=>tableRow(x,expanded.has(x.i),reading,blocked(x.j),failures.get(x.i))).join('');
   output.innerHTML=html?`<table><thead><tr><th>任务 / 账号</th><th>质检 / 运行</th><th>预期 / 虚频</th><th>⟨S²⟩</th><th>复核线索</th><th>详情</th></tr></thead><tbody>${html}</tbody></table>`:'<p class="muted">当前条件下没有记录。</p>';
   save.disabled=reading||!rows.length;
   $('#qcConform').disabled=reading;
   $('#qcConform').onclick=()=>window.openConform({jobs:rows.map(x=>x.j)});
   save.onclick=()=>download(rows);
   save.title=`导出当前显示的 ${rows.length} 项`;
  }
  async function refresh(indices){
   if(reading||!indices.length)return;
   reading=true;message='';draw();
   let done=0;
   try{
    for(const [n,i] of indices.entries()){
     if(!live())return;
     const j=jobs[i],path=pathOf(j),runKey=j.runKey||'';
     read.innerHTML=spin()+`补读 ${n+1} / ${indices.length}`;
     failures.delete(i);
     try{
      if(blocked(j))throw Error(blocked(j));
      const data=await api('qualityRead',{user:j.user,id:j.id,runKey,path});
      if(data.user!==j.user||data.id!==j.id||data.runKey!==runKey||data.report?.path!==path)
       throw Error('记录与日志不一致，请刷新后核实。');
      j.report=data.report;j.flag=data.report.status;done++;
     }catch(e){failures.set(i,e.message)}
    }
    message=`已补读 ${done} 项，失败 ${indices.length-done} 项。`;
   }finally{
    reading=false;
    if(done&&view==='archive'&&$('#archiveTable'))drawArchive();
    draw();
   }
  }
  mode.onchange=()=>{overrides.clear();draw()};
  filter.onchange=()=>{draw();output.scrollTop=0};
  read.onclick=()=>refresh(jobs.flatMap((j,i)=>unread(j)?[i]:[]));
  output.onchange=e=>{
   if(e.target.matches('[data-qc-mode]')){overrides.set(Number(e.target.dataset.qcMode),e.target.value);draw()}
  };
  output.onclick=e=>{
   const button=e.target.closest('button');
   if(!button)return;
   const {qcRead,qcView,qcToggle}=button.dataset;
   if(qcRead!=null)refresh([Number(qcRead)]);
   if(qcView!=null){
    const j=jobs[Number(qcView)];
    if(blocked(j))return toast(blocked(j));
    window.chemView(j.user,pathOf(j),j);
    modal.addEventListener('close',()=>{if(view==='archive')archive()},{once:true});
   }
   if(qcToggle!=null){
    const i=Number(qcToggle),open=!expanded.has(i);
    if(open)expanded.add(i);else expanded.delete(i);
    button.setAttribute('aria-expanded',String(open));
    button.textContent=open?'收起':'证据';
    const detail=$('#qcDetail'+i);
    detail.innerHTML=open?evidence(all[i],reading,blocked(jobs[i])):'';
    detail.hidden=!open;
   }
  };
  draw();
 };
})();
