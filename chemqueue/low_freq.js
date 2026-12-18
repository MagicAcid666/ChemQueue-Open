// Original temperature only. Keep assumptions and degeneracies in the saved plan.
(()=>{
 'use strict';
 const num=(n,p=2)=>Number.isFinite(n)?n.toFixed(p):'—';
 const pct=x=>x<.00005?'<0.01%':x>.99995?'>99.99%':num(x*100)+'%';
 const standard=q=>q.standard==='M'?'1 mol/L':'1 atm · '+num(q.concentration,5)+' mol/L';
 const constants=q=>`Truhlar · ${esc(q.cutoff)} cm⁻¹ · 缩放 ${esc(q.scale)}`;
 function configure(plan,example,apply){
  const cfg=plan.qh||{},c=cfg.competition||{},paths=plan.channels;
  const compare=paths.length>=2;
  const field=(id,val,title)=>`<label>${title}<input id="${id}" class="field" inputmode="decimal" maxlength="15" value="${esc(val)}"></label>`;
  show(promptBox,'低频校正与竞争通道',`<div id="qhForm">
   <div class="qh-intro"><b>Truhlar 准谐熵校正</b><p>使用原温度下的 Gaussian 谐振频率。低于阈值的正频率在计算熵时按阈值处理，虚频不参与。启用后暂停定 H、S 温度扫描。</p></div>
   <div class="qh-fields">${field('qhCut',cfg.cutoff??100,'低频阈值 / cm⁻¹')}${field('qhScale',cfg.scale??1,'频率缩放因子')}</div>
   <p class="en-note">按原频率判断阈值，再缩放。缩放作用于零点能、振动热焓和熵。无单独依据时保留 1.0。标准态沿用能垒图设置。</p>
   <div class="qh-label">首步竞争 <small>${paths.length} 条通道</small></div>
   ${compare?`<p class="en-note">各通道从相同反应物到首个过渡态。填写构象简并度以外的等价路径数，已计入的对称性不要重复计算。无额外简并填 1，不确定时留空。</p>
    <div class="qh-deg">${paths.map((p,i)=>`<label><span>${i+1}　${esc(p.name)}<small>${esc(p.steps[0].name)} → ${esc(p.steps[1]?.name||'缺过渡态')}</small></span>
     <input class="field" data-qdeg="${i}" inputmode="numeric" aria-label="通道 ${i+1} 路径简并度" maxlength="6" placeholder="简并度" value="${esc(c.degeneracies?.[i]??(example&&!cfg.competition?'1':''))}"></label>`).join('')}</div>
    <label class="qh-check"><input type="checkbox" id="qhAck" ${c.confirmed?'checked':''}>
     <span>我已核实构象和路径简并度，确认各通道由相同起点平行竞争，首步决定分支，指前因子和传输系数相同。</span></label>
    <p class="en-note">未确认时只校正自由能。比例用于比较首步动力学分支，不能直接推断实验产率。</p>`:
    '<p class="en-note">再添加一条通道即可比较首步选择性。可先复制原通道，再为首个过渡态指定另一份日志。</p>'}
   <div id="qhError" class="en-bad" role="alert"></div></div>`,cancel+'<button class="btn primary" id="qhApply">应用校正</button>','qh-window');
  const err=t=>{$('#qhError').textContent=t};
  $('#qhForm').oninput=()=>err('');
  $('#qhApply').onclick=()=>{
   const numeric=id=>{const s=$(id).value.trim();return /^(?:\d+\.?\d*|\.\d+)$/.test(s)?Number(s):NaN};
   const cutoff=numeric('#qhCut'),scale=numeric('#qhScale');
   if(!(cutoff>=1&&cutoff<=500))return err('请输入 1 至 500 cm⁻¹ 的阈值。');
   if(!(scale>=.5&&scale<=1.5))return err('请输入 0.5 至 1.5 的缩放因子。');
   const confirmed=!!$('#qhAck')?.checked;
   const degrees=paths.map((_,i)=>{
    const s=$('[data-qdeg="'+i+'"]')?.value.trim()||'';
    return s===''?null:/^\d+$/.test(s)?Number(s):NaN;
   });
   if(degrees.some(d=>d!==null&&!(d>=1&&d<=100000)))return err('路径简并度请填写 1 至 100000 的整数，或留空。');
   if(confirmed&&degrees.includes(null))return err('请补全每条路径的简并度，或取消勾选后仅做低频校正。');
   promptBox.close();
   apply({method:'Truhlar',cutoff,scale,competition:{confirmed,degeneracies:degrees}});
  };
 }
 function source(info){
  if(!info)return '';
  if(info.issue)return `<p class="en-bad">低频校正 · ${esc(info.issue)}</p>`;
  return `<div class="qh-intro"><b>低频校正 · ${esc(info.temperature)} K · ${standard(info)}</b>
    <p>G / Eh　${num(info.before,9)} → ${num(info.after,9)}</p>
    <p>缩放贡献 ${num(info.scaleDelta,9)} Eh　低频熵贡献 ${num(info.entropyDelta,9)} Eh</p>
    <p>${info.positive} 个正频率中有 ${info.low.length} 个低于阈值${info.low.length?'　'+esc(info.low.join('，'))+' cm⁻¹':''}</p></div>`;
 }

 function render(result,sources){
  const q=result.qh;
  if(!q)return '';
  const a=q.competition,entries=Object.entries(q.sources),n=result.unit==='Eh'?6:2;
  const ok=entries.filter(([,v])=>!v.issue);
  const conditions=[...new Set(ok.map(([,v])=>v.temperature+' K · '+standard(v)))];
  const stat=ok.reduce((acc,[,v])=>acc+v.low.length,0);
  const range=conditions.length===1?conditions[0]:conditions.length?'多组温度或标准态':'待核实原温度与标准态';
  const rows=a.rows.map((r,i)=>`<div class="qh-branch" data-qrow="${i}">
   <div class="qh-name"><b>${esc(r.name)}</b><small>${esc(r.ts)} · 路径简并度 ${r.deg}</small></div>
   <div class="qh-val"><small>ΔG‡</small>${num(r.before,n)} → <b>${num(r.after,n)}</b></div>
   <div class="qh-val"><small>ΔΔG‡</small>${num(r.deltaBefore,n)} → <b>${num(r.deltaAfter,n)}</b></div>
   <div class="qh-share"><span>${esc(pct(r.shareBefore))} → <b>${esc(pct(r.shareAfter))}</b></span>
   <div class="qh-track"><i style="width:${100*r.shareAfter}%"></i></div></div></div>`).join('');
  const values=entries.map(([k,v])=>`<tr><td><button class="link" data-qsource="${esc(k)}">${esc(sources[k].name)}</button></td>
   ${v.issue?`<td colspan="5" class="en-bad">${esc(v.issue)}</td>`:`<td>${v.low.length} / ${v.positive}</td>
   <td>${num(v.before,8)}</td><td>${num(v.after,8)}</td><td>${num(v.scaleDelta,8)}</td><td>${num(v.entropyDelta,8)}</td>`}</tr>`).join('');
  return `<section class="qh-card">
   <div class="qh-line"><b>${constants(q.config)}</b><span>${esc(range)}</span></div>
   <div class="qh-line"><strong>首步竞争</strong>${rows?`<small>${num(a.temperature)} K · ${esc(result.unit)} · 校正前 → 校正后</small>`:''}</div>
   ${rows||`<p class="en-note" id="qhBlocked">${esc(a.issue)} 请在「校正设置」中核对。</p>`}
   ${rows?'<p class="en-note">ΔΔG‡ 分别相对校正前、后的最低势垒。按相同指前因子和传输系数估算首步分支，后续步骤未计入，不能据此预测实验产率。</p>':''}
   <details id="qhEvidence" ${ok.length<entries.length?'open':''}><summary>校正明细　${ok.length} / ${entries.length} 份来源可用 · ${stat} 个低频</summary>
    ${values?`<div class="en-scroll"><table><thead><tr><th>构象</th><th>低频 / 正频</th><th>原 G</th><th>校正 G</th><th>缩放贡献</th><th>低频熵贡献</th></tr></thead><tbody>${values}</tbody></table></div>
    <p class="en-note">表内能量均为 Eh。两列 G 采用相同标准态，尚未做构象加权。点击名称可核对低频和来源。</p>`:'<p class="en-note">请先选择计算来源。</p>'}
   </details></section>`;
 }
 window.energyQH={configure,source,render};
})();

