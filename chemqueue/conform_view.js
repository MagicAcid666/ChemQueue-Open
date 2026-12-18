// One camera, one origin and one scale for both fitted conformers.
// Coordinates are never independently re-centred or fitted by this viewer.
(()=>{
'use strict';
const edgeR={H:.31,B:.84,C:.76,N:.71,O:.66,F:.57,Al:1.21,Si:1.11,P:1.07,S:1.05,Cl:1.02,Se:1.20,Br:1.20,I:1.39};
const tint=[0x0096ca,0xff6a37],ink=['#006e73','#af510b'],bright=['#4bd4fa','#ffae72'];
const distance=(a,b)=>Math.hypot(a[1]-b[1],a[2]-b[2],a[3]-b[3]);
function edges(atoms){
 const out=[];
 for(let i=1;i<atoms.length;i++)for(let j=0;j<i;j++){
  const a=atoms[i],b=atoms[j],r=edgeR[a[0]]+edgeR[b[0]],d=distance(a,b);
  if(d>.35&&d<=1.22*r)out.push([i,j]);
 }
 return out;
}
function rotate([x,y,z],yaw,pitch,roll){
 const a=x*Math.cos(yaw)+z*Math.sin(yaw),b=z*Math.cos(yaw)-x*Math.sin(yaw);
 const c=y*Math.cos(pitch)-b*Math.sin(pitch),d=b*Math.cos(pitch)+y*Math.sin(pitch);
 return [a*Math.cos(roll)-c*Math.sin(roll),c*Math.cos(roll)+a*Math.sin(roll),d];
}
// Accumulate rotations about screen axes, keeping the original structure intact.
const turn=(matrix,x,y,z=0)=>matrix.map(v=>rotate(v,x,y,z));
const unit=[[1,0,0],[0,1,0],[0,0,1]];
function transform(point,matrix){
 return [0,1,2].map(i=>point[0]*matrix[0][i]+point[1]*matrix[1][i]+point[2]*matrix[2][i]);
}
function projection(model,matrix,w,h,radii){
 let rx=0,ry=0;
 const views=model.map(row=>row.map((a,i)=>{
   const p=transform(a,matrix);
   rx=Math.max(rx,Math.abs(p[0])+radii[i]);
   ry=Math.max(ry,Math.abs(p[1])+radii[i]);
   return p;
 }));
 const scale=Math.max(.1,Math.min((w-25)/(rx*2),(h-24)/(ry*2)));
 return {views,scale};
}
function startPose(model,w,h,radii){
 // Prioritize visible bonds, displacements, and a good in-frame fit.
 let score=-Infinity,pose=unit;
 const n=model[0].length;
 for(const y of [0,.27,-.32,.62,-.87,1.27])for(const p of [.18,-.38,.6,-.96,1.44]){
   let matrix=turn(unit,y,p);
   let xx=0,xy=0,yy=0;
   for(const a of model[0]){
    const [x,y]=transform(a,matrix);
    xx+=x*x;xy+=x*y;yy+=y*y;
   }
   if(xx+yy>1e-8)matrix=turn(matrix,0,0,-.5*Math.atan2(2*xy,xx-yy));
   const {views,scale}=projection(model,matrix,w,h,radii);
   let penalty=0,signal=0;
   for(let i=0;i<n;i++){
    signal+=Math.hypot(views[0][i][0]-views[1][i][0],views[0][i][1]-views[1][i][1]);
    for(const v of views)for(let j=Math.max(0,i-80);j<i;j++){
     const q=Math.hypot(v[i][0]-v[j][0],v[i][1]-v[j][1])/(radii[i]+radii[j]);
     penalty+=Math.max(0,1.3-q)**2;
    }
   }
   const rank=(1+Math.min(.35,signal/n))*(scale**.45)/(1+penalty/n);
   if(rank>score){score=rank;pose=matrix}
 }
 return pose;
}
function setup(canvas,w,h){
 const r=Math.min(2,window.devicePixelRatio||1);
 const width=Math.round(w*r),height=Math.round(h*r);
 if(canvas.width!==width||canvas.height!==height){canvas.width=width;canvas.height=height}
 const g=canvas.getContext('2d');
 g.setTransform(width/w,0,0,height/h,0,0);
 g.clearRect(0,0,w,h);
 return g;
}
function annotate(g,points,ids,side,w,h,palette){
 const placed=[];
 g.save();
 g.font='600 11px Segoe UI, sans-serif';g.textBaseline='middle';g.textAlign='center';
 for(const id of ids){
  const a=points.find(p=>p.id===id);
  if(!a||a.x<0||a.x>w||a.y<0||a.y>h)continue;
  g.strokeStyle=palette[side];g.lineWidth=1.8;
  g.beginPath();g.arc(a.x,a.y,a.r+3,0,Math.PI*2);g.stroke();
  const label=a.s+a.number,half=Math.ceil(g.measureText(label).width/2)+5;
  let best=Infinity,cx,cy;
  for(const turn of [-1,1,0,-2,2,-3,3,4]){
   const dx=Math.sin(turn*Math.PI/4),dy=-Math.cos(turn*Math.PI/4);
   const x=a.x+dx*(a.r+half+5),y=a.y+dy*(a.r+15);
   if(x<half+1||x>w-half-1||y<10||y>h-10)continue;
   let penalty=placed.some(b=>Math.abs(b.x-x)<b.half+half+4&&Math.abs(b.y-y)<20)?1000:0;
   for(const b of points)if(Math.abs(b.x-x)<b.r+half&&Math.abs(b.y-y)<b.r+10)penalty++;
   if(penalty<best){best=penalty;cx=x;cy=y}
  }
  if(best>=1000)continue;
  placed.push({x:cx,y:cy,half});
  g.fillStyle=ink[side];
  g.beginPath();g.roundRect(cx-half,cy-8,2*half,16,4);g.fill();
  g.fillStyle='white';g.fillText(label,cx,cy);
 }
 g.restore();
}
function selectedOverlay(g,points,ids,palette){
 g.save();
 for(const id of ids){
  const a=points[0].find(p=>p.id===id),b=points[1].find(p=>p.id===id);
  if(!a||!b)continue;
  const distance=Math.hypot(a.x-b.x,a.y-b.y);
  if(distance>a.r+b.r+8){
   g.strokeStyle='#8193a3';g.setLineDash([3,3]);g.lineWidth=1.2;
   g.beginPath();g.moveTo(a.x,a.y);g.lineTo(b.x,b.y);g.stroke();g.setLineDash([]);
  }
  for(const [i,p] of [a,b].entries()){
   g.strokeStyle=palette[i];g.lineWidth=2;
   g.beginPath();
   const angle=distance<4?Math.PI:0;
   g.arc(p.x,p.y,p.r+3,i*angle,Math.PI*2-(1-i)*angle);g.stroke();
  }
 }
 g.restore();
}
const markup='<div class="cfv-tabs" role="group" aria-label="结构视图">'+
 ['A','叠合','B'].map((s,i)=>'<button type="button" data-cfv-tab="'+i+'" aria-pressed="'+(i===1)+'">'+s+'</button>').join('')+'</div>'+
 '<div class="cfv-grid">'+['A','叠合','B'].map((s,i)=>
 '<div class="cfv-pane" data-cfv-pane="'+i+'"><div class="cfv-txt">'+
 (i===1?'<b>叠合</b><span><i></i>A　<i></i>B　投影重叠呈灰色</span>':'<b>'+s+'</b><span></span>')+
 '</div><canvas tabindex="0" aria-label="'+s+' 三维视图，方向键旋转，加减键缩放，回车选择原子"></canvas></div>').join('')+
 '</div><div class="cfv-tools"><div class="cfv-style" role="group" aria-label="分子显示方式">'+
 '<button type="button" data-cfv-style="ball" aria-pressed="true">球棍</button><button type="button" data-cfv-style="stick" aria-pressed="false">棒状</button>'+
 '<button type="button" data-cfv-style="space" aria-pressed="false">空间填充</button></div>'+
 '<label><input type="checkbox" data-cfv-h checked>显示氢</label><span class="cfv-value" aria-live="polite"></span>'+
 '<span class="cfv-help">拖动旋转，滚轮缩放，连线按距离估算</span><button type="button" data-cfv-reset>重置视角</button></div>';

window.conformView=function(container,left,fit,labels=[]){
 const root=document.createElement('div');
 root.className='cfv';
 root.dataset.show='1';
 container.replaceChildren(root);
 const right=fit?.aligned,order=fit?.order,n=left?.length;
 if(!n||!Array.isArray(right)||right.length!==n||!Array.isArray(order)||order.length!==n||
    new Set(order).size!==n||order.some(i=>!Number.isInteger(i)||i<1||i>n)||
    [left,right].some(row=>row.some(a=>!Array.isArray(a)||a.length!==4||!a.slice(1).every(Number.isFinite)))){
  root.textContent='没有可对照的原子映射';
  return {destroy:()=>root.remove(),draw(){},highlight(){}};
 }
 root.innerHTML=markup;
 const all=s=>[...root.querySelectorAll(s)],canvases=all('canvas');
 const [hide]=all('[data-cfv-h]'),[note]=all('.cfv-value');
 for(const i of [0,1]){
   const title=all('.cfv-txt span')[2*i];
   title.textContent=title.title=labels[i]||'构象 '+(i+1);
 }
 const sides=[left,right],surface=sides.map(()=>window.chemSurface());
 const scratch=document.createElement('canvas');
 let matrix=null,zoom=1,mode='ball',ids=[],drag=null,frame=0,closed=false;
 let rows,model,bonds,points,visible,width,height;
 hide.disabled=!left.some(a=>a[0]==='H')||left.every(a=>a[0]==='H');
 const request=()=>{if(!closed&&!frame)frame=requestAnimationFrame(draw)};
 function selectAtoms(){
   visible=left.map((a,i)=>i).filter(i=>hide.checked||left[i][0]!=='H');
   rows=sides.map(row=>visible.map(i=>row[i]));
   const center=[1,2,3].map(k=>rows.reduce((s,a)=>s+a.reduce((b,p)=>b+p[k],0),0)/(2*visible.length));
   model=rows.map(row=>row.map(a=>center.map((v,k)=>a[k+1]-v)));
   bonds=rows.map(edges);
 }
 function draw(){
   if(frame)cancelAnimationFrame(frame);
   frame=0;
   if(closed||!root.isConnected)return;
   const shown=canvases.filter(c=>c.clientWidth&&c.clientHeight);
   if(!shown.length)return;
   width=Math.min(...shown.map(c=>c.clientWidth));height=Math.min(...shown.map(c=>c.clientHeight));
   const w=width,h=height,radii=rows[0].map(p=>surface[0].radius(p[0],mode));
   if(!matrix)matrix=startPose(model,w,h,radii);
   const view=projection(model,matrix,w,h,radii),scale=view.scale*zoom;
   const palette=root.closest('.dark')?bright:ink;
   points=view.views.map((row,k)=>row.map(([x,y,z],i)=>({
     x:w/2+scale*x,y:h/2-scale*y,z,r:Math.max(1.25,radii[i]*scale),
     s:rows[k][i][0],id:visible[i]+1,number:k?order[visible[i]]:visible[i]+1
   })));
   for(let k=0;k<2;k++){
     const canvas=canvases[2*k];if(!canvas.clientWidth)continue;
     const g=setup(canvas,w,h);
     surface[k].render(g,w,h,points[k],bonds[k],scale,mode);
     annotate(g,points[k],ids,k,w,h,palette);
   }
   if(canvases[1].clientWidth){
     const g=setup(canvases[1],w,h),back=setup(scratch,w,h);
     // Give both objects full opacity outside their shared projection;
     // an exact overlap mixes the same lighting from each into neutral gray.
     for(const k of [0,1]){
       const tinted=points[k].map(p=>({...p,color:tint[k]}));
       surface[k].render(k?back:g,w,h,tinted,bonds[k],scale,mode);
     }
     g.save();
     g.globalAlpha=.5;g.drawImage(scratch,0,0,w,h);
     g.globalAlpha=1;g.globalCompositeOperation='destination-over';
     g.drawImage(scratch,0,0,w,h);g.restore();
     selectedOverlay(g,points,ids,palette);
   }
 }
 function highlight(list=[]){
   if(closed)return;
   ids=[...new Set(list)].filter(i=>Number.isInteger(i)&&i>=1&&i<=n);
   if(!hide.checked&&ids.some(i=>left[i-1][0]==='H')){hide.checked=true;selectAtoms()}
   const i=ids[0]-1;
   note.textContent=ids.length===1?'A '+left[i][0]+(i+1)+' ↔ B '+right[i][0]+order[i]+' · 位移 '+distance(left[i],right[i]).toFixed(3)+' Å':
     ids.length?'已标出 '+ids.length+' 对原子':'点击原子查看位移';
   request();
 }
 function choose(id){
   highlight([id]);
   container.dispatchEvent(new CustomEvent('conformpick',{bubbles:true,detail:{id}}));
 }
 function reset(){matrix=null;zoom=1;request()}
 function magnify(f){zoom=Math.min(7,Math.max(.25,zoom*f));request()}
 hide.onchange=()=>{selectAtoms();highlight(ids.filter(id=>hide.checked||left[id-1][0]!=='H'))};
 all('[data-cfv-reset]')[0].onclick=reset;
 for(const b of all('[data-cfv-style]'))b.onclick=()=>{
   mode=b.dataset.cfvStyle;
   all('[data-cfv-style]').forEach(node=>node.setAttribute('aria-pressed',String(node===b)));
   request();
 };
 for(const b of all('[data-cfv-tab]'))b.onclick=()=>{
   root.dataset.show=b.dataset.cfvTab;
   all('[data-cfv-tab]').forEach(node=>node.setAttribute('aria-pressed',String(node===b)));
   request();
 };
 function pick(which,x,y){
   if(!points)return;
   const list=[];
   for(const k of which===1?[0,1]:[which/2]){
    const pos=surface[k].pick(x,y),p=points[k][pos];
    if(p)list.push({id:p.id,d:Math.hypot(p.x-x,p.y-y)/p.r});
   }
   if(list.length)choose(list.sort((a,b)=>a.d-b.d)[0].id);
 }
 for(const [which,c] of canvases.entries()){
   c.onpointerdown=e=>{
     if(e.button!==0||drag)return;
     drag={id:e.pointerId,x:e.clientX,y:e.clientY,moved:false};
     c.setPointerCapture(e.pointerId);
   };
   c.onpointermove=e=>{
     if(!drag||drag.id!==e.pointerId||!matrix)return;
     const dx=e.clientX-drag.x,dy=e.clientY-drag.y;
     if(!drag.moved&&Math.hypot(dx,dy)<4)return;
     drag.moved=true;
     matrix=e.shiftKey?turn(matrix,0,0,-dx*.012):turn(matrix,dx*.012,dy*.012);
     drag.x=e.clientX;drag.y=e.clientY;request();
   };
   c.onpointercancel=c.onlostpointercapture=e=>{if(drag?.id===e.pointerId)drag=null};
   c.onpointerup=e=>{
     if(!drag||drag.id!==e.pointerId)return;
     const click=!drag.moved&&Math.hypot(e.clientX-drag.x,e.clientY-drag.y)<4;
     drag=null;
     if(click){
       if(frame)draw();
       const r=c.getBoundingClientRect();
       pick(which,(e.clientX-r.left)*width/r.width,(e.clientY-r.top)*height/r.height);
     }
   };
   c.addEventListener('wheel',e=>{
     e.preventDefault();
     magnify(Math.exp(-.0015*e.deltaY*(e.deltaMode===1?16:1)));
   },{passive:false});
   c.onkeydown=e=>{
    const key=e.key,m=matrix||unit;
    if(key==='ArrowUp'||key==='ArrowDown')matrix=turn(m,0,key==='ArrowUp'?-.12:.12);
    else if(key==='ArrowLeft'||key==='ArrowRight')matrix=turn(m,key==='ArrowLeft'?-.12:.12,0);
    else if(key==='+'||key==='=')magnify(1.14);
    else if(key==='-')magnify(1/1.14);
    else if(key==='Home')reset();
    else if(key==='Enter')choose(visible[(visible.indexOf(ids[0]-1)+1)%visible.length]+1);
    else return;
    e.preventDefault();request();
   };
 }
 const observer=new ResizeObserver(request);
 canvases.forEach(c=>observer.observe(c));
 selectAtoms();highlight([]);draw();
 return {draw,highlight,destroy(){
   closed=true;observer.disconnect();cancelAnimationFrame(frame);
   root.remove();
   surface.length=0;
   for(const c of [scratch,...canvases])c.width=c.height=1;
 }};
};
})();

