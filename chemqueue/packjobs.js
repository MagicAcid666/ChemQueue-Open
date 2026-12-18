/* The worker belongs to the desktop service, so dismissing the dialog does not
   cancel it. Every write is to an application-created local project directory. */
(()=>{
 'use strict';
 const active=el=>modal.open&&el.isConnected;
 const labels={input:'计算输入',log:'输出日志',structure:'结构文件'};
 const finished=j=>(!j.active||j.state==='completed')&&(['normal','error'].includes(j.flag)||j.state==='completed');
 const pending=j=>!j.active&&j.flag==='unknown'&&!finished(j);
 const close='<button class="btn" data-close>关闭</button>';
 const location=(where)=>`<label class="pack-path">${icon('FolderOpen')}<input readonly aria-label="归档目录" title="${esc(where)}" value="${esc(where)}"></label>`;
 const pathSelect=()=>{const field=modal.querySelector('.pack-path input');if(field)field.onclick=()=>field.select()};
 function progress(state,setup){
  show(modal,'项目归档进度',`<div id="packProgress">
   <div class="row"><b id="packResult"></b><span id="packCount" class="right"></span></div>
   <div class="track"><span></span></div>
   <div id="packCurrent" class="muted"></div>
   <div id="packSummary"></div>
   <div id="packDestination"></div>
   <div id="packRows"></div><p class="note" id="packHint"></p></div>`,
   `<button class="btn" id="packAgain" hidden>新建归档</button><button class="btn" id="packStop">停止归档</button>
   <button class="btn primary" id="packDismiss" data-close>后台继续</button>`,'wide pack-box');
  const root=$('#packProgress'),stop=$('#packStop'),again=$('#packAgain'),dismiss=$('#packDismiss');
  let stopping=false,folder='',lastEvent='';
  again.onclick=setup;
  stop.onclick=async()=>{
   stopping=true;stop.disabled=true;stop.textContent='正在停止…';
   try{await api('packStop',{token:state.token})}
   catch(e){stopping=false;if(active(root)){stop.disabled=false;stop.textContent='停止归档';fail(modal,e)}}
  };
  function render(s){
   if(!active(root))return;
   if(state.token!==s.token){
    fail(modal,Error('已有新的归档任务，请重新打开进度。'));
    stop.hidden=true;dismiss.textContent='关闭';return;
   }
   $('#packResult').textContent=s.running?'正在归档':s.problem?'归档中断':s.cancelled?'已停止':s.demo?'演示完成':s.failed||s.missing?'已处理，部分文件未归档':'归档完成';
   $('#packCount').textContent=s.done+' / '+s.total+' 项作业';
   root.querySelector('.track span').style.width=(100*s.done/s.total)+'%';
   $('#packCurrent').textContent=[s.project,s.current].filter(Boolean).join(' · ');
   $('#packSummary').innerHTML=`<span>${s.demo?'演示':'已保存'} <b>${s.saved}</b> 份</span><span>已传输 <b>${bytes(s.transferred)}</b></span><span>未匹配 <b>${s.missing}</b></span><span>失败 <b class="${s.failed?'failure':''}">${s.failed}</b></span>`;
   if(s.folder&&s.folder!==folder){folder=s.folder;$('#packDestination').innerHTML=location(folder);pathSelect()}
   if(s.problem)fail(modal,Error(s.problem));
   const key=[s.saved,s.failed,s.missing,s.running].join('/');
   if(lastEvent!==key){
    lastEvent=key;
    $('#packRows').innerHTML=s.rows.slice().reverse().map(r=>`<div><span><b>${esc(r.name||r.id)}</b><small>${esc(r.user)} · ${esc(r.id)}</small></span>
     <span>${esc(r.kind)}<small>${esc(r.path||r.note)}</small></span>
     <b class="${r.status==='失败'?'failure':r.status==='未匹配'?'muted':'success'}">${esc(r.status)}</b></div>`).join('');
   }
   $('#packHint').textContent=s.demo?'离线演示只模拟归档流程，没有写入本机或访问服务器。':
    s.running?'可在后台继续，重新点“项目归档”即可查看进度。停止后保留已完成文件。':
    s.folder?'完整记录见目录中的“归档清单.csv”。此处显示最近 100 条。点路径可全选复制。':'未生成归档目录。';
   stop.hidden=!s.running;stop.disabled=stopping||s.stopping;
   stop.textContent=stop.disabled?'正在停止…':'停止归档';
   again.hidden=s.running;dismiss.textContent=s.running?'后台继续':'关闭';
   if(s.running)setTimeout(async()=>{
    if(!active(root))return;
    try{render(await api('packState'))}
    catch(e){if(active(root)){fail(modal,Error('无法刷新进度，请重新打开归档窗口核实。'));dismiss.textContent='关闭'}}
   },600);
  }
  render(state);
 }
 window.openPackJobs=async function(jobs,project=''){
  const done=jobs.filter(finished),waiting=jobs.filter(pending);
  show(modal,'项目归档',`<div id="packInit">${spin()} 正在读取本机归档状态…</div>`,close,'wide pack-box');
  const loader=$('#packInit');
  const showSession=s=>progress(s,()=>window.openPackJobs(jobs,project));
  const setup=()=>{
   const title=project||'全部项目';
   show(modal,'项目归档',`<div id="packSetup">
    <div class="row pack-overview"><b>${esc(title)}</b><span class="muted">共 ${jobs.length} 项 · 跳过 ${jobs.length-done.length-waiting.length} 项未结束作业</span></div>
    <div class="pack-choice">${Object.entries(labels).map(([k,label])=>`<label><input type="checkbox" checked data-pack-type="${k}">${label}</label>`).join('')}</div>
    ${waiting.length?`<label class="pack-unknown"><input type="checkbox" id="packUnknown">包含已离队、结果待核实的 ${waiting.length} 项</label>`:''}
    <div class="row" id="packSelected"></div>
    <div id="packList"></div>
    ${demo?'<p class="warn">离线演示只模拟流程，未连接服务器或写入文件。</p>':location(prefs.folder||'请先在设置中选择本地下载目录')}
    <p class="note">每次在下载目录新建文件夹，按账号和作业分开保存，附 CSV 清单及 SHA-256 校验值。选择输出日志时，已完成归档的多步作业会同时核对并下载各阶段日志。缺少结构时尝试从日志提取最后一组完整坐标，请核实收敛情况。服务器上的原文件保持不变。</p>
    </div>`,`<button class="link" id="packLast" hidden>上次归档</button>${close}<button class="btn primary" id="packStart">${icon('Download')}开始归档</button>`,'wide pack-box');
   const root=$('#packSetup'),start=$('#packStart'),prev=$('#packLast');
   const types=()=>Array.from(root.querySelectorAll('[data-pack-type]:checked'),el=>el.dataset.packType);
   const list=()=>$('#packUnknown')?.checked?done.concat(waiting):done;
   function render(){
    const items=list();
    $('#packSelected').innerHTML=`<b>已选 ${items.length} 项</b><span class="muted">正常 ${items.filter(j=>j.flag==='normal').length} · 异常 ${items.filter(j=>j.flag==='error').length}</span>`;
    $('#packList').innerHTML=items.length?items.map(j=>`<div>${tag(j.user)}<b>${esc(folders.taskName(j))}</b><small>${esc(j.id)}</small></div>`).join(''):'<p class="muted">当前范围没有可归档的已结束作业。</p>';
    start.disabled=!items.length||!types().length||(!demo&&!prefs.folder);
   }
   root.onchange=render;
   pathSelect();render();
   if(last?.token){
    prev.hidden=false;prev.onclick=()=>showSession(last);
   }
   start.onclick=async()=>{
    const args={jobs:JSON.stringify(list().map(j=>({user:j.user,id:j.id,runKey:j.runKey||''}))),
                project:title,types:JSON.stringify(types()),includeUnknown:String(!!$('#packUnknown')?.checked)};
    start.disabled=true;prev.disabled=true;
    for(const control of root.querySelectorAll('input[type=checkbox]'))control.disabled=true;
    try{const s=await api('packStart',args);if(active(root))showSession(s)}
    catch(e){
     if(active(root)){
      fail(modal,e);prev.disabled=false;
      for(const control of root.querySelectorAll('input[type=checkbox]'))control.disabled=false;
      render();
     }
    }
   };
  };
  let last;
  try{
   last=await api('packState');
   if(!active(loader))return;
   if(last.running)showSession(last);else setup();
  }catch(e){if(active(loader)){loader.textContent='';fail(modal,e)}}
 };
})();

