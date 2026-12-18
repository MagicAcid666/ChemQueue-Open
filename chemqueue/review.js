(()=>{
 const box=promptBox;
 const btn=(id,label,primary=false)=>`<button class="btn ${primary?'primary':''}" id="rv${id}">${label}</button>`;
 const verifyBtn=btn('Verify',icon('ShieldCheck')+'校验复核包');
 const size=n=>n<1024?n+' B':n<2**20?(n/1024).toFixed(1)+' KiB':n<2**30?(n/2**20).toFixed(2)+' MiB':(n/2**30).toFixed(2)+' GiB';
 const files=rows=>rows.map(x=>`<div class="rv-file" title="SHA-256 · ${esc(x.sha256)}"><span>${esc(x.label||x.name)}
   ${x.label?`<small>${esc(x.name)}</small>`:''}</span><code>${size(x.size)}</code></div>`).join('');
 const privacy='自动生成的报告省略账号、地址、原路径和项目原名。数值、原子编号和文件指纹仍可能识别研究内容，请在分享前核对。';
 const risk='附件正文不脱敏，可能包含账号、路径、未发表结构和计算细节。';
 function page(title,body,foot='',large=false){
   show(box,title,`<div id="rvRoot">${body}</div>`,foot,'rv-dialog'+(large?' rv-large':''));
   const node=$('#rvRoot');
   return ()=>box.open&&node.isConnected;
 }
 function error(e){
   fail(box,e);
   box.querySelector('.error').scrollIntoView({block:'nearest'});
 }
 function bind(id,fn){
   const b=$('#rv'+id);
   if(!b)return;
   b.onclick=async()=>{
     if(b.disabled)return;
     b.disabled=true;
     box.querySelector('.error').textContent='';
     try{await fn()}
     catch(e){if(box.open&&b.isConnected)error(e)}
     finally{if(b.isConnected)b.disabled=false}
   };
 }
 async function choose(op,args,alive){
   const scope=$('#rvRoot'),footer=box.querySelector('.dlgfoot');
   scope.inert=true;if(footer)footer.inert=true;
   lockBox(box,true);
   try{return await api(op,args)}
   finally{
     if(alive()){scope.inert=false;if(footer)footer.inert=false;lockBox(box,false)}
   }
 }
 function preview(p,dirty=false,selected=p.selected){
   const raw=selected.length>0;
   const alive=page('导出复核包',`<div class="rv-flex"><h3>${esc(p.heading)}</h3>
    ${p.example?'<b class="rv-tag">示例数据</b>':''}<span class="rv-tag">${dirty?'待更新清单':raw?'含未脱敏附件':'仅脱敏报告'}</span></div>
    <p class="rv-muted">${privacy}</p>
    <div class="rv-grid">
     <div><div class="rv-chart"><img role="button" tabindex="0" title="点击放大或还原" aria-pressed="false" alt="编号后的图形预览，点击放大或还原" src="data:image/svg+xml;base64,${p.svg}"></div>
     <div class="rv-summary">${p.summary.map(x=>`<div><small>${esc(x.label)}</small>${esc(x.value)}</div>`).join('')}</div>
     <details><summary>处理依据 · ${p.tables.length} 张表</summary>
      ${p.tables.map(t=>`<div class="rv-flex"><span>${esc(t.title)}</span><span>${t.rows} 行</span></div>`).join('')}
      ${p.notes.map(n=>`<p class="rv-muted">${esc(n)}</p>`).join('')}</details>
     </div>
     <div><div class="rv-flex"><h3>文件清单</h3><strong id="rvSize" title="${p.size.toLocaleString()} 字节">${p.entries.length} 项 · ${size(p.size)}</strong></div>
      <div id="rvFiles">${files(p.entries)}</div>
      <div class="rv-flex rv-inspect"><select id="rvPick" class="field" aria-label="要检查的文件">${['evidence.json','tables.csv','manifest.json','index.html','chart.svg','verify.py'].map(n=>`<option>${n}</option>`).join('')}</select>
      ${btn('Inspect','查看内容')}</div>
     </div>
    </div>
    <div id="rvSource" hidden><p class="rv-muted"></p><pre id="rvText" tabindex="0"></pre></div>
    ${p.options.length||p.logs&&!demo||p.missing?`<section class="rv-extra"><div class="rv-flex">
      <h3>可选附件 <span class="rv-muted" id="rvCount"></span></h3>
      ${p.logs&&!demo?btn('Logs','匹配原始日志'):''}</div>
      <p class="rv-muted">${risk}${p.logs?' 仅接受与本图来源 SHA-256 一致的文件。':''}${p.missing?` 有 ${p.missing} 个文件暂不可用。`:''}</p>
      <div id="rvOptions">${p.options.map(x=>`<label><input type="checkbox" value="${x.key}" ${selected.includes(x.key)?'checked':''}>
       <span>${esc(x.label)} ${esc(x.ext)}</span><small>${size(x.size)}</small></label>`).join('')}</div>
      <div id="rvConsent" class="warn" hidden><label><input type="checkbox" id="rvRaw">我已核对所选附件，确认将未脱敏的正文写入复核包。</label></div>
      <div id="rvPending" hidden>请先更新清单，核对变更后的文件及大小。</div>
    </section>`:''}`,verifyBtn+'<span class="rv-spacer"></span>'+cancel+btn('Update','更新清单',true)+btn('Start',icon('Download')+'选择目录并导出',true),true);
   const keys=()=>Array.from(box.querySelectorAll('#rvOptions input:checked'),x=>x.value);
   const chart=box.querySelector('.rv-chart img');
   chart.onclick=()=>chart.setAttribute('aria-pressed',String(chart.getAttribute('aria-pressed')!=='true'));
   chart.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();chart.click()}};
   $('#rvPick').onchange=()=>$('#rvSource').hidden=true;
   function reconcile(){
     const n=keys().length;
     $('#rvUpdate').hidden=!dirty;
     $('#rvStart').hidden=dirty;
     $('#rvStart').disabled=dirty||!!n&&!$('#rvRaw')?.checked;
     $('#rvInspect').disabled=dirty;
     $('#rvFiles').hidden=dirty;
     $('#rvSize').hidden=dirty;
     if($('#rvOptions')){
       $('#rvCount').textContent='· 已选 '+n+' 项';
       $('#rvConsent').hidden=dirty||!n;
       $('#rvPending').hidden=!dirty;
     }
   }
   if($('#rvOptions')){
     $('#rvOptions').onchange=()=>{
       dirty=true;
       box.querySelector('.rv-tag:last-child').textContent='待更新清单';
       $('#rvRaw').checked=false;
       $('#rvSource').hidden=true;
       reconcile();
     };
     $('#rvRaw').onchange=reconcile;
   }
   reconcile();
   bind('Inspect',async()=>{
     const name=$('#rvPick').value;
     const r=await api('reviewInspect',{id:p.id,confirm:p.token,name});
     if(!alive()||dirty||$('#rvPick').value!==name)return;
     const el=$('#rvSource');
     el.hidden=false;el.querySelector('p').textContent=name+(r.clipped?' · 仅预览前 128 KiB':' · 全文');
     $('#rvText').textContent=r.text;
     $('#rvText').scrollTop=0;
     el.scrollIntoView({block:'nearest'});
   });
   bind('Logs',async()=>{
     const r=await choose('reviewLogs',{id:p.id},alive);
     if(alive()&&r){preview({...p,options:r.options},true,keys().concat(r.added));$('#rvOptions').scrollIntoView({block:'nearest'})}
   });
   bind('Update',async()=>{
     const chosen=keys();
     const task=await choose('reviewUpdate',{id:p.id,keys:JSON.stringify(chosen)},alive);
     if(alive())track(task,()=>preview(p,true,chosen));
   });
   bind('Start',async()=>{
     const task=await choose('reviewStart',{id:p.id,confirm:p.token,raw:$('#rvRaw')?.checked?'1':'0'},alive);
     if(alive()&&task)track(task,()=>preview(p,true,p.selected));
   });
   bind('Verify',()=>check());
 }
 function check(digest='',recent=null){
   const alive=page('校验复核包',`<div class="rv-lead">${icon('ShieldCheck')}<h3>在本机核对 ZIP 文件</h3></div>
     <p class="rv-muted">逐项核对文件名、大小和 SHA-256，检查有无改动、缺失或多余文件。校验时不会解压或运行包内代码。</p>
     <label class="fieldlabel">另行收到的整包 SHA-256（可选）
     <input id="rvDigest" class="field mono" placeholder="粘贴 64 位摘要" value="${esc(digest)}" spellcheck="false" autocomplete="off"></label>
     <p class="rv-muted">留空时只检查包内一致性。请通过可信渠道独立核实来源，确认可信后再打开报告。</p>`,
     (recent?btn('Last','上次导出')+'<span class="rv-spacer"></span>':'')+cancel+btn('Check','选择 ZIP 并校验',true));
   bind('Last',()=>success(recent));
   bind('Check',async()=>{
     const value=$('#rvDigest').value.trim();
     const task=await choose('reviewVerify',{digest:value},alive);
     if(alive()&&task)track(task,()=>check(value));
   });
 }
 function success(task){
   const r=task.result,out=task.operation==='export';
   const raw=out?r.extra:r.entries.filter(x=>x.name.startsWith('attachments/')).length;
   page(out?'已导出并回读校验':'校验结果',`<div id="rvResult" data-type="${task.operation}">
    <div class="rv-lead">${icon('ShieldCheck')}<h3>${out?'本地复核包已生成':r.matched?'文件清单与整包摘要均一致':'文件与包内清单一致'}</h3></div>
    <p class="rv-muted">${out?'ZIP':r.kind==='energy'?'反应路径与能垒':'沿反应路径比较波函数'} · ${out?r.count:r.entries.length+1} 个文件 · ${size(r.size)} · ${raw?raw+' 个附件':'无原始附件'}</p>
    ${out?`<p class="rv-path">${esc(r.path)}</p>`:`<details><summary>核对的文件（另含清单）</summary>${files(r.entries)}</details>`}
    <label class="fieldlabel">整包 SHA-256<input id="rvHash" class="field mono" readonly value="${esc(r.sha256)}"></label>
    ${raw?`<p class="warn">${risk}</p>`:''}
    <p class="rv-muted">${out?'建议通过独立渠道将整包摘要提供给复核人。':'校验结果不能证明作者身份或科学结论。'}确认来源可信后，解压并打开 index.html 即可离线阅读。</p>
   </div>`,cancel+verifyBtn+(out?btn('Folder',icon('FolderOpen')+'打开目录',true):''));
   $('#rvHash').onclick=e=>e.target.select();
   bind('Folder',()=>api('reviewFolder',{id:task.id}));
   bind('Verify',()=>check());
 }
 async function track(task,retry=()=>check()){
   const title={export:'正在写入并回读校验',verify:'正在校验复核包',preview:'正在核对附件'}[task.operation];
   const alive=page('科研结果复核包',`<div class="rv-lead">${spin()}<h3>${title}</h3></div>
    <progress id="rvBar"></progress><p id="rvProgress" class="rv-muted" role="status"></p>
    <p class="rv-muted">关闭窗口后仍会继续。可在「项目与结果」的「校验复核包」查看进度。</p>`,btn('Cancel','取消操作'));
   bind('Cancel',async()=>{
     await api('reviewCancel',{id:task.id});
     if(alive())$('#rvCancel').textContent='正在取消…';
   });
   try{
     while(alive()&&task.state==='running'){
       if(task.total){
         $('#rvBar').max=task.total;$('#rvBar').value=task.done;
         $('#rvProgress').textContent=task.name+' · '+size(task.done)+' / '+size(task.total);
       }
       await new Promise(resolve=>setTimeout(resolve,300));
       if(!alive())return;
       task=await api('reviewStatus',{id:task.id});
     }
     if(!alive())return;
     if(task.state==='done'){
       if(task.operation==='preview'){
         preview(task.result);
         $('#rvConsent')?.scrollIntoView({block:'nearest'});
       }else success(task);
     }else{
       retry();
       error(Error(task.state==='cancelled'?'操作已取消。':task.message));
     }
   }catch(e){if(alive()){retry();error(e)}}
 }
 window.openReview=async request=>{
   const alive=page('科研结果复核包',`<div class="rv-lead">${spin()} 正在核对复核依据…</div>`,cancel);
   try{
     const job=await api('reviewStatus');
     if(!alive())return;
     if(job?.state==='running')return track(job);
     if(!request)return check('',job?.operation==='export'&&job.state==='done'?job:null);
     const p=await api('reviewPlan',request);
     if(alive())preview(p);
   }catch(e){if(alive()){page('科研结果复核包','',cancel+verifyBtn);bind('Verify',()=>check());error(e)}}
 };
})();

