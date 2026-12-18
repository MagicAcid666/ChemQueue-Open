/* One TS numbering scheme, one shared camera, three independently verified files. */
(()=>{
'use strict';
const stages=['R','TS','P'],titles=['反应物','过渡态','产物'];
const sides={reactant:'反应物',product:'产物',optForward:'正向末点优化',optReverse:'反向末点优化',forward:'正向 IRC 末点',reverse:'反向 IRC 末点'};
const options={structure:'分子结构',mo:'分子轨道',density:'电子密度',esp:'静电势'};
const fmt=(v,n=4)=>Number(v).toFixed(n).replace(/^-0\.0+$/,s=>s.slice(1));
const signed=v=>(+fmt(v)>0?'+':'')+fmt(v);
const button=(id,text,primary=false)=>`<button id="${id}" class="btn small ${primary?'primary':''}">${text}</button>`;
let files=[null,null,null];
function sourceLabel(s){
 if(demo)return '结构、电荷和键级均为模拟数据';
 return `${esc(s.method)} / ${esc(s.basis)} · 电荷 ${s.charge} · ${s.multiplicity} 重态 · ${s.alpha}α ${s.beta}β`;
}
function parseSelection(n,atoms,pairs){
 const items=v=>v.trim().split(/[\s,，;；]+/).filter(Boolean);
 const idx=v=>{
   if(!/^[1-9]\d*$/.test(v)||+v>n)throw Error('请输入 1 至 '+n+' 之间的原子编号。');
   return +v;
 };
 const which=items(atoms).map(idx);
 const list=items(pairs.replace(/\s*[-–—:：]\s*/g,'-')).map(p=>{
   const a=p.split('-');
   if(a.length!==2)throw Error('键对请写成 2-5 5-6，用空格或逗号分开。');
   return a.map(idx);
 });
 return {atoms:which.length?which:Array.from({length:n},(_,i)=>i+1),pairs:list};
}
function graphs(data){
 return `<div class="wp-grid">${data.sources.map((s,i)=>`<article class="wp-tile">
   <div class="wp-file"><strong>${stages[i]}</strong><b title="${esc(s.name)}">${esc(s.name)}</b><button class="link" data-xyz>XYZ</button></div>
   <canvas data-geometry tabindex="0" aria-label="${titles[i]}三维结构，可拖动旋转"></canvas>
   <div class="wp-value" data-value>${titles[i]}</div></article>`).join('')}</div>
   <div class="wp-row wp-caption"><div id="wpStyles" role="group" aria-label="分子显示方式">
     <button data-model="ball" aria-pressed="true">球棍</button><button data-model="stick" aria-pressed="false">棒状</button><button data-model="space" aria-pressed="false">空间填充</button>
   </div><label class="wp-ack"><input id="wpLabels" type="checkbox" checked>标注</label>
   <span>拖动同步旋转，滚轮缩放。按距离推测连线。</span><button class="link" id="wpReset">重置视角</button></div>`;
}
function viewers(data,focus,pick){
 const ext=Math.max(...data.aligned.map(rows=>{
   const center=[1,2,3].map(k=>rows.reduce((sum,r)=>sum+r[k]/rows.length,0));
   return Math.max(...rows.map(a=>Math.hypot(...center.map((c,k)=>a[k+1]-c))));
 }));
 const pose={yaw:.22,pitch:.46,zoom:1.08};
 // Use one orientation for the whole path. Prefer a projection that separates
 // nearby atoms across all three structures, especially on small molecules.
 if(data.aligned[1].length<=32){
   let best=-1;
   for(const yaw of [.22,-.36,.48,-.48,.6,-.6,.74,-.93,1.26,0])for(const pitch of [.46,-.49,.2,-.21,.89,-.95]){
     let gap=1;
     for(const row of data.aligned)for(let i=0;i<row.length;i++)for(let j=0;j<i;j++){
       const x=row[i][1]-row[j][1],y=row[i][2]-row[j][2],z=row[i][3]-row[j][3];
       const rx=x*Math.cos(yaw)+z*Math.sin(yaw);
       const ry=y*Math.cos(pitch)-Math.sin(pitch)*(z*Math.cos(yaw)-x*Math.sin(yaw));
       gap=Math.min(gap,Math.hypot(rx,ry)/Math.min(1.45,Math.hypot(x,y,z)));
     }
     const score=gap+.73*Math.abs(Math.cos(yaw));
     if(score>best){best=score;pose.yaw=yaw;pose.pitch=pitch}
   }
   // Keep one magnification across the three panels even for uneven molecular spans.
   const tile=tilesWidth();
   let zx=0,zy=0;
   for(const row of data.aligned){
     const center=[1,2,3].map(k=>row.reduce((s,a)=>s+a[k]/row.length,0));
     for(const a of row){
       const [x,y,z]=center.map((c,k)=>a[k+1]-c);
       const rx=x*Math.cos(pose.yaw)+z*Math.sin(pose.yaw);
       const ry=y*Math.cos(pose.pitch)-Math.sin(pose.pitch)*(z*Math.cos(pose.yaw)-x*Math.sin(pose.yaw));
       zx=Math.max(zx,Math.abs(rx));zy=Math.max(zy,Math.abs(ry));
     }
   }
   pose.zoom=Math.min(1.32,(ext+.56)/Math.max((zx+.55)/tile,zy+.66));
 }
 function tilesWidth(){
   const c=$('#wpRoot .wp-tile canvas');
   return Math.max(1,c.clientWidth/Math.max(1,c.clientHeight));
 }
 const list=[];
 const tiles=[...document.querySelectorAll('#wpRoot .wp-tile')];
 function overlay({g,pts,w,h}){
   if(!$('#wpLabels')?.checked)return;
   const selected=focus(),ids=selected.length?selected:pts.length<=14?pts.map((_,i)=>i+1):[];
   g.save();g.font='bold 12px Segoe UI';g.textAlign='center';g.textBaseline='middle';
   const placed=[];
   for(const id of ids){
     const p=pts[id-1];if(!p)continue;
     if(p.x<0||p.y<0||p.x>w||p.y>h)continue;
     const color=id===ids[1]&&selected.length?'#b86819':'#087c71';
     if(selected.length){
       g.beginPath();g.arc(p.x,p.y,p.r+3,0,Math.PI*2);g.strokeStyle=color;g.lineWidth=2.5;g.stroke();
     }
     const label=p.s+id,size=g.measureText(label).width+10;
     let x,y,lowest=Infinity;
     for(const distance of [0,16,32])for(const [dx,dy] of [[0,-1],[0,1],[1,0],[-1,0],[1,-1],[-1,1],[-1,-1],[1,1]]){
       const cx=p.x+dx*(p.r+size/2+4+distance),cy=p.y+dy*(p.r+12+distance);
       if(cx<size/2+1||cx>w-size/2-1||cy<10||cy>h-10)continue;
       const overlap=placed.some(t=>Math.abs(t.x-cx)<(t.size+size)/2+3&&Math.abs(t.y-cy)<20);
       const clashes=pts.filter(q=>Math.abs(q.x-cx)<q.r+size/2+2&&Math.abs(q.y-cy)<q.r+10).length;
       const score=Number(overlap)*10000+clashes*100+Math.hypot(cx-p.x,cy-p.y);
       if(score<lowest){lowest=score;x=cx;y=cy}
     }
     if(x===undefined)continue;
     placed.push({x,y,size});
     if(Math.hypot(x-p.x,y-p.y)>p.r+19){
       g.strokeStyle=color;g.lineWidth=1;g.beginPath();g.moveTo(p.x,p.y);g.lineTo(x,y);g.stroke();
     }
     g.fillStyle=color;g.beginPath();g.roundRect(x-size/2,y-8,size,17,5);g.fill();
     g.fillStyle='white';g.fillText(label,x,y);
   }
   g.restore();
 }
 function sync(v){
   const pose=v.snapshot();
   for(const other of list)if(other!==v)other.sync(pose);
 }
 for(const [i,tile] of tiles.entries()){
   const v=window.chemMolecule(tile,{coordinates:data.aligned[i],path:stages[i],modes:[],sharedExtent:ext,overlay,pick},pose);
   list.push(v);
   for(const ev of ['pointermove','keydown','wheel'])tile.querySelector('canvas').addEventListener(ev,e=>{
     if(ev!=='pointermove'||e.buttons)sync(v);
   });
 }
 $('#wpReset').onclick=()=>list.forEach(v=>v.sync(pose));
 for(const item of document.querySelectorAll('#wpStyles button'))item.onclick=()=>{
   for(const option of document.querySelectorAll('#wpStyles button'))option.setAttribute('aria-pressed',option===item);
   list.forEach(v=>v.setStyle(item.dataset.model));
 };
 const draw=()=>list.forEach(v=>v.draw());
 $('#wpLabels').onchange=draw;
 const ro=new ResizeObserver(draw);tiles.forEach(t=>ro.observe(t));
 return {draw,stop:()=>{ro.disconnect();list.forEach(v=>v.stop())}};
}
function refs(data){
 if(data.synthetic)return '<p class="note">教学模型演示氯离子与氯甲烷交换。C1 与 Cl5 逐渐成键，C1 与 Cl6 逐渐断键。三组结构和数值均为模拟数据。</p>';
 const used=data.refs||data.references||[];
 return `<details class="wp-info"><summary>计算方法、来源与原子编号</summary>
   ${data.sources.map((s,i)=>`<div><b>${stages[i]} · ${esc(s.name)}</b>　${sourceLabel(s)} · ${s.unrestricted?'非限制性':'限制性'} · 对齐 RMSD ${fmt(data.rmsd[i],3)} Å
     ${used[i]?`<br>核对依据　${esc(used[i].label)} · TS 对应序列 ${used[i].order.join(' ')}`:''}<code>SHA-256　${esc(s.sha256)}</code></div>`).join('')}
   <p>按 TS 编号　${data.aligned[1].map((a,i)=>esc(a[0])+(i+1)).join('　')}</p>
   ${data.warnings.map(w=>`<p>${esc(w)}</p>`).join('')}
   ${data.version?`<p>Multiwfn ${esc(data.version)} · Hirshfeld 归一化电荷（内置自由原子密度） · Mayer 总键级</p>`:''}
 </details>`;
}
function mini(values){
 const lo=Math.min(...values),range=Math.max(...values)-lo;
 const pts=values.map((v,i)=>[5+i*32,range<1e-7?14:23-18*(v-lo)/range]);
 return `<svg class="wp-mini" viewBox="0 0 74 28" aria-hidden="true"><polyline points="${pts.map(p=>p.join(',')).join(' ')}" fill="none" stroke="currentColor" stroke-width="2"/>
   ${pts.map(([x,y])=>`<circle cx="${x}" cy="${y}" r="3" fill="currentColor"/>`).join('')}</svg>`;
}
function table(data){
 return ['bond','charge'].map(k=>{
   const rows=data.series.map((r,i)=>[r,i]).filter(([r])=>r.kind===k);
   if(!rows.length)return '';
   return `<h3>${k==='bond'?'Mayer 键级':'Hirshfeld 电荷 · e'}</h3>
     <div class="wp-scroll"><table><thead><tr><th>TS 编号</th><th>趋势</th><th>R</th><th>TS</th><th>P</th><th>TS − R</th><th>P − TS</th><th>P − R</th></tr></thead>
     <tbody>${rows.map(([r,i])=>`<tr data-series="${i}"><th><button class="link">${esc(r.label)}</button></th>
       <td>${mini(r.values)}</td>${r.values.map(v=>`<td title="${v}">${fmt(v)}</td>`).join('')}
       ${r.delta.map(v=>`<td>${signed(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
 }).join('');
}

window.openWavePath=function(current=null,binding=null){
 let link=null,pairs='',atoms='',sidesUsed=['',''];
 if(binding){
   link=binding;
   sidesUsed=['reactant','product'].map(k=>link.keys[k]?k:'');
   pairs=link.pairs.map(p=>p.join('-')).join(' ');atoms='';
 }
 show(modal,'沿反应路径比较波函数','<div id="wpRoot"></div>',
    '<span class="muted" id="wpFoot">本机分析 · 不提交计算</span><button class="btn" id="wpBack">返回</button><button class="btn" data-close>关闭</button>','wp-dialog');
 const root=$('#wpRoot'),alive=()=>root.isConnected&&modal.open;
 let previous,view,screen,timer,graphics,locked=false,serial=0;
 const cleanup=()=>{graphics?.stop();graphics=null;clearTimeout(timer)};
 const observer=new MutationObserver(()=>{if(!alive()){cleanup();observer.disconnect()}});
 observer.observe(modal,{childList:true,attributes:true,attributeFilter:['open']});
 function drawPage(mode,html){
   serial++;cleanup();screen=mode;
   root.innerHTML=`<div id="wpMessage" role="status" hidden></div>${html}`;
   modal.querySelector('.dlgbody').scrollTop=0;
   $('#wpBack').textContent=mode==='files'?(binding?'返回 TS / IRC':'单文件分析'):mode==='view'?'返回对照表':'选择文件';
 }
 function message(text,error=false){
   const node=$('#wpMessage');
   if(!alive()||!node)return;
   node.hidden=!text;node.textContent=text;node.className=error?'warn':'wp-hint';
   if(text)node.scrollIntoView({block:'nearest'});
 }
 async function run(fn,msg=''){
   if(locked||!alive())return;
   locked=true;root.setAttribute('aria-busy','true');$('#wpBack').disabled=true;
   message(msg);
   try{await fn()}
   catch(e){if(alive())message(e.message,true)}
   finally{locked=false;if(alive()){root.removeAttribute('aria-busy');$('#wpBack').disabled=false}}
 }
 function sourcePage(){
   const chooseSide=(label,i)=>`<label>${label}<select class="field wp-side" data-side="${i}">
    <option value="">不对照端点</option>${Object.keys(sides).filter(k=>link.keys[k]).map(k=>
     `<option value="${k}" ${sidesUsed[i]===k?'selected':''}>${sides[k]}</option>`).join('')}</select></label>`;
   drawPage('files',`<div class="wp-row"><div><b>R → TS → P</b>　Hirshfeld 电荷与 Mayer 键级</div>
    ${button('wpExample',demo?'查看 SN2 教学示例':'载入 SN2 示例')}</div>
    ${demo?'<p class="note">离线教学示例使用模拟数据，不会启动 Multiwfn 或 VMD。</p>':`
    <p class="note">选择三份全体系 .fch 或 .fchk。请保持计算级别、总电荷、自旋和原子顺序一致。</p>
    <div class="wp-grid">${files.map((file,i)=>`<button data-pick="${i}" class="wp-pick">
     <span>${stages[i]} · ${titles[i]}</span>${icon('FolderOpen')}
     <b>${file?esc(file.name):'选择波函数'}</b>
     <small>${file?file.atoms+' 个原子 · '+bytes(file.size):'从本机选择'}</small></button>`).join('')}</div>
    ${current?`<div class="wp-row wp-hint">将 ${esc(current.name)} 用作
       ${stages.map((r,i)=>`<button class="link" data-current="${i}">${r}</button>`).join('')}</div>`:''}
    ${link?`<div class="wp-link"><b>按过渡态验证页的 TS 编号核对</b>
     <p>选择对应端点，正向 IRC 未必通向产物。只比对选定的参考结构。</p>
     <div class="wp-row">${chooseSide('R',0)}${chooseSide('P',1)}<button class="link" id="wpUnlink">取消关联</button></div></div>`:''}
    <div class="wp-row wp-end"><button class="link" id="wpClear">清空</button>${button('wpPreview','核对三份结构',true)}</div>`}
    ${previous?button('wpLast','查看上次对照表'):''}`);
   if(!demo){
     for(const el of root.querySelectorAll('[data-pick]'))el.onclick=()=>run(async()=>{
       const f=await api('wavePick');
       if(!alive()||!f)return;
       if(f.kind!=='fchk')throw Error('请使用含轨道系数的 .fch 或 .fchk 文件。');
       files[+el.dataset.pick]=f;sourcePage();
     });
     for(const el of root.querySelectorAll('[data-current]'))el.onclick=()=>{
       files[+el.dataset.current]=current;sourcePage();
     };
     for(const el of root.querySelectorAll('[data-side]'))el.onchange=()=>sidesUsed[+el.dataset.side]=el.value;
     if(link)$('#wpUnlink').onclick=()=>{link=null;pairs='';sourcePage()};
     $('#wpClear').onclick=()=>{files=[null,null,null];atoms=pairs='';link=null;sourcePage()};
     $('#wpPreview').disabled=files.some(f=>!f);
     $('#wpPreview').onclick=()=>run(preview,'正在核对方法、基组、原子顺序与文件摘要…');
   }
   $('#wpExample').onclick=()=>run(async()=>{
     const example=await api('wpExample');
     if(!alive())return;
     if(demo){previous={data:example};return reportPage()}
     files=example;link=null;atoms='';pairs='2-5 5-6 2-6';sourcePage();
     await preview();
   },demo?'正在生成 SN2 教学示例…':'正在载入 Multiwfn 的 SN2 样例…');
   if(previous)$('#wpLast').onclick=reportPage;
 }
 async function preview(){
   const bindingData=link?JSON.stringify({keys:link.keys,maps:link.maps,sides:sidesUsed}):'';
   const data=await api('wpPreview',{tokens:JSON.stringify(files.map(f=>f.token)),refs:bindingData});
   if(!alive())return;
   drawPage('preview',`<div id="wpPreviewArea">
    <div class="wp-row"><strong>核对 TS 原子编号</strong><span>${sourceLabel(data.sources[1])}</span></div>
    ${graphs(data)}${refs(data)}
    <div class="wp-selection"><label>电荷 · 原子编号<input class="field wp-input" id="wpAtoms" value="${esc(atoms)}" placeholder="留空表示全部原子"></label>
    <label>键级 · 原子对<input class="field wp-input" id="wpPairs" value="${esc(pairs)}" placeholder="例如 2-5 5-6"></label></div>
    <div class="wp-row wp-caption"><span id="wpTip">点击结构中的两个原子加入键对，或用空格分隔手填。键对留空仅比较电荷。</span></div>
    ${data.warnings.map(x=>`<p class="wp-caution">${esc(x)}</p>`).join('')}
    <div class="wp-row"><label class="wp-ack"><input id="wpAck" type="checkbox">我已核对三份文件的原子编号和电子态</label>
      ${button('wpRun','开始比较',true)}</div></div>`);
   const a=$('#wpAtoms'),b=$('#wpPairs'),ack=$('#wpAck'),go=$('#wpRun');
   a.oninput=()=>atoms=a.value;b.oninput=()=>pairs=b.value;
   go.disabled=true;ack.onchange=()=>go.disabled=!ack.checked;
   let focus=[];
   graphics=viewers(data,()=>focus,k=>{
     if(focus.length!==1){
       focus=[k];$('#wpTip').textContent='已选 '+k+'，再点一个原子加入键对。';
     }else{
       if(k!==focus[0]){
         focus.push(k);pairs=b.value=(b.value.trim()+' '+focus.join('-')).trim();
         $('#wpTip').textContent='已加入 '+focus.join('–')+'，可继续点选或编辑。';
       }else{focus=[];$('#wpTip').textContent='已取消点选。'}
     }
     graphics.draw();
   });
   go.onclick=()=>run(async()=>{
     if(!ack.checked)return;
     const selection=parseSelection(data.aligned[1].length,atoms,pairs);
     const job=await api('wpStart',{id:data.id,confirm:'1',selection:JSON.stringify(selection)});
     if(alive()){previous=view=null;progress(job)}
   });
 }
 function progress(job){
   drawPage('progress',`<div class="wp-progress"><b>${spin()} ${job.draw?'准备 VMD 三联视图':'比较波函数'}</b>
    <p id="wpLive" role="status"></p><p class="note">收起面板后仍在本机运行。退出 ChemQueue 会停止分析。</p>
    ${button('wpStop','取消分析')}</div>`);
   $('#wpLive').textContent=job.message;
   $('#wpStop').onclick=()=>run(async()=>{
     await api('wpCancel',{id:job.id});
     if(alive()&&$('#wpStop'))$('#wpStop').disabled=true;
   });
   const ticket=serial;
   async function poll(){
     if(!alive()||serial!==ticket)return;
     try{
       const status=await api('wpStatus');
       if(!alive()||serial!==ticket)return;
       const j=status.job;
       if(j.state==='running'){
         $('#wpLive').textContent=j.message;
         timer=setTimeout(poll,600);return;
       }
       previous=status.report;view=status.view;
       if(previous)reportPage();else sourcePage();
       if(j.state!=='done')message(j.message,true);
       else if(j.draw)message('已生成共用视角的三联图，可点「打开 VMD」查看。');
     }catch(e){if(alive()&&serial===ticket)message(e.message,true)}
   }
   timer=setTimeout(poll,400);
 }

 function reportPage(){
   const data=previous.data,stage=data.sources[1];
   drawPage('report',`<div id="wpReport">
    <div class="wp-row"><div><strong>${demo?'SN2 教学示例':'三点对照'}</strong>　${sourceLabel(stage)}</div>
    <div class="wp-tools">${button('wpReview',icon('ShieldCheck')+'导出复核包')}${!demo?button('wpFolder','结果与 CSV')+button('wpDraw','VMD 三联视图',true):''}</div></div>
    ${view?`<div class="wp-row wp-hint"><span>${options[view.parameters.mode]} · 三联视图已生成</span>
     <button class="link" id="wpVFolder">图形目录</button>${button('wpView','打开 VMD')}</div>`:''}
    ${graphs(data)}
    ${table(data)}
    <p class="note">点击表格行可在三份结构中定位。趋势线按行缩放，数值以对照表为准。等价原子需人工复核。</p>
    ${refs(data)}</div>`);
   const rows=data.series;
   let index=rows.findIndex(r=>r.kind==='bond');if(index<0)index=0;
   const select=i=>{
     index=i;
     const row=rows[i];
     for(const tr of root.querySelectorAll('[data-series]'))tr.classList.toggle('is-active',+tr.dataset.series===i);
     root.querySelectorAll('[data-value]').forEach((el,k)=>{
       el.textContent=row.label+'　'+fmt(row.values[k],5)+(row.kind==='charge'?' e':'  ·  '+fmt(row.distance[k],3)+' Å');
     });
     graphics.draw();
   };
   graphics=viewers(data,()=>rows[index].indices,k=>{
     const i=rows.findIndex(r=>r.kind==='charge'&&r.indices[0]===k);
     if(i>=0)select(i);
   });
   for(const tr of root.querySelectorAll('[data-series]'))tr.onclick=()=>{
     select(+tr.dataset.series);
     const grid=root.querySelector('.wp-grid');
     if(grid.getBoundingClientRect().top<modal.querySelector('.dlgbody').getBoundingClientRect().top-5)
       grid.scrollIntoView({block:'start'});
   };
   select(index);
   $('#wpReview').onclick=()=>window.openReview({kind:'wave',job:demo?'sample':previous.job,view:view?.job||''});
   if(!demo){
     $('#wpFolder').onclick=()=>run(()=>api('wpFolder',{id:previous.job}));
     $('#wpDraw').onclick=drawOptions;
     if(view){
       $('#wpView').onclick=()=>run(()=>api('wpView',{id:view.job}));
       $('#wpVFolder').onclick=()=>run(()=>api('wpFolder',{id:view.job}));
     }
   }
 }
 function drawOptions(){
   const data=previous.data,s=data.sources[1],opened=s.unrestricted||s.multiplicity!==1;
   drawPage('view',`<h3>并排查看 R、TS、P</h3>
    <p class="note">三份结构按 TS 编号叠合后并排显示，共用正交视角与缩放比例。生成后可自行打开 VMD。</p>
    <div class="wp-selection">
    <label>显示内容<select class="field" id="wpMode">${Object.entries(options).map(([k,t])=>`<option value="${k}">${t}</option>`).join('')}</select></label>
    <label id="wpLevel">等值面 (a.u.)<input id="wpIso" type="number" step="any" class="field"></label>
    <label id="wpScale">静电势色标 ± (a.u.)<input id="wpLimit" value="0.05" type="number" step="any" class="field"></label>
    </div>
    <div id="wpMO"><div class="wp-row"><label>自旋通道 <select class="field" id="wpSpin">${opened?
      '<option value="">请选择</option><option value="alpha">α</option><option value="beta">β</option>':
      '<option value="paired">配对空间轨道</option>'}</select></label>
      <span>${opened&&!s.unrestricted?'限制性开壳层共用空间轨道。':''}请分别确认轨道性质，编号相同不保证轨道对应。</span></div>
      <div class="wp-grid">${stages.map((r,i)=>`<label>${r} · 通道内编号<input type="number" min="1" step="1" class="field" id="wp${r}" placeholder="1 – ${data.sources[i].orbitals}"></label>`).join('')}</div></div>
    <p class="note" id="wpModeNote"></p>
    <div class="wp-row wp-end">${button('wpGenerate','生成三联视图',true)}</div>`);
   const mode=$('#wpMode'),iso=$('#wpIso');
   mode.onchange=()=>{
     const k=mode.value;
     $('#wpLevel').hidden=k==='structure';$('#wpScale').hidden=k!=='esp';$('#wpMO').hidden=k!=='mo';
     iso.value=k==='mo'?'0.03':'0.001';
     $('#wpModeNote').textContent={mo:'三份文件共用正、负等值面。轨道相位可整体翻转，须结合轨道形状判断。',
       esp:'电子密度等值面映射静电势，三份使用相同色标，超过范围的颜色会饱和。生成网格可能需要几分钟。',
       structure:'VMD 将按原子间距推测成键。',density:'三份文件使用相同电子密度等值面。'}[k];
   };
   mode.onchange();
   $('#wpGenerate').onclick=()=>run(async()=>{
    const job=await api('wpDraw',{id:previous.job,mode:mode.value,iso:iso.value,limit:$('#wpLimit').value,
      spin:$('#wpSpin').value,...Object.fromEntries(stages.map(k=>[k,$('#wp'+k).value]))});
    if(alive())progress(job);
   });
 }
 $('#wpBack').onclick=()=>{
   if(screen==='files')return binding?window.openTransition():window.openWave();
   if(screen==='progress')return modal.close();
   if(screen==='view')return reportPage();
   sourcePage();
 };
 drawPage('loading',spin()+' 正在读取分析记录…');
 run(async()=>{
   const status=await api('wpStatus');
   if(!alive())return;
   previous=status.report;view=status.view;
   if(status.job?.state==='running')return progress(status.job);
   if(previous&&!current&&!binding)reportPage();else sourcePage();
   if(status.job&&['failed','cancelled'].includes(status.job.state))message(status.job.message,true);
 });
};
})();

