// Gaussian optimization playback. Only the selected and reference frames cross the local API.
(()=>{
 'use strict';
 const kcal=627.509474063;
 const fmt=(v,d=4)=>Number.isFinite(v)?v.toFixed(d):'—';
 const delta=(a,b)=>Number.isFinite(a)&&Number.isFinite(b)?a-b:null;
 const title=['最大力','均方根力','最大位移','均方根位移'];
 const convUnits=['Eh/a₀','Eh/a₀','a₀','a₀'];
 const statuses={open:'未确认收敛',completed:'优化完成',stopped:'优化停止',step:'优化中间步'};
 const palette=['#0b9788','#687cdf','#de9241','#bc709f'];
 const btn=(id,s,css='btn small')=>`<button type="button" id="trj${id}" class="${css}">${s}</button>`;
 const opt=(v,s)=>`<option value="${v}">${esc(s)}</option>`;
 const release=token=>token&&api('trajDrop',{token}).catch(()=>{});
 async function upload(file,live,info){
  if(!file.size||file.size>48*1024*1024)throw Error('请选非空的 Gaussian 日志，单个文件不超过 48 MiB。');
  let token='';
  try{
   for(let i=0;i<file.size;i+=1048576){
    if(!live())throw Error('已取消载入。');
    info.textContent=`正在读取日志 · ${Math.round(i*100/file.size)}%`;
    const chunk=await new Promise((ok,no)=>{
     const f=new FileReader();f.onload=()=>ok(f.result.split(',')[1]);f.onerror=()=>no(Error('文件读取失败。'));
     f.readAsDataURL(file.slice(i,i+1048576));
    });
    const r=await api('trajUpload',{name:file.name,token,chunk,size:String(file.size),offset:String(i)});
    if(r.data)return r.data;
    token=r.token;
   }
   throw Error('日志未完整载入。');
  }catch(e){if(token)await api('trajUpload',{token,abort:'1'}).catch(()=>{});throw e}
 }
 function measure(atoms,ids){
  if(ids.length<2||ids.some(i=>!atoms[i-1]))return null;
  const [a,b,c,d]=ids.map(i=>atoms[i-1].slice(1));
  const sub=(x,y)=>x.map((v,k)=>v-y[k]);
  const dot=(x,y)=>x.reduce((n,v,k)=>n+v*y[k],0);
  const norm=x=>Math.hypot(...x);
  const scale=(x,n)=>x.map(v=>v*n);
  let v=sub(a,b);
  if(!c)return norm(v);
  const line=sub(c,b);
  if(Math.min(norm(line),norm(v))<1e-9)return null;
  const axis=scale(line,1/norm(line));
  if(!d)return Math.acos(Math.min(1,Math.max(-1,dot(axis,v)/norm(v))))*180/Math.PI;
  const reject=x=>sub(x,scale(axis,dot(x,axis)));
  v=reject(v);
  const w=reject(sub(d,c));
  if(Math.min(norm(w),norm(v))<1e-9)return null;
  const [x,y,z]=axis,[p,q,r]=v;
  return Math.atan2(dot([y*r-z*q,z*p-x*r,x*q-y*p],w),dot(v,w))*180/Math.PI;
 }

 // X uses the literal optimizer step. Neither absent steps nor invalid values are joined.
 function chart(c,rows,active,base,metric){
  const w=c.clientWidth,h=c.clientHeight;
  if(!w||!h||!rows.length)return null;
  const ratio=Math.min(2,window.devicePixelRatio||1);
  c.width=Math.round(w*ratio);c.height=Math.round(h*ratio);
  const g=c.getContext('2d'),vars=getComputedStyle(c);
  g.scale(ratio,ratio);g.font='11px "Segoe UI",sans-serif';
  const text=vars.getPropertyValue('--sub'),grid=vars.getPropertyValue('--rule');
  const min=rows.reduce((v,s)=>s.energy==null?v:Math.min(s.energy,v),Infinity);
  const mode=+metric;
  const val=s=>{
   if(mode<0)return s.energy==null?null:(s.energy-min)*kcal;
   const conv=s.conv[mode];return conv?.value??null;
  };
  const threshold=s=>s.conv[mode]?.threshold;
  let lo=Infinity,hi=-Infinity;
  for(const s of rows)for(const v of [val(s),threshold(s)])if(Number.isFinite(v)){lo=Math.min(lo,v);hi=Math.max(hi,v)}
  if(!Number.isFinite(lo)){lo=0;hi=1}
  if(lo===hi){lo-=.005;hi+=.005}
  const first=rows[0].step,last=rows[rows.length-1].step,left=57,right=w-18,top=17,bottom=h-26;
  const x=v=>first===last?(left+right)/2:left+(right-left)*(v-first)/(last-first);
  const y=v=>bottom-(bottom-top)*(v-lo)/(hi-lo);
  function line(x1,y1,x2,y2,color=grid){
   g.strokeStyle=color;g.beginPath();g.moveTo(x1,y1);g.lineTo(x2,y2);g.stroke()
  }
  g.textAlign='right';g.fillStyle=text;
  for(let i=0;i<=4;i++){
   const v=lo+(hi-lo)*i/4,t=y(v);
   line(left,t,right,t);
   const a=Math.abs(v),label=a>9999||a>0&&a<.0001?v.toExponential(1):String(Number(v.toFixed(hi-lo<.1?5:hi-lo<2?3:2)));
   g.fillText(label,left-6,t+4,left-9);
  }
  g.textAlign='center';
  const perLabel=14+String(last).length*8;
  const count=Math.max(1,Math.min(15,Math.floor((right-left)/perLabel),last-first));
  for(const v of new Set(Array.from({length:count+1},(_,i)=>Math.round(first+(last-first)*i/count))))
   g.fillText(v,x(v),h-6);
  const activeRow=rows.find(r=>r.index===active),ref=rows.find(r=>r.index===base);
  g.setLineDash([4,3]);if(ref)line(x(ref.step),top-6,x(ref.step),bottom+3,'#8394b2');
  if(mode>=0){
   let prev;
   for(const s of rows){
    if(prev&&s.step===prev.step+1&&Number.isFinite(threshold(prev))&&Number.isFinite(threshold(s)))
     line(x(prev.step),y(threshold(prev)),x(s.step),y(threshold(s)),'#df9337');
    prev=s;
   }
  }
  g.setLineDash([]);
  g.lineWidth=1.7;const color=mode<0?palette[0]:palette[1];let prev;
  for(const s of rows){
   if(!Number.isFinite(val(s))){prev=null;continue}
   const a=x(s.step),b=y(val(s));
   if(prev&&s.step===prev.step+1)line(x(prev.step),y(val(prev)),a,b,color);
   if(rows.length<=150||s.index===active||s.index===base||!s.atoms){
    g.fillStyle=s.atoms?color:'#ce7a29';
    g.beginPath();g.arc(a,b,s.index===active?5:3,0,Math.PI*2);g.fill();
   }
   prev=s;
  }
  if(activeRow){
   const a=x(activeRow.step),v=val(activeRow);
   line(a,top-6,a,bottom+4,color);
   if(Number.isFinite(v)){
    g.strokeStyle=color;g.beginPath();g.arc(a,y(v),8,0,Math.PI*2);g.stroke();
   }
  }
  return clientX=>{
   const x0=clientX-c.getBoundingClientRect().left;
   const target=first===last?first:Math.max(first,Math.min(last,Math.round(first+(x0-left)/(right-left)*(last-first))));
   return rows.find(r=>r.step===target);
  };
 }
 function table(current,base){
  return `<div class="trj-table"><table><thead><tr><th>收敛项</th><th>参照</th><th>当前</th><th>阈值</th><th>判定</th></tr></thead>
   <tbody>${title.map((label,i)=>{
    const c=current.conv[i],ok=c&&Number.isFinite(c.value)&&Number.isFinite(c.threshold);
    return `<tr><td>${label}</td><td>${fmt(base.conv[i]?.value,6)}</td><td>${fmt(c?.value,6)}</td><td>${fmt(c?.threshold,6)}</td>
      <td class="${ok?c.ok?'trj-pass':'trj-fail':''}">${ok?c.ok?'达标':'未达':'—'}</td></tr>`;
   }).join('')}</tbody></table></div>`;
 }
 window.openTrajectory=function(origin=null){
  const remote=origin?.path&&origin?.user&&!demo,box=origin?promptBox:modal;
  show(box,'优化轨迹回放',`<div id="trjRoot">
   <div class="trj-top">
    <div id="trjSource">Gaussian · Opt</div><span class="trj-gap"></span>
    ${remote?btn('Remote','读取服务器日志','btn small primary'):''}
    ${btn('Local',icon('FolderOpen')+'本地日志',remote?'btn small':'btn small primary')}
    ${btn('Example','教学示例')}
    <input type="file" hidden id="trjFiles" accept=".log,.out,.gout">
   </div>
   <div id="trjInfo" role="status"></div>
   <div id="trjBody"><div class="trj-empty">${icon('ChartSpline')}
    <h3>顺着能量变化，查看每一步结构</h3>
    <p>读取一份 Gaussian Opt 日志，拖动滑块或点击曲线。可固定参照、测量键长和二面角，导出当前步的 XYZ。</p>
    <p>单个文件最多 48 MiB。按实际优化步号配对，缺少依据的帧留空。</p>
    ${remote?`<p>已选远程日志 · ${esc(origin.path.split('/').pop())}</p>
      ${origin.job?'<p>作业入口需核对已结束的日志。还在计算时，可从远程文件中分析一份读取期间保持不变的日志。</p>':''}`:''}
    ${btn('Try','试一试 · 过氧化氢优化','btn')}</div>
   </div></div>`,
   `<span id="trjFooter" class="trj-gap">仅在内存中读取</span><button class="btn" data-close>返回</button>
    <button class="btn" id="trjExport" disabled>${icon('Download')}导出 XYZ</button>
    <button class="btn primary" id="trjES" disabled>ES 打开当前帧</button>`,'trj-window');
  const get=id=>box.querySelector('#trj'+id);
  const root=get('Root'),body=get('Body'),info=get('Info');
  const live=()=>root.isConnected&&box.open;
  let source=null,group=null,rows=[],picked=[],viewer=null,overlay=null,frame=null,pose=null;
  let loading=false,reading=false,timer=null,playing=false,active=0,reference=0,hit=null,sequence=0;
  const listen=(id,fn)=>{if(get(id))get(id).onclick=fn};
  const stop=()=>{
   clearTimeout(timer);playing=false;
   if(get('Play'))get('Play').textContent='播放';
  };
  const destroy=()=>{
   viewer?.stop();viewer=null;overlay?.destroy();overlay=null;
  };
  const observer=new ResizeObserver(()=>{if(live()){viewer?.draw();overlay?.draw();draw()}});
  box.addEventListener('close',()=>{stop();destroy();observer.disconnect();release(source?.token)},{once:true});
  const error=e=>{if(live()){info.className='trj-fail';info.textContent=e.message||String(e);info.scrollIntoView({block:'nearest'})}};
  function busy(yes){
   loading=yes;
   body.inert=yes;
   controls();
  }
  function controls(){
   for(const b of root.querySelectorAll('.trj-top button,#trjTry'))b.disabled=loading||reading;
   const valid=!!frame?.atoms.length&&!loading&&!reading;
   get('ES').disabled=get('Export').disabled=!valid||playing;
   if(!source||!group||!get('Pin'))return;
   get('Pin').disabled=!valid||reference===active;
   get('Prev').disabled=get('First').disabled=active<=group.begin;
   get('Next').disabled=get('Last').disabled=active>=group.end;
   get('Play').disabled=rows.length<2;
   get('Play').textContent=playing?'暂停':'播放';
   get('Overlay').disabled=!valid||!frame.fit;
  }
  async function open(load){
   if(!live()||loading||reading)return;
   stop();busy(true);info.className='';info.textContent='正在索引优化步与坐标偏移…';
   try{
    const next=await load();
    if(!live()){release(next?.token);return}
    const old=source;source=next;
    mount();
    await choose(0);
    if(old)release(old.token);
   }catch(e){error(e)}finally{if(live())busy(false)}
  }
  listen('Local',()=>get('Files').click());
  get('Files').onchange=e=>{
   const f=e.target.files[0];e.target.value='';
   if(f)open(()=>upload(f,live,info));
  };
  listen('Remote',()=>open(()=>api('trajRemote',{user:origin.user,path:origin.path,...(origin.job?{id:origin.job.id,runKey:origin.job.runKey||''}:{})})));
  listen('Example',()=>open(()=>api('trajExample')));
  listen('Try',()=>get('Example').click());

  function mount(){
   destroy();frame=null;pose=null;
   get('Source').innerHTML=`<b>${esc(source.name)}</b> <span>${bytes(source.size)} · ${source.segments.length} 段 · ${source.steps.length} 步</span>`;
   get('Source').title='SHA-256 · '+source.sha256;
   get('Footer').textContent=source.example?'教学示例 · 以下能量与几何均为模拟值':'导出原始坐标 · 不改变计算文件';
   info.className='';info.textContent='';
   body.innerHTML=`<div class="trj-nav">
    <select class="field" id="trjSegment" aria-label="选择优化段">${source.segments.map((s,i)=>opt(i,`第 ${i+1} 段 · ${statuses[s.status]}`)).join('')}</select>
    ${btn('First','首步')}${btn('Prev','上一步')}${btn('Play','播放','btn small primary')}${btn('Next','下一步')}${btn('Last','末步')}
    <input type="range" id="trjRange" aria-label="选择优化步" min="0" max="0" value="0">
    <b id="trjCount"></b><select id="trjSpeed" aria-label="回放速度" class="field"><option value="900">慢速</option><option value="450" selected>常速</option><option value="160">快速</option></select>
   </div>
   <div class="trj-core">
    <section class="trj-card">
     <div class="trj-line"><h3>优化进程</h3><span class="trj-gap"></span>
       <select class="field" id="trjMetric" aria-label="曲线指标"><option value="-1">相对 SCF 能量 · kcal/mol</option>${title.map((t,i)=>opt(i,t+' · '+convUnits[i])).join('')}</select>
     </div>
     <canvas id="trjPlot" tabindex="0" aria-label="优化曲线，左右方向键切换帧"></canvas>
     <div id="trjFootnote"></div>
     <div class="trj-line trj-headline"><h3>收敛检查</h3><span class="trj-gap"></span><span id="trjCycle"></span></div>
     <div id="trjConv"></div>
     <div class="trj-soft">力按 Eh/a₀、位移按 a₀。达标与否沿用 Gaussian 判定。</div>
    </section>
    <section class="trj-card">
     <div class="trj-line"><h3 id="trjFrameTitle">当前步</h3><span id="trjState"></span><span class="trj-gap"></span>
      <label><input type="checkbox" id="trjAlign" checked> 对齐参照</label></div>
     <div class="trj-view" id="trjView"></div>
     <div class="trj-line trj-modes"><b>几何测量</b>
      <select id="trjType" aria-label="测量类型" class="field"><option value="2">键长</option><option value="3">键角</option><option value="4">二面角</option></select>
      <span class="trj-gap"></span>${btn('Clear','清除','link')}</div>
     <div id="trjAtoms" class="trj-line"></div><div id="trjMeasure"></div>
     <div class="trj-soft">按顺序点击原子或选择编号。拖动旋转，滚轮缩放，连线按距离估算。</div>
    </section>
   </div>
   <div class="trj-line trj-compare"><h3 id="trjRef"></h3>${btn('Pin','当前步设为参照')}${btn('RefFirst','重设参照','link')}
    <span class="trj-gap"></span>${btn('Overlay','并排叠合')}</div>
   <div id="trjStats"></div><div id="trjOverlayView" hidden></div>
   <div id="trjWarn"></div>
   <details class="trj-method"><summary>配对方式和数据依据</summary>
     <p>按 Gaussian 的 Step number 标记索引，单个优化步内取最后一次 SCF Done 记录。图中相对能以本段最低 SCF 值为零点，仅用于观察收敛趋势。独立频率段不计入优化，缺项留空。跨越缺失步号时断线。</p>
     <p>结构按原子编号固定配对，通过平移和正旋转拟合全部原子，不置换原子或镜像。全原子 RMSD 和最大位移的单位为 Å，与优化器输出的位移收敛项口径不同。导出 XYZ 与发送到 ES 均保留文件中的原顺序和原坐标。</p>
     <p>原始文件 SHA-256　<code>${esc(source.sha256)}</code></p>
   </details>`;
   observer.observe(body);
   get('Segment').onchange=e=>choose(+e.target.value);
   get('Range').oninput=e=>select(+e.target.value);
   get('Metric').onchange=draw;
   get('Align').onchange=scene;
   get('Type').onchange=()=>{picked=[];measurement(true)};
   listen('Clear',()=>{picked=[];measurement(true)});
   listen('First',()=>select(group.begin));listen('Last',()=>select(group.end));
   listen('Prev',()=>select(active-1));listen('Next',()=>select(active+1));
   listen('Play',()=>{
    if(playing){stop();controls();return}
    playing=true;controls();select(active>=group.end?group.begin:active+1,true);
   });
   listen('Pin',()=>{reference=active;select(active)});
   listen('RefFirst',()=>{reference=rows.find(r=>r.atoms)?.index??group.begin;select(active)});
   listen('Overlay',()=>{
    const view=get('OverlayView');view.hidden=!view.hidden;
    get('Overlay').textContent=view.hidden?'并排叠合':'收起叠合';
    if(!view.hidden){stop();controls();compare();view.scrollIntoView({block:'nearest'})}
    else{overlay?.destroy();overlay=null}
   });
   const plot=get('Plot');
   plot.onclick=e=>{const s=hit?.(e.clientX);if(s)select(s.index)};
   plot.onkeydown=e=>{
    if(e.key==='ArrowRight'||e.key==='ArrowLeft'){e.preventDefault();select(active+(e.key==='ArrowRight'?1:-1))}
   };
   plot.onmousemove=e=>{
    const s=hit?.(e.clientX);
    plot.title=s?`第 ${s.step} 步 · ${fmt(s.energy,9)} Eh · ${s.atoms?s.atoms+' 个原子':'坐标缺失'}`:'无此步号';
   };
  }
  function choose(i){
   group=source.segments[i];rows=source.steps.slice(group.begin,group.end+1);
   reference=rows.find(s=>s.atoms)?.index??group.begin;
   pose=source.example?{yaw:.46,pitch:.88,zoom:1.1}:null;picked=[];destroy();
   get('Range').min=group.begin;get('Range').max=group.end;
   get('Type').value=source.example?'4':'2';
   if(source.example)picked=[3,1,2,4];
   return select(group.begin);
  }
  function draw(){
   if(!source||!group||!get('Plot'))return;
   const metric=get('Metric').value;
   hit=chart(get('Plot'),rows,active,reference,metric);
   get('Footnote').textContent='点击曲线切换步号 · 灰色虚线为参照 · '+(metric==='-1'?'以本段最低 SCF 能量为零点':'橙色虚线为收敛阈值');
  }
  async function select(index,auto=false){
   if(!auto)stop();
   active=Math.min(group.end,Math.max(group.begin,index));
   sequence++;
   get('Range').value=active;
   get('Count').textContent=`第 ${source.steps[active].step} 步 / ${rows[rows.length-1].step}`;
   draw();
   if(reading)return;
   reading=true;controls();
   try{
    while(live()){
     const seq=sequence;
     const data=await api('trajFrame',{token:source.token,index:String(active),reference:String(reference)});
     if(!live())return;
     if(seq!==sequence)continue;
     frame=data;info.textContent='';info.className='';
     render();break;
    }
    if(live()&&playing){
     if(active>=group.end)stop();
     else timer=setTimeout(()=>{if(live()&&playing)select(active+1,true)},Number(get('Speed').value));
    }
   }catch(e){
    if(live()){
     stop();frame=null;destroy();get('View').textContent='无法读取该帧。';
     for(const k of ['Measure','Atoms','Stats','Warn','OverlayView','Cycle','Conv','FrameTitle','State','Ref'])get(k).textContent='';
     error(e);
    }
   }finally{reading=false;if(live())controls()}
  }
  function render(){
   const s=source.steps[active],ref=source.steps[reference],fit=frame.fit;
   get('Cycle').textContent=`SCF 记录 ${s.scfCount} 条 · 末次 ${s.cycles??'—'} 轮迭代`;
   get('Conv').innerHTML=table(s,ref);
   get('FrameTitle').textContent='第 '+s.step+' 步';
   get('State').textContent=statuses[s.status];
   get('Ref').textContent=`参照 ${ref.step} → 当前 ${s.step}`;
   const difference=delta(s.energy,ref.energy);
   const fields=[['参照 SCF / Eh',fmt(ref.energy,9)],['当前 SCF / Eh',fmt(s.energy,9)],
     ['ΔE / kcal/mol',fmt(difference==null?null:kcal*difference)],
     ['全原子 RMSD / Å',fmt(fit?.rmsd)],
     ['最大位移 / Å',fit?fmt(fit.maximum)+' · '+frame.atoms[fit.peak-1][0]+fit.peak:'—']];
   get('Stats').innerHTML=fields.map(([t,v])=>`<div><small>${t}</small><b>${esc(v)}</b></div>`).join('');
   const warnings=[...source.warnings];
   if(!group.explicit)warnings.push('缺少明确的 Opt 路线，按日志中的优化步号展示，请核对计算类型。');
   if(group.gap)warnings.push('本段步号不连续，未对缺失区间插值。');
   if(group.status==='open')warnings.push('本段未见优化完成标记，请核对日志是否完整。');
   if(group.status==='stopped')warnings.push('本段优化已停止，请查看末步收敛条件。');
   if(!fit&&frame.atoms.length)warnings.push('不能与参照帧配准，已保留原始坐标。');
   get('Warn').textContent=[...s.notes,...warnings].join(' ');
   get('Align').disabled=!fit;
   scene();compare();
  }
  function compare(){
   overlay?.destroy();overlay=null;
   const view=get('OverlayView');view.textContent='';
   if(view.hidden||!frame?.fit)return;
   const order=frame.atoms.map((_,i)=>i+1);
   overlay=window.conformView(view,frame.baseline,{order,aligned:frame.fit.aligned},
     [`参照步 ${source.steps[reference].step}`,`当前步 ${source.steps[active].step}`]);
   overlay.highlight(picked);
  }
  function scene(){
   const view=get('View');
   pose=viewer?.snapshot()||pose;viewer?.stop();viewer=null;view.textContent='';
   if(!frame?.atoms.length){
    view.innerHTML='<p class="trj-soft">此步没有完整坐标</p>';
    get('Atoms').textContent='';get('Measure').textContent='几何测量不可用。';
    return;
   }
   const display=get('Align').checked&&frame.fit?frame.fit.aligned:frame.atoms;
   view.innerHTML=`<canvas tabindex="0" data-geometry aria-label="三维结构。拖动或用方向键旋转，点击选中原子。"></canvas>
     <div class="cq-cam"><button data-zoom="reset" class="link">重置</button></div>
     <span>${display===frame.atoms?'原始坐标':'对齐参照'} · ${display.length} 原子</span>
     <button hidden data-xyz></button>`;
   viewer=window.chemMolecule(view,{coordinates:display,modes:[],pick:i=>{
    if(reading||loading)return;
    const at=picked.indexOf(i);if(at!==-1)picked.splice(at,1);
    else{if(picked.length>=+get('Type').value)picked=[];picked.push(i)}
    measurement(true);
   },overlay:({g,pts})=>{
    g.save();g.strokeStyle='#047c75';g.lineWidth=1.8;g.fillStyle='#087971';g.textAlign='center';g.textBaseline='middle';
    g.font='bold 12px "Segoe UI",sans-serif';
    g.beginPath();
    for(const i of picked){const a=pts[i-1];if(a)g.lineTo(a.x,a.y)}
    g.stroke();
    for(const i of picked){
     const a=pts[i-1];if(!a)continue;
     g.beginPath();g.arc(a.x,a.y,Math.max(7,a.r+3),0,Math.PI*2);g.stroke();
     const txt=a.s+i,x=a.x,y=a.y-Math.max(9,a.r+3)-11;
     g.lineWidth=3;g.strokeStyle='#fff';g.strokeText(txt,x,y);g.fillText(txt,x,y);
     g.lineWidth=1.8;g.strokeStyle='#047c75';
    }
    g.restore();
   }},pose);
   measurement(true);
  }

  function measurement(rebuild){
   if(!frame?.atoms.length)return;
   const count=+get('Type').value;
   picked=picked.slice(0,count).filter(i=>i<=frame.atoms.length);
   if(rebuild){
    const html=frame.atoms.map(([el],i)=>opt(i+1,el+(i+1))).join('');
    const group=get('Atoms');
    group.innerHTML=Array.from({length:count},(_,i)=>`<select aria-label="测量原子 ${i+1}" class="field" data-trj-atom="${i}"><option value="">原子 ${i+1}</option>${html}</select>`).join('');
    for(const b of group.querySelectorAll('select')){
     const i=+b.dataset.trjAtom;b.value=picked[i]??'';
     b.onchange=()=>{
      const n=+b.value;
      if(n&&picked.includes(n)){
       const j=picked.indexOf(n);picked[j]=picked[i];picked[i]=n;
      }else picked[i]=n||null;
      picked=picked.filter(Boolean);
      measurement(true);
     };
    }
   }
   const units=count===2?'Å':'°', a=measure(frame.baseline,picked), b=measure(frame.atoms,picked);
   let diff=delta(b,a);
   if(diff!=null&&count===4)diff=(diff+540)%360-180;
   const precision=count===2?4:2;
   get('Measure').innerHTML=picked.length===count?`<b>当前 ${fmt(b,precision)} ${units}</b>　参照 ${fmt(a,precision)} ${units}　变化 ${fmt(diff,precision)} ${units}`:
    `请按顺序选择 ${count} 个原子，已选 ${picked.length} 个。`;
   if(picked.length&&frame.fit)get('Measure').innerHTML+=`<small>位移 Å · ${picked.map(i=>frame.atoms[i-1][0]+i+' '+fmt(frame.fit.distance[i-1])).join('　')}</small>`;
   viewer?.draw();overlay?.highlight(picked);
  }
  const filename=()=>`ChemQueue-${source.example?'demo-':''}opt-${group.segment}-step-${source.steps[active].step}.xyz`;
  listen('Export',()=>{
   if(!frame?.xyz||reading||loading)return;
   const link=document.createElement('a');
   link.href=URL.createObjectURL(new Blob([frame.xyz],{type:'text/plain;charset=utf-8'}));link.download=filename();
   link.click();setTimeout(()=>URL.revokeObjectURL(link.href),5000);
  });
  listen('ES',async()=>{
   if(!frame?.xyz||reading||loading)return;
   busy(true);
   try{
    const res=await api('esStructure',{name:filename(),xyz:frame.xyz});
    if(live()){
     info.className='';info.textContent=res.message+(res.path?' '+res.path:'');
     info.scrollIntoView({block:'nearest'});
    }
   }catch(e){error(e)}finally{if(live())busy(false)}
  });
 };
})();

