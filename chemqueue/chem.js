/* Gaussian / ORCA text analysis. All rendering stays in the local panel. */
(function () {
'use strict';
const palette=['#3679f4','#10a588','#e69038','#a177d5'];
const finite=Number.isFinite;
const fixed=(v,n=6)=>finite(v)?v.toFixed(n):'—';
const sections=['Maximum Force','RMS Force','Maximum Displacement','RMS Displacement'];
const tail=rows=>rows[rows.length-1]||[];
const dims=(cv)=>{
  const w=Math.max(cv.clientWidth,1),h=Math.max(cv.clientHeight,1),r=Math.min(window.devicePixelRatio||1,2);
  if(cv.width!==Math.round(w*r)||cv.height!==Math.round(h*r)){
    cv.width=Math.round(w*r);cv.height=Math.round(h*r);
  }
  const g=cv.getContext('2d');
  g.setTransform(r,0,0,r,0,0);g.clearRect(0,0,w,h);
  return {g,w,h};
};

function inspection(d) {
  const cv=tail(d.convergence),ok=cv.filter(x=>x&&x[2]).length,
    labels=d.program==='ORCA'?['Max gradient','RMS gradient','Max step','RMS step']:sections;
  const freqHint=!d.hasFreq?'未读到频率表。请检查日志范围和计算类型。':
    d.imaginary.length===1?'检测到单个虚频。请查看位移模式，核对是否沿目标反应坐标，必要时检查 IRC。':
    d.imaginary.length>1?'检测到多个虚频。请逐一核对振动模式与结构。':'已读频率中没有负值。请结合完整频率表核实。';
  const header=[
    ['最近电子能 · Eh',fixed(d.energy,8),d.energyKind||'未识别能量记录'],
    ['优化步数',d.steps?d.steps+(d.maxSteps?' / '+d.maxSteps:''):'—',d.convergence.length+' 组收敛记录'],
    ['最近收敛项',cv.length?ok+' / 4':'—',cv.length&&cv.some(x=>!x)?'收敛表不完整':'以日志判据为准'],
    ['虚频数量',d.hasFreq?d.imaginary.length:'—',d.hasFreq?'已读 '+d.frequencies.length+' 个频率':'未读到频率表']
  ];
  const stats=[
    ['零点能校正 ZPE',d.zpe],['电子能 + ZPE',d.zpeTotal],
    ['焓 H',d.enthalpy],['Gibbs 自由能 G',d.gibbs]
  ];
  const numericRows=labels.map((label,i)=>{
    const r=cv[i];
    return `<tr><td><button class="cq-legend" data-cq-series="${i}" aria-pressed="true" title="显示或隐藏曲线"><i style="background:${palette[i]}"></i>${label}</button></td>
      <td>${r?fixed(r[0]):'—'}</td><td>${r?fixed(r[1]):'—'}</td><td class="${r?r[2]?'cq-ok':'cq-hi':''}">${r?r[2]?'通过':'未通过':'—'}</td></tr>`;
  }).join('');
  return `<div class="cq-summary">${header.map(([k,v,t])=>`<div><small>${k}</small><strong>${esc(v)}</strong><small title="${esc(t)}">${esc(t)}</small></div>`).join('')}</div>
    ${d.clipped?'<div class="cq-tip">日志较大。此处只解析文件末段，曲线、结构或频率可能不完整。</div>':''}
    ${d.diagnosis?`<div class="cq-tip">${esc(d.diagnosis)}</div>`:''}
    ${d.route?`<div class="cq-route mono">${esc(d.route)}</div>`:''}
    <div class="cq-grid">
      <div class="cq-left">
        <section class="cq-panel">
          <div class="cq-head"><h3>能量变化</h3>
            <select data-sees aria-label="曲线范围"><option value="0">全部记录</option><option value="20">最近 20 条</option><option value="50">最近 50 条</option></select></div>
          <small>${esc(d.seriesKind||'电子能')} · 相对可见区间最低值，单位 mEh</small>
          <canvas data-energy tabindex="0" aria-label="按输出顺序的能量曲线，可用左右方向键查看数值"></canvas>
          <div class="cq-readout" data-energy-val></div>
        </section>
        <section class="cq-panel">
          <div class="cq-head"><h3>几何收敛</h3><small>数值 / 阈值 · 对数刻度</small></div>
          <canvas data-conv tabindex="0" aria-label="收敛比值曲线，可用左右方向键查看数值"></canvas>
          <div class="cq-readout" data-conv-val></div>
          <div class="cq-wrap"><table><thead><tr><th>指标 · 点击切换曲线</th><th>最近值</th><th>阈值</th><th>结果</th></tr></thead><tbody>${numericRows}</tbody></table></div>
        </section>
      </div>
      <div class="cq-right">
        <section class="cq-panel cq-structure">
          <div class="cq-head"><h3>最近结构 <small>${d.coordinates.length?d.coordinates.length+' 个原子':''}</small></h3>
            <button class="btn small" data-xyz ${d.coordinates.length?'':'disabled'}>导出 XYZ</button></div>
          ${d.coordinates.length?`<div class="cq-stage">
            <canvas data-geometry tabindex="0" aria-label="三维结构，拖动或使用方向键旋转，滚轮缩放"></canvas>
            <div class="cq-cam"><button data-zoom="in" title="放大">＋</button><button data-zoom="out" title="缩小">−</button><button data-zoom="reset">复位</button></div></div>
            <small>拖动旋转 · 滚轮缩放 · 连线根据原子间距估算</small>`:'<div class="cq-blank">未读到完整的原子坐标表</div>'}
          ${d.modes.length?`<div class="cq-motion">
            <select data-mode aria-label="虚频模式">${d.modes.map((m,i)=>`<option value="${i}">${fixed(m.frequency,2)} cm⁻¹</option>`).join('')}</select>
            <button data-play class="btn small primary">播放振动</button>
            <label>振幅 <input aria-label="振幅" data-ampl type="range" min="0" max="60" value="27"></label>
            </div><small>按日志位移向量演示，振幅与播放速度已缩放。</small>`:
            d.imaginary.length?'<div class="cq-tip">没有与当前坐标匹配的完整位移向量，无法播放振动。</div>':''}
        </section>
        <section class="cq-panel">
          <div class="cq-head"><h3>频率核查</h3><small>cm⁻¹</small></div>
          ${d.imaginary.length?`<div class="cq-neg">${d.imaginary.map(v=>`<span>${fixed(v,2)}</span>`).join('')}</div>`:''}
          <div class="cq-message">${freqHint}</div>
          ${d.hasFreq?`<details><summary>全部频率（${d.frequencies.length}）</summary><div class="cq-freq mono">${d.frequencies.map(v=>fixed(v,2)).join('　')}</div></details>`:''}
        </section>
        <section class="cq-panel">
          <div class="cq-head"><h3>热化学结果</h3><small>Hartree</small></div>
          ${stats.map(([name,v])=>`<div class="cq-stat"><span>${name}</span><b class="mono">${fixed(v,8)}</b></div>`).join('')}
          <small>数值对应日志中最近的各项输出，跨步骤比较前请核对计算条件。</small>
        </section>
      </div>
    </div>`;
}

function chart(root,d,isConv,enabled=[true,true,true,true]) {
  const c=root.querySelector(isConv?'[data-conv]':'[data-energy]'),
    read=root.querySelector(isConv?'[data-conv-val]':'[data-energy-val]'),
    rows=isConv?d.convergence:d.energies,
    n=rows.length, span=root.querySelector('[data-sees]'),
    colors=isConv?palette:['#397af5'];
  let pin=null, left=0, width=1, count=0, start=0;
  function draw(){
    const {g,w,h}=dims(c);
    const dark=document.body.classList.contains('dark');
    const shade=dark?'#a6b7d1':'#687c97',grid=dark?'#34445d':'#e6edf5';
    g.font='11px Segoe UI, Microsoft YaHei, sans-serif';g.textBaseline='middle';g.textAlign='center';
    count=Math.min(n,Number(span.value)||n);start=n-count;
    if(!n || isConv&&!enabled.some(Boolean)){
      g.fillStyle=shade;g.fillText(!n?'当前日志暂无对应数据':'点击下方指标显示曲线',w/2,h/2);
      read.textContent='';return;
    }
    let minE=Infinity,maxE=-Infinity;
    if(!isConv) for(let j=start;j<n;j++){minE=Math.min(minE,rows[j]);maxE=Math.max(maxE,rows[j])}
    const series=isConv?enabled.map((on,i)=>on?rows.slice(start).map(row=>{
      const r=row[i];if(!r||r[0]===null||!r[1])return null;
      return Math.log10(Math.max(1e-4,Math.abs(r[0])/r[1]));
    }):[]):[rows.slice(start).map(v=>(v-minE)*1000)];
    let lo=isConv?0:0,hi=isConv?0:Math.max(.00001,(maxE-minE)*1000);
    if(isConv){
      for(const a of series)for(const v of a)if(finite(v)){lo=Math.min(lo,v);hi=Math.max(hi,v)}
      lo=Math.min(-1,Math.floor(lo));hi=Math.max(1,Math.ceil(hi));
    }else hi*=1.07;
    left=53;width=Math.max(1,w-left-14);
    const top=12,bottom=h-22,x=i=>left+(count===1?.5:i/(count-1))*width,
      y=v=>bottom-(bottom-top)*(v-lo)/(hi-lo);
    const yTicks=[];
    if(isConv){
      const stride=Math.max(1,Math.ceil((hi-lo)/5));
      for(let a=lo;a<=hi;a+=stride)yTicks.push(a);
      if(!yTicks.includes(0))yTicks.push(0);
    }else for(let i=0;i<=4;i++)yTicks.push(lo+(hi-lo)*i/4);
    for(const t of yTicks){
      const matched=isConv&&t===0;
      g.strokeStyle=matched?'#19ab89':grid;
      g.setLineDash(matched?[4,4]:[]);g.beginPath();g.moveTo(left,y(t));g.lineTo(left+width,y(t));g.stroke();g.setLineDash([]);
      const txt=isConv?(Math.abs(t)>3?'1e'+t:String(Number((10**t).toPrecision(2)))):
        (t===0?'0':(hi<.01||hi>9999?t.toExponential(1):t.toFixed(hi<1?3:hi<10?2:1)));
      g.fillStyle=matched?'#14a986':shade;g.textAlign='right';g.fillText(txt,left-8,y(t));
    }
    const columns=Math.max(1,Math.min(count,Math.floor(width/57)));
    g.fillStyle=shade;g.textAlign='center';
    for(let i=0;i<columns;i++){
      const j=columns===1?count-1:Math.round(i*(count-1)/(columns-1));
      g.fillText((start+j+1).toString(),x(j),bottom+13);
    }
    const sel=pin===null?count-1:Math.min(count-1,Math.max(0,pin-start));
    if(pin!==null){g.strokeStyle=shade;g.lineWidth=1;g.setLineDash([3,4]);g.beginPath();g.moveTo(x(sel),top);g.lineTo(x(sel),bottom);g.stroke();g.setLineDash([])}
    for(let j=0;j<series.length;j++){
      const values=series[j];if(!values.length)continue;
      const color=colors[j];g.strokeStyle=color;g.lineWidth=1.9;g.lineJoin='round';g.beginPath();
      let gap=true;
      for(let i=0;i<count;i++){
        if(!finite(values[i])){gap=true;continue}
        if(gap)g.moveTo(x(i),y(values[i]));else g.lineTo(x(i),y(values[i]));gap=false;
      }
      g.stroke();
      if(!isConv&&count>1){
        const wash=g.createLinearGradient(0,top,0,bottom);wash.addColorStop(0,'rgba(57,122,245,.19)');wash.addColorStop(1,'rgba(57,122,245,.015)');
        g.lineTo(x(count-1),bottom);g.lineTo(x(0),bottom);g.closePath();g.fillStyle=wash;g.fill();
      }
      for(let i=0;i<count;i++)if(finite(values[i])&&(count<=30||i===sel)){
        g.fillStyle=color;g.beginPath();g.arc(x(i),y(values[i]),i===sel?3.6:1.85,0,2*Math.PI);g.fill();
        if(i===sel){g.lineWidth=1.2;g.strokeStyle=dark?'#152239':'white';g.stroke()}
      }
    }
    const record=rows[start+sel];
    read.innerHTML='第 '+(start+sel+1)+' 条　'+(isConv?
      record.map((r,j)=>enabled[j]?`<span><i style="background:${palette[j]}"></i>${r?fixed(r[0]):'—'}</span>`:'').join(' '):
      fixed(record,9)+' Eh');
  }
  c.addEventListener('pointermove',e=>{
    pin=start+Math.round(Math.max(0,Math.min(1,(e.clientX-c.getBoundingClientRect().left-left)/width))*(count-1));draw();
  });
  c.addEventListener('pointerleave',()=>{pin=null;draw()});
  c.addEventListener('keydown',e=>{
    if(e.key!=='ArrowLeft'&&e.key!=='ArrowRight')return;
    e.preventDefault();pin=Math.max(start,Math.min(n-1,(pin===null?n-1:pin)+(e.key==='ArrowLeft'?-1:1)));draw();
  });
  span.addEventListener('change',()=>{pin=null;draw()});
  if(isConv)root.querySelectorAll('[data-cq-series]').forEach(b=>{
    b.setAttribute('aria-pressed',String(enabled[+b.dataset.cqSeries]));
    b.onclick=()=>{const i=+b.dataset.cqSeries;enabled[i]=!enabled[i];b.setAttribute('aria-pressed',String(enabled[i]));draw()};
  });
  draw();
  return draw;
}

const radii={H:.31,He:.28,Li:1.28,Be:.96,B:.84,C:.76,N:.71,O:.66,F:.57,Ne:.58,Na:1.66,Mg:1.41,Al:1.21,Si:1.11,P:1.07,S:1.05,Cl:1.02,K:2.03,Ca:1.76,Ti:1.6,V:1.53,Cr:1.39,Mn:1.39,Fe:1.32,Co:1.26,Ni:1.24,Cu:1.32,Zn:1.22,Se:1.2,Br:1.2,Ru:1.46,Rh:1.42,Pd:1.39,Ag:1.45,I:1.39,Pt:1.36,Au:1.36};

function xyzDownload(d){
  const data=[String(d.coordinates.length),'ChemQueue | Cartesian coordinates in angstrom'].concat(
    d.coordinates.map(row=>row[0]+'   '+row.slice(1).map(n=>n.toFixed(9)).join('   '))).join('\n')+'\n';
  const url=URL.createObjectURL(new Blob([data],{type:'text/plain;charset=utf-8'}));
  const el=document.createElement('a');
  el.href=url;el.download=(d.path||'geometry').split('/').pop().replace(/\.[^.]*$/,'').replace(/[^a-zA-Z0-9_.-]/g,'_')+'.xyz';
  document.body.appendChild(el);el.click();el.remove();setTimeout(()=>URL.revokeObjectURL(url),20000);
}

function bonds(atoms){
  // Spatial bins avoid quadratic work on large molecules.
  const cells=new Map(),list=[],scale=5;
  for(let i=0;i<atoms.length;i++){
    const [s,x,y,z]=atoms[i];if(s==='X')continue;
    const key=[x,y,z].map(v=>Math.floor(v/scale));
    for(let ix=-1;ix<=1;ix++)for(let iy=-1;iy<=1;iy++)for(let iz=-1;iz<=1;iz++){
      const group=cells.get([key[0]+ix,key[1]+iy,key[2]+iz].join(','));
      if(!group)continue;
      for(const j of group){
        const [t,u,v,w]=atoms[j],r=(radii[t]||1.25)+(radii[s]||1.25);
        const dist=Math.hypot(x-u,y-v,z-w);
        if(dist>.35&&dist<=r*1.22)list.push([i,j]);
      }
    }
    const hash=key.join(',');if(!cells.has(hash))cells.set(hash,[]);
    cells.get(hash).push(i);
  }
  return list;
}

function molecule(root,d,prior){
  const c=root.querySelector('[data-geometry]');
  if(!c)return {draw(){},stop(){}};
  const play=root.querySelector('[data-play]'),m=root.querySelector('[data-mode]'),amp=root.querySelector('[data-ampl]');
  root.querySelector('[data-xyz]').onclick=()=>xyzDownload(d);
  if(d.coordinates.length>2500){
    c.parentNode.innerHTML='<div class="cq-blank">超过 2,500 个原子，请导出 XYZ 查看。</div>';
    if(play)play.disabled=true;
    return {draw(){},stop(){}};
  }
  const atoms=d.coordinates,edges=bonds(atoms),center=[0,0,0];
  for(const a of atoms)for(let k=0;k<3;k++)center[k]+=a[k+1]/atoms.length;
  const base=atoms.map(a=>center.map((v,k)=>a[k+1]-v)),
    extent=base.reduce((r,a)=>Math.max(r,Math.hypot(...a)),d.sharedExtent||.55),
    norms=d.modes.map(t=>t.vectors.reduce((r,a)=>Math.max(r,Math.hypot(...a)),1e-10));
  let yaw=prior?.yaw??.44,pitch=prior?.pitch??-.12,zoom=prior?.zoom??1,drag=null,playing=false,tick=0,phase=0,last=0;
  const surface=window.chemSurface();
  let mouseStart,projected,style=prior?.style||'ball';
  const draw=()=>{
    if(!c.isConnected)return;
    const {g,w,h}=dims(c),
      scale=zoom*Math.min(w,h)/(2.08*(extent+(style==='space'?2.25:style==='stick'?.35:.56))),co=Math.cos(yaw),si=Math.sin(yaw),
      cp=Math.cos(pitch),sp=Math.sin(pitch),displaced=m&&d.modes[+m.value],
      displacement=displaced?Math.sin(phase)*Number(amp.value)*.01/norms[+m.value]:0;
    const xyz=d.overlay?[]:null;
    const pts=base.map((a,i)=>{
      const [x,y,z]=displaced?a.map((v,k)=>v+displaced.vectors[i][k]*displacement):a;
      if(xyz)xyz.push([x,y,z]);
      const rx=x*co+z*si,rz=-x*si+z*co,ry=cp*y-sp*rz,depth=sp*y+cp*rz;
      const symbol=atoms[i][0],radius=surface.radius(symbol,style);
      return {x:w/2+scale*rx,y:h/2-scale*ry,z:depth,r:Math.max(1.25,radius*scale),s:symbol};
    });
    surface.render(g,w,h,pts,edges,scale,style);
    if(!d.overlay&&style==='ball'){
      g.fillStyle='white';g.textAlign='center';g.textBaseline='middle';
      g.strokeStyle='rgba(34,45,60,.58)';g.lineWidth=2.2;g.lineJoin='round';
      pts.forEach(({x,y,s,r},i)=>{
        if(r<9||s==='H'||s==='C'||surface.pick(x,y)!==i)return;
        g.font='600 '+Math.min(14,r*.94)+'px Segoe UI';
        g.strokeText(s,x,y);g.fillText(s,x,y);
      });
    }
    if(d.overlay){projected=pts;d.overlay({g,pts,xyz,phase,w,h})}
  };
  const stop=()=>{playing=false;cancelAnimationFrame(tick)};
  function run(now){
    if(!playing||!c.isConnected||!modal.open)return;
    if(now-last>=32){
      phase+=Math.min(90,now-last)*.0045;last=now;draw();
    }
    tick=requestAnimationFrame(run);
  }
  const magnify=f=>{zoom=Math.max(.15,Math.min(10,zoom*f));draw()};
  c.onpointerdown=e=>{mouseStart=drag=[e.clientX,e.clientY];c.setPointerCapture(e.pointerId)};
  c.onpointermove=e=>{
    if(!drag)return;
    yaw+=(e.clientX-drag[0])*.012;pitch+=(e.clientY-drag[1])*.012;
    drag=[e.clientX,e.clientY];draw();
  };
  c.onpointercancel=c.onlostpointercapture=()=>drag=null;
  c.onpointerup=e=>{
    if(d.pick&&projected&&drag&&mouseStart&&Math.hypot(e.clientX-mouseStart[0],e.clientY-mouseStart[1])<5){
      const r=c.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top;
      const candidates=projected.map((p,i)=>({i,z:p.z,dist:Math.hypot(p.x-x,p.y-y)/Math.max(p.r,8)}))
        .filter(p=>p.dist<1.15).sort((a,b)=>b.z-a.z);
      const visible=surface.pick(x,y);
      if(visible>=0)d.pick(visible+1);
      else if(candidates.length&&style!=='space')d.pick(candidates[0].i+1);
    }
    drag=null;
  };
  c.addEventListener('wheel',e=>{e.preventDefault();magnify(Math.exp(-.0013*e.deltaY))},{passive:false});
  c.onkeydown=e=>{
    if(!e.key.startsWith('Arrow'))return;e.preventDefault();
    if(e.key==='ArrowUp'||e.key==='ArrowDown')pitch+=e.key==='ArrowUp'?-.12:.12;
    else yaw+=e.key==='ArrowRight'? .12:-.12;
    draw();
  };
  root.querySelectorAll('[data-zoom]').forEach(b=>b.onclick=()=>{
    if(b.dataset.zoom==='reset'){zoom=1;yaw=.44;pitch=-.12;phase=0;draw()}
    else magnify(b.dataset.zoom==='in'?1.2:1/1.2);
  });
  if(play){
    m.onchange=()=>{phase=0;draw()};amp.oninput=draw;
    play.onclick=()=>{
      if(playing){stop();play.textContent='继续播放'}
      else{playing=true;last=performance.now();tick=requestAnimationFrame(run);play.textContent='暂停振动'}
    };
    if(prior?.amplitude!=null){
      amp.value=prior.amplitude;
      // A new frequency table may be reordered or omit the previous mode.
      // Only resume a uniquely matching mode, never a different vibration.
      const matches=d.modes.filter(t=>t.frequency===prior.frequency);
      if(matches.length===1){
        m.value=String(d.modes.indexOf(matches[0]));
        phase=prior.phase;
        if(prior.playing)play.click();
        else if(phase)play.textContent='继续播放';
      }
    }
  }
  const snapshot=()=>({yaw,pitch,zoom,style,phase,playing,amplitude:amp?.value,frequency:m?d.modes[+m.value]?.frequency:null});
  const sync=pose=>{yaw=pose.yaw;pitch=pose.pitch;zoom=pose.zoom;draw()};
  const setStyle=mode=>{style=mode;draw()};
  const toolbar=root.querySelector('.cq-cam,.pv-zoom');
  if(toolbar){
    let choice=toolbar.querySelector('[data-model-select]');
    if(!choice){
      choice=document.createElement('select');
      choice.dataset.modelSelect='';choice.setAttribute('aria-label','分子显示方式');
      for(const [key,label] of [['ball','球棍'],['stick','棒状'],['space','空间填充']])
        choice.add(new Option(label,key));
      toolbar.prepend(choice);
    }
    choice.value=style;choice.onchange=()=>setStyle(choice.value);
  }
  draw();return {draw,stop,snapshot,sync,setStyle};
}

window.chemMolecule=molecule;
let terminate=null;
window.chemView=async function(user,path,job=null){
  if(pbsOutputLabel(path))return toast('PBS 输出仅供排错，请从工作目录选择计算日志。');
  if(terminate)terminate();
  show(modal,'计算分析 · '+String(path).split('/').pop(),
    `<div class="cq-toolbar"><span data-from class="mono">${esc(user)} · ${esc(path)}</span>
      <label><input type="checkbox" data-repeat> 每 60 秒更新</label>
      <button class="btn small" data-reload-chem>${icon('RefreshCw')}刷新</button></div>
      <div class="cq-linkbar" hidden></div><div data-cq-error></div><div class="cq-meta"></div>
      <div class="cq-content"><div class="cq-blank">正在解析计算记录…</div></div>`,
    '', 'cq-window');
  const root=modal.querySelector('.cq-content'),meta=modal.querySelector('.cq-meta'),failure=modal.querySelector('[data-cq-error]'),
    refresh=modal.querySelector('[data-reload-chem]'),repeat=modal.querySelector('[data-repeat]');
  const enabled=[true,true,true,true];
  let waiting=false,alive=true,timer=null,stopDraw=()=>{},previous=null,camera;
  const onClose=()=>{if(!modal.open||!root.isConnected)close()};
  const close=()=>{
    alive=false;clearInterval(timer);stopDraw();
    modal.removeEventListener('close',onClose);
    if(terminate===close)terminate=null;
  };
  terminate=close;
  modal.addEventListener('close',onClose);
  const check=()=>alive&&modal.open&&root.isConnected;
  async function update(force=false){
    if(!check()){close();return}
    if(waiting)return;
    waiting=true;refresh.disabled=true;refresh.textContent='读取中…';failure.textContent='';
    try{
      const d=await api('analyze',{user,path,...(job?{jobId:job.id,runKey:job.runKey||''}:{})});
      if(!check())return;
      const states={normal:'正常结束',error:'异常结束',running:'未见结束标记',unknown:'状态未知'};
      meta.innerHTML=`<b class="cq-${esc(d.status)}">${states[d.status]||'状态未知'}</b>
        ${esc(d.program)}　${d.mtime?'文件更新于 '+new Date(d.mtime*1000).toLocaleString('zh-CN'):''}　读取于 ${new Date().toLocaleTimeString('zh-CN')}`;
      if(!force&&previous&&previous.mtime&&d.mtime===previous.mtime&&d.size===previous.size)return;
      const scroll=root.closest('.dlgbody').scrollTop,prior=root.querySelector('[data-sees]');
      const visible=prior?prior.value:'0',expanded=root.querySelector('details')?.open;
      const sameAtoms=previous&&previous.coordinates.length===d.coordinates.length&&
        d.coordinates.every((atom,i)=>atom[0]===previous.coordinates[i][0]);
      const priorCamera=sameAtoms?camera?.():null;
      if(window.chemLinks)window.chemLinks(modal.querySelector('.cq-linkbar'),d,user,path,job);
      stopDraw();root.innerHTML=inspection(d);root.querySelector('[data-sees]').value=visible;
      if(expanded&&root.querySelector('details'))root.querySelector('details').open=true;
      const energy=chart(root,d,false),conv=chart(root,d,true,enabled),viewer=molecule(root,d,priorCamera);
      camera=viewer.snapshot;
      const onResize=()=>{energy();conv();viewer.draw()};
      let observer;
      if(window.ResizeObserver){
        observer=new ResizeObserver(onResize);observer.observe(root);
      }else window.addEventListener('resize',onResize);
      stopDraw=()=>{viewer.stop();if(observer)observer.disconnect();window.removeEventListener('resize',onResize)};
      root.closest('.dlgbody').scrollTop=scroll;previous=d;
    }catch(e){
      if(!check())return;
      failure.textContent=(previous?'刷新失败，保留上次结果。':'')+e.message;
      if(!previous)root.innerHTML='';
    }finally{
      waiting=false;refresh.disabled=false;refresh.innerHTML=icon('RefreshCw')+'刷新';
    }
  }
  repeat.onchange=()=>{clearInterval(timer);if(repeat.checked)timer=setInterval(()=>update(),60000)};
  refresh.onclick=()=>update(true);
  await update(true);
};
})();
