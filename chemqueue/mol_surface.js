// Orthographic ball-and-stick rasterizer. Surface depth and normals come from
// the sphere / finite cylinder equations in view space, including intersections.
(()=>{
'use strict';
const palette={
 H:0xffffff,He:0xd9ffff,Li:0xcc80ff,Be:0xc2ff00,B:0xffb5b5,C:0x686d76,N:0x3050f8,O:0xff2525,F:0x85db43,Ne:0xb3e3f5,
 Na:0xab5cf2,Mg:0x8aff00,Al:0xbfa6a6,Si:0xf0c8a0,P:0xff8000,S:0xffde23,Cl:0x29d326,Ar:0x80d1e3,K:0x8f40d4,
 Ca:0x3dff00,Sc:0xe6e6e6,Ti:0xbfc2c7,V:0xa6a6ab,Cr:0x8a99c7,Mn:0x9c7ac7,Fe:0xe06633,Co:0xf090a0,Ni:0x50d050,
 Cu:0xc88033,Zn:0x7d80b0,Ga:0xc28f8f,Ge:0x668f8f,As:0xbd80e3,Se:0xffa100,Br:0xa62929,Kr:0x5cb8d1,Rb:0x702eb0,
 Sr:0x00ff00,Zr:0x94e0e0,Mo:0x54b5b5,Ru:0x248f8f,Rh:0x0a7d8c,Pd:0x4e98b3,Ag:0xc0c0c0,Cd:0xffd98f,Sn:0x668080,
 Sb:0x9e63b5,Te:0xd47a00,I:0x940094,Xe:0x429eb0,Cs:0x57178f,Ba:0x00c900,W:0x2194d6,Os:0x266696,Ir:0x175487,
 Pt:0xd0d0e0,Au:0xffc629,Hg:0xb8b8d0,Pb:0x575961
};
// Approximate display radii in angstroms. See THIRD_PARTY_NOTICES.md for references. These values are never used for bond or charge analysis.
const radii={H:1.2,He:1.4,Li:1.82,Be:1.53,B:1.92,C:1.7,N:1.55,O:1.52,F:1.47,Ne:1.54,Na:2.27,Mg:1.73,
 Al:1.84,Si:2.1,P:1.8,S:1.8,Cl:1.75,Ar:1.88,K:2.75,Ca:2.31,Ni:1.63,Cu:1.4,Zn:1.39,Se:1.9,Br:1.85,
 Kr:2.02,Pd:1.63,Ag:1.72,I:1.98,Xe:2.16,Pt:1.75,Au:1.66,Hg:1.55};
function radius(symbol,mode){
 const r=radii[symbol]||1.85;
 return mode==='space'?r:mode==='stick'?.185:r*.265;
}
window.chemSurface=function(){
 const scratch=document.createElement('canvas'),ctx=scratch.getContext('2d');
 let image,depth,owner,pixels,W,H,ratio;
 function shade(i,z,x,y,n,color,id){
   if(depth[i]>=z)return;
   depth[i]=z;owner[i]=id;
   // Soft key above the left shoulder, cool fill and two specular lobes.
   const light=Math.max(0,-.408*x-.542*y+.734*n);
   const half=Math.max(0,-.219*x-.291*y+.931*n);
   const h2=half*half,h4=h2*h2,h8=h4*h4,h16=h8*h8,h32=h16*h16;
   const rim=(1-n)*(1-n);
   const base=.34+.63*light+.095*n+.086*Math.max(0,x+.42*y);
   const shine=123*h32*h16+23*h8+rim*20;
   const p=i*4;
   pixels[p]=(color>>16)*base+shine;
   pixels[p+1]=((color>>8)&255)*base+shine+3*rim;
   pixels[p+2]=(color&255)*base+shine+8*(1-light);
   pixels[p+3]=255;
 }
 function sphere(p,i){
   const {x,y,z,r,color}=p;
   const y0=Math.max(0,Math.ceil(y-r)),y1=Math.min(H-1,Math.floor(y+r));
   for(let v=y0;v<=y1;v++){
     const b=v-y,half2=r*r-b*b,dx=Math.sqrt(half2);
     const x0=Math.max(0,Math.ceil(x-dx)),x1=Math.min(W-1,Math.floor(x+dx));
     for(let u=x0;u<=x1;u++){
       const a=u-x,c=Math.sqrt(Math.max(0,half2-a*a));
       shade(v*W+u,z+c,a/r,b/r,c/r,color,i);
     }
   }
 }
 function rod(a,b,r){
   const dx=b.x-a.x,dy=b.y-a.y,dz=b.z-a.z,d=Math.hypot(dx,dy);
   if(d<.001)return;
   const len=Math.hypot(d,dz),ux=dx/d,uy=dy/d,slope=dz/len,cos=d/len;
   // Scan the shorter direction around the projected segment, not its entire box.
   const vertical=Math.abs(dy)>Math.abs(dx);
   const x0=vertical?a.y:a.x,y0=vertical?a.x:a.y;
   const step=vertical?dy:dx,skew=(vertical?dx:dy)/step,pad=r*Math.hypot(1,skew);
   const lo=Math.max(0,Math.ceil(x0+Math.min(0,step)-r));
   const hi=Math.min((vertical?H:W)-1,Math.floor(x0+Math.max(0,step)+r));
   for(let i=lo;i<=hi;i++){
     const mid=y0+(i-x0)*skew;
     const start=Math.max(0,Math.ceil(mid-pad)),end=Math.min((vertical?W:H)-1,Math.floor(mid+pad));
     for(let j=start;j<=end;j++){
       const x=(vertical?j:i)-a.x,y=(vertical?i:j)-a.y;
       const cross=y*ux-x*uy,q=r*r-cross*cross;if(q<=0)continue;
       const height=Math.sqrt(q),along=x*ux+y*uy;
       const frac=(along+slope*height)/d;
       if(frac<0||frac>1)continue;
       const shift=-height*slope;
       shade(vertical?i*W+j:j*W+i,a.z+frac*dz+height*cos,(shift*ux-cross*uy)/r,
             (shift*uy+cross*ux)/r,height*cos/r,frac<.5?a.color:b.color,-1);
     }
   }
 }
 function render(g,w,h,points,edges,scale,mode){
   ratio=Math.min(2,Math.sqrt(1250000/(w*h)));
   W=Math.ceil(w*ratio);H=Math.ceil(h*ratio);
   if(!image||image.width!==W||image.height!==H){
     scratch.width=W;scratch.height=H;
     image=ctx.createImageData(W,H);pixels=image.data;
     depth=new Float32Array(W*H);owner=new Int16Array(W*H);
   }
   pixels.fill(0);depth.fill(-Infinity);owner.fill(-1);
   const px=scale*ratio;
   const pts=points.map(p=>({x:p.x*ratio-.5,y:p.y*ratio-.5,z:p.z*px,r:p.r*ratio,color:p.color??palette[p.s]??0x5cb7bf}));
   pts.forEach(sphere);
   if(mode!=='space'){
     const thick=Math.max(.75*ratio,px*(mode==='stick'?.185:.135));
     for(const [i,j] of edges)rod(pts[i],pts[j],thick);
   }
   ctx.putImageData(image,0,0);
   g.drawImage(scratch,0,0,w,h);
 }
 function pick(x,y){
   if(!owner||x<0||y<0||x*ratio>=W||y*ratio>=H)return -1;
   return owner[Math.floor(y*ratio)*W+Math.floor(x*ratio)];
 }
 return {render,pick,radius};
};
})();

