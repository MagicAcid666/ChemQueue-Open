'use strict';
(() => {
  const account=()=>$('#bUser').value;
  const read=(fixed,first)=>{
    const p=$('#bPipeline').checked,end=$('#bEnd').value;
    return {
      fixed,cores:fixed?+$('#bCores').value:null,memory:fixed?+$('#bMem').value:null,
      hours:+$('#bHours').value,sync:$('#bSync').checked,first:first.trim(),
      pipeline:p?{target:$('#bTarget').value,end,freq:$('#bFreq').value.trim(),
        sp:end==='sp'?$('#bSP').value.trim():''}:null,
      schedule:$('#bSchedule').checked?{limit:+$('#bLimit').value,burst:+$('#bBurst').value}:null
    };
  };
  function level(input){
    const route=String(input||'').replace(/\r/g,'').match(/^[ \t]*#(?:[pnt](?=\s))?([^\n]*(?:\n(?![ \t]*\n)[^\n]+)*)/im);
    const found=(route?.[1]||'').replace(/\s*\/\s*/g,'/').trim().split(/\s+/).filter(t=>
      /^[a-z][a-z\d_+.-]*(?:\([a-z\d,]+\))?\/[a-z\d][a-z\d_+.*-]*(?:\([a-z\d,+*-]+\))?$/i.test(t));
    return found.length===1?found[0]:'';
  }
  function review(plans,version){
    const want=version.settings.first;
    const issues=[];
    if(want)for(const {plan} of plans){
      const actual=level(plan.content);
      if(actual.toLowerCase()!==want.toLowerCase())issues.push(esc(plan.file)+' · '+(esc(actual)||'未识别'));
    }
    return `<div id="prReview" class="${issues.length?'warn':'b-hint'}">模板来源　${esc(version.name)} · v${version.version}
      ${want?` · 首步核对 ${esc(want)}${issues.length?`<br><b>首步方法待核对，请检查原始路线</b><br>${issues.join('<br>')}`:'，全部匹配'}`:''}
      <br>首步保留原文件路线。最终采用上方资源与预览中的脚本、输入。</div>`;
  }
  function display(v){
    const p=v.pipeline,s=v.schedule;
    const [c,m]=v.fixed?[v.cores,v.memory]:accountResources[account()];
    return {
      '核数 / 内存':`${v.fixed?'固定':'跟随账号'} · ${c} 核 / ${m} GiB`,
      '总时限':v.hours+' 小时',
      '输入资源':v.sync?(v.fixed?'同步核数 · 内存 85%':'同步为账号默认值'):'保留输入设置',
      '计算步骤':p?'优化 → 频率 → '+(p.end==='sp'?'单点 → ':'')+'归档':'按输入文件执行',
      '驻点目标':p?(p.target==='ts'?'过渡态':'极小值'):'—',
      '首步核对':v.first||'不核对方法',
      '频率路线':p?p.freq||'待填写':'—',
      '单点路线':p?.end==='sp'?p.sp||'待填写':'—',
      '分批投递':s?`在队 ≤ ${s.limit} · 每轮 ≤ ${s.burst}`:'单次投递'
    };
  }
  function diff(old,next,left,right){
    const a=old&&display(old),b=display(next);
    return `<div class="pr-diff${a?'':' pr-single'}">
      <div class="pr-caption"><span>设置</span>${a?`<span>${left}</span>`:''}<span>${right}</span></div>
      ${Object.keys(b).map(k=>`<div class="${a&&a[k]!==b[k]?'pr-changed':''}"><span>${k}</span>
      ${a?`<span>${esc(a[k])}</span>`:''}<span>${esc(b[k])}</span></div>`).join('')}</div>`;
  }
  function error(e){
    fail(promptBox,e);
    promptBox.querySelector('.error').scrollIntoView({block:'nearest'});
  }
  async function open(files,applied,apply){
    show(promptBox,'批次模板',`<div id="prRoot">${spin()} 正在读取本机版本…</div>`,
      cancel+'<button id="prCommit" class="btn primary" disabled>套用到表单</button>','pr-dialog');
    const root=$('#prRoot'),commit=$('#prCommit');
    const live=()=>root.isConnected&&promptBox.open;
    let data;
    try{data=await api('presetList')}catch(e){if(live())error(e);return}
    if(!live())return;
    const rows=data.rows;
    const find=name=>rows.filter(v=>v.name===name).sort((a,b)=>b.version-a.version);
    const current=read($('#bTemplate').value!=='account',applied?.settings.first||'');
    let selected=applied||rows[0],saving=!rows.length,saved=null;
    function paint(){
      promptBox.querySelector('.error').textContent='';
      root.innerHTML=`<div class="pr-bar"><div class="pr-tabs">
        <button id="prLoad" class="btn small" aria-pressed="${!saving}" ${rows.length?'':'disabled'}>选择版本</button>
        <button id="prNew" class="btn small" aria-pressed="${saving}">保存当前设置</button>
        </div><span>${tag(account())}　${data.demo?'演示 · 仅本次会话':'仅保存在本机'}</span></div>
        ${data.skipped?`<div class="warn">跳过 ${data.skipped} 个无法读取的版本。</div>`:''}
        ${saved?`<div id="prSaved" class="pr-callout" role="status">已保存 ${esc(saved.name)} · v${saved.version}，当前表单未修改。</div>`:''}
        <div id="prPane"></div>
        <p class="pr-muted">模板不带入账号、项目、路径、队列、程序、文件或前序作业。套用只更新表单，仍需预览脚本并单独确认投递。</p>`;
      const pane=$('#prPane');
      const names=[...new Set(rows.map(r=>r.name))];
      const options=names.map(n=>`<option value="${esc(n)}">${esc(n)}</option>`).join('');
      $('#prLoad').onclick=()=>{if(saving){saving=false;saved=null;paint()}};
      $('#prNew').onclick=()=>{if(!saving){saving=true;saved=null;paint()}};
      commit.disabled=false;
      if(!saving){
        pane.innerHTML=`<div class="pr-fields"><label>模板名称<select class="field" id="prName">${options}</select></label>
          <label>历史版本<select class="field" id="prVersion"></select></label></div>
          <div id="prChanges"></div>`;
        const name=$('#prName'),version=$('#prVersion');
        name.value=selected.name;
        function draw(){
          const history=find(name.value),index=history.findIndex(r=>r.version===+version.value);
          selected=history[index];
          const prev=history[index+1];
          $('#prChanges').innerHTML=`<p class="pr-muted">高亮项将在套用时改变。${selected.settings.fixed?'固定资源会沿用到其他账号，切换后请复核节点规格。':'跟随账号的核数和内存会随服务器切换。'}</p>
            ${diff(current,selected.settings,'当前表单','套用 v'+selected.version+' 后')}
            ${prev?`<details><summary>比较 v${prev.version} 与 v${selected.version} 的变化</summary>${diff(prev.settings,selected.settings,'v'+prev.version,'v'+selected.version)}</details>`:''}`;
        }
        function versions(){
          const history=find(name.value);
          version.innerHTML=history.map((r,i)=>`<option value="${r.version}">v${r.version}${i===0?' · 最新':''}　${esc(fmtDate(r.ts))}</option>`).join('');
          if(selected.name===name.value)version.value=String(selected.version);
          draw();
        }
        versions();name.onchange=versions;version.onchange=draw;
        commit.textContent='套用到表单';
        commit.onclick=()=>{try{apply(selected);promptBox.close()}catch(e){error(e)}};
        return;
      }
      const [c,m]=accountResources[account()];
      pane.innerHTML=`<div class="pr-fields">
        <label>新建或追加版本<input id="prName" class="field" list="prNames" value="${esc(selected?.name||'')}" placeholder="例如 过渡态 · 三步" maxlength="64"><datalist id="prNames">${options}</datalist></label>
        <label>首步方法核对 · 可选<span class="pr-inline"><input id="prFirst" class="field" placeholder="如 B3LYP/6-31G(d)" value="${esc(current.first)}" maxlength="160">
          ${files.length?'<button id="prRead" class="btn small">读首份</button>':''}</span></label></div>
        <div class="pr-muted">同名将追加版本。首步只检查方法/基组，原始路线不改动。频率和单点路线来自表单中的多步计算设置。</div>
        <label class="pr-check"><input type="checkbox" id="prFixed">固定当前 ${+$('#bCores').value} 核 / ${+$('#bMem').value} GiB，切换账号也沿用</label>
        <div class="pr-muted">默认跟随账号，当前为 ${c} 核 / ${m} GiB。是否同步输入副本取自当前表单。</div>
        <div id="prChanges"></div>`;
      const name=$('#prName'),first=$('#prFirst'),fixed=$('#prFixed');
      const key=()=>name.value.trim().normalize('NFC');
      const draft=()=>read(fixed.checked,first.value);
      function compare(){
        const prior=find(key())[0],next=(prior?.version||0)+1;
        commit.textContent='保存 v'+next;
        $('#prChanges').innerHTML=diff(prior?.settings,draft(),prior?'最新 v'+prior.version:'','待保存 v'+next);
      }
      name.oninput=first.oninput=fixed.onchange=compare;compare();
      const readButton=$('#prRead');
      if(readButton)readButton.onclick=async()=>{
        try{
          const method=level(await files[0].text());
          if(!readButton.isConnected||!live())return;
          if(!method)throw Error('未识别到唯一的首步方法/基组，请手动填写。');
          first.value=method;
          promptBox.querySelector('.error').textContent='';
          compare();
        }catch(e){if(readButton.isConnected&&live())error(e)}
      };
      commit.onclick=async()=>{
        const prior=find(key())[0];
        const controls=[...root.querySelectorAll('input,button')].filter(e=>!e.disabled);
        controls.forEach(e=>e.disabled=true);
        commit.disabled=true;
        try{
          saved=await api('presetSave',{name:key(),previous:String(prior?.version||0),confirmFixed:fixed.checked?'1':'0',data:JSON.stringify(draft())});
          if(!live())return;
          rows.unshift(saved);selected=saved;saving=false;paint();
          promptBox.querySelector('.dlgbody').scrollTop=0;
        }catch(e){
          if(live()){controls.forEach(el=>el.disabled=false);commit.disabled=false;error(e)}
        }
      };
    }
    paint();
  }

  const size=n=>{
    if(n==null)return '未知';
    let i=0,value=Math.abs(n);
    while(value>=1024&&i<4){i++;value/=1024}
    return (n<0?'−':'')+value.toLocaleString('zh-CN',{maximumFractionDigits:2})+' '+['B','KiB','MiB','GiB','TiB'][i];
  };
  const state={running:'正在下载',paused:'已暂停 · 可尝试续传',blocked:'受阻 · 先核对记录',unverified:'待核对 · 不计续传量'};
  function card(label,free,remaining,rows,note){
    return `<section class="pr-card"><b>${label}</b>
      <div class="pr-line"><span>当前可用</span><strong>${size(free)}</strong></div>
      ${rows.map(([k,v])=>`<div class="pr-line"><span>${k}</span><span>${size(v)}</span></div>`).join('')}
      <div class="pr-total ${remaining<0?'pr-low':''}"><span>${remaining<0?'空间不足 · 缺口':'预计余量'}</span><strong>${size(remaining<0?-remaining:remaining)}</strong></div>
      <div class="pr-muted">${note}</div></section>`;
  }
  function report(d){
    const r=d.remote;
    const where=r.path?esc(r.path)+(r.exact?'':' · 按父目录估算，挂载点可能不同'):'未匹配目标文件系统';
    const stamp=r.current?esc(fmtDate(r.observed)):'快照缺失或已过期，请刷新服务器后重算';
    return `<div class="pr-cards">
      ${card('服务器文件系统 · '+esc(d.user),r.free,r.remaining,d.count?
        [['原输入合计',d.input],['预计结果',d.output],['并发临时预留',d.scratch]]:[],
        `${where}<br>${stamp}<br><b>个人配额未知</b>，共享空间不保证可用。`)}
      ${d.volumes.map(v=>card('本机 '+esc(v.disk)+' · '+(v.labels.join(' / ')||'其他下载盘'),v.free,v.remaining,
        [['已有断点占用',v.parts],['下载完成还需空间',v.pending],...(v.result?[['本批结果全部下载',v.result]]:[])],
        (v.labels.includes('默认下载目录')?esc(d.local)+'<br>':'')+
        (v.unknown?'有 '+v.unknown+' 条记录待核对，余量可能偏高。':'当前可用已扣除临时文件占用。'))).join('')}
      ${d.local?'':card('本机 · 默认下载目录',null,null,[],'尚未配置或目录不可用，无法预估下载后余量。')}
    </div>
    ${d.count?`<p class="pr-muted">按 ${d.count} 份输入 × ${d.steps} 步，最多 ${d.parallel} 份同时运行。服务器预留 ${size(d.needed)}。暂未计入脚本、归档重复副本及其他作业的增长。</p>`:''}
    <h3>下载中心 · 所有服务器</h3>
    ${d.parts.length?`<div class="pr-diff pr-parts">
      ${d.parts.map(p=>`<div><span>${tag(p.user)} ${esc(p.name)}<small>${esc(p.folder)}</small></span>
        <span>${state[p.state]}<small>已占 ${size(p.occupied)}　待传 ${size(p.remaining)}</small></span></div>`).join('')}</div>
      <p class="pr-muted">继续下载前在对应账号的下载中心复核断点和远程源文件。此处保留全部记录及临时文件。</p>`:'<p class="pr-muted">未发现进行中或暂停的下载记录。</p>'}
    ${d.unread?`<div class="warn">另有 ${d.unread} 条记录无法读取，未计入。</div>`:''}
    <h3>已有副本 · 只读核对</h3>
    <div class="pr-muted">主动核对时，检查默认下载目录及下载中心 ${d.complete} 条已完成记录中的常用计算文件。按原始字节的 SHA-256 判断内容，同名仅供排查。不会整理或删除文件。</div>
    ${d.scan?`<div id="prMatches"><div class="pr-callout">已检查 ${d.scan.checked} 份，计算 ${d.scan.hashed} 份摘要，跳过 ${d.scan.ignored} 项，找到 ${d.scan.found} 组候选。仅核对计算文件和结果日志，跳过普通文本及隐藏文件。${d.scan.partial?'已达扫描限制或目录不可用，结果不完整。':''}</div>
      ${d.scan.groups.map(g=>`<details open><summary>${esc(g.label)} · ${g.n} 份本地或本批文件</summary>
        ${g.paths.map(path=>`<div class="pr-path">${esc(path)}</div>`).join('')}
        ${g.sha?`<small>SHA-256　${esc(g.sha)}</small>`:''}</details>`).join('')}
      <p class="pr-muted">最多检查 3,000 个目录项、8 层子目录，摘要读取上限 512 MiB。最多显示 50 组，每组 10 项。自定义检查点名可能未覆盖。</p></div>`:''}`;
  }
  async function space({user,files=[],parent='~',steps=1,parallel='50',back=null}){
    const hasFiles=files.length>0;
    show(promptBox,'空间预算',`<section id="prBudget">
      <div class="pr-bar"><span>${tag(user)}　${hasFiles?files.length+' 份输入 · '+steps+' 步':'未计入新批次'}</span>
        <span class="pr-muted">${demo?'离线示例数据':'只读估算 · 不会预占空间'}</span></div>
      ${hasFiles?`<div class="pr-fields">
        <label>结果 / 每份每步 · MiB<input class="field" id="prResult" type="number" min="1" max="1048576" value="128"></label>
        <label>临时空间 / 每份并发 · MiB<input class="field" id="prScratch" type="number" min="0" max="1048576" value="1024"></label>
      </div><div class="pr-muted">初值仅供试算。请按相近体系的日志、检查点及临时文件大小调整，实际用量可能更大。</div>`:''}
      <div id="prNumbers" aria-live="polite"></div></section>`,
      (back?'<button class="btn" id="prBack">返回下载中心</button>':cancel)+
      '<button id="prRefresh" class="btn">重算</button><button id="prScan" class="btn primary">核对副本</button>','pr-dialog');
    const root=$('#prBudget'),numbers=$('#prNumbers'),refresh=$('#prRefresh'),scan=$('#prScan');
    const live=()=>root.isConnected&&promptBox.open;
    if(back)$('#prBack').onclick=back;
    let listing=null;
    const inputs=[...root.querySelectorAll('input')];
    for(const field of inputs)field.oninput=()=>{numbers.innerHTML='<p class="pr-callout">参数已变更，请重算或核对副本。</p>'};
    async function run(check){
      promptBox.querySelector('.error').textContent='';
      if(!inputs.every(field=>field.value!==''&&field.reportValidity())){
        error(Error('请填写整数预算，结果至少 1 MiB，临时空间允许为 0。'));return;
      }
      if(!Number.isInteger(+parallel)||+parallel<1||+parallel>50){
        error(Error('请先将本批在队上限设为 1 至 50 的整数。'));return;
      }
      numbers.innerHTML=spin()+(check?' 正在核对已有副本…':' 正在读取空间快照…');
      const controls=[refresh,scan,...inputs];
      controls.forEach(e=>e.disabled=true);
      try{
        if(!listing)listing=await Promise.all(files.map(async file=>{
          const hash=new Uint8Array(await crypto.subtle.digest('SHA-256',await file.arrayBuffer()));
          return {name:file.name,size:file.size,sha:Array.from(hash,n=>n.toString(16).padStart(2,'0')).join('')};
        }));
        if(!live())return;
        const data=await api('presetBudget',{user,parent,steps:String(steps),parallel:String(+parallel),
          files:JSON.stringify(listing),result:hasFiles?String(+inputs[0].value):'1',
          scratch:hasFiles?String(+inputs[1].value):'0',scan:check?'1':'0'});
        if(!live())return;
        numbers.innerHTML=report(data);
        if(check)$('#prMatches').scrollIntoView({block:'start'});
      }catch(e){if(live()){numbers.innerHTML='';error(e)}}
      finally{controls.forEach(e=>e.disabled=false)}
    }
    refresh.onclick=()=>run(false);
    scan.onclick=()=>run(true);
    await run(false);
  }
  window.batchPresets={open,review,space};
})();

