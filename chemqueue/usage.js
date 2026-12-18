// Read-only. Never write a recommendation into a queue option or input template.
(()=>{
 'use strict';
 const kind={final:'终态',sample:'在队采样',missing:'资料不全'};
 const mode={live:'仍在队',normal:'正常离队',other:'其他离队'};
 const basis={total:'总申请量',perCore:'pmem × 核数',legacy:'历史申请值',unknown:'申请量未核实'};
 const num=(x,d=2)=>Number.isFinite(x)?Number(x.toFixed(d)).toString():'—';
 const pct=x=>Number.isFinite(x)?num(x)+'%':'—';
 const gib=x=>Number.isFinite(x)?(x>0&&x<5.12?'＜0.01':num(x/1024)):'—';
 const dur=v=>{
  if(!Number.isFinite(v))return '—';
  if(v<60)return num(v,1)+'秒';
  let s=Math.round(v);
  const h=Math.floor(s/3600),m=Math.floor(s%3600/60);
  return h?h+'时'+(m?m+'分':''):m+'分'+(s%60?s%60+'秒':'');
 };
 const clock=v=>Number.isFinite(v)?[Math.floor(v/3600),Math.floor(v%3600/60),v%60].map(n=>String(n).padStart(2,'0')).join(':'):'—';
 const option=(v,s,pick)=>`<option value="${esc(v)}" ${v===pick?'selected':''}>${esc(s)}</option>`;
 const select=(id,label,options,pick)=>`<label>${label}<select id="us${id}" class="field">${options.map(([v,s])=>option(v,s,pick)).join('')}</select></label>`;
 const chip=r=>`<span class="us-chip ${r.kind}">${kind[r.kind]}</span>`;
 const spec=r=>(r.cores??'—')+' 核 / '+(r.requested?gib(r.requested)+' GiB':'内存未记');
 const channel=r=>`<b class="us-server ${alternate(r.user)?'alt':''}">${esc(r.user)}</b>`;
 const mini=(n,fn)=>n.n?(n.n===1?'1 项':fn(n.p25)+' – '+fn(n.p75)):'无记录';
 const value=(n,fn)=>`<b>${fn(n.p50)}</b><small>${mini(n,fn)}</small>`;
 const span=x=>Math.min(100,Math.max(0,x));
 function bar(s){
  if(!s.n)return '';
  const start=span(s.p25);
  return `<div class="us-axis" aria-hidden="true"><i style="left:${start}%;width:${span(s.p75)-start}%"></i><b style="left:${span(s.p50)}%"></b></div>`;
 }
 function summary(g){
  const s=g.stats;
  const times=['queue','wait','elapsed','total'];
  return `<tr data-us-spec="${g.key}" class="${alternate(g.user)?'alt':''}">
   <td>${channel(g)} <b>${spec(g)}</b><small>${esc(g.label)}</small>
     <small>${basis[g.basis]}${g.legacy?' · 旧记录':''}</small></td>
   <td>${chip(g)}<small>${mode[g.mode]}</small></td>
   <td class="us-rate">${value(s.cpu,pct)}${bar(s.cpu)}</td>
   <td class="us-rate"><b>${gib(s.memory.p50)}</b> ${s.memoryPct.n?`<span>${pct(s.memoryPct.p50)}</span>`:''}
    <small>${mini(s.memory,gib)}</small>${bar(s.memoryPct)}
    ${g.over?`<small class="us-attn">${g.over} 项超过申请值</small>`:''}</td>
   ${times.map(k=>`<td>${value(s[k],dur)}${s[k].n&&s[k].n<g.n?`<small>${s[k].n} / ${g.n} 项</small>`:''}</td>`).join('')}
   <td><button class="link" data-us-group="${g.key}">${g.n} 项 ${icon('ChevronRight')}</button></td>
  </tr>`;
 }
 function notes(d){
  return `<details class="us-notes"><summary>统计口径与读数限制</summary>
   <p>日期按本机最后记录时间筛选。各 计算服务器分别计时。旧记录仅按单个执行节点和同一份调度记录的核数核算，未保存原始槽位与申请内存类型。新记录还会核对单节点申请与执行槽位。</p>
   <p>终态需要 PBS C/F 或 Slurm 已核实终态及有效起止时刻。R 或 E 保留最后一次在队采样，运行时间仅截至采样。CPU 利用率 = 累计 CPU 秒 ÷（同次运行秒 × 核数）。缺少有效计时、重跑或超过 100% 时只列明细。CPU 利用率不能单独说明并行加速效果。</p>
   <p>PBS 内存为 resources_used.mem。Slurm 仅在核实后显示申请量，未采集的实测值留空。百分数以各作业的申请记录为分母。pmem 按每核限额折算，旧记录可能包含折算值。内存超出申请时保留原百分数。缺失或单位不明时留空，采样读数不能证明峰值或可安全降配。</p>
   <p>开跑前等待含挂起、依赖等时间。只有连续记录能证明全程普通排队，才列普通排队时长。提交至完成取终态完成时刻减提交时刻，可能与等待加运行有偏差。</p>
   <p>同类按程序、类型、方法和基组、确切原子数区分。分类不全仍按账号、程序与规格汇总，仅供查看。中位数下方显示 P25–P75，横条上的点为中位数，色带为中间 50% 的范围，刻度上限 100%。申请量不同、在队与终态、旧记录和新记录分开统计。${d.demo?'当前为演示数据。':''}</p>
  </details>`;
 }
 function csv(rows,d){
  const cols=['服务器别名','作业 ID','作业名','本机最后记录','分类','结果范围','证据','申请核数','CPU 秒','运行秒','CPU 利用率 %','内存 MiB','申请记录 MiB','内存口径','内存占比 %','普通排队秒','开跑前等待秒','提交至完成秒','核数依据','提示'];
  const data=rows.map(j=>[j.user,j.id,j.name,fmtDate(j.seen),j.label,mode[j.mode],kind[j.kind],j.cores,j.cput,j.elapsed,
   j.cpu==null?null:+j.cpu.toFixed(5),j.memory,j.requested,basis[j.basis],j.memoryPct==null?null:+j.memoryPct.toFixed(5),j.queue,j.wait,j.total,
   j.legacy?'历史单节点记录':'调度器核验字段',j.notes.join('，')]);
  const cell=x=>{
   let v=String(x??'').replace(/[\0-\x1f]+/g,' ');
   if(typeof x==='string'&&/^\s*[+=@-]/.test(v))v="'"+v;
   return '"'+v.replaceAll('"','""')+'"';
  };
  const blob=new Blob(['\uFEFF'+[cols,...data].map(r=>r.map(cell).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'});
  const a=document.createElement('a');
  a.href=URL.createObjectURL(blob);a.download='ChemQueue-资源复盘'+(d.demo?'示例':'')+'.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
 }

 window.openUsage=function(opt={}){
  const batch=opt.batch||'',offset=opt.offset||0;
  const filters={days:opt.days||(batch?'all':'90'),user:'',scope:batch?'all':'normal',profile:'',kind:'',...opt.filters};
  let data=null,revision=0,group=opt.group||'',page=opt.page||0,sort=opt.sort||'seen',query=opt.query||'',gp=opt.gp||0;
  const button=(id,text,cls='btn')=>`<button class="${cls}" id="us${id}">${text}</button>`;
  show(modal,'资源使用复盘'+(batch?' · 批次 #'+batch:''),`<div id="usageRoot">
   <div class="us-filters">
    ${select('Days','最后记录',[['7','近 7 天'],['30','近 30 天'],['90','近 90 天'],['all','全部日期']],filters.days)}
    ${select('User','服务器',[['','全部 计算服务器'],...queueUsers().map(u=>[u,u])],filters.user)}
    ${select('Scope','作业范围',[['normal','正常离队'],['departed','所有离队'],['live','在队运行及退出中'],['all','全部记录']],filters.scope)}
    ${select('Profile','计算分组',[['','全部计算']],filters.profile)}
   </div>
   <div id="usInfo" role="status"></div><div id="usResult"></div>
  </div>`,`${batch?button('BatchBack',icon('ChevronLeft')+'批次 #'+esc(batch),'link'):button('Timing',icon('ChartSpline')+(queueUsers().length>1?'历史耗时对比':'历史耗时'),'link')}
   <span class="us-gap"></span>${button('Refresh',icon('RefreshCw')+'刷新统计') }
   <button id="usCSV" class="btn" disabled title="含作业名称和编号，分享前请核对">导出明细 CSV</button><button class="btn" data-close>关闭</button>`,'us-dialog');
  const root=$('#usageRoot'),display=$('#usResult'),info=$('#usInfo'),download=$('#usCSV');
  const live=()=>root.isConnected&&modal.open;
  const saved=()=>({batch,offset,filters:{...filters},page,sort,group,query,gp});
  const matching=()=>{
   const q=query.trim().toLowerCase();
   const rows=data.jobs.filter(j=>(!group||j.key===group)&&(!q||(j.id+' '+j.name+' '+(j.displayName||'')).toLowerCase().includes(q)));
   if(sort!=='seen')rows.sort((a,b)=>sort==='low'?(a.cpu??101)-(b.cpu??101):(b[sort]??-1)-(a[sort]??-1));
   return rows;
  };
  function inspect(j){
   const label=j.kind==='sample'?(j.active?'在队采样':'最后一次在队采样'):kind[j.kind];
   const rows=[['服务器',j.user],['作业 ID',j.id],['计算节点',j.node||'—'],['采样状态',(j.state||'—')+' · '+label],
     ['计算分组',j.label],['本机最后记录',fmtDate(j.seen)],['申请核数',j.cores??'—'],['CPU 利用率',pct(j.cpu)],
     ['内存读数',j.memory==null?'—':num(j.memory,3)+' MiB'],['申请内存记录',j.requested==null?'—':num(j.requested,3)+' MiB'],
     ['占申请记录',pct(j.memoryPct)],['内存口径',basis[j.basis]],['累计 CPU 时间',clock(j.cput)],['运行时长',clock(j.elapsed)],
     ['普通排队',clock(j.queue)],['开跑前等待',clock(j.wait)],['提交至完成',clock(j.total)],['资源依据',j.legacy?'历史记录 · 未留存原始槽位':j.kind==='missing'?'查看核对提示':'单节点槽位已核对']];
   show(promptBox,'资源明细',`<div class="us-inspect"><b>${esc(j.displayName||j.name)}</b>
    <p>${j.cpu!=null?`${j.cput} CPU 秒 ÷（${j.elapsed} 秒 × ${j.cores} 核）= ${pct(j.cpu)}`:'本次记录无法核实 CPU 利用率'}</p>
    <dl>${rows.map(([k,v])=>`<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>
    ${j.notes.map(n=>`<p class="us-attn">${esc(n)}</p>`).join('')}
    <p>${j.kind==='sample'?'运行读数只截至上次采样，不能当作终态。':''}时间格式为时、分、秒。缺失值不计为零。</p></div>`,
    cancel+(!data.demo?button('OpenJob','查看原作业','btn primary'):''),'us-detail');
   const orig=$('#usOpenJob');
   if(orig)orig.onclick=async()=>{
    orig.disabled=true;
    try{
     const job=await api('usageJob',{user:j.user,id:j.id,runKey:j.runKey||''});
     if(!live()||!orig.isConnected||!promptBox.open)return;
     promptBox.close();recordedJob(job);
     modal.querySelector('.dlgfoot').insertAdjacentHTML('afterbegin',button('Return',icon('ChevronLeft')+'资源复盘','link'));
     $('#usReturn').onclick=()=>window.openUsage(saved());
    }catch(e){if(orig.isConnected&&promptBox.open){fail(promptBox,e);orig.disabled=false}}
   };
  }
  function detail(){
   const rows=matching(),size=12,n=Math.ceil(rows.length/size);
   page=Math.max(0,Math.min(n-1,page));download.disabled=!rows.length;
   const shown=rows.slice(page*size,(page+1)*size);
   const g=data.groups.find(r=>r.key===group);
   $('#usGroup').innerHTML=g?`<button class="link" id="usReset">${esc(g.user)} · ${spec(g)} · ${kind[g.kind]} ${icon('X')}</button>`:'';
   if(g)$('#usReset').onclick=()=>{group='';page=0;detail()};
   $('#usJobs').innerHTML=rows.length?`<div class="us-scroll"><table><thead><tr><th>作业 · 点击查看依据</th><th>记录</th><th>核数</th><th>CPU 利用率</th><th>内存 / 申请 GiB</th><th>运行时间</th><th>核对提示</th></tr></thead>
    <tbody>${shown.map((j,i)=>`<tr><td>${channel(j)}<button class="link" data-us-job="${i}">${esc(j.displayName||j.name||j.id)}</button><small>${esc(j.id)} · ${esc(fmtDate(j.seen))}</small></td>
     <td>${chip(j)}<small>${mode[j.mode]}</small></td><td>${j.cores??'—'}</td><td>${pct(j.cpu)}</td>
     <td>${gib(j.memory)} / ${gib(j.requested)}<small class="${j.memoryPct>100?'us-attn':''}">${pct(j.memoryPct)}</small></td>
     <td>${clock(j.elapsed)}</td><td class="us-reason">${esc(j.notes.join(' · ')||j.label)}</td></tr>`).join('')}</tbody></table></div>
    <div class="us-line us-pages"><span>${rows.length} 项 · CSV 包含筛选后的全部明细及作业名</span><span class="us-gap"></span>
     ${button('Prev','上一页','link')}${page+1} / ${n}${button('Next','下一页','link')}</div>`:'<p class="us-blank">没有匹配的作业明细</p>';
   if(!rows.length)return;
   for(const b of root.querySelectorAll('[data-us-job]'))b.onclick=()=>inspect(shown[+b.dataset.usJob]);
   $('#usPrev').disabled=page===0;$('#usNext').disabled=page+1>=n;
   for(const [id,step] of [['Prev',-1],['Next',1]])$('#us'+id).onclick=()=>{
    page+=step;detail();$('#usDetail').scrollIntoView({block:'start'});
   };
  }

  function render(){
   const d=data, batchInfo=d.batchInfo;
   info.textContent=(d.demo?'演示数据 · ':'')+(batchInfo?`共 ${batchInfo.total} 项，已受理 ${batchInfo.accepted} 项，${batchInfo.missing} 项回执未关联。`:'')+
    '仅读取本机记录 · '+fmtDate(d.asOf);
   $('#usProfile').innerHTML=option('','全部计算',filters.profile)+d.profiles.map(p=>option(p.id,p.label+' · '+p.n+' 项',filters.profile)).join('')+
    (filters.profile&&!d.profiles.some(p=>p.id===filters.profile)?option(filters.profile,'所选分组暂无记录',filters.profile):'');
   const n=Object.values(d.totals).reduce((a,b)=>a+b,0),total={all:n,...d.totals};
   const over=d.jobs.filter(j=>j.memoryPct>100).length;
   const sample=d.jobs.some(j=>j.kind==='sample');
   const hints=[];
   if(sample)hints.push('在队采样仅反映采样时的用量，内存读数不能当作峰值。');
   if(over)hints.push(`${over} 项内存读数超过申请记录。`);
   if(d.jobs.some(j=>j.profile==='unknown'))hints.push('未分类记录缺少可靠的同类依据，不能用于判断加速效果。');
   const last=Math.max(0,Math.ceil(d.groups.length/8)-1);
   gp=Math.min(gp,last);
   if(!d.groups.some(g=>g.key===group))group='';
   display.innerHTML=`<div class="us-switch">${[['','全部记录'],['final','终态'],['sample','在队采样'],['missing','资料不全']].map(([v,label])=>
    `<button data-us-kind="${v}" aria-pressed="${filters.kind===v}"><span>${label}</span><b>${total[v||'all']}</b></button>`).join('')}</div>
    ${hints.length?`<div class="us-hint">${hints.join(' ')}</div>`:''}
    ${d.groups.length?`<div class="us-line"><h3>规格对比</h3><span>中位数与 P25–P75</span><span class="us-gap"></span>
       ${last?button('GPrev','上一页','link')+(gp+1)+' / '+(last+1)+button('GNext','下一页','link'):'点击项数筛选明细'}</div>
     <div class="us-scroll"><table id="usGroups"><thead><tr><th>服务器 · 核数 / 申请内存</th><th>读数依据</th><th>CPU 利用率</th><th>内存 GiB · 占比</th>
      <th>普通排队</th><th>开跑前等待</th><th>运行时间</th><th>提交至完成</th><th>明细</th></tr></thead>
      <tbody>${d.groups.slice(gp*8,gp*8+8).map(summary).join('')}</tbody></table></div>`:
      `<p class="us-blank">${d.jobs.length?'当前记录缺少可用的核效数据，具体原因见下方明细。':'当前范围暂无作业，可切换作业范围或扩大日期。'}</p>`}
     ${notes(d)}
     <div class="us-line" id="usDetail"><h3>作业明细</h3><span id="usGroup"></span><span class="us-gap"></span>
      <input class="field" type="search" id="usSearch" placeholder="查找作业名或编号" aria-label="查找作业名或编号" value="${esc(query)}">
      <select class="field" id="usOrder" aria-label="明细排序">${[['seen','最近记录'],['low','CPU 低到高'],['memoryPct','内存占比高到低'],['elapsed','运行时间长到短']].map(([k,s])=>option(k,s,sort)).join('')}</select>
     </div><div id="usJobs"></div>`;
   if(last){
    $('#usGPrev').disabled=gp===0;$('#usGNext').disabled=gp===last;
    $('#usGPrev').onclick=()=>{gp--;render()};$('#usGNext').onclick=()=>{gp++;render()};
   }
   for(const b of root.querySelectorAll('[data-us-kind]'))b.onclick=()=>{filters.kind=b.dataset.usKind;reset();load()};
   for(const b of root.querySelectorAll('[data-us-group]'))b.onclick=()=>{
    group=b.dataset.usGroup;page=0;query='';$('#usSearch').value='';detail();$('#usDetail').scrollIntoView({block:'start'});
   };
   $('#usSearch').oninput=e=>{query=e.target.value;page=0;detail()};
   $('#usOrder').onchange=e=>{sort=e.target.value;page=0;detail()};
   detail();
  }
  function reset(){page=gp=0;query=group=''}
  async function load(){
   const id=++revision;
   download.disabled=true;display.innerHTML='';info.textContent='正在核对本机调度记录…';
   try{
    const next=await api('usageStats',{...filters,batch});
    if(live()&&revision===id){data=next;render()}
   }catch(e){
    if(live()&&revision===id){info.textContent='读取失败，请重新刷新。';display.innerHTML=`<p class="warn">${esc(e.message)}</p>`}
   }
  }
  for(const id of ['Days','User','Scope','Profile'])$('#us'+id).onchange=e=>{
   filters[id.toLowerCase()]=e.target.value;
   if(id!=='Profile'){filters.profile='';$('#usProfile').value=''}
   reset();load();
  };
  $('#usRefresh').onclick=load;
  download.onclick=()=>csv(matching(),data);
  if(batch)$('#usBatchBack').onclick=()=>window.openBatches(batch,offset);
  else $('#usTiming').onclick=()=>window.openTiming();
  load();
 };
})();

