// The settings dialog stays open underneath. Only the native picker chooses
// paths, and only the opaque token of a reviewed preview may be committed.
(()=>{
 'use strict';
 const size=v=>v<1024?v+' B':v<2**20?(v/1024).toFixed(1)+' KiB':(v/2**20).toFixed(2)+' MiB';
 const count=n=>Number(n).toLocaleString('zh-CN');
 const sum=(d,key)=>d.groups.reduce((n,g)=>n+g[key],0);
 const line=(title,body)=>`<div class="bk-line"><b>${title}</b><span>${body}</span></div>`;
 const area=demoMode=>`<div class="bk-rules">
   ${line('备份范围','作业历史与星标、项目与矩阵、批次回执、模板、追溯快照、通知、操作记录和资源趋势。')}
   ${line('路径信息','包含默认下载目录和已保存的星标日志路径。恢复时保留本机设置。')}
   ${line('不含','登录凭据、其他应用设置、计算文件、日志正文、下载中心记录和续传断点。')}
   ${line('恢复方式','先查看预检结果，确认后补入本机缺失的记录。已有记录保留，匹配到同一作业实例时可以补回星标。')}
  </div>
  <div class="bk-callout">${icon('Shield')}<span>ZIP 未加密，内含账号名、路径和计算摘要。请妥善保管，只恢复自己信任的备份。</span></div>
  ${demoMode?'<div class="bk-demo">演示记录只能恢复到离线演示。选择目录后会实际写入演示备份文件。</div>':''}`;
 function file(d){
  const name=d.path.split(/[\\/]/).pop();
  return `<details class="bk-file">
    <summary><bdi>${esc(name)}</bdi><small>${esc(fmtDate(d.at))} · ${esc(size(d.size))}</small></summary>
    ${line('本机路径','<bdi>'+esc(d.path)+'</bdi>')}
    ${line('SHA-256','<code>'+esc(d.sha256)+'</code>')}
   </details>`;
 }
 function metrics(items){
  return `<div class="bk-metrics">${items.map(([key,n])=>`<div><small>${key}</small><b>${count(n)}</b></div>`).join('')}</div>`;
 }
 function table(d,done){
  return `<div class="bk-comparison"><table aria-label="按类别核对备份与本机记录">
    <thead><tr><th scope="col">记录类别</th><th scope="col">备份中</th><th scope="col">${done?'已新增':'将新增'}</th><th scope="col">跳过</th></tr></thead>
    <tbody>${d.groups.map(g=>`<tr><th scope="row">${esc(g.label)}</th><td>${count(g.total)}</td><td>${count(g.add)}</td><td>${count(g.skip)}</td></tr>`).join('')}</tbody>
   </table></div>`;
 }
 function links(d){
  const issues=(d.warnings||[]).map(x=>`<p>${esc(x)}</p>`).join('');
  const paths=(d.missing||[]).map(v=>`<li><b>${esc(v.label)}</b> · ${esc(v.reason)}<bdi>${esc(v.path)}</bdi></li>`).join('');
  const more=d.missingCount>(d.missing?.length||0);
  const summary=[d.missingCount&&count(d.missingCount)+' 项文件关联需核对',d.unchecked&&count(d.unchecked)+' 项未检查'].filter(Boolean).join(' · ');
  if(!(issues||paths||d.unchecked||d.missingCount))return '';
  return `<div class="bk-issues">${issues}${paths?
   `<details><summary>${summary}</summary><ul>${paths}</ul>${more?`<p>仅列出前 ${d.missing.length} 项。</p>`:''}</details>`:
   (d.unchecked||d.missingCount?`<p>${summary}</p>`:'')}</div>`;
 }
 const addedStars=d=>d.addStars?`<p>${d.extraStars?'其中 '+count(d.extraStars)+' 个星标补到本机已有作业。':''}恢复的星标暂停自动下载，需要时可取消后重新点星。</p>`:'';
 const review=(d,done)=>`${metrics([[done?'已新增':'将新增',sum(d,'add')],['跳过',sum(d,'skip')],[done?'补回星标':'将补回星标',d.addStars]])}
  ${table(d,done)}
  <div class="bk-notes">
   <p>同账号、同编号的作业保留本机记录。只有核实为同一次运行，才会补回缺失的星标。</p>
   ${addedStars(d)}
   <p>${d.live?'备份时仍在队列的 '+count(d.live)+' 个作业仅作为历史快照。':''}不提交作业、不续传文件，不改当前设置和下载目录。</p>
  </div>`;
 window.openBackup=()=>{
  const box=promptBox;
  if(box.open)return;
  show(box,'本地记录备份与恢复',`<section id="bkRoot"></section><div id="bkBusy" role="status"></div>`,
       '<button class="btn" data-close id="bkBack">返回设置</button><span id="bkActions"></span>','bk-dialog');
  const root=$('#bkRoot'),actions=$('#bkActions'),status=$('#bkBusy');
  const alive=()=>box.open&&root.isConnected;
  const pick=`<button class="btn" id="bkPick">${icon('FolderOpen')}选择备份</button>`;
  const home='<button class="btn" id="bkHome">备份首页</button>';
  let busy=false;
  function draw(content,foot){
   root.innerHTML=content;
   actions.innerHTML=foot;
   box.querySelector('.dlgbody').scrollTop=0;
   if($('#bkHome'))$('#bkHome').onclick=start;
   if($('#bkPick'))$('#bkPick').onclick=preview;
  }
  async function run(label,fn){
   if(!alive()||busy)return;
   busy=true;
   lockBox(box,true);actions.inert=true;root.inert=true;
   status.innerHTML=spin()+label;
   box.querySelector('.error').textContent='';
   try{await fn()}
   catch(e){
    if(alive()){
     fail(box,e);
     box.querySelector('.error').scrollIntoView({block:'nearest'});
    }
   }finally{
    if(alive()){
     status.textContent='';root.inert=false;actions.inert=false;lockBox(box,false);busy=false;
    }
   }
  }
  function start(){
   box.querySelector('.error').textContent='';
   draw(`<div class="bk-lead">${icon('HardDrive')}<span><b>保留一份本机记录</b><small>选择保存目录，生成独立的 ZIP 备份。已有备份不会被覆盖。</small></span></div>${area(demo)}`,
        pick+`<button class="btn primary" id="bkCreate">${icon('Download')}一键备份</button>`);
   $('#bkCreate').onclick=()=>run('正在选择目录并备份本机记录…',async()=>{
    const d=await api('backupCreate');
    if(!d||!alive())return;
    draw(`<div class="bk-lead">${icon('FolderCheck')}<span><b>备份已保存</b><small>${count(sum(d,'total'))} 条记录 · ${count(d.stars)} 个星标</small></span></div>
     ${file(d)}
     <div class="bk-location"><bdi>${esc(d.path)}</bdi></div>
     <div class="bk-summary">${d.groups.map(g=>`<div>${esc(g.label)}<b>${count(g.total)}</b></div>`).join('')}</div>
     <div class="bk-notes">这是未加密的个人备份。可选择该文件做恢复预检，预检不会写入本机记录。</div>`,
     home+pick);
   });
  }
  function preview(){
   run('正在选择备份并核对内容…',async()=>{
    if(root.querySelector('.bk-comparison'))start();
    const d=await api('backupPreview');
    if(!d||!alive())return;
    const ready=d.canRestore&&!!d.token;
    draw(`<div class="bk-lead">${icon('ShieldCheck')}<span><b>恢复预检 · 只读</b><small>${demo?'演示备份 · ':''}文件完整性校验已通过，${ready?'尚未写入本机记录。':'当前没有可恢复的记录。'}</small></span></div>
     ${file(d)}${links(d)}${review(d,false)}
     ${ready?`<label class="bk-consent"><input type="checkbox" id="bkConsent">我信任此备份，已核对以上内容，同意补入缺少的记录。</label>`:''}`,
     home+pick+(ready?'<button class="btn primary" id="bkRestore" disabled>确认恢复</button>':''));
    if(!ready)return;
    const ack=$('#bkConsent'),restore=$('#bkRestore');
    ack.onchange=()=>{restore.disabled=!ack.checked};
    restore.onclick=()=>{
     if(!ack.checked||restore.disabled)return;
     run('正在恢复本机记录…',async()=>{
      restore.disabled=true;ack.disabled=true;
      let result;
      try{result=await api('backupRestore',{token:d.token,confirm:'merge'})}
      catch(e){
       if(alive())start();
       throw Error(e.message+' 请重新选择备份核对当前记录。');
      }
      if(!alive())return;
      draw(`<div class="bk-lead">${icon('Check')}<span><b>恢复完成</b><small>已保留本机已有记录。可回到「项目与结果」查看作业。</small></span></div>
       ${file(d)}${review({...result,live:d.live},true)}`,home);
      if(result.updatedStars?.length){
       const match=new Set(result.updatedStars.map(row=>JSON.stringify(row)));
       for(const j of [...all(),...archiveRows]){
        if(match.has(JSON.stringify([j.user,j.id,j.runKey||''])))Object.assign(j,{starred:true,restoredStar:true});
       }
       if(view==='home')renderTable();
      }
      if(view==='archive')archive();
      if(view==='trends')trends();
      if(view==='history')records();
      notices(false);
     });
    };
   });
  }
  start();
 };
})();
