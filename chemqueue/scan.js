(()=>{
'use strict';
const fmt=(x,n=3)=>Number.isFinite(x)?x.toFixed(n):'—';
const roles=['正扫','反扫'];
const names=['forward','reverse'];
const metric=d=>['','', '键长','键角','二面角'][d.ids.length];
const pretty=(x,n=2)=>Number.isFinite(x)?String(+x.toFixed(n)):'—';
const button=(id,label,style='')=>`<button id="sc${id}" class="btn small ${style}">${label}</button>`;
function download(name,text){
 const a=document.createElement('a');
 a.download=name;a.href=URL.createObjectURL(new Blob([text],{type:'text/plain;charset=utf-8'}));
 a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
}
function chart(d,side,index){
 const xs=d.points.map(p=>p.x).filter(Number.isFinite);
 const ymin=0,ymax=Math.max(.001,...d.points.map(p=>p.relative??0))*1.15;
 const xmin=Math.min(...xs),xmax=Math.max(...xs);
 const X=v=>xmin===xmax?302:55+494*(v-xmin)/(xmax-xmin),Y=v=>166-(v-ymin)*132/(ymax-ymin);
 let grid='',edges='',dots='';
 for(let i=0;i<=4;i++){
  const v=ymax*i/4;
  grid+=`<path d="M55 ${Y(v)} H549"/><text x="46" y="${Y(v)+4}" text-anchor="end">${pretty(v,ymax<.1?4:2)}</text>`;
  if(xmax>xmin||!i){
   const t=xmin+(xmax-xmin)*i/4;
   grid+=`<text x="${X(t)}" y="185" text-anchor="middle">${pretty(t,3)}</text>`;
  }
 }
 for(const [i,p] of d.points.entries()){
  if(!p.ok)continue;
  const x=X(p.x),y=Y(p.relative),q=d.points[i-1];
  if(p.link)edges+=`M${X(q.x)} ${Y(q.relative)} L${x} ${y} `;
  dots+=`<g data-sc-point="${i}" role="button" aria-label="点 ${p.index}">
    <title>点 ${p.index}　${fmt(p.x)} ${d.unit}　${fmt(p.relative)} kcal/mol</title>
    <circle cx="${x}" cy="${y}" r="9" fill="transparent"/>
    ${i===index?`<circle cx="${x}" cy="${y}" r="8" fill="none" stroke="currentColor" stroke-width="1.7"/>`:''}
    <circle cx="${x}" cy="${y}" r="4.6" fill="${p.peak?'#de792e':'currentColor'}" stroke="var(--surface)" stroke-width="1.2"/>
    ${p.peak?`<text x="${x}" y="${y-13}" text-anchor="middle">#${p.index}</text>`:''}</g>`;
 }
 return `<section class="sc-series sc-${side}">
  <div class="sc-line"><b>${roles[side]} · ${metric(d)} ${d.ids.join('–')}${d.stride?' · 步长 '+(d.stride>0?'+':'')+Number(d.stride.toFixed(3))+d.unit:''}</b><span>${d.valid} / ${d.points.length} 有效 · ${d.peaks} 个候选</span></div>
  <small>${esc(d.name)} · ${esc(d.program)}　最低点 ${fmt(d.zero,8)} Eh</small>
  <svg viewBox="0 0 580 214" aria-label="${roles[side]}势能曲线" data-sc-side="${side}">
   <g class="sc-grid">${grid}<text x="55" y="16">相对能量 / kcal·mol⁻¹</text><text x="302" y="207" text-anchor="middle">${metric(d)} / ${d.unit}</text></g>
   <path d="${edges}" fill="none" stroke="currentColor" stroke-width="2.25"/>${dots}</svg></section>`;
}
async function upload(file,live){
 if(!file.size||file.size>48*1024**2)throw Error('请选择不超过 48 MiB 的非空日志。');
 let token='';
 try{
  for(let offset=0;offset<file.size;offset+=1024**2){
   if(!live())throw Error('已停止读取。');
   const chunk=await new Promise((ok,bad)=>{
    const r=new FileReader();
    r.onload=()=>ok(r.result.split(',')[1]);r.onerror=()=>bad(Error('读取文件失败'));
    r.readAsDataURL(file.slice(offset,offset+1024**2));
   });
   const p=await api('scanUpload',{token,size:String(file.size),name:file.name,offset:String(offset),chunk});
   if(p.result)return p.result;
   token=p.token;
  }
  throw Error('文件传输不完整。');
 }catch(e){if(token)await api('scanUpload',{token,abort:'1'}).catch(()=>{});throw e}
}
window.openScan=function(seed=null){
 let data=[null,null],side=0,index=0,slot=0,view=null,watch=null,pose=null,busy=false;
 const controls=`<div class="sc-line">${button('Forward',icon('FolderOpen')+'导入正扫','primary')}${button('Reverse','导入反扫')}
  ${seed&&!demo?button('Remote','读取当前日志'):''}${button('Example','教学示例')}${button('Clear','清空')}
  <input hidden type="file" id="scFile" accept=".log,.gout,.out"><span id="scInfo" role="status"></span></div>`;
 show(modal,'一维势能面扫描',`<div id="scRoot">${controls}<div id="scMain"></div></div>`,
  `<span class="sc-foot">候选点须进一步优化，并核对虚频振型与 IRC。</span>${button('CSV','导出扫描表')}<button class="btn" data-close>关闭</button>`,'sc-dialog');
 const root=$('#scRoot'),main=$('#scMain'),info=$('#scInfo');
 const live=()=>root.isConnected&&modal.open;
 const stop=()=>{watch?.disconnect();watch=null;pose=view?.snapshot?.()||pose;view?.stop();view=null};
 const observer=new MutationObserver(()=>{if(!live()){stop();observer.disconnect()}});
 observer.observe(modal,{childList:true,attributes:true,attributeFilter:['open']});
 const bind=(id,fn)=>{const b=$('#sc'+id);if(b)b.onclick=fn};
 async function run(fn){
  if(busy||!live())return;
  busy=true;info.textContent='处理中…';root.inert=true;$('#scCSV').disabled=true;
  try{const msg=await fn();if(live())info.textContent=msg||''}
  catch(e){if(live())info.textContent=e.message}
  finally{if(live()){root.inert=false;busy=false;$('#scCSV').disabled=!data.some(Boolean)}}
 }
 function add(d,i){
  if(!live())return;
  if(data.some(x=>x?.example))data=[null,null];
  data[i]=d;side=i;index=0;render();
 }
 for(let i=0;i<2;i++)bind(i?'Reverse':'Forward',()=>{slot=i;$('#scFile').click()});
 $('#scFile').onchange=e=>{
  const file=e.target.files[0];e.target.value='';
  if(file)run(async()=>add(await upload(file,live),slot));
 };
 bind('Remote',()=>run(async()=>{
  const {user,path,job}=seed;
  const req={user,path,...(job?.id?{id:job.id,runKey:job.runKey||''}:{})};
  add((await api('scanRemote',req)).result,0);
 }));
 bind('Example',()=>run(async()=>{const d=await api('scanExample');if(live()){data=d;side=0;index=6;render()}}));
 bind('Clear',()=>{stop();data=[null,null];index=side=0;info.textContent='';render()});
 bind('CSV',()=>{
  const rows=['方向,步号,原子编号,坐标单位,实测值,展开坐标,状态,能量 Eh,相对能量 kcal/mol,局部极大候选,文件 SHA-256'];
  data.forEach((d,k)=>d?.points.forEach(p=>rows.push([roles[k],p.index,d.ids.join(' '),d.unit,p.value,p.x,p.label,p.energy,p.relative,p.peak?'是':'否',d.sha256].join(','))));
  download('ChemQueue-扫描'+(data.some(d=>d?.example)?'示例':'')+'.csv','\uFEFF'+rows.join('\r\n'));
 });
 function move(s,i){
  if(!data[s]?.points[i])return;
  side=s;index=i;update();
 }
 function update(){
  stop();
  const d=data[side],p=d.points[index];
  $('#scPlots').innerHTML=data.map((q,i)=>q?chart(q,i,i===side?index:-1):'').join('');
  for(const graph of root.querySelectorAll('[data-sc-side]'))graph.onclick=e=>{
   const mark=e.target.closest('[data-sc-point]');if(mark)move(+graph.dataset.scSide,+mark.dataset.scPoint);
  };
  $('#scDirection').value=String(side);
  $('#scStep').max=d.points.length-1;$('#scStep').value=index;
  $('#scPrev').disabled=index===0;$('#scNext').disabled=index===d.points.length-1;
  $('#scJump').innerHTML=d.points.map((q,i)=>`<option value="${i}">#${q.index} · ${fmt(q.x)} ${d.unit} · ${q.peak?'极大候选':q.label}</option>`).join('');
  $('#scJump').value=index;
  $('#scDetails').innerHTML=`<div class="sc-line"><h3>${roles[side]} · 点 ${p.index}</h3><b class="${p.peak||!p.ok?'sc-amber':''}">${p.label}${p.peak?' · 极大候选':''}</b></div>
   <p>${metric(d)} ${fmt(p.value)} ${d.unit}　${d.ids.length===4?'展开 '+fmt(p.x)+'°':''}</p>
   <p>${fmt(p.energy,9)} Eh　相对 ${fmt(p.relative)} kcal/mol</p>`;
  const v=$('#scStructure');
  v.innerHTML=p.atoms.length?`<div class="pv-stage"><canvas data-geometry tabindex="0" aria-label="当前扫描结构"></canvas>
   <div class="pv-zoom"><button data-zoom="in">＋</button><button data-zoom="out">−</button><button data-zoom="reset">复位</button></div></div>
   <div class="sc-line"><button class="btn small" id="scXYZ" data-xyz>导出 XYZ</button>${button('ES','发往 ES')}${button('Guess','导出 TS 初猜','primary')}</div>`:
   '<div class="sc-blank">这一点没有可核对的完整结构，已断开曲线。</div>';
  if(!p.atoms.length)return;
  function overlay({g,pts}){
   g.save();g.lineWidth=2;g.strokeStyle='#ef9431';g.setLineDash([5,3]);g.beginPath();
   for(const id of d.ids){const a=pts[id-1];if(a)g.lineTo(a.x,a.y)}
   g.stroke();g.setLineDash([]);g.textAlign='center';g.font='bold 12px Segoe UI';
   for(const id of d.ids){
    const a=pts[id-1];if(!a)continue;
    g.strokeStyle='white';g.lineWidth=3;g.fillStyle='#19403d';
    const label=a.s+id;
    g.strokeText(label,a.x,a.y-a.r-3);g.fillText(label,a.x,a.y-a.r-3);
   }
   g.restore();
  }
  view=window.chemMolecule(v,{coordinates:p.atoms,modes:[],overlay},pose);
  watch=new ResizeObserver(()=>view?.draw());watch.observe(v);
  const xyz=guess=>[String(p.atoms.length),(d.example?'SIMULATION ':'')+(guess?'Unverified TS guess ':'')+names[side]+' scan point '+p.index+' '+(p.ok?'converged':'unverified')+' E='+String(p.energy??'NA')+' Eh',...p.atoms.map(a=>a.join(' '))].join('\n')+'\n';
  const base=(d.example?'demo-':'')+'scan-'+names[side]+'-'+p.index;
  bind('XYZ',()=>download(base+'.xyz',xyz(false)));
  $('#scGuess').disabled=!p.ok;
  bind('Guess',()=>download('TS-guess-'+base+'.xyz',xyz(true)));
  bind('ES',()=>run(async()=>{const r=await api('esStructure',{name:base,xyz:xyz(false)});return r.cancelled?'已取消':r.message||'已交给 ES'}));
 }

 function render(){
  stop();pose=null;
  $('#scCSV').disabled=!data.some(Boolean);
  if(!data.some(Boolean)){
   main.innerHTML='<div class="sc-blank"><h3>从已有的弛豫扫描日志开始</h3><p>按方向导入 Gaussian 的单坐标 ModRedundant 扫描，或 ORCA 的一维弛豫扫描。每份上限 48 MiB。</p><p>支持键长、键角和二面角。请分别提供正扫与反扫日志。</p></div>';return;
  }
  main.innerHTML=`<p class="sc-note">点选曲线查看结构。每个方向单独以最低有效点为零，二面角按扫描顺序展开。缺失及未收敛点不连线。橙点为局部极大候选。
    ${data[0]?.stride*data[1]?.stride>0?'<b class="sc-amber">两份扫描同向，正反扫仅为导入栏位，请核对方向。</b>':''}</p>
   <div class="sc-columns"><div id="scPlots"></div><section id="scSelection">
    <div class="sc-line"><select id="scDirection" class="field" aria-label="扫描方向">${data.map((q,i)=>q?`<option value="${i}">${roles[i]}</option>`:'').join('')}</select>
     <select id="scJump" class="field" aria-label="选择扫描点"></select></div>
    <div id="scDetails"></div><div id="scStructure"></div>
    <div class="sc-line">${button('Prev','上一点')}<input id="scStep" aria-label="浏览扫描点" type="range" min="0">${button('Next','下一点')}</div>
    <p class="sc-note">扫描原子按 1 起编。TS 初猜为未经验证的 XYZ 结构。请先检查参数、振型和反应方向，导出不会提交作业。</p></section></div>`;
  $('#scDirection').onchange=e=>move(+e.target.value,0);
  $('#scJump').onchange=e=>move(side,+e.target.value);
  $('#scStep').oninput=e=>move(side,+e.target.value);
  bind('Prev',()=>move(side,index-1));bind('Next',()=>move(side,index+1));
  update();
 }
 render();
};
})();

