/* Optional controls for batch.js. Opening an editor or a restored batch never sends
 * an SSH request. Every submitted setting comes from a separately confirmed plan. */
(()=>{
  'use strict';
  const hint=s=>`<div class="b-hint">${s}</div>`;
  const parse=v=>v&&typeof v==='string'?JSON.parse(v):v;
  const jobKey=j=>JSON.stringify([j.user,j.id,j.runKey]);
  const conditionText=v=>v==='finished'?'全部离队即可，可能包含异常终止':'全部离队且日志正常结束';
  const targetText=v=>v==='ts'?'过渡态 · 1 个虚频':'极小值 · 无虚频';
  const rule='输入仅保存在本机内存。ChemQueue 运行时约每 60 秒检查一次，在满足前序条件并有空位时自动投递。退出程序后需在批次记录中重选原文件并确认。暂停或停止不影响已发出的作业。';
  const handoff='跨账号前序须正常结束，随后等待你再次确认。请先核对已下载的交接文件与本批输入，软件不会在服务器间直接复制文件。';
  const records='在远程作业目录保留各步输入、日志和检查点，并记录 pipeline-status.txt 与 pipeline-sha256.txt。';
  function path(end){
    const labels=end==='sp'?['优化','频率','单点','归档']:['优化','频率','归档'];
    return `<div class="bf-path">${labels.map((v,i)=>`<span><b>${i+1}</b>${v}</span>`).join(icon('ChevronRight'))}</div>`;
  }
  function form(){
    return `<details id="bFlow" class="bf-flow">
      <summary>${icon('Workflow')}<b>并发、前序与多步计算</b><span id="bFlowLabel"></span>${icon('ChevronDown')}</summary>
      <div class="bf-panel">
        <div class="bf-row"><b>队列 / 分区策略</b><span id="bPolicyUser" class="muted"></span>
          <button class="btn small" id="bPolicyLoad">${icon('RefreshCw')}读取策略</button></div>
        <div id="bPolicy" aria-live="polite"></div>
      </div>
      <div class="bf-panel">
        <label class="bf-switch"><input type="checkbox" id="bSchedule"><b>限制并发，分批投递</b><span>可选前序作业</span></label>
        <div id="bScheduleFields" hidden>
          <div class="b-grid bf-numbers">
            <label>本批在队上限<input class="field" type="number" id="bLimit" min="1" max="50" value="2"></label>
            <label>每轮最多投递<input class="field" type="number" id="bBurst" min="1" max="50" value="1"></label>
            <label>前序放行条件<select class="field" id="bCondition"><option value="normal">全部离队且日志正常结束</option><option value="finished">全部离队，含异常终止</option></select></label>
          </div>
          ${hint('本批已提交的排队、挂起和运行作业均占用名额。其他批次和已在运行的作业不会被更改。实际启动时间由调度器决定。')}
          <div class="bf-row bf-prehead">
            <b id="bPreCount">前序作业 · 0 / 10</b>
            <button id="bPreLoad" class="btn small">选择前序作业</button>
          </div>
          <div id="bChosen"></div>
          <div id="bPrePane" hidden>
            <div class="bf-row">
              <input id="bPreSearch" aria-label="搜索前序作业" type="search" class="field" placeholder="按作业名、编号或项目筛选">
              <label class="bf-switch"><input type="checkbox" id="bCross">显示其他账号</label>
            </div>
            <div id="bPreRows" role="group" aria-label="前序作业列表"></div>
          </div>
          <div id="bPreStatus" class="b-hint" role="status"></div>
          <div id="bCrossHint" class="warn" hidden></div>
          ${hint(rule)}
        </div>
      </div>
      <div class="bf-panel">
        <label class="bf-switch"><input id="bPipeline" type="checkbox"><b>Gaussian 多步计算</b><span>每份输入共用一个 作业</span></label>
        <div id="bPipelineFields" hidden>
          <div id="bFlowPath"></div>
          <div class="b-grid bf-routes">
            <label>驻点目标<select class="field" id="bTarget"><option value="min">极小值 · 无虚频</option><option value="ts">过渡态 · 1 个虚频</option></select></label>
            <label>计算终点<select class="field" id="bEnd"><option value="sp">单点能后归档</option><option value="freq">频率后归档</option></select></label>
            <label>频率 · 方法/基组及其他选项<input id="bFreq" class="field mono" autocomplete="off" spellcheck="false" placeholder="如 B3LYP/6-31G(d)"></label>
            <label id="bSPLabel">单点 · 方法/基组及其他选项<input id="bSP" class="field mono" autocomplete="off" spellcheck="false" placeholder="如 B3LYP/def2TZVP"></label>
          </div>
          ${hint('首步使用单段 Opt 输入，需显式方法/基组与标准笛卡尔坐标。过渡态可用 Opt=(TS,CalcFC,NoEigenTest)。不支持 Opt Freq 合写、Link1、自定义基组和外部文件。')}
          ${hint('后续各步通过 %OldChk 和 Geom=AllCheck 读取上一步检查点。逐步写明方法/基组及溶剂、色散等所需选项，省略 #、任务类型、Geom、Guess 及检查点指令。')}
          ${hint('所有步骤共用申请的核数、内存与总时限。优化未收敛、频率不完整、虚频数不符或执行失败时，后续计算停止。'+records)}
        </div>
      </div>
      <div id="bFlowError" class="warn" role="alert" hidden></div>
    </details>`;
  }

  // A missing server attribute is unknown. It does not mean unlimited.
  function policy(d){
    const value=v=>v===null||v===undefined||v===''?'未披露':esc(v);
    const state=v=>v===true?'是':v===false?'否':'未披露';
    const line=(name,v)=>`<span>${name} <b>${v}</b></span>`;
    const caps=q=>line('每用户运行上限',value(q.maxRunning))+line('每用户在队上限',value(q.maxQueued))+
      line('最长时限',value(q.walltime))+(q.cores!=null?line('最多核数',value(q.cores)):'')+
      (q.memory!=null?line('最大内存',value(q.memory)+' MiB'):'')+(q.nodes!=null?line('最多节点',value(q.nodes)):'');
    const rows=(d.queues||[]).map(q=>`<div class="bf-policy-row"><b>${value(q.name)}</b>
       ${line('启用',state(q.enabled))}${line('启动',state(q.started))}${caps(q)}</div>`).join('');
    const array=d.arrayPolicy===true?'检测到作业数组相关配置，本账号的使用权限仍需核实。':
      d.arrayPolicy===false&&d.serverRead?'未见作业数组相关配置，支持情况待核实。':'作业数组配置未披露。';
    return `<div class="bf-policy"><div class="bf-policy-row"><b>${value(d.flavor)} · ${value(d.version)}</b>${line('默认队列',value(d.defaultQueue))}${caps(d)}${line('数组上限',value(d.arrayLimit))}${line('数组槽位',value(d.arraySlots))}</div>
      ${rows||hint('未读取到队列明细。')}</div>
      ${d.serverRead===false?hint('未能读取服务端设置。'):''}${d.truncated?hint('队列明细未完整展示。'):''}
      ${hint(array+'本批使用独立作业。未披露的上限请向管理员确认。')}`;
  }

  function setup(restore){
    const root=$('#bFlow'),user=$('#bUser'),limit=$('#bLimit'),burst=$('#bBurst');
    const schedule=$('#bSchedule'),pipeline=$('#bPipeline'),end=$('#bEnd'),condition=$('#bCondition');
    const search=$('#bPreSearch'),cross=$('#bCross'),rows=$('#bPreRows'),pane=$('#bPrePane');
    const preButton=$('#bPreLoad'),policyButton=$('#bPolicyLoad'),problem=$('#bFlowError');
    cross.closest('label').hidden=queueUsers().length<2;
    const taken=new Map();
    let list=[],ready=false,epoch=0,invalid=false;
    const foreign=()=>[...taken.values()].filter(j=>j.user!==user.value);
    const live=serial=>serial===epoch&&root.isConnected&&modal.open;
    function redraw(){
      const labels=[];
      if(schedule.checked)labels.push('在队 ≤ '+(limit.value||'？')+(taken.size?' · 前序 '+taken.size:''));
      if(pipeline.checked)labels.push(end.value==='freq'?'优化 → 频率':'优化 → 频率 → 单点');
      $('#bFlowLabel').textContent=labels.join('　')||'可选';
      $('#bScheduleFields').hidden=!schedule.checked;
      $('#bPipelineFields').hidden=!pipeline.checked;
      $('#bSPLabel').hidden=end.value!=='sp';
      $('#bFlowPath').innerHTML=path(end.value);
      $('#bPreCount').textContent='前序作业 · '+taken.size+' / 10';
      const count=foreign().length;
      if(count)condition.value='normal';
      condition.disabled=count>0||!!restore?.schedule;
      $('#bCrossHint').hidden=!count;
      $('#bCrossHint').textContent=count>1?'切换账号后有多份跨账号前序，请最多保留一份。':handoff;
    }
    function selection(){
      const chosen=[...taken.values()];
      const current=new Map(list.map(j=>[jobKey(j),j]));
      $('#bChosen').innerHTML=chosen.map((j,i)=>{
        const found=current.get(jobKey(j));
        const title=ready&&!found?'原记录未匹配，请核对':(found?folders.taskName(found):'')||j.name||'已恢复前序';
        return `<div>${tag(j.user)}<span>${esc(title)} · <code>${esc(j.id)}</code></span>
          ${restore?.schedule?'':`<button class="icon" data-unpick="${i}" aria-label="移除前序 ${esc(j.id)}">${icon('X')}</button>`}</div>`;
      }).join('');
      for(const b of root.querySelectorAll('[data-unpick]'))b.onclick=()=>{
        taken.delete(jobKey(chosen[Number(b.dataset.unpick)]));selection();filter();
      };
      redraw();
    }
    function filter(){
      if(!ready)return;
      const q=search.value.toLowerCase().trim().split(/\s+/);
      const choices=list.filter(j=>(j.user===user.value||cross.checked)&&q.every(w=>[j.user,j.name,folders.taskName(j),j.id,j.project].join(' ').toLowerCase().includes(w)));
      rows.innerHTML=choices.map((j,i)=>`<label class="bf-pre">
        <input type="checkbox" data-pre="${i}" data-other="${j.user===user.value?0:1}" ${taken.has(jobKey(j))?'checked':''}>
        <span>${esc(folders.taskName(j))} <code>${esc(j.id)}</code><small>${esc(j.user)} · ${esc(j.project||'未指定项目')} · ${esc(fmtDate(j.seen))}</small></span>
        <small>${j.active?'仍在队列':j.flag==='normal'?'正常结束':j.flag==='error'?'异常终止':'离队待核实'}</small>
      </label>`).join('')||hint('没有匹配的作业。请调整筛选或刷新记录。');
      rows.scrollTop=0;
      rows.onchange=e=>{
        const j=choices[Number(e.target.dataset.pre)];
        if(!j)return;
        if(e.target.checked)taken.set(jobKey(j),j);
        else taken.delete(jobKey(j));
        selection();restrictions();
      };
      restrictions();
    }
    function restrictions(){
      const hasOther=foreign().length>0;
      // Keep chosen records removable even at the selection limit.
      for(const item of rows.querySelectorAll('[data-pre]')){
        item.disabled=!item.checked&&(taken.size>=10||hasOther&&item.dataset.other==='1');
      }
      $('#bPreStatus').textContent='沿用本机最新记录。最多选 10 项'+(queueUsers().length>1?'，其中另一账号最多 1 项。':'。');
    }

    preButton.onclick=async()=>{
      const serial=epoch;
      preButton.disabled=true;
      $('#bPreStatus').textContent='正在读取本机作业记录…';
      try{
        const d=await api('archive');
        if(!live(serial))return;
        list=d.rows.filter(j=>hasQueue(j.user)&&j.id&&(demo||j.runKey)).map(j=>({...j,runKey:j.runKey||''})).sort((a,b)=>
          Number(b.active)-Number(a.active)||Number(b.user===user.value)-Number(a.user===user.value)||b.seen-a.seen);
        ready=true;pane.hidden=false;
        preButton.textContent='刷新作业列表';
        filter();selection();
      }catch(e){
        if(live(serial))$('#bPreStatus').textContent=e.message;
      }finally{if(live(serial))preButton.disabled=false}
    };
    policyButton.onclick=async()=>{
      const serial=epoch;
      policyButton.disabled=true;
      $('#bPolicy').textContent='正在读取队列策略…';
      try{
        const d=await api('queuePolicy',{user:user.value});
        if(live(serial)){
          $('#bPolicy').innerHTML=policy(d);
          policyButton.textContent='刷新策略';
        }
      }catch(e){
        if(live(serial))$('#bPolicy').textContent=e.message;
      }finally{if(live(serial))policyButton.disabled=false}
    };
    function accountChanged(){
      epoch++;
      preButton.disabled=false;preButton.textContent='选择前序作业';
      policyButton.disabled=false;policyButton.textContent='读取策略';
      $('#bPolicyUser').textContent=user.value;$('#bPolicy').replaceChildren();
      ready=false;list=[];rows.replaceChildren();pane.hidden=true;
      search.value='';cross.checked=!!foreign().length;
      $('#bPreStatus').textContent=restore?.schedule?'恢复时沿用原批次的在队上限、每轮投递数和前序条件。':
        taken.size?'保留了原前序作业，请重新核对目标账号和放行条件。':'';
      selection();
    }
    function reject(text,field){
      problem.textContent=text;problem.hidden=false;root.open=true;
      field?.focus({preventScroll:true});
      problem.scrollIntoView({block:'nearest'});
      return null;
    }
    function settings(){
      if(invalid)return reject('无法恢复原调度或多步设置，请核对批次记录。');
      problem.hidden=true;
      const extra={};
      if(schedule.checked){
        if(preButton.disabled)return reject('正在更新前序记录，请稍候再预览。');
        if(ready&&[...taken.keys()].some(k=>!list.some(j=>jobKey(j)===k)))
          return reject('有前序作业未能匹配原始运行记录，请核对并移除失效前序。');
        const n=/^(?:[1-9]|[1-4][0-9]|50)$/;
        if(!n.test(limit.value))return reject('在队上限应为 1 到 50 的整数。',limit);
        if(!n.test(burst.value)||Number(burst.value)>Number(limit.value))
          return reject('每轮投递数应为正整数，且不超过本批在队上限。',burst);
        if(foreign().length>1)return reject('跨账号前序最多一项，请移除多余的作业。');
        if(foreign().length&&condition.value!=='normal')return reject('跨账号前序须正常结束。');
        const predecessors=[...taken.values()].map(({user,id,runKey})=>({user,id,runKey}));
        extra.schedule=typeof restore?.schedule==='string'?restore.schedule:
          JSON.stringify({limit:Number(limit.value),burst:Number(burst.value),condition:condition.value,predecessors});
      }
      if(pipeline.checked){
        const freq=$('#bFreq').value.trim(),sp=end.value==='sp'?$('#bSP').value.trim():'';
        if(!freq||freq.includes('#'))return reject('请输入频率计算所需的方法/基组及其他选项，不含 #。',$('#bFreq'));
        if(end.value==='sp'&&(!sp||sp.includes('#')))return reject('请输入单点能计算所需的方法/基组及其他选项，不含 #。',$('#bSP'));
        extra.pipeline=typeof restore?.pipeline==='string'?restore.pipeline:
          JSON.stringify({target:$('#bTarget').value,end:end.value,freq,sp});
      }
      return extra;
    }
    search.oninput=filter;cross.onchange=filter;
    for(const f of [schedule,pipeline,end])f.onchange=redraw;
    limit.oninput=redraw;
    root.addEventListener('input',()=>{if(!invalid)problem.hidden=true});
    try{
      if(restore?.schedule){
        const s=parse(restore.schedule);
        for(const j of s.predecessors)taken.set(jobKey(j),j);
        schedule.checked=true;limit.value=s.limit;burst.value=s.burst;
        condition.value=s.condition;root.open=true;
        schedule.disabled=limit.disabled=burst.disabled=true;preButton.hidden=true;
      }
      if(restore?.pipeline){
        const p=parse(restore.pipeline);
        pipeline.checked=true;$('#bTarget').value=p.target;end.value=p.end;
        $('#bFreq').value=p.freq;$('#bSP').value=p.sp||'';root.open=true;
        pipeline.disabled=end.disabled=$('#bTarget').disabled=$('#bFreq').disabled=$('#bSP').disabled=true;
      }
    }catch{
      invalid=true;
      reject('无法恢复原调度或多步设置，请核对批次记录。');
    }
    accountChanged();
    return {settings,accountChanged};
  }

  function summary(plan,plans){
    const s=parse(plan.schedule),p=parse(plan.pipeline);
    if(!s&&!p)return '';
    let html='';
    if(s){
      const other=s.predecessors.some(j=>j.user!==plan.user);
      const deps=s.predecessors.map(j=>`<span>${tag(j.user)} <code>${esc(j.id)}</code></span>`).join('、');
      const names=other?plans.map(item=>esc(item.plan.file)).join('、'):'';
      html+=`<div class="bf-panel"><b>自动投递 · ${esc(plan.user)} · 共 ${plans.length} 份</b>
        <div>本批最多 ${esc(s.limit)} 项在队，每轮最多投递 ${esc(s.burst)} 项。</div>
        ${deps?`<div>前序 ${deps} · ${conditionText(s.condition)}</div>`:''}
        ${other?`<div class="warn">${handoff}<br>目标　${esc(plan.user)} · <code>${esc(plan.parent)}</code>
          <div class="bf-files">输入　${names}</div></div>`:''}
        ${hint(rule)}</div>`;
    }
    if(p)html+=`<div class="bf-panel"><b>多步计算 · ${targetText(p.target)}</b>${path(p.end)}
      ${hint('各步共用 '+esc(plan.hours)+' 小时总时限。优化须收敛，频率表须完整且虚频数与目标一致。失败时停止后续计算。'+(p.target==='ts'?'请另核对振动方向与 IRC 端点。':'')+records)}</div>`;
    return `<div id="bFlowPreview" class="bf-flow">${html}</div>`;
  }
  function inspect(plan){
    const wrap=$('#bStageWrap'),stages=plan.stages;
    wrap.innerHTML=`<label>查看各步输入<select class="field" id="bStage">${stages.map((s,i)=>
      `<option value="${i}">${i+1} · ${esc(s.label)} · ${esc(s.input)}</option>`).join('')}</select></label>
      <div class="b-hint" id="bStageInfo" aria-live="polite"></div>`;
    const select=$('#bStage');
    select.onchange=()=>{
      const i=Number(select.value),stage=stages[i];
      $('#bStageInfo').textContent=(i?'读取 '+stages[i-1].chk:'从首步输入读取结构')+
        ' → '+stage.input+' → '+stage.log+'、'+stage.chk;
      $('#bInputTitle').textContent=stage.input;
      $('#bInput').textContent=stage.content;
      $('#bInput').scrollTop=0;
    };
    select.onchange();
  }
  window.batchFlow={form,setup,summary,inspect};
})();

