// All removal actions go through the local history API, never the queue controls.
(()=>{
 'use strict';
 const bin=`<svg class="i" viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18 M9 6V3h6v3 M5 6l1 14q0 1 1 1h10q1 0 1-1l1-14 M10 10v7 M14 10v7"/></svg>`;
 const identify=j=>[j.user,j.id,j.runKey||'',j.project,j.seen,j.runKey?[]:[j.name||'',j.submitted||'',j.workdir||'',j.stdout||'']];
 const describe=(data,items)=>{
  if(data.mode==='notices'){
   const line=items.length===1?`<p class="td-detail">${esc(items[0].displayTitle||items[0].title)} · ${esc(fmtDate(items[0].ts))}<br>${esc(items[0].displayDetail||items[0].detail)}</p>`:'';
   return `<b>将从本机通知中心删除 ${data.notices} 条通知。</b>${line}
    <p class="note">保留作业历史和文件。新到的通知不受影响。删除后无法在这里撤销。</p>`;
  }
  const name=data.project?`整个项目「${esc(data.project)}」`:'所选记录';
  const matrix=data.plan?'同时删除本项目的完成矩阵。':'';
  const detail=items.slice(0,5).map(j=>`<div><bdi>${esc(folders.taskName(j))}</bdi> · ${esc(j.user)} · ${esc(j.id)}<small>${esc(j.workdir||j.project)}</small></div>`).join('');
  return `<strong>${name}</strong>
   <p>将删除 ${data.jobs} 条作业历史（含 ${data.stars} 个星标）及 ${data.notices} 条关联通知。${matrix}${data.unlinked?'另将解除 '+data.unlinked+' 份矩阵中的相关作业关联。':''}</p>
   ${data.project?'<p class="td-warning">按整个项目删除，包括筛选范围外的记录。</p>':''}
   ${data.unknown?`<p class="td-warning">含 ${data.unknown} 条结果待核实的记录。请先确认不需要继续跟踪。</p>`:''}
   ${detail?`<div class="td-detail">${detail}${items.length>5?`<small>仅列出前 5 条，共 ${items.length} 条。</small>`:''}</div>`:''}
   <p class="note">仅清理本机历史，不取消队列中的作业，不删除本机或服务器文件。保留批次回执和独立快照，原作业详情与续算可能无法再打开。建议先在设置中备份。</p>
   <label class="td-consent"><input id="tdConsent" type="checkbox">已核对范围，确认删除以上本地记录。</label>`;
 };
 async function preview(request,items,after){
  const box=promptBox;
  if(box.open)return;
  const isNotice=request.mode==='notices';
  show(box,isNotice?'删除本机通知':request.project?'删除本地项目':'删除本地作业记录',
    '<div id="tdDetail">'+spin()+' 核对本机记录…</div>',
    cancel+'<button type="button" id="tdConfirm" class="btn danger" disabled>确认删除</button>','td-dialog');
  const area=$('#tdDetail'),accept=$('#tdConfirm');
  const alive=()=>box.open&&area.isConnected;
  try{
   const d=await api('tidyPreview',request);
   if(!alive())return;
   area.innerHTML=describe(d,items);
   const check=$('#tdConsent');
   accept.disabled=!!check;
   if(check)check.onchange=()=>{accept.disabled=!check.checked};
   accept.onclick=async()=>{
    if(accept.disabled||check&&!check.checked)return;
    lockBox(box,true);accept.disabled=true;
    if(check)check.disabled=true;
    try{
     await api('tidyConfirm',{token:d.token,confirm:'local'});
     if(!alive())return;
     box.close();
     after();
    }catch(e){
     if(alive()){
      fail(box,e);
      if(check){check.checked=false;check.disabled=true}
      accept.disabled=false;
      accept.textContent='重新核对';
      accept.classList.remove('danger');
      accept.onclick=()=>{box.close();preview(request,items,after)};
      box.querySelector('.error').scrollIntoView({block:'nearest'});
     }
    }finally{lockBox(box,false)}
   };
  }catch(e){
   if(alive()){
    area.textContent='未删除任何记录。';
    fail(box,e);
   }
  }
 }
 function jobs(items,project=''){
  const mode=project?'project':'selected';
  preview({mode,project,jobs:JSON.stringify(items.map(identify))},items,()=>{
   archiveMarked.clear();
   if(project&&archiveProject===project)archiveProject='';
   if(view==='archive')archive();
   notices(false);
   toast('本地记录已删除，原文件保留。');
  });
 }
 window.bindArchiveTidy=(checked,project,group)=>{
  const edit=$('#editGoal');
  if(edit&&project){
   if(!$('#tidyProject'))edit.insertAdjacentHTML('afterend',`<button class="link td-remove" id="tidyProject">${icon('FolderX')}删除本地项目</button>`);
   $('#tidyProject').onclick=()=>jobs(group,project);
  }
  if(!$('#tidyJobs'))$('#archiveMove').insertAdjacentHTML('afterend',`<button class="btn small td-remove" id="tidyJobs">${bin}删除所选记录</button>`);
  const btn=$('#tidyJobs');
  btn.hidden=!checked.length;
  btn.onclick=()=>{if(checked.length)jobs(checked)};
 };

 window.bindNoticeTidy=(rows,body)=>{
  if(!rows.length)return;
  const selected=new Set(),checks=[];
  const remove=items=>{
   if(!items.length||body.querySelector('[data-notice][aria-busy=true]'))return;
   const ids=new Set(items.map(x=>x.id)),scroll=body.scrollTop;
   preview({mode:'notices',rows:JSON.stringify(items.map(r=>[r.id,r.ts,r.title,r.detail]))},items,()=>{
    // Keep newly arrived notices unread until the user next opens the bell.
    if(modal.open&&body.isConnected)drawNotices(rows.filter(x=>!ids.has(x.id)),scroll);
    notices(false);
    toast(`已删除 ${items.length} 条本机通知。`);
   });
  };
  modal.insertAdjacentHTML('beforeend',`<div class="dlgfoot td-footer">
   <label><input type="checkbox" id="tdAll">全选</label>
   <button class="link td-remove" id="tdClear">清空当前列表</button>
   <button class="btn small td-remove" id="tdSelected" disabled>删除所选</button>
  </div>`);
  const all=$('#tdAll'),chosen=$('#tdSelected');
  function sync(){
   all.checked=selected.size===rows.length;
   all.indeterminate=selected.size>0&&!all.checked;
   chosen.disabled=!selected.size;
   chosen.textContent='删除所选'+(selected.size?' ('+selected.size+')':'');
  }
  body.querySelectorAll('.nline').forEach((line,i)=>{
   const x=rows[i],wrap=document.createElement('div');
   wrap.className='td-notice';
   const label=esc((x.displayTitle||x.title)+' · '+fmtDate(x.ts));
   wrap.innerHTML=`<input type="checkbox" data-td-pick="${x.id}" aria-label="选择通知 · ${label}">
    <button type="button" class="td-bin" data-td-remove="${x.id}" title="删除此通知" aria-label="删除通知 · ${label}">${bin}</button>`;
   line.before(wrap);wrap.lastElementChild.before(line);
   const check=wrap.firstElementChild;
   checks.push(check);
   check.onchange=()=>{if(check.checked)selected.add(x);else selected.delete(x);sync()};
   wrap.lastElementChild.onclick=()=>remove([x]);
  });
  all.onchange=()=>{
   const on=all.checked;
   selected.clear();
   checks.forEach((c,i)=>{c.checked=on;if(on)selected.add(rows[i])});
   sync();
  };
  chosen.onclick=()=>remove([...selected]);
  $('#tdClear').onclick=()=>remove(rows);
 };
})();

