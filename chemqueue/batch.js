/* PBS workflow dialogs. Everything stays on this host until the final confirm. */
(() => {
  'use strict';
  const buttonBack = '<button class="btn" data-close>返回</button>';
  const templates = [
    ['小型', 2, 4, 24],
    ['标准', 8, 16, 48],
    ['大内存', 16, 64, 72]
  ];
  const defaults = user => profiles[user]?.executable||'g16';
  const work = plan => plan.parent.replace(/\/+$/,'')+'/'+plan.folder;
  const info = s => `<span class="muted">${esc(s)}</span>`;
  // Keep number inputs consistent with batch._plan, including the accepted
  // integer notation. Native number fields also accept e.g. 2e1 and 4.0.
  const limits = {bCores:'核数', bMem:'内存', bHours:'时限'};
  function resourceProblem(field) {
    const el = $('#'+field);
    return /^[1-9][0-9]{0,3}$/.test(el.value) && Number(el.value)<=Number(el.max)
      ? '' : limits[field]+'应为 1 到 '+el.max+' 的整数。';
  }
  function noServer(user) {
    const message=user
      ? `所选账号 ${user} 未连接。请在控制台连接该账号，或手动选择其他已连接的账号后再预览。`
      : '请先在控制台连接一个计算账号，再预览或提交作业。';
    if(!modal.open)return show(modal,'连接服务器','<p>'+esc(message)+'</p>',buttonBack);
    // A local Gaussian editor or ES import dialog may contain unsaved changes.
    fail(modal,Error(message));
    modal.querySelector('.error').scrollIntoView({block:'nearest'});
  }

  // availmem can include swap. Discount all reported swap for a cautious estimate.
  function estimate(n) {
    if (!(n.memFree >= 0 && n.memFree != null && n.physical > 0 && n.memTotal >= n.physical)) return null;
    return Math.max(0, Math.min(n.physical, n.memFree - (n.memTotal - n.physical)));
  }
  window.queueMemoryEstimate=estimate;
  function recommend(cores, memory, byAccount=false) {
    const rows = queueUsers().map(user => {
      const s = servers[user];
      const [cpu,gib]=byAccount?accountResources[user]:[cores,memory];
      if (!s.online) return {user, priority:-1, label:'未连接'};
      const nodes=s.nodes||[], queued=s.jobs.filter(j=>j.state==='queued').length;
      const known=nodes.filter(n=>['idle','partial','busy'].includes(n.status));
      const missing=nodes.some(n=>n.status==='unknown');
      if(!known.length)return {user, priority:0, queued, best:null,
        label:!nodes.length?'暂无节点数据':missing?'节点状态待核实':'暂无在线节点'};
      const active = known.filter(n=>n.status!=='busy');
      const coreFit = active.filter(n=>n.free>=cpu);
      const fit = coreFit.filter(n=>estimate(n)>=gib*1024);
      const unknown = coreFit.some(n=>estimate(n)===null);
      const best = Math.max(0, ...active.map(n=>n.free||0));
      const ram = Math.max(0,...coreFit.map(n=>estimate(n)||0));
      const priority = fit.length ? 3 : unknown ? 2 : coreFit.length ? 1 : 0;
      const label = fit.length ? fit.length+' 台符合估算'
        : !coreFit.length ? (missing?'已知节点空闲核数不足':'空闲核数不足') : unknown ? '内存待核实' : '估算内存不足';
      return {user, priority, best, ram, queued, label, missing, count:fit.length};
    });
    const ranked = rows.filter(r=>r.priority===3)
      .sort((a,b)=>b.count-a.count || a.queued-b.queued || b.best-a.best || b.ram-a.ram);
    const best = ranked.length ? ranked[0].user : null;
    return {rows,best};
  }
  function recommendationUI() {
    const target = $('#bRecommend'), c=Number($('#bCores').value), m=Number($('#bMem').value);
    const error=resourceProblem('bCores')||resourceProblem('bMem');
    if (error) {
      target.innerHTML = info(error);
      return;
    }
    const auto=$('#bTemplate').value==='account';
    const {rows,best}=recommend(c,m,auto);
    target.innerHTML=`<div class="b-rec-list">${rows.map(r=>`<div class="b-rec ${r.user===best?'b-best':''}">
      <div class="row">${tag(r.user)}${auto?info(accountResources[r.user].join(' 核 / ')+' GiB'):''}${r.user===best?'<b class="success">推荐</b>':''}<span class="right">${esc(r.label)}</span></div>
      ${r.priority<0?info('登录后可参与比较。'):info((r.best==null?'':`${r.missing?'已知':''}单节点最多空闲 ${r.best} 核 · `)+`我的排队 ${r.queued} 项`)}
      ${r.priority>0?info('满足核数的节点中，保守可用内存最大约 '+(r.ram?unit(r.ram)+' GiB':'未知或为零')):''}
    </div>`).join('')}</div>
    <div class="row b-hint"><span>${best?'按每个作业的需求比较，优先考虑满足条件的节点数和个人排队数。':'当前没有足够数据或空闲资源作出推荐，仍可选择服务器排队。'}预计内存扣除上报的交换空间。实际启动时间由调度器决定。</span>
    ${best&&best!==$('#bUser').value&&!$('#bUser').disabled?`<button class="link" id="bUse">改用 ${esc(best)}</button>`:''}</div>`;
    if ($('#bUse')) $('#bUse').onclick=()=>{$('#bUser').value=best;$('#bUser').onchange()};
  }

  function directoryBrowser() {
    let serial=0;
    const area=$('#bBrowse'),path=$('#bParent'),user=$('#bUser');
    const reset=()=>{serial++;area.innerHTML='';area.hidden=true};
    async function browse(p) {
      const n=++serial;
      area.hidden=false;
      area.innerHTML=spin()+' 读取目录…';
      try {
        const d=await api('browse',{user:user.value,path:p||'~'});
        if(n!==serial||!area.isConnected)return;
        const dirs=d.items.filter(f=>f.dir);
        area.innerHTML=`<div class="row"><b class="mono break">${esc(d.path)}</b>
          <button class="btn small right" id="bSelect">选择此目录</button>
          <button class="icon" id="bHide" aria-label="收起目录">${icon('X')}</button></div>
          <div class="b-folders">${d.parent?`<button class="link" id="bBack">${icon('ArrowUp')}上级目录</button>`:''}
          ${dirs.map((dir,i)=>`<button class="link" data-b-dir="${i}">${icon('Folder')}${esc(dir.name)}</button>`).join('')||info('未显示子目录')}</div>
          ${d.truncated?info('仅列出部分目录，可直接输入完整路径。'):''}`;
        $('#bSelect').onclick=()=>{path.value=d.path;reset()};
        $('#bHide').onclick=reset;
        if($('#bBack'))$('#bBack').onclick=()=>browse(d.parent);
        area.querySelectorAll('[data-b-dir]').forEach(b=>b.onclick=()=>browse(dirs[Number(b.dataset.bDir)].path));
      }catch(e){if(n===serial)area.innerHTML=`<span class="failure">${esc(e.message)}</span>`}
    }
    $('#bOpen').onclick=()=>browse(path.value.trim());
    path.oninput=reset;
    return reset;
  }

  function batchSubmit(initialFiles=[],esCores=false,options={}) {
    const target=options.user||scope,restore=options.restore,origin=options.retryOf;
    if(target&&!hasQueue(target))return toast('请选择 PBS 或 Slurm 服务器。');
    if(target&&!servers[target]?.online)return noServer(target);
    if(!online().some(hasQueue))return noServer();
    const files=[];
    const initial=target||recommend(null,null,true).best||online().find(hasQueue);
    const [cores,memory]=accountResources[initial];
    const label=u=>'账号默认 · '+accountResources[u].join(' 核 / ')+' GiB';
    const notice=restore?`<p class="note">恢复批次 #${esc(restore.id)} · 仅限未发出的原输入。已带入原设置，请核对后重新预览。</p>`:
      origin?`<p class="note">重算来源　${tag(origin.user)} <code>${esc(origin.id)}</code> · 新作业会使用独立目录。</p>`:'';
    const form=`${notice}<div class="b-head"><h3>单任务资源</h3>
      ${window.batchPresets?`<div class="pr-actions">
       ${origin||restore?'':`<button id="bPresets" class="btn small">${icon('Layers')}批次模板</button>`}
       <button id="bSpace" class="btn small">${icon('HardDrive')}空间预算</button></div>`:info('无需选择文件即可比较可用资源')}</div>
      <div id="bApplied" class="b-hint" aria-live="polite" hidden></div>
      <div class="b-grid b-params">
        <label>资源模板<select class="field" id="bTemplate">
          <option value="account" selected>${label(initial)}</option>
          ${templates.map(([title,c,m],i)=>`<option value="${i}">${title} · ${c} 核 / ${m} GiB</option>`).join('')}
          <option value="-1">自定义</option></select></label>
        <label>CPU 核数<input class="field" type="number" id="bCores" min="1" max="1024" value="${cores}"></label>
        <label>内存 GiB<input class="field" type="number" id="bMem" min="1" max="8192" value="${memory}"></label>
        <label>时限 / 小时<input class="field" type="number" id="bHours" min="1" max="999" value="72"></label>
      </div><div id="bRecommend"></div>
      <div class="b-head"><h3>提交位置</h3>${demo?info('离线演示，不会访问实际服务器'):''}</div>
      <div class="b-grid b-location">
        <label>目标账号<select class="field" id="bUser">${serverOptions(initial,true,true)}</select></label>
        <label>项目名称 · 可选<input class="field" type="text" id="bProject" maxlength="80" placeholder="例如 动力学研究"></label>
        <label><span id="queueTitle">队列 · 可选</span><input class="field mono" id="bQueue" placeholder="默认队列" maxlength="31"></label>
        <label>Gaussian 16 程序<input class="field mono" id="bExe" value="${esc(defaults(initial))}"></label>
        <label class="b-parent">远程父目录<div class="row"><input class="field mono" id="bParent" value="~"><button id="bOpen" class="btn">${icon('FolderOpen')}浏览</button></div></label>
      </div>
      <div id="bBrowse" hidden></div>
      ${origin?'':window.batchFlow.form()}
      <div class="b-head"><h3>Gaussian 输入文件</h3>${info('每份文件单独建目录，预览前不会上传')}</div>
      <input type="file" id="bFiles" accept=".gjf,.com" multiple hidden>
      <button class="b-drop" id="bDrop">${icon('FileCode2')}点击选择或拖入 .gjf / .com 文件 <small>每份 ≤ 256 KiB · 一批最多 50 份</small></button>
      <div id="bFileList"></div>
      <label class="b-sync"><input id="bSync" type="checkbox"><span id="bSyncLabel"></span></label>
      <p class="b-hint"><span id="bSyncHint" aria-live="polite"></span>仅适用于独立的单节点输入。文件会转为 UTF-8 和 Unix 换行，原文件保留。依赖已有检查点、外部文件或定制环境时，请使用服务器脚本。</p>`;
    show(modal,'批量提交与服务器推荐',form,
      `<span id="bFileCount" class="muted"></span>${buttonBack}<button class="btn primary" id="bPreview" disabled>预览脚本</button>`,'wide b-dialog');
    const resetDirectory=directoryBrowser();
    const user=$('#bUser'), exe=$('#bExe'),drop=$('#bDrop'),picker=$('#bFiles'),preview=$('#bPreview');
    const names=['#bCores','#bMem','#bHours'];
    const template=$('#bTemplate'), sync=$('#bSync');
    const flow=origin?null:window.batchFlow.setup(restore?.settings);
    $('#bProject').value=options.project||'';
    const auto=()=>template.value==='account';
    function queueDefault(){
      const queue=$('#bQueue');
      queue.value=profiles[user.value].queue||'';
      const kind=isSlurm(user.value)?'分区':'队列';
      $('#queueTitle').textContent=kind+' · 可选';
      queue.placeholder=queue.value||'默认'+kind;
      queue.title='留空使用默认'+kind+'。';
    }
    queueDefault();
    let manualSync=false;
    function applyAccount(){
      template.options[0].textContent=label(user.value);
      if(!auto())return;
      const [cpu,mem]=accountResources[user.value];
      $('#bCores').value=cpu;
      $('#bMem').value=mem;
      if(!manualSync)sync.checked=!(esCores?.[0]===cpu&&esCores?.[1]===mem&&files.length===1&&files[0]===initialFiles[0]);
    }
    user.onchange=()=>{
      exe.value=defaults(user.value);
      $('#bParent').value='~';queueDefault();
      applyAccount();syncHint();resetDirectory();recommendationUI();flow?.accountChanged();
    };
    function syncHint(){
      const [cpu,mem]=accountResources[user.value];
      $('#bSyncLabel').textContent=auto()?`同步每段输入副本为 %NProcShared=${cpu}、%Mem=${mem}GB`:
        '将每段输入的 %NProcShared 同步为申请核数，%Mem 设为申请内存的 85%';
      $('#bSyncHint').textContent=(auto()?`${user.value} 默认申请 ${cpu} 核和 ${mem} GiB。`:'')+
        (sync.checked?'预览将更新输入副本。':'保留输入文件的核数与内存。')+
        (auto()||!sync.checked?'如需给程序开销留余量，可增加 内存申请。':'');
    }
    sync.onchange=()=>{manualSync=true;syncHint()};
    template.onchange=e=>{
      const t=templates[Number(e.target.value)];
      if(auto()){
        manualSync=false;
        applyAccount();
      }else if(t){
        names.forEach((field,i)=>$(field).value=t[i+1]);
        sync.checked=true;
      }
      syncHint();
      recommendationUI();
    };
    // Typing (e.g. raising only the PBS memory request) retains the user's sync choice.
    names.forEach(field=>$(field).oninput=()=>{
      if(field!=='#bHours'||!auto())template.value='-1';
      syncHint();recommendationUI();
    });
    if(restore){
      const s=restore.settings;
      user.disabled=true;
      template.value=s.sync==='account'?'account':'-1';
      names.forEach((field,i)=>$(field).value=[s.cores,s.memory,s.hours][i]);
      exe.value=s.executable;
      $('#bParent').value=s.parent;
      if(s.queue)$('#bQueue').value=s.queue;
      sync.checked=s.sync!=='0';manualSync=true;
    }else if(options.memory){
      template.value='-1';$('#bMem').value=String(options.memory);
      sync.checked=true;
    }
    applyAccount();
    syncHint();
    recommendationUI();
    let preset=null;
    if($('#bPresets'))$('#bPresets').onclick=()=>window.batchPresets.open(files,preset,version=>{
      const v=version.settings;
      if($('#bChosen').children.length)throw Error('请先核对并移除已选前序，套用后再为本批选择。');
      template.value=v.fixed?'-1':'account';
      manualSync=true;
      sync.checked=v.sync;
      if(v.fixed){$('#bCores').value=v.cores;$('#bMem').value=v.memory}
      $('#bHours').value=v.hours;
      const p=v.pipeline,s=v.schedule;
      $('#bSchedule').checked=!!s;$('#bPipeline').checked=!!p;
      $('#bLimit').value=s?.limit??2;$('#bBurst').value=s?.burst??1;
      $('#bCondition').value='normal';
      $('#bTarget').value=p?.target||'min';$('#bEnd').value=p?.end||'sp';
      $('#bFreq').value=p?.freq||'';$('#bSP').value=p?.sp||'';
      $('#bFlow').open=!!(p||s);
      $('#bFlowError').hidden=true;
      applyAccount();syncHint();recommendationUI();
      $('#bPipeline').onchange();
      preset=version;
      const note=$('#bApplied');
      note.hidden=false;
      note.textContent=`已套用 ${version.name} · v${version.version}。以当前表单为准。${v.first?'首步核对 '+v.first+'，保留文件中的原始路线。':''}`;
    });
    if($('#bSpace'))$('#bSpace').onclick=()=>window.batchPresets.space({
      user:user.value,parent:$('#bParent').value.trim(),files:files.slice(),
      steps:$('#bPipeline')?.checked?($('#bEnd').value==='sp'?3:2):1,
      parallel:$('#bSchedule')?.checked?$('#bLimit').value:'50'
    });
    function fileList(){
      if(auto()){applyAccount();syncHint()}
      $('#bFileCount').textContent=files.length?'已选 '+files.length+' 份':'';
      preview.disabled=!files.length;
      $('#bFileList').innerHTML=files.map((f,i)=>`<div class="row b-file"><span>${esc(f.name)}</span>${info(bytes(f.size))}${origin||restore?'':`<button class="icon right" data-rm-file="${i}" aria-label="移除此文件">${icon('X')}</button>`}</div>`).join('');
      modal.querySelectorAll('[data-rm-file]').forEach(b=>b.onclick=()=>{files.splice(Number(b.dataset.rmFile),1);fileList()});
    }
    function warnFile(message) {
      fail(modal, Error(message));
      modal.querySelector('.error').scrollIntoView({block:'nearest'});
    }
    function addFiles(list){
      const incoming=Array.from(list);
      const count=files.length+incoming.length;
      if(count>50)return warnFile('一批最多可提交 50 个文件。');
      const invalid=incoming.find(f=>!/\.(?:gjf|com)$/i.test(f.name)||!f.size||f.size>262144);
      if(invalid)return warnFile(invalid.name+' 格式或大小不合规，未新增文件。');
      const unique=new Set([...files,...incoming].map(f=>f.name.toLowerCase()));
      if(unique.size!==count)return warnFile('存在同名文件，请移除重复文件或改名后再加入。');
      modal.querySelector('.error').textContent='';
      files.push(...incoming);fileList();
      $('#bSync').scrollIntoView({block:'nearest'});
    }
    if(Array.isArray(initialFiles)&&initialFiles.length)addFiles(initialFiles);
    if(origin||restore){
      picker.disabled=true;drop.hidden=true;
      if(restore){
        const back=document.createElement('button');
        back.className='link';back.textContent='重新选择原输入';
        back.onclick=()=>window.openBatches(restore.id);
        drop.after(back);
      }
    }
    drop.onclick=()=>picker.click();
    picker.onchange=()=>{addFiles(picker.files);picker.value=''};
    drop.ondragover=e=>{e.preventDefault();drop.classList.add('b-drag')};
    drop.ondragleave=()=>drop.classList.remove('b-drag');
    drop.ondrop=e=>{e.preventDefault();drop.classList.remove('b-drag');if(!origin&&!restore)addFiles(e.dataTransfer.files)};
    preview.onclick=async()=>{
      if(!files.length)return;
      for(const field of Object.keys(limits)){
        const error=resourceProblem(field);
        if(error){warnFile(error);$('#'+field).focus({preventScroll:true});return}
      }
      const params={user:user.value,parent:$('#bParent').value.trim(),project:$('#bProject').value.trim(),
        cores:$('#bCores').value,memory:$('#bMem').value,hours:$('#bHours').value,
        executable:exe.value.trim(),queue:$('#bQueue').value.trim(),sync:sync.checked?(auto()?'account':'1'):'0'};
      if(flow){
        const extra=flow.settings();
        if(!extra)return;
        Object.assign(params,extra);
      }
      const queue=files.slice(), plans=[];
      preview.disabled=true;
      modal.querySelector('.error').textContent='';
      const block=modal.querySelector('.dlgbody');
      block.inert=true;
      block.classList.add('b-freeze');
      let name='';
      try{
        for(const file of queue){
          if(!preview.isConnected||!modal.open)return;
          name=file.name;
          preview.innerHTML=spin()+`预览 ${plans.length+1} / ${queue.length}`;
          const data=await file.arrayBuffer();
          let content;
          try{content=new TextDecoder('utf-8',{fatal:true}).decode(data)}
          catch{content=new TextDecoder('gb18030',{fatal:true}).decode(data)}
          const input={...params,file:file.name,content};
          if(origin)input.retryOf=JSON.stringify(origin);
          if(restore)input.resume=restore.items.find(row=>row.file===file.name).folder;
          const plan=await api('prepareBatch',input);
          plans.push({input,plan});
        }
        if(preview.isConnected&&modal.open)confirmPlans(plans,preset);
      }catch(e){if(preview.isConnected)warnFile(name+' · '+e.message)}
      finally{preview.disabled=false;preview.textContent='预览脚本';block.inert=false;block.classList.remove('b-freeze')}
    };
  }

  function confirmPlans(plans,preset) {
    const first=plans[0].plan;
    const scheduled=!!first.schedule;
    const action=scheduled?(demo?'模拟启动分批投递':'启动自动投递'):
      demo?'模拟提交':'提交';
    const duplicates=[];
    const seen=new Map();
    for(const {plan} of plans){
      const item=plan.receipt?.item;
      if(!item)continue;
      const matches=item.matches.map(m=>`${tag(m.user)} ${m.id?esc(m.id):m.state==='waiting'?'调度待投递':'结果未知'} · 批次 #${esc(m.batch)} · ${esc(m.file)}`);
      if(seen.has(item.digest))matches.unshift('本批次 · '+esc(seen.get(item.digest)));
      else seen.set(item.digest,plan.file);
      if(matches.length)duplicates.push(`<div><b>${esc(plan.file)}</b> 与 ${matches.join('、')} 的输入相同</div>`);
    }
    const warning=duplicates.length?`<div class="warn b-duplicates"><strong>可能重复提交 · ${duplicates.length} 份</strong>
      <div>${duplicates.join('')}</div>对比本批次和所有账号在本机留有输入摘要的提交，忽略核数、内存与换行差异。请核对是否需要再次计算。</div>`:'';
    show(promptBox,'核对上传与提交',
      `<div class="row">${tag(first.user)}<b>${plans.length} 个任务</b>${info(`每个作业 ${first.cores} 核 · ${first.memory} GiB · ${first.hours} 小时`)}</div>
       <div class="b-hint">${first.project?'项目 '+esc(first.project)+' · ':''}每个文件独立执行一次 ${schedulerCommand(first.user,'submit')}。${first.sync==='account'?`输入副本已同步为 ${first.cores} 核、${first.memory} GB。`:first.sync==='1'?'输入核数已同步，%Mem 设为申请内存的 85%。':'沿用输入中的核数和内存设置。'}请选择文件核对脚本及输入。</div>
       ${window.batchFlow.summary(first,plans)}
       ${preset?window.batchPresets.review(plans,preset):''}
       ${warning}<select class="field" id="bInspect" aria-label="选择要核对的文件">${plans.map(({plan:p},i)=>`<option value="${i}">${i+1}. ${esc(p.file)} → ${esc(p.input)}</option>`).join('')}</select>
       <p class="note mono" id="bFolder"></p>
       ${first.pipeline?'<div id="bStageWrap"></div>':''}
       <div class="b-panes"><div><h3>submit.${isSlurm(first.user)?'slurm':'pbs'}</h3><pre id="bScript"></pre></div><div><h3 id="bInputTitle"></h3><pre id="bInput"></pre></div></div>
       <p class="warn">${demo?'演示模式只更改内存中的模拟任务。':scheduled?'确认后即授权 ChemQueue 按上述条件自动上传并提交这些输入。请逐项核对文件、目标账号、前序条件与申请资源。':'请核对所有文件、计算环境和申请资源。确认后按顺序上传并提交。若中途失败，已提交的任务和已上传的文件会保留。'}</p>`,
      buttonBack+`<button class="btn primary" id="bStart">${duplicates.length?'确认重复并':demo||scheduled?'':'确认上传并'}${action} ${plans.length} 项</button>`,'wide b-dialog');
    const sel=$('#bInspect');
    sel.onchange=()=>{
      const p=plans[Number(sel.value)].plan;
      $('#bFolder').textContent=work(p)+(p.coordinateFix?' · 优化输入副本中的整数坐标已补小数点，避免被 Gaussian 误读为冻结标记。':'');
      $('#bScript').textContent=p.script+(p.runner?'\n# ─── pipeline-run.sh · 独立执行脚本 ───\n'+p.runner:'');
      $('#bInputTitle').textContent=p.input;
      $('#bInput').textContent=p.content;
      if(first.pipeline)window.batchFlow.inspect(p);
      $('#bInput').scrollTop=$('#bScript').scrollTop=0;
    };
    sel.onchange();
    const start=$('#bStart');
    start.onclick=async()=>{
      start.disabled=true;lockBox(promptBox,true);
      let batch;
      try{
        if(scheduled){
          await window.startDispatch(plans);
          return;
        }
        ({batch}=await api('beginBatch',{receipts:JSON.stringify(plans.map(({plan})=>plan.receipt))}));
      }catch(e){
        fail(promptBox,e);promptBox.querySelector('.error').scrollIntoView({block:'nearest'});
        return;
      }finally{start.disabled=false;lockBox(promptBox,false)}
      if(!start.isConnected||!promptBox.open)return;
      const tasks=plans.map(({input,plan})=>({user:input.user,title:input.file,detail:work(plan),
        run:async()=>{const result=await api('submitBatch',{...input,confirm:plan.confirm,batch});return result.id}}));
      runBatch('提交任务',tasks,batch);
    };
  }

  const actions={
    hold:{label:'挂起排队任务',allow:j=>jobActions(j).includes('hold'),description:'挂起尚未运行的排队任务。'},
    release:{label:'解除用户挂起',allow:j=>jobActions(j).includes('release'),description:'仅解除用户挂起，跳过系统和管理员挂起。'},
    delete:{label:'取消任务',allow:j=>jobActions(j).includes('delete'),description:'运行中的计算可能立即终止。取消无法撤销。'}
  };
  function batchManage(jobs){
    const unique = new Map();
    for(const j of jobs||[]){
      if(j&&j.id&&users.includes(j.user))unique.set(j.user+'|'+j.id,{...j});
    }
    const list=Array.from(unique.values());
    if(!list.length){toast('请先勾选任务');return}
    show(modal,'批量管理',
      `<div class="b-head"><h3>已选择 ${list.length} 个任务</h3>${info('执行前调度器 将再次核验账号和状态')}</div>
      <select class="field" aria-label="选择批量操作" id="bAction">
      ${Object.keys(actions).map(k=>`<option value="${k}">${actions[k].label} · ${list.filter(actions[k].allow).length} 项</option>`).join('')}</select>
      <div id="bTargets"></div>`,
      buttonBack+'<button class="btn primary" id="bNext">核对操作</button>','wide b-dialog');
    const sel=$('#bAction'),next=$('#bNext');
    const redraw=()=>{
      const act=actions[sel.value],n=list.filter(act.allow).length;
      $('#bTargets').innerHTML=`<p class="note">${esc(act.description)} 本次可操作 ${n} 项，跳过 ${list.length-n} 项。</p>
        <div class="b-list">${list.map(j=>`<div class="b-line ${act.allow(j)?'':'b-skip'}">${tag(j.user)}<div><b>${esc(folders.taskName(j))}</b> <code>${esc(j.id)}</code></div>${stateBadge(j)}${info(act.allow(j)?'将执行':'跳过')}</div>`).join('')}</div>`;
      next.disabled=!n;
    };
    sel.onchange=redraw;redraw();
    next.onclick=()=>{
      const op=sel.value,act=actions[op],targets=list.filter(act.allow);
      const del=op==='delete',phrase=`取消 ${targets.length} 项`;
      if(!targets.length)return;
      show(promptBox,act.label+' · '+targets.length+' 项',
        `<div class="b-list">${targets.map(j=>`<div class="b-target">${tag(j.user)}<span>${esc(folders.taskName(j))}</span><code>${esc(j.id)}</code><small>${schedulerCommand(j.user,op)}</small></div>`).join('')}</div>
         <div class="warn">${demo?'离线演示。':''}${esc(act.description)}${targets.some(j=>j.id.includes('[]'))?'已选择作业数组，操作可能影响数组中的全部作业。':''}</div>
         ${del?`<label class="b-confirm">请完整输入「${phrase}」以确认<input id="bPhrase" autocomplete="off" class="field" placeholder="${phrase}"></label>`:''}`,
        buttonBack+`<button class="btn ${del?'danger':'primary'}" id="bExecute" ${del?'disabled':''}>确认${act.label}</button>`,'b-dialog b-confirm-dialog');
      const box=$('#bPhrase'),exec=$('#bExecute');
      if(del){box.oninput=()=>exec.disabled=box.value.trim()!==phrase;box.focus()}
      exec.onclick=()=>{
        if(del&&box.value.trim()!==phrase)return;
        const tasks=targets.map(j=>({user:j.user,title:folders.taskName(j),detail:j.id,
          run:async()=>{await api(op,{user:j.user,id:j.id,confirm:j.id,runKey:j.runKey||''});return schedulerName(j.user)+' 已接受'}}));
        runBatch(act.label,tasks);
      };
    };
  }

  async function runBatch(label,tasks,batch=''){
    promptBox.close();
    show(modal,label,
      `<div class="b-head"><b id="bDone">等待执行</b>${info('不会自动重试')}</div>
       <div class="track"><span style="width:0%" id="bProgress"></span></div>
       <div class="b-list">${tasks.map((t,i)=>`<div class="b-result">${tag(t.user)}<div><b>${esc(t.title)}</b> <code>${esc(t.detail)}</code></div><div id="bResult${i}" class="muted">等待中</div></div>`).join('')}</div>
       <p class="note" id="bFootnote">停止后不再发出下一条请求。已发出的请求会继续执行。</p>`,
      (batch?'<button id="bRecord" class="btn" hidden>查看批次记录</button>':'')+'<button id="bStop" class="btn">停止余下操作</button><button class="btn primary" data-close>完成</button>','wide b-dialog');
    lockBox(modal,true);
    const stop=$('#bStop'),root=$('#bProgress'),caption=$('#bDone');
    let halted=false,good=0,bad=0;
    stop.onclick=()=>{halted=true;stop.disabled=true;stop.textContent='正在停止'};
    const touched=new Set();
    try{
      for(let i=0;i<tasks.length;i++){
        if(!modal.open||!root.isConnected)break;
        const task=tasks[i],result=$('#bResult'+i);
        if(halted){result.textContent='未执行';continue}
        touched.add(task.user);
        caption.textContent=`处理中 ${i+1} / ${tasks.length}`;
        result.innerHTML=spin();
        result.scrollIntoView({block:'nearest'});
        try{
          result.textContent=await task.run();
          result.className='success';
          good++;
        }catch(e){
          result.className='failure';
          result.textContent=e.message||'未确认成功';
          bad++;
          halted=true;
        }
        root.style.width=(100*(i+1)/tasks.length)+'%';
      }
      caption.textContent=`已接受 ${good} 项 · 未确认成功 ${bad} 项 · 未执行 ${tasks.length-good-bad} 项`;
      $('#bFootnote').textContent=bad?'遇到错误后已停止。请核对队列和远程目录，避免重复提交或操作。':'可在控制台查看更新后的任务状态。';
      if(batch){
        $('#bRecord').hidden=false;
        $('#bRecord').onclick=()=>window.openBatches(batch);
        if(good<tasks.length)$('#bFootnote').textContent='已停止。可在批次记录中核对结果，仅可恢复确认未发出的项。';
      }
    }finally{
      stop.hidden=true;lockBox(modal,false);
      window.dispatchEvent(new CustomEvent('batchDone',{detail:{good,bad}}));
      await Promise.all(Array.from(touched).map(user=>refresh(user)));
    }
  }
  window.batchSubmit=batchSubmit;
  window.batchManage=batchManage;
})();

