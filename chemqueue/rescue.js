'use strict';
// Prepare an independent copy. Only the batch dialog can request a submission.
function openRescue(j=null){
 const job=j?{user:j.user,id:j.id,runKey:j.runKey||''}:{};
 const online=!!j&&!!servers[j.user]?.online;
 const pbs=Number(j?.requestedMemory)/1024;
 const jobLabel=j?`${tag(j.user)}<b>${esc(folders.taskName(j))}</b><span class="mono muted">${esc(j.id)}</span>`:'<b>本地排查</b>';
 show(modal,'Gaussian 异常助手',`<section id="rescueRoot">
   <div class="row rescue-header">${jobLabel}<span class="muted right">${esc(j?.project||'预览不会提交作业')}</span></div>
   <div id="rescueGuide" role="status" aria-live="polite"></div>
   <div class="row">
    <span id="rescueLogName" class="muted">${j?'来自作业记录':'尚未导入日志'}</span>
    <button class="link right" id="rescueLoadLog">${icon('FileText')}导入日志</button>
    <button class="link" id="rescuePaste">粘贴日志</button>
    <input type="file" id="rescueLogFile" accept=".log,.out,.gout,.txt" hidden>
   </div>
   <div id="rescueLogBox" ${j?'hidden':''}>
    <textarea id="rescueLog" class="field mono" spellcheck="false" placeholder="粘贴日志末尾，或导入 .log / .out 文件。只读取最后 512 KiB。" aria-label="日志末尾"></textarea>
    <div class="row"><button class="link" id="rescueClear">${j?'使用作业记录':'清除日志'}</button><button class="btn small right" id="rescueDiagnose">分析日志</button></div>
   </div>
   <div class="row rescue-source">
    <b>原始输入</b><button class="link right" id="rescueLoadFile">${icon('Upload')}导入 GJF / COM</button>
    <input type="file" id="rescueFile" accept=".gjf,.com" hidden>
    ${online?'<button class="link" id="rescueRemote">查找作业输入</button>':''}
   </div>
   <div id="rescueFiles" class="row" hidden>
    <select class="field" id="rescuePaths" aria-label="作业输入文件"></select>
    <button class="btn small" id="rescueRead">读取输入</button>
   </div>
   <small id="rescueInputName" class="muted">${j&&!online?'当前账号未连接，可导入本地文件或粘贴输入。':'请核对任务和输入文件是否对应。'}</small>
   <textarea class="field mono" id="rescueText" aria-label="原始 Gaussian 输入" spellcheck="false" placeholder="粘贴完整单段 Gaussian 输入，最大 1 MiB。可在此手动编辑副本。"></textarea>
   <div class="rescue-options">
    <label>修正方式<select id="rescueRepair" class="field"><option value="auto">按诊断生成修改建议</option><option value="manual">保留上方输入的关键词</option></select></label>
    <label>重算起点<select id="rescueGeometry" class="field"><option value="original">沿用原始结构</option><option value="last">从日志最后完整结构新算</option></select></label>
   </div>
   <small class="muted" id="rescueOrigin"></small>
   <label class="row" id="rescueMemBox" hidden>计划申请内存 · GiB<input id="rescueMem" type="number" class="field" min="1" max="8192" step="1" value="${Number.isInteger(pbs)&&pbs>0?pbs:(accountResources[j?.user||submissionTarget()]?.[1]||4)}"></label>
   <div id="rescueReview" hidden>
    <b>待核对的修改</b>
    <div id="rescueDiff"></div>
    <div class="row"><b>重算副本</b><span class="mono muted right" id="rescueName"></span></div>
    <div id="rescueMeta"></div>
    <div id="rescueInspect">
     <textarea aria-label="修正后 Gaussian 输入" class="field mono" id="rescueResult" readonly spellcheck="false"></textarea>
     <div id="rescueMolecule"></div>
    </div>
    <small id="rescueESStatus" role="status" class="muted"></small>
    <p class="note" id="rescueNext"></p>
    <label class="row"><input id="rescueConfirm" type="checkbox">我已核对作业、输入与日志来源、结构和全部修改</label>
   </div>
   <div id="rescueWarning" role="alert" class="warn" hidden></div>
  </section>`,
  `<button class="btn" data-close>关闭</button><button class="btn primary" id="rescuePreview">生成预览</button>
   <button class="btn" id="rescueSave" disabled hidden>${icon('Download')}下载 GJF 副本</button>
   <button class="btn primary" id="rescueRetry" disabled hidden>预览重算</button>`,'rescue-window');
 const root=$('#rescueRoot'),log=$('#rescueLog'),text=$('#rescueText'),mem=$('#rescueMem');
 const preview=$('#rescuePreview'),save=$('#rescueSave'),check=$('#rescueConfirm'),warn=$('#rescueWarning');
 const review=$('#rescueReview'),guide=$('#rescueGuide'),name=$('#rescueInputName'),logName=$('#rescueLogName');
 const paths=$('#rescuePaths'),logBox=$('#rescueLogBox');
 const repair=$('#rescueRepair'),geometry=$('#rescueGeometry'),retry=$('#rescueRetry');
 const molecule=$('#rescueMolecule'),inspect=$('#rescueInspect');
 const recordName=logName.textContent;
 let serial=0,logVersion=0,fileVersion=0,previewVersion=0,scanVersion=0,basename=j?.name||'Gaussian',draft=null,diagnosis=null;
 const alive=()=>root.isConnected&&modal.open;
 function alertText(message=''){
  warn.hidden=!message;warn.textContent=message;
  if(message)warn.scrollIntoView({block:'nearest'});
 }
 function invalidate(){
  ++previewVersion;
  draft=null;check.checked=false;save.disabled=save.hidden=review.hidden=retry.hidden=retry.disabled=true;
  preview.hidden=preview.disabled=false;preview.textContent='生成预览';
  $('#rescueESStatus').textContent='';
  $('#rescueDiff').replaceChildren();$('#rescueResult').value='';molecule.replaceChildren();
  updateOptions();
  alertText();
 }
 function sourceChanged(fileName){
  ++fileVersion;invalidate();
  name.textContent=fileName||'已手动编辑，请再次核对和预览。';
  if(fileName)basename=fileName.split('/').pop().replace(/\.(gjf|com)$/i,'');
 }
 function showGuide(d){
  diagnosis=d;
  guide.innerHTML=`<strong>${esc(d.title)}</strong><div>${esc(d.hint)}</div>${d.detail&&d.code==='other'?`<small>${esc(d.detail)}</small>`:''}`;
  updateOptions();
 }
 function updateOptions(){
  const manual=repair.value==='manual';
  preview.disabled=!!diagnosis&&!diagnosis.canDraft&&(!manual||['normal','orca','empty'].includes(diagnosis.code));
  $('#rescueMemBox').hidden=manual||diagnosis?.code!=='memory';
  const origin=geometry.value==='last'?
    (log.value.trim()?'读取上方本地日志。':j?'预览时读取原作业日志末尾，最多 6 MiB。':'请导入或粘贴日志。')+
     '仅支持无约束的单段 Å 直角坐标，需核对元素顺序、电荷和多重度。':'保留上方输入的几何结构。';
  $('#rescueOrigin').textContent=origin+'新算不从 .chk 续算，不恢复波函数或优化历史。';
 }
 function logChanged(label){
  ++logVersion;++serial;diagnosis=null;invalidate();
  logName.textContent=log.value.trim()?(label||'使用手动输入的日志'):recordName;
  guide.textContent='日志已更新，点击“分析日志”核对原因。';
  $('#rescueMemBox').hidden=true;
 }
 async function diagnose(){
  const n=++serial;
  invalidate();guide.textContent='正在核对日志…';
  try{
   const d=await api('rescue',{...job,action:'diagnose',log:log.value});
   if(alive()&&n===serial)showGuide(d);
  }catch(e){if(alive()&&n===serial){guide.textContent='暂时无法诊断';alertText(e.message)}}
 }
 repair.onchange=geometry.onchange=invalidate;
 function fileInput(button,input,isLog){
  const field=$(input);
  $(button).onclick=()=>field.click();
  field.onchange=async()=>{
   const f=field.files[0];field.value='';
   if(!f)return;
   const n=isLog?++logVersion:++fileVersion;
   invalidate();
   try{
    if(!isLog&&(!/\.(gjf|com)$/i.test(f.name)||f.size>1048576))throw Error('请选择不超过 1 MiB 的 GJF 或 COM 输入。');
    let data=await (isLog?f.slice(-524288):f).text();
    if(isLog&&f.size>524288)data=data.slice(data.indexOf('\n')+1);
    if(!alive()||n!==(isLog?logVersion:fileVersion))return;
    if(!data.trim()||data.includes('\0')||(!isLog&&data.includes('\ufffd')))throw Error('无法解读该文件，请确认是 UTF-8 纯文本。');
    if(isLog){
     log.value=data;logChanged(f.name+(f.size>524288?' · 末尾 512 KiB':''));logBox.hidden=true;
     await diagnose();
    }else{text.value=data;sourceChanged(f.name)}
   }catch(e){if(alive()&&n===(isLog?logVersion:fileVersion))alertText(e.message)}
  };
 }
 fileInput('#rescueLoadLog','#rescueLogFile',true);
 fileInput('#rescueLoadFile','#rescueFile',false);
 $('#rescuePaste').onclick=()=>{logBox.hidden=false;log.focus()};
 $('#rescueClear').onclick=()=>{log.value='';logChanged();diagnose()};
 $('#rescueDiagnose').onclick=diagnose;
 log.oninput=()=>logChanged();text.oninput=()=>sourceChanged();mem.oninput=invalidate;
 if(online){
  const find=$('#rescueRemote'),read=$('#rescueRead');
  find.onclick=async()=>{
   const n=++scanVersion;
   ++fileVersion;find.disabled=true;invalidate();$('#rescueFiles').hidden=true;
   try{
    const files=await api('rescue',{...job,action:'scan'});
    if(!alive()||n!==scanVersion)return;
    if(!files.length)throw Error('未找到对应输入文件，请从本地导入 GJF 或 COM。');
    paths.replaceChildren(...files.map(f=>new Option(f.name,f.path)));
    if(files.length>1)paths.selectedIndex=-1;
    $('#rescueFiles').hidden=false;
   }catch(e){if(alive()&&n===scanVersion)alertText(e.message)}
   finally{find.disabled=false}
  };
  paths.onchange=()=>{++fileVersion;invalidate()};
  read.onclick=async()=>{
   if(!paths.value)return alertText('请选择与本次计算对应的输入文件。');
   const n=++fileVersion,path=paths.value;
   invalidate();read.disabled=true;
   try{
    const data=await api('rescue',{...job,action:'input',path});
    if(alive()&&n===fileVersion){text.value=data;sourceChanged(path)}
   }catch(e){if(alive()&&n===fileVersion)alertText(e.message)}
   finally{read.disabled=false}
  };
 }
 function structureView(s){
  const meta=$('#rescueMeta');
  inspect.classList.toggle('with-geometry',!!s);
  if(!s){
   meta.textContent='沿用输入结构。无法可靠显示三维构型，请人工核对坐标与单位。';
   return;
  }
  const stats=`${s.coordinates.length} 个原子 · 电荷 ${s.charge} · 多重度 ${s.spin} · Å`;
  const local=s.source==='本地日志';
  meta.textContent=s.source?
   `${local?logName.textContent:s.source} · ${s.orientation} · 所读片段第 ${s.line} 行 · `+
   (s.step==null?'未找到步号。':`日志最近步号 ${s.step}，请核实与构型的对应关系。`)+
   (s.skipped?`已跳过末尾 ${s.skipped} 张未完成的坐标表。`:'')+
   `元素顺序、电荷及多重度一致。请核对同元素原子和连接关系。\n${stats}`:
   `原始结构 · ${stats}`;
  molecule.innerHTML=`<div><canvas data-geometry tabindex="0" aria-label="重算起始结构，可拖动或用方向键旋转，滚轮缩放"></canvas></div>
    <div class="row"><button class="link" data-zoom="reset">复位</button><button class="link" data-xyz>下载 XYZ</button>
     <button class="link right" id="rescueES">用 ES 核对</button></div>`;
  window.chemMolecule(molecule,{coordinates:s.coordinates,modes:[],path:draft.file.name});
  const es=$('#rescueES'),n=previewVersion;
  es.onclick=async()=>{
   if(!draft||n!==previewVersion)return;
   es.disabled=true;
   const xyz=[String(s.coordinates.length),'ChemQueue retry in angstrom',...s.coordinates.map(a=>a.join(' '))].join('\n')+'\n';
   try{
    const r=await api('esStructure',{name:draft.file.name.replace(/\.gjf$/i,'.xyz'),xyz});
    if(alive()&&n===previewVersion)$('#rescueESStatus').textContent=r.message;
   }catch(e){if(alive()&&n===previewVersion)alertText(e.message)}
   finally{es.disabled=false}
  };
 }
 function previewResult(result){
  showGuide(result.diagnosis);
  const stem=basename.replace(/[^\u4e00-\u9fff\w+.-]/g,'_').replace(/^\.+/,'').slice(0,95)||'Gaussian';
  const file=new File([result.content],stem+'_retry.gjf',{type:'text/plain;charset=utf-8'});
  const options=j?{user:j.user,project:result.project,retryOf:job}:{};
  if(repair.value==='auto'&&result.diagnosis.code==='memory')options.memory=Number(mem.value);
  const reason=!result.canRetry?'当前作业仍在队列中或已正常结束，请核实原作业。':
    file.size>262144?'副本超过批量提交的 256 KiB 限制。':
    j&&!hasQueue(j.user)?'原作业所在的服务器仅支持查看作业。':
    j&&!servers[j.user]?.online?'请先连接原作业账号。':
    !queueUsers().some(u=>servers[u]?.online)?'请先连接一个 计算服务器。':'';
  draft={file,options,reason};
  $('#rescueDiff').innerHTML=result.changes.map(c=>{
   const diff=`${c.before?`<div class="minus">− ${esc(c.before)}</div>`:''}<div class="plus">+ ${esc(c.after)}</div>`;
   return c.geometry?`<details><summary>对照原始与替换后的坐标</summary>${diff}</details>`:diff;
  }).join('')||'<div>副本保留上方输入，未自动修改关键词。</div>';
  $('#rescueResult').value=result.content;$('#rescueName').textContent=file.name;
  $('#rescueNext').textContent=(reason?reason+'当前仅可下载副本。':
    (j?`将关联原作业 ${job.id}，沿用 ${job.user} 和项目「${result.project}」。`:'本地输入按独立任务预览，不关联历史作业。')+
    (options.memory?`按 ${options.memory} GiB 自定义申请内存。`:'下一步按账号默认值同步核数和内存，可手动调整。')+
    '核对脚本并再次确认后才会在新目录提交。')+'已有 %Chk 会使用新文件名。副本未经 Gaussian 试跑。';
  review.hidden=save.hidden=retry.hidden=false;preview.hidden=true;
  structureView(result.structure);
  review.scrollIntoView({block:'start'});
 }
 preview.onclick=async()=>{
  invalidate();++serial;
  if(j&&geometry.value==='last'&&!log.value.trim()&&!servers[j.user]?.online)
   return alertText('请先连接原作业账号，或导入同一作业的本地日志。');
  const n=previewVersion;
  preview.disabled=true;preview.textContent='正在核对…';
  try{
   const result=await api('rescue',{...job,action:'preview',content:text.value,log:log.value,memory:mem.value,
     geometry:geometry.value,repair:repair.value});
   if(!alive()||n!==previewVersion)return;
   previewResult(result);
  }catch(e){if(alive()&&n===previewVersion)alertText(e.message)}
  finally{if(alive()&&n===previewVersion){preview.textContent='生成预览';updateOptions()}}
 };
 check.onchange=()=>{save.disabled=!draft||!check.checked;retry.disabled=save.disabled||!!draft?.reason};
 retry.onclick=()=>{
  if(!draft||!check.checked||draft.reason)return;
  window.batchSubmit([draft.file],false,draft.options);
 };
 save.onclick=()=>{
  if(!draft||!check.checked)return;
  const a=document.createElement('a');
  a.href=URL.createObjectURL(draft.file);
  a.download=draft.file.name;document.body.append(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(a.href),15000);
 };
 diagnose();
}

