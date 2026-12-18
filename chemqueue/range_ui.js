// The dialog owns the poller and any automatic handoff. Transfers live in the desktop service.
(()=>{
  let currentUser;
  const present=node=>node.isConnected&&promptBox.open;
  const unit=n=>n>=1073741824?(n/1073741824).toFixed(2)+' GiB':
    n>=1048576?(n/1048576).toFixed(2)+' MiB':n>=1024?(n/1024).toFixed(1)+' KiB':n+' B';
  const tool={wave:'波函数分析',es:'ES',file:'仅保存'};
  const stages={paused:'已暂停',blocked:'需检查',complete:'校验通过',running:'传输中'};
  function progress(row){
    const percent=row.size?Math.floor(row.done*100/row.size):row.state==='complete'?100:0;
    return `<div class="range-flex range-count"><span>已核对 ${unit(row.done)} / ${unit(row.size)}</span>
      <strong>${percent}%</strong></div><progress aria-label="已核对的下载进度" max="100" value="${percent}"></progress>`;
  }
  function preview(plan,where='default'){
    const {user,folder,name,path,needed,free,confirm,resume,target}=plan;
    show(promptBox,resume?'核对续传':'核对下载',`<div id="rangePreview">
      <div class="range-flex">${tag(user)}<span class="range-mode">${tool[target]}</span></div>
      <h3>${esc(name)}</h3><div class="range-path">${esc(path)}</div>
      <div class="range-disk">
        <div class="range-path">${icon('FolderOpen')}<bdi>${esc(folder)}</bdi></div>
        <div class="range-metrics">${[['文件大小',plan.size],['还需空间',needed],['磁盘可用',free]].map(([k,n])=>
          `<div>${k}<strong>${unit(n)}</strong></div>`).join('')}</div>
      </div>
      ${resume?progress(plan):''}
      ${confirm?'':'<p class="warn">磁盘空间不足。请释放空间，或返回重新选择目录。</p>'}
      <p class="note">${plan.recover?'检测到文件已保存，将复核本地 SHA-256 并恢复完成记录。':
        (resume?'将复核本机已有数据，从完整块之后继续。'+
          (plan.size-plan.done>needed?'未校验的尾块会重传，所需空间只计文件净增长。':''):
          '每 '+unit(plan.blockSize)+' 保存一次进度，可在下载中心暂停和继续。')+
        '整份文件通过 SHA-256 校验后才会保存，同名文件自动编号。'}${target==='file'?'':'保留下载中心窗口，完成后将打开'+tool[target]+'。'}</p>
    </div>`,`${resume?'<button class="btn" id="rangeBack">下载中心</button>':cancel}
      <button class="btn primary" id="rangeConfirm">${!confirm?'重新核对':icon('Download')+(plan.recover?'复核并恢复记录':resume?'继续下载':'开始下载')}</button>`,'range-box');
    const start=$('#rangeConfirm'),back=$('#rangeBack');
    if(back)back.onclick=()=>center(user);
    let retry=!confirm;
    start.onclick=async()=>{
      if(start.disabled)return;
      start.disabled=true;
      if(back)back.disabled=true;
      try{
        if(retry){
          const next=await api('rangePlan',resume?{user,id:plan.id}:{user,path,target,where});
          if(present(start)&&next)preview(next,where);
          return;
        }
        const task=await api('rangeStart',{user,confirm});
        if(present(start))center(user,target==='file'?null:task.id);
      }catch(e){
        if(!present(start))return;
        fail(promptBox,e);
        retry=true;
        start.textContent='重新核对';
      }finally{
        if(retry)start.disabled=false;
        if(back)back.disabled=false;
      }
    };
  }
  function remove(row){
    const {id,user,name,folder}=row,complete=row.state==='complete';
    show(promptBox,complete?'移除下载记录':'清理下载断点',`<div class="range-remove">
      ${tag(user)}<h3>${esc(name)}</h3><p class="range-path">${esc(folder)}</p>
      ${complete?'只移除这条记录，保留已下载的文件。':'将删除本次下载的临时文件和断点，需重新下载。远程原件和同名文件都会保留。'}</div>`,
      `<button class="btn" id="rangeBack">取消</button><button class="btn primary" id="rangeRemove">${complete?'移除记录':'确认清理'}</button>`,'range-box');
    const back=$('#rangeBack'),ok=$('#rangeRemove');
    back.onclick=()=>center(user);
    let forget=false;
    ok.onclick=async()=>{
      if(ok.disabled)return;
      ok.disabled=back.disabled=true;
      try{
        await api(forget?'rangeForget':'rangeDiscard',{id,user,confirm:id});
        if(present(ok))center(user);
      }catch(e){
        if(!present(ok))return;
        forget=!complete;
        fail(promptBox,forget?Error(e.message+' 可以仅移除记录，临时文件将留在原处。'):e);
        if(forget)ok.textContent='仅移除记录';
        ok.disabled=back.disabled=false;
      }
    };
  }
  function render(row){
    const {state,id,target,sha256}=row;
    const control=(key,label,primary=false,disabled=false)=>
      `<button class="btn ${primary?'primary':''}" data-${key}="${id}" ${disabled?'disabled':''}>${label}</button>`;
    return `<article class="range-task ${state}" data-id="${id}">
      <div class="range-flex"><h3>${esc(row.name)}</h3><strong class="range-phase">${stages[state]}</strong></div>
      <div class="range-path">${esc(row.saved||row.folder)}</div>
      ${progress(row)}
      <div class="range-flex range-actions">
        <span>${esc(row.message||'SHA-256 校验通过')}</span>
        ${state==='running'?control('pause',row.stopping?'暂停中':'暂停',false,row.stopping):control('clean',state==='complete'?'移除记录':'清理断点')}
        ${state==='paused'?control('resume','继续下载',true):''}
        ${state==='complete'&&target!=='file'?control('open-result','打开 '+tool[target],true):''}
      </div>
      <details><summary>来源与校验 · ${tool[target]}</summary>
        <div class="range-path">${esc(row.path)}</div>
        ${sha256?`<div>SHA-256</div><code>${esc(sha256)}</code>`:''}
      </details></article>`;
  }
  function center(user,auto=null){
    show(promptBox,'下载中心',`<div class="range-header">${tag(user)}<span>收起后继续下载，重启后可手动续传。</span></div>
      <div id="rangePanel">${spin()} 正在读取下载记录…</div>`,
      (window.batchPresets&&!auto?'<button class="btn" id="rangeSpace">空间预算</button>':'')+
      '<button class="btn" id="rangeRefresh">刷新</button><button class="btn primary" data-close>收起</button>','range-box range-center');
    if($('#rangeSpace'))$('#rangeSpace').onclick=()=>window.batchPresets.space({user,back:()=>center(user)});
    const root=$('#rangePanel'),refresh=$('#rangeRefresh');
    let rows=[],timer,busy=false,generation=0;
    async function action(row,key){
      if(busy||!present(root))return;
      if(key==='clean')return remove(row);
      generation++;
      clearTimeout(timer);
      busy=true;
      refresh.disabled=true;
      root.setAttribute('aria-busy','true');
      promptBox.querySelector('.error').textContent='';
      const id=row.id;
      try{
        if(key==='pause'){
          if(id===auto)auto=null;
          await api('rangePause',{user,id});
        }else if(key==='resume'){
          const plan=await api('rangePlan',{user,id});
          if(present(root))preview(plan);
        }else if(key==='openResult'){
          const result=await api('rangeOpen',{user,id});
          if(!present(root))return;
          if(row.target==='wave'){
            promptBox.close();
            if(modal.open)modal.close();
            window.openWave(result);
          }else{
            promptBox.close();
            toast(result.message||'文件已交给 ES');
          }
        }
      }catch(e){if(present(root))fail(promptBox,e)}
      finally{
        busy=false;
        root.removeAttribute('aria-busy');
        refresh.disabled=false;
        if(present(root))update();
      }
    }
    async function update(){
      if(!present(root)||busy)return;
      clearTimeout(timer);
      const ticket=++generation;
      try{
        const data=await api('rangeList',{user});
        if(ticket!==generation||!present(root))return;
        // Keep controls under the pointer when two downloads commit in turn.
        const positions=new Map(rows.map((r,i)=>[r.id,i]));
        rows=data.rows.sort((a,b)=>(positions.get(a.id)??-1)-(positions.get(b.id)??-1));
        const expanded=new Set([...root.querySelectorAll('details[open]')].map(n=>n.closest('article').dataset.id));
        const html=rows.map(render).join('')||empty('暂无断点下载记录','Download');
        if(root._last!==html){
          root._last=html;
          root.innerHTML=html;
          for(const el of root.querySelectorAll('article'))if(expanded.has(el.dataset.id))el.querySelector('details').open=true;
        }
        const deliver=rows.find(r=>r.id===auto);
        if(deliver?.state!=='running')auto=null;
        if(deliver?.state==='complete')return action(deliver,'openResult');
        if(rows.some(r=>r.state==='running'))timer=setTimeout(update,750);
      }catch(e){if(ticket===generation&&present(root))fail(promptBox,e)}
    }
    root.onclick=e=>{
      const btn=e.target.closest('button');
      if(!btn)return;
      const [key,id]=Object.entries(btn.dataset)[0];
      const row=rows.find(r=>r.id===id);
      if(row)action(row,key);
    };
    refresh.onclick=()=>{promptBox.querySelector('.error').textContent='';update()};
    update();
  }
  function bind(user){
    const hub=$('#rangeHub');
    if(!hub)return;
    hub.hidden=demo;
    hub.onclick=()=>center(user);
    if(!demo&&currentUser&&user!==currentUser){
      const old=currentUser;
      api('rangeLeave',{user:old}).then(n=>{
        if(n>0)toast(old+' 的下载正在暂停，可在原账号下载中心继续。');
      }).catch(e=>toast(e.message));
    }
    currentUser=user;
  }
  window.rangeDownloads={preview,bind};
})();

