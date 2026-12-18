/* Discrete stationary points. One common, linear energy scale for every path.
 * No inference of shared intermediates or interpolation across missing data. */
(()=>{
 'use strict';
 const ns='http://www.w3.org/2000/svg';
 const font='Arial, "Microsoft YaHei", sans-serif';
 const ink='#132d37',muted='#4e6571',axis='#45606b';
 const palette=['#006f62','#3e559b','#9d4920','#843866','#30688b','#716126'];
 const dashes=['5 4','8 3 2 3','3 3','9 4','6 3 2 3 2 3','2 4'];
 const finite=Number.isFinite;
 const clean=v=>String(v??'').replace(/[\u0000-\u001f\u007f-\u009f\uD800-\uDFFF\uFFFE\uFFFF]/gu,' ').replace(/\s+/g,' ').trim();
 function make(parent,type,props={},content){
  const el=document.createElementNS(ns,type);
  for(const [k,v] of Object.entries(props))el.setAttribute(k,String(v));
  if(content!=null)el.textContent=clean(content);
  if(parent)parent.appendChild(el);
  return el;
 }
 const line=(g,x1,y1,x2,y2,stroke,width,attrs)=>make(g,'line',{x1,y1,x2,y2,stroke,'stroke-width':width,...attrs});
 const text=(g,x,y,s,size=14,weight=400,color=ink,anchor='middle')=>make(g,'text',
  {x,y,'text-anchor':anchor,'font-size':size,'font-weight':weight,fill:color},s);
 const colName=i=>String.fromCharCode(65+i);
 function typesetter(){
  const ctx=document.createElement('canvas').getContext('2d');
  const measure=(s,size=14,weight=400)=>{
   if(!ctx)return Array.from(s).length*size;
   ctx.font=weight+' '+size+'px '+font;
   return ctx.measureText(s).width;
  };
  // Keep labels within their own step. Full labels remain in the SVG title.
  function wrap(s,limit,size,weight=400,count=2){
   const lines=[];
   let row='';
   for(const ch of s){
    if(row&&measure(row+ch,size,weight)>limit){
     if(lines.length===count-1){
      const short=Array.from(row);
      while(short.length&&measure(short.join('')+'…',size,weight)>limit)short.pop();
      lines.push(short.join('')+'…');return lines;
     }
     lines.push(row.trim());row='';
    }
    row+=ch;
   }
   if(row.trim())lines.push(row.trim());
   return lines;
  }
  return {measure,wrap};
 }
 function number(value,precision){
  if(!finite(value))return '—';
  const v=Number(value.toFixed(precision))===0?0:value;
  return (Math.abs(v)>=1e7?v.toExponential(Math.min(precision,4)):v.toFixed(precision)).replace(/-/g,'−');
 }
 function scaleFor(values){
  const min=Math.min(0,...values),max=Math.max(0,...values);
  // Avoid a fictitious spread when every energy is exactly zero.
  if(min===max)return {lo:-1,hi:1,ticks:values.length?[{v:0,label:'0'}]:[]};
  const span=max-min,approx=span/5,base=10**Math.floor(Math.log10(approx));
  const step=[1,2,2.5,5,10].map(k=>k*base).reduce((a,b)=>
   Math.abs(span/b-5)<Math.abs(span/a-5)?b:a);
  const ticks=[];
  if(!finite(step)||step<=0)throw Error('能量数值超出可绘制范围，请核实单位和参考态。');
  for(let i=Math.ceil(min/step-1e-10);i<=Math.floor(max/step+1e-10);i++){
   const v=i*step;
   const label=!i?'0':(step<.00001||Math.abs(v)>=1e7?v.toExponential(2):String(+v.toPrecision(9)));
   ticks.push({v,label:label.replace(/-/g,'−')});
  }
  return {lo:min,hi:max,ticks};
 }
 window.energyGraph=function(options={}){
  const {onSelect}=options;
  const metric=options.metric==='E'?'ΔE':'ΔG';
  const unit=clean(options.unit)||'kcal/mol';
  const precision=Number.isInteger(options.precision)?Math.min(10,Math.max(0,options.precision)):unit==='Eh'?6:1;
  const title=clean(options.title)||'反应能量剖面',subtitle=clean(options.subtitle);
  const {measure,wrap}=typesetter();
  const values=[],targets=[];
  let bar=58,longest=1;
  const channels=(options.channels||[]).map((c,i)=>{
   const steps=(c.steps||[]).map((s,j)=>{
    const valid=finite(s.value),ts=s.kind==='ts';
    if(valid)values.push(s.value);
    const name=clean(s.name)||((ts?'TS':'S')+(j+1));
    const display=ts&&!/‡|^TS/i.test(name)?name+'‡':name;
    const labels=wrap(display,88,14,700);
    const label=number(s.value,precision);
    const barrier=valid&&ts&&j>0&&finite(c.steps[j-1].value)&&finite(s.barrier)?
     metric+'‡ '+number(s.barrier,precision):'';
    bar=Math.max(bar,measure(label,16,700)+10,measure(barrier,13,600)+8,
     ...labels.map(l=>measure(l,14,700)+8));
    return {name,labels,label,valid,barrier,value:s.value,ts};
   });
   longest=Math.max(longest,steps.length);
   return {name:clean(c.name)||'通道 '+colName(i),steps};
  });
  bar=Math.ceil(bar);
  const {lo,hi,ticks}=scaleFor(values);
  const left=Math.ceil(Math.max(31,...ticks.map(t=>measure(t.label,13)))+48),right=26;
  const count=channels.length;
  // Short paths share an axis in adjacent facets. Longer paths stack on the
  // same scale, keeping every step wide enough for its labels and connectors.
  const needs=longest*(bar+42);
  const cols=count>=3&&count%3===0&&needs<=352?3:count>1&&needs<=574?2:1;
  const panel=Math.max(needs,cols===1?632:cols===2?388:315),gutter=30;
  const width=left+cols*panel+(cols-1)*gutter+right;
  const axisLabel=metric+' ('+unit+')';
  const titleLines=wrap(title,width-52,21,700,2),subLines=wrap(subtitle,width-52,13,400,3);
  const [rc,rs]=options.reference||[];
  const ref=channels[rc]?.steps[rs];
  const refText=ref?'零点 · '+(count>1?colName(rc)+' / ':'')+ref.name+(ref.valid?'':'（缺值）'):'零点未指定';
  const refLines=wrap(refText,width-52,13,400,2);
  const headerHeight=20+titleLines.length*27+(subLines.length?4+subLines.length*19:0)+refLines.length*19+12;
  const svg=make(null,'svg',{'font-family':font,'font-size':14,role:'group','aria-label':title+' · '+axisLabel});
  make(svg,'title',{},title);
  make(svg,'desc',{},[subtitle,axisLabel,refText,'各路径共用纵轴标度。能级上方为相对值，过渡态的 ‡ 标注取相邻前态为基准。'].filter(Boolean).join('　'));
  const bg=make(svg,'rect',{x:0,y:0,width,height:1,fill:'#ffffff'});
  const head=make(svg,'g',{'data-layer':'heading'});
  let ty=36;
  titleLines.forEach(s=>{text(head,25,ty,s,21,700,ink,'start');ty+=27});
  if(subLines.length)ty+=4;
  subLines.forEach(s=>{text(head,25,ty-7,s,13,400,muted,'start');ty+=19});
  refLines.forEach(s=>{text(head,25,ty-7,s,13,400,muted,'start');ty+=19});
  line(head,25,headerHeight-3,width-right,headerHeight-3,'#ccdadf',1);
  if(!count)text(svg,width/2,headerHeight+58,'请先添加反应路径',15,400,muted);
  const plotSpan=ticks.length<2?64:cols===1?225:193;
  let top=headerHeight+20;
  for(let row=0;row<count;row+=cols){
   const paths=channels.slice(row,row+cols),n=paths.length;
   const headings=paths.map((c,k)=>wrap((count>1?colName(row+k)+'  ·  ':'')+c.name,panel-43,16,700,2));
   const blank=paths.some(c=>c.steps.some(s=>!s.valid));
   const start=top+Math.max(1,...headings.map(h=>h.length))*21+6;
   const bottom=start+plotSpan+106;
   const y=v=>start+53+(hi-v)/(hi-lo)*plotSpan;
   const center=(start+bottom)/2;
   const axes=make(svg,'g',{'data-layer':'axis'});
   if(values.length){
    const label=text(axes,26,center,axisLabel,15,700);
    label.setAttribute('transform','rotate(-90 26 '+center+')');
    line(axes,left,start,left,bottom,axis,1.25);
    for(const tick of ticks){
     const y0=y(tick.v);
     line(axes,left-5,y0,left,y0,axis,1.15);
     text(axes,left-10,y0+4.5,tick.label,13,400,muted,'end');
    }
   }
   paths.forEach((channel,k)=>{
    const i=row+k,color=palette[i%palette.length],x0=left+k*(panel+gutter),x1=x0+panel;
    const group=make(svg,'g',{'data-path':i});
    make(group,'title',{},channel.name);
    line(group,x0+3,top+5,x0+27,top+5,color,3.4);
    headings[k].forEach((s,a)=>text(group,x0+35,top+10+21*a,s,16,700,color,'start'));
    for(const tick of ticks){
     const y0=y(tick.v);
     if(tick.v===0)line(axes,x0,y0,x1,y0,'#96adb4',1.1,{'stroke-dasharray':'3 5'});
     else line(axes,x0,y0,x1,y0,'#e3ebed',.85);
    }
    if(k>0)line(axes,x0-gutter/2,top-3,x0-gutter/2,bottom,'#d5e0e3',1);
    line(axes,x0,bottom,x1,bottom,axis,1.15);
    make(axes,'path',{d:'M'+(x1-8)+' '+(bottom-4)+'l8 4 -8 4',stroke:axis,'stroke-width':1.15,fill:'none'});
    text(axes,x0+panel/2,bottom+(blank?81:28),'Reaction progress',15,400,ink);
    if(!channel.steps.length){
     text(group,x0+panel/2,center,'暂无步骤',14,400,muted);
     return;
    }
    const pitch=panel/channel.steps.length;
    const x=j=>x0+(j+.5)*pitch;
    const connections=make(group,'g',{'data-layer':'connections'});
    for(let j=1;j<channel.steps.length;j++){
     const a=channel.steps[j-1],b=channel.steps[j];
     if(a.valid&&b.valid)line(connections,x(j-1)+bar/2,y(a.value),x(j)-bar/2,y(b.value),color,1.4,
      {'stroke-dasharray':dashes[i%dashes.length],opacity:.92});
    }
    channel.steps.forEach((s,j)=>{
     const cx=x(j),cy=s.valid?y(s.value):bottom+8;
     const node=make(group,'g',{'data-channel':i,'data-step':j,'data-kind':s.ts?'ts':'min'});
     const info=[channel.name,s.name,s.ts?'过渡态':'',s.valid?metric+' '+s.label+' '+unit:'能量缺失',
      s.barrier?s.barrier+' '+unit+'（相对 '+channel.steps[j-1].name+'）':''].filter(Boolean).join('　');
     make(node,'title',{},info);
     if(s.valid){
      // Mask gridlines directly behind labels. The bar itself never moves.
      const rise=s.barrier?45:27;
      make(node,'rect',{x:cx-bar/2,y:cy-rise,width:bar,height:rise+20*s.labels.length+6,fill:'#fff'});
      line(node,cx-bar/2,cy,cx+bar/2,cy,color,3.7,{'data-level':s.value});
      text(node,cx,cy-10,s.label,16,700,ink);
      if(s.barrier)text(node,cx,cy-31,s.barrier,13,600,color);
      s.labels.forEach((l,a)=>text(node,cx,cy+21+18*a,l,14,700,color));
     }else{
      text(node,cx,cy+10,'缺值',12,400,muted);
      s.labels.forEach((l,a)=>text(node,cx,cy+28+17*a,l,14,700,muted));
     }
     targets.push({node,info,i,j,cx,cy,rise:s.valid?(s.barrier?48:30):5,
      drop:s.valid?9+19*s.labels.length:17+18*s.labels.length});
    });
   });
   top=bottom+(blank?120:68);
  }
  const height=Math.ceil(count?top-21:headerHeight+110);
  svg.setAttribute('viewBox','0 0 '+width+' '+height);
  svg.setAttribute('width',width);
  svg.setAttribute('height',height);
  bg.setAttribute('height',height);
  // Snapshot only presentation elements, before adding keyboard focus and
  // pointer feedback. Host style and third-party DOM edits never reach export.
  const xml=new XMLSerializer().serializeToString(svg);
  if(typeof onSelect==='function')for(const t of targets){
   const {node,info,i,j,cx,cy,rise,drop}=t;
   node.setAttribute('role','button');
   node.setAttribute('tabindex','0');
   node.setAttribute('aria-label',info+'　查看来源');
   node.setAttribute('cursor','pointer');
   const box=make(node,'rect',{x:cx-bar/2-5,y:cy-rise,width:bar+10,height:rise+drop,rx:5,
    fill:'transparent','pointer-events':'all',stroke:'none','stroke-width':1.5});
   const highlight=()=>box.setAttribute('stroke',node.matches(':focus,:hover')?palette[i%palette.length]:'none');
   for(const name of ['focus','blur','mouseenter','mouseleave'])node.addEventListener(name,highlight);
   node.addEventListener('click',()=>onSelect(i,j));
   node.addEventListener('keydown',e=>{
    if(e.key==='Enter'||e.key===' '){
     e.preventDefault();
     if(!e.repeat)onSelect(i,j);
    }
   });
  }
  return {svg,serialize:()=>'<?xml version="1.0" encoding="UTF-8"?>\n'+xml};
 };
})();
