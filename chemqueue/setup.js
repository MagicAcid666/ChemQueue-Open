'use strict';
const $=id=>document.getElementById(id),form=$('profile'),field=k=>form.elements.namedItem(k);
const key=location.hash.slice(1)||sessionStorage.getItem('chemqueueOpenKey');
if(key)sessionStorage.setItem('chemqueueOpenKey',key);
history.replaceState(null,'','/setup');
let model,editing='',heartbeat,baseline='',saving=false;
const fields=()=>Array.from(form.elements).filter(f=>f.name);
const snapshot=()=>JSON.stringify(fields().map(f=>f.type==='checkbox'?f.checked:f.value));
const edited=()=>!!baseline&&snapshot()!==baseline;
function mayLeave(){
 return !saving&&(!edited()||confirm('连接信息尚未保存。放弃本次编辑？'));
}
async function api(op,args={}){
 const r=await fetch('/api',{method:'POST',headers:{'Content-Type':'application/json','X-Lab-Key':key||''},body:JSON.stringify({op,...args}),keepalive:op==='presence'});
 if(!r.ok)throw Error('会话已失效，请从软件重新打开。');
 const result=await r.json();
 if(result.error)throw Error(result.error);
 return result.data;
}
function message(text,error=false){$('message').className=error?'error':'';$('message').textContent=text}
function failed(e){message(e.message,true)}
function sync(){
 $('path').hidden=field('authMode').value==='password';
 form.querySelector('fieldset').hidden=field('scheduler').value==='files';
}
function edit(p){
 form.reset();editing=p?.id||'';
 for(const k of ['id','host','port','username','scheduler'])field(k).disabled=!!editing;
 if(p)for(const [k,v] of Object.entries(p)){
  if(k==='enabled')continue;
  if(field(k).type==='checkbox')field(k).checked=v;else field(k).value=v;
 }
 $('title').textContent=editing?'编辑 '+editing+' · 更换服务器请新建连接':'新连接';
 $('remove').hidden=!editing;
 for(const b of $('sites').querySelectorAll('button'))b.classList.toggle('on',b.dataset.site===editing);
 sync();baseline=snapshot();message('');
}
async function refresh(choose,{keepForm=false,pending=new Map(),revision}={}){
 model=await api('profilesRead');
 const concurrent=revision&&model.revision!==revision;
 if(model.version) document.title='ChemQueue Open v'+model.version+' · 服务器设置';
 if(model.browserManaged&&!heartbeat){
  const tab=crypto.randomUUID().replaceAll('-','');
  const ping=state=>api('presence',{tab,state}).catch(()=>{});
  ping('alive');heartbeat=setInterval(()=>ping('alive'),25000);
  addEventListener('pagehide',e=>ping(e.persisted?'frozen':'left'));
 }
 $('enter').disabled=!model.active&&!model.items.some(p=>p.enabled);
 $('add').disabled=model.items.length>=32;
 if(model.active){
  $('hint').textContent='控制台正在运行。配置变更将在完整退出并重新启动软件后生效。移除连接会保留本机历史。';
  $('enter').textContent='返回控制台';
 }
 $('sites').replaceChildren();
 for(const p of model.items){
  const b=document.createElement('button'),sub=document.createElement('small');
  b.dataset.site=p.id;b.textContent=p.id;sub.textContent=p.username+' @ '+p.host+' · '+p.scheduler;
  const row=document.createElement('div'),box=document.createElement('input');
  row.className='site';box.type='checkbox';box.checked=concurrent?p.enabled:(pending.get(p.id)??p.enabled);box.value=p.id;
  box.setAttribute('aria-label','启用 '+p.id);box.onchange=()=>{message('');countSites()};
  b.append(sub);b.onclick=()=>{if(mayLeave())edit(p)};row.append(box,b);$('sites').append(row);
 }
 countSites();
 if(keepForm&&!concurrent){
  for(const b of $('sites').querySelectorAll('button'))b.classList.toggle('on',b.dataset.site===editing);
 }else edit(model.items.find(x=>x.id===choose));
 if(concurrent)throw Error('其他窗口也更新了连接，已重新载入，请核对配置。');
}
const selected=()=>Array.from($('sites').querySelectorAll('input:checked'),i=>i.value);
function countSites(){
 const list=selected(),dirty=model.items.some(p=>list.includes(p.id)!==p.enabled);
 $('scopeCount').textContent='已选 '+list.length+' / '+model.items.length+' 台';
 $('applySites').disabled=!dirty||!list.length;
 $('enter').disabled=dirty||(!model.active&&!list.length);
 $('selectNote').textContent=!list.length&&model.items.length?'请至少选择一台服务器。':dirty?'点击「应用选择」保存。已运行的控制台重启后生效。':'勾选要启用的服务器。取消勾选会保留配置和历史。';
}
$('applySites').onclick=()=>change('profileSelect',{selected:JSON.stringify(selected())});
$('add').onclick=()=>{if(mayLeave()){edit();field('id').focus()}};
form.addEventListener('input',()=>message(''));
field('authMode').onchange=field('scheduler').onchange=sync;
async function change(op,args){
 if(!model||saving)return;
 const keepForm=op==='profileSelect',pending=new Map();
 if(!keepForm){
  const list=selected();
  for(const p of model.items)if(list.includes(p.id)!==p.enabled)pending.set(p.id,!p.enabled);
 }
 saving=true;
 document.querySelector('main').inert=true;
 $('enter').disabled=true;
 $('save').disabled=$('remove').disabled=true;
 try{
  const revision=await api(op,{...args,revision:model.revision});
  await refresh(args.profile?JSON.parse(args.profile).id:'',{keepForm,pending,revision});
  const result=keepForm?'选择已应用。':op==='profileDelete'?'已移除连接。':'连接已保存。';
  const dirty=model.items.some(p=>selected().includes(p.id)!==p.enabled);
  message(result+(edited()?'右侧编辑仍需点「保存连接」。':dirty?'服务器勾选尚未应用。':model.active?'完整重启软件后生效。':selected().length?'可继续添加或进入控制台。':'请添加或启用服务器。'));
 }catch(e){failed(e)}finally{
  saving=false;document.querySelector('main').inert=false;
  $('save').disabled=$('remove').disabled=false;countSites();
 }
}
form.onsubmit=e=>{
 e.preventDefault();
 const p={};
 for(const f of form.elements)if(f.name)p[f.name]=f.type==='number'?f.valueAsNumber:f.type==='checkbox'?f.checked:f.value.trim();
 if(!editing&&model.items.some(x=>x.id.toLowerCase()===p.id.toLowerCase()))return message('该别名已存在，请从列表选择或使用新名称。',true);
 if(p.authMode==='password')p.keyFile='';
 change('profileSave',{profile:JSON.stringify(p)});
};
$('remove').onclick=()=>{if(editing&&confirm('从本机移除连接 '+editing+'？保留历史记录和远程文件。'))change('profileDelete',{id:editing})};
$('enter').onclick=async()=>{
 if(!mayLeave())return;
 try{
  if(!model.active)await api('profilesStart',{revision:model.revision});
  location.replace('/#'+key);
 }catch(e){failed(e)}
};
refresh().catch(failed);
