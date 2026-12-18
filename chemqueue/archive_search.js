// Search only the in-memory copy returned by archive(). No server calls or local file reads.
const archiveSearch=(()=>{
 'use strict';
 const fields={arUser:'账号',arProgram:'程序',arRoute:'方法 / 路线',arFormula:'分子式',arIssue:'诊断',arSince:'从',arUntil:'至'};
 let filters={},opened=false;
 const reset=()=>{filters={};opened=false;folders.reset('archive')};
 const account=()=>`<label class="filter btn"><select id="arUser" aria-label="筛选账号">
  <option value="">全部账号</option>${users.map(u=>`<option value="${esc(u)}">${esc(u)}</option>`).join('')}</select>${icon('ChevronDown')}</label>`;
 const panel=()=>`<div class="ar-fields" id="arFields" hidden>
  <label>方法、基组或路线<input type="search" class="field" id="arRoute" placeholder="如 B3LYP freq" maxlength="160"></label>
  <label>分子式 · 精确匹配<input type="search" class="field" id="arFormula" placeholder="如 C6H6 或 H₂O" maxlength="220"></label>
  <label>诊断或报错<input type="search" class="field" id="arIssue" placeholder="如 SCF" maxlength="160"></label>
  <label>计算程序<select class="field" id="arProgram"><option value="">全部程序</option><option>Gaussian</option><option>ORCA</option></select></label>
  <label>最后记录 · 从<input type="date" class="field" id="arSince" min="1970-01-01" max="9999-12-31"></label>
  <label>至（含当天）<input type="date" class="field" id="arUntil" min="1970-01-01" max="9999-12-31"></label>
  <span class="ar-help">在本机摘要中查找，空格分隔的关键词需全部命中。分子式区分元素大小写，顺序不限。缺少字段的作业可用名称或编号查找。</span>
 </div>
 <div class="ar-summary" id="arSummary" hidden><span id="arCount" role="status"></span>
  <span id="arChips"></span><button class="link" id="arClear">清除筛选</button></div>`;
 function bind(){
  if(archiveRows.some(j=>j.restoredHistory))$('#archiveFilter').add(new Option('备份记录','restored'));
  if(archiveFilter==='restored'&&!archiveRows.some(j=>j.restoredHistory))archiveFilter='';
  $('#archiveFilter').value=archiveFilter;
  $('#archiveFilter').setAttribute('aria-label','筛选任务状态');
  for(const key of Object.keys(fields)){
   const input=$('#'+key);
   input.value=filters[key]||'';
   input[input.tagName==='SELECT'?'onchange':'oninput']=()=>{if(key==='arUser')folders.reset('archive');filters[key]=input.value;drawArchive()};
  }
  $('#arToggle').onclick=()=>{opened=!opened;drawArchive()};
  $('#arClear').onclick=()=>{
   folders.reset('archive');
   filters={};
   $('#archiveText').value=archiveText='';
   $('#archiveFilter').value=archiveFilter='';
   for(const key of Object.keys(fields))$('#'+key).value='';
   drawArchive();$('#archiveText').focus();
  };
 }
 // The stored composition is usually alphabetized with explicit counts (e.g. H2 O1).
 // Parse element tokens before trimming separators: "C O" must never match cobalt.
 const elements=new Set(('H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr '+
  'Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu '+
  'Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og').split(' '));
 function formula(text){
  if(typeof text!=='string'||text.length>2048)return '';
  const counts=new Map();
  for(const word of text.normalize('NFKC').trim().split(/\s+/)){
   let pos=0;
   for(const m of word.matchAll(/([A-Z][a-z]?)(\d*)/g)){
    if(m.index!==pos||!elements.has(m[1])||m[2].startsWith('0')||m[2].length>7)return '';
    pos+=m[0].length;
    counts.set(m[1],(counts.get(m[1])||0)+Number(m[2]||1));
   }
   if(pos!==word.length)return '';
  }
  return [...counts.keys()].sort().map(k=>k+counts.get(k)).join(' ');
 }
 const norm=text=>text.normalize('NFKC').toLowerCase();
 const words=text=>[...new Set(norm(text).trim().split(/\s+/).filter(Boolean))];
 const day=value=>{
  if(!Number.isFinite(value)||value<=0)return '';
  const d=new Date(value*1000);
  if(!Number.isFinite(d.getTime()))return '';
  return [d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');
 };
 function searchable(job){
  const r=job.report||{},q=r.quality||{},profile=job.timingProfile||{};
  const list=[];
  function add(scope,name,value){
   if(typeof value==='string'&&value.trim()){
    const text=value.replace(/\s+/g,' ').trim();
    list.push({scope,name,text,key:norm(text)});
   }
  }
  for(const [name,value] of [['任务',job.name],['编号',job.id],['账号',job.user],['项目',job.project],
   ['节点',job.node],['队列',job.queue],['状态',jobStatus[job.flag]],['调度',labels[job.state]],
   ['程序',r.program||profile.program],['目录',job.workdir],['日志',r.path||job.batchLog]])add('job',name,value);
  add('formula','组成',r.composition);
  add('route','方法',q.method);
  add('route','基组',q.basis);
  if(typeof q.method==='string'&&q.method.trim()&&typeof q.basis==='string'&&q.basis.trim())
   add('route','方法 / 基组',q.method.trim()+'/'+q.basis.trim());
  add('route','路线',r.route);
  if(q.optRoute!==r.route)add('route','优化路线',q.optRoute);
  add('route','能量类型',r.energyKind);
  if(q.solvent!=='关键词未见 SCRF')add('route','溶剂',q.solvent);
  add('route','色散',q.dispersion);
  add('route','提交方法',profile.method);
  add('route','提交类型',profile.kind);
  add('issue','诊断',r.diagnosis);
  add('issue','振动模式',q.modeIssue);
  add('issue','几何检查',q.geometryNote);
  add('issue','调度器提示',job.reason);
  return list;
 }
 function query(text,status){
  const f=Object.fromEntries(Object.entries(filters).map(([k,v])=>[k,v.trim()]).filter(([,v])=>v));
  const active=Object.keys(f).filter(k=>k!=='arUser');
  const terms=words(text),route=words(f.arRoute||''),issue=words(f.arIssue||'');
  const exact=formula(f.arFormula);
  const problem=f.arFormula&&!exact?'分子式无效，请使用 C6H6 或 C6 H6。':
    f.arSince&&f.arUntil&&f.arSince>f.arUntil?'起始日期不能晚于结束日期。':
    ['arSince','arUntil'].some(k=>!$('#'+k).validity.valid)?'请填写完整的有效日期。':'';
  // A bare formula in the quick box can match the stored expanded composition.
  const tokens=text.normalize('NFKC').trim().split(/\s+/);
  const forms=new Map(tokens.map(word=>[norm(word),formula(word)]));
  const evidenceByJob=new Map();
  function match(job){
   if(problem||f.arUser&&job.user!==f.arUser)return false;
   if(f.arProgram&&(job.report?.program||job.timingProfile?.program)!==f.arProgram)return false;
   if(f.arSince||f.arUntil){
    const date=day(job.seen);
    if(!date||f.arSince&&date<f.arSince||f.arUntil&&date>f.arUntil)return false;
   }
   if(!terms.length&&!route.length&&!issue.length&&!exact)return true;
   const composition=formula(job.report?.composition);
   if(exact&&exact!==composition)return false;
   const values=searchable(job),hits=new Set();
   if(exact)hits.add(values.find(v=>v.scope==='formula'));
   function has(token,scope){
    const hit=values.find(v=>(!scope||v.scope===scope)&&
      (v.key.includes(token)||v.scope==='formula'&&composition&&forms.get(token)===composition));
    if(hit)hits.add(hit);
    return !!hit;
   }
   if(!route.every(t=>has(t,'route'))||!issue.every(t=>has(t,'issue'))||!terms.every(t=>has(t)))return false;
   evidenceByJob.set(job,[...hits]);
   return true;
  }
  function evidence(job){
   const restored=job.restoredHistory?'<span class="ar-restored" title="来自个人备份，当前状态以重新查询服务器为准">备份记录</span>':'';
   const paused=job.restoredStar&&job.starred?'<span class="ar-restored" title="取消星标后再点星，恢复此作业的自动下载">自动下载暂停</span>':'';
   const hits=evidenceByJob.get(job);
   if(!hits?.length)return restored+paused;
   const short=hits.slice(0,2).map(v=>v.name).join('、')+(hits.length>2?' 等 '+hits.length+' 项':'');
   return restored+paused+`<details class="ar-hit"><summary title="查看命中字段">命中 · ${esc(short)}</summary>
    ${hits.map(v=>`<div><strong>${esc(v.name)}</strong> ${esc(v.text)}</div>`).join('')}</details>`;
  }
  function summary(count,total){
   $('#arToggle').setAttribute('aria-expanded',String(opened));
   $('#arToggle span').textContent='高级搜索'+(active.length?' · '+active.length:'');
   $('#arFields').hidden=!opened;
   $('#arSummary').hidden=!(problem||active.length||text.trim()||status||f.arUser||folders.has('archive'));
   $('#arCount').classList.toggle('ar-warn',!!problem);
   $('#arCount').textContent=problem||`命中 ${count} / ${total} 项`;
   $('#arChips').innerHTML=active.map(k=>`<button class="ar-chip" data-ar-clear="${k}" title="移除${fields[k]}条件"><span>${fields[k]} · ${esc(f[k])}</span>${icon('X')}</button>`).join('');
   for(const btn of $('#arChips').querySelectorAll('button'))btn.onclick=()=>{
    const k=btn.dataset.arClear;delete filters[k];$('#'+k).value='';drawArchive()
   };
  }
  return {match,evidence,summary};
 }
 return {reset,account,panel,bind,query};
})();
