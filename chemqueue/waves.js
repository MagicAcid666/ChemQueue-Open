/* The server accepts native file selection tokens only. Browser code never sends an executable or script. */
(()=>{
'use strict';
const modes={
 interactive:['交互分析','Multiwfn','在独立窗口使用完整菜单，分析副本保留在本次目录。'],
 structure:['分子结构','VMD','从检查点提取原子和坐标，VMD 根据距离推测成键。'],
 mo:['分子轨道','± 等值面','按指定轨道编号生成两种颜色的正、负等值面。'],
 density:['电子密度','密度等值面','显示电子密度等值面，默认 0.001 a.u.。'],
 esp:['静电势','密度面着色','在密度等值面映射静电势。蓝色为低值、红色为高值，色阶 ±0.05 a.u.，超出范围会饱和。'],
 cube:['载入格点','VMD','载入结构和体数据，在 VMD 中选择表示方式。']
};
let source=null;
window.openWave=async function(selected){
 if(selected)source=selected;
 show(modal,'波函数分析与可视化',`<section id="waveRoot">
 <div class="wv-tools"><strong>Multiwfn</strong><span id="wvMulti">检测中</span><i></i><strong>VMD</strong><span id="wvVmd">检测中</span>
 <button class="btn small" id="openWavePath">${icon('Layers')}沿反应路径比较</button></div>
 ${demo?'<p class="warn">离线演示使用水分子样例，不读写本地文件或启动外部程序。</p>':''}
 <div class="wv-source"><div id="wvInput"></div><button class="btn small" id="wvPick">${icon('FolderOpen')}选择本地文件</button></div>
 <div id="wvConfig" hidden>
 <div id="wvModes" role="group" aria-label="分析方式"></div>
 <div class="wv-fields"><label id="wvIndex">轨道编号<input id="wvOrb" class="field" inputmode="numeric" type="number" min="1" max="999999" step="1" placeholder="从 1 开始"></label>
 <label id="wvLevel">等值面数值 (a.u.)<input id="wvIso" type="number" class="field" min="0" step="any" max="100"></label>
 <label id="wvShow"><input type="checkbox" id="wvAuto" checked>完成后打开 VMD</label></div>
 <p class="note" id="wvHint"></p></div>
 <section hidden id="wvJob" aria-live="polite"></section>
 <details class="wv-help"><summary>文件位置与计算说明</summary>
 <p>原文件保持不变。选中的文件仅用于本机分析。每次分析创建独立目录，包含输入摘要及本次结果。会话中可从这里重新打开最近一项，历史文件可在下方路径查找。</p>
 <code id="wvRootPath"></code>
 <p>自动分析使用中等网格，约 51 万点、2 线程、最长 15 分钟。静电势需两份格点文件，较大体系建议使用交互分析。可在生成期间关闭面板，退出整个程序会停止自动分析。交互窗口独立运行。</p></details>
 </section>`,cancel+'<button class="btn primary" id="wvStart" disabled>开始分析</button>','wide wv-dialog');
 const root=$('#waveRoot'),live=()=>modal.open&&root.isConnected;
 $('#openWavePath').onclick=()=>window.openWavePath(source?.kind==='fchk'?source:null);
 const pick=$('#wvPick'),start=$('#wvStart'),orb=$('#wvOrb'),iso=$('#wvIso'),auto=$('#wvAuto'),box=$('#wvJob');
 let mode,info,busy=false,timer,last='',error=modal.querySelector('.error');
 const isCube=()=>source?.kind==='cube';
 const automatic=()=>!isCube()&&['mo','density','esp'].includes(mode);
 const level=()=>['mo','density','esp'].includes(mode);
 const valid=()=>source&&info&&!busy&&info.job?.state!=='running'&&
  (!(automatic()||mode==='interactive')||info.multi)&&
  (mode==='interactive'||automatic()&&!auto.checked||info.vmd)&&
  (!(automatic()&&mode==='mo')||/^[1-9][0-9]{0,5}$/.test(orb.value))&&
  (!level()||+iso.value>0&&+iso.value<=100);
 function update(){
  start.disabled=!valid();pick.disabled=busy;
  start.textContent=mode==='interactive'?'打开 Multiwfn':automatic()?(auto.checked?'生成并用 VMD 查看':'生成 Cube'):'用 VMD 查看';
 }
 function configure(next){
  mode=next;
  for(const b of root.querySelectorAll('[data-wmode]'))b.setAttribute('aria-pressed',b.dataset.wmode===mode);
  $('#wvIndex').hidden=!(automatic()&&mode==='mo');$('#wvLevel').hidden=!level();
  $('#wvShow').hidden=!automatic();iso.value=mode==='mo'?'0.03':'0.001';
  let note=modes[mode][2];
  if(isCube()&&level())note='请确认所选 Cube 储存的是'+(mode==='mo'?'轨道振幅，将显示正负两面。':'电子密度，将显示单一等值面。');
  if(automatic()&&mode==='mo')note+=' 编号以 Multiwfn 为准，开壳层请先核对自旋与顺序。';
  if(mode==='esp')note+=' 计算完整空间的电势，可能较慢。';
  $('#wvHint').textContent=note;
  update();
 }
 function file(){
  $('#wvInput').innerHTML=source?`<b>${esc(source.name)}</b><small>${source.atoms} 个原子 · ${bytes(source.size)}</small><small>${esc(source.path)}</small>`:
   '<b>选择格式化检查点或格点文件</b><small>.fchk　.fch　.cub　.cube</small><small>也可在远程文件中选择“波函数”。</small>';
  $('#wvConfig').hidden=!source;
  if(!source){update();return}
  const options=isCube()?['cube','mo','density']:['interactive','structure','mo','density','esp'];
  $('#wvModes').innerHTML=options.map(k=>`<button data-wmode="${k}"><b>${modes[k][0]}</b><small>${modes[k][1]}</small></button>`).join('');
  orb.value='';
  configure(options[0]);
 }
 function display(){
  const j=info.job;
  box.hidden=!j;
  if(!j||JSON.stringify(j)===last)return;
  last=JSON.stringify(j);
  const running=j.state==='running',done=j.state==='done';
  const title={done:'已处理',running:'处理中',failed:'未完成',cancelled:'已取消'}[j.state];
  box.innerHTML=`<div class="wv-top"><b>${running?spin():''} ${modes[j.mode][0]}${j.orbital?' #'+j.orbital:''} · ${esc(j.name)}</b><strong class="${j.state}">${title}</strong></div>
  <p>${esc(j.message)}</p>
  ${j.files.length?`<small>${j.files.map(esc).join('　')}</small>`:''}
  ${j.folder?`<code>${esc(j.folder)}</code>`:''}
  <div class="wv-actions">${running&&['mo','density','esp'].includes(j.mode)?'<button class="link" id="wvStop">取消分析</button>':''}
  ${!running&&j.folder?'<button class="link" id="wvFolder">打开结果目录</button>':''}
  ${done&&j.folder&&j.mode!=='interactive'&&info.vmd?'<button class="link" id="wvView">用 VMD 查看</button>':''}</div>`;
  for(const [name,op] of [['wvStop','waveCancel'],['wvView','waveView'],['wvFolder','waveFolder']]){
   const b=$('#'+name);if(!b)continue;
   b.onclick=async()=>{b.disabled=true;try{await api(op,{id:j.id});if(op==='waveCancel')b.textContent='正在取消…'}
    catch(e){if(live())fail(modal,e)}finally{if(op!=='waveCancel')b.disabled=false}};
  }
 }
 async function refresh(){
  clearTimeout(timer);
  if(!live())return;
  try{
   const reply=await api('waveStatus');
   if(!live())return;
   info=reply;
   for(const [selector,enabled] of [['#wvMulti',info.multi],['#wvVmd',info.vmd]]){
    const label=$(selector);
    label.textContent=demo?'演示':enabled?'已就绪':'未找到';
    label.classList.toggle('ready',enabled);
   }
   $('#wvRootPath').textContent=info.root;
   display();update();
   if(info.job?.state==='running')timer=setTimeout(refresh,1100);
  }catch(e){if(live())fail(modal,e)}
 }
 pick.onclick=async()=>{
  busy=true;update();error.textContent='';
  try{
   const f=await api('wavePick');
   if(live()&&f){source=f;file()}
  }catch(e){if(live())fail(modal,e)}
  finally{busy=false;if(live())update()}
 };
 $('#wvModes').onclick=e=>{
  const b=e.target.closest('[data-wmode]');
  if(b&&!busy){configure(b.dataset.wmode);error.textContent=''}
 };
 orb.oninput=iso.oninput=auto.onchange=update;
 start.onclick=async()=>{
  if(!valid())return;
  busy=true;update();error.textContent='';
  try{
   await api('waveStart',{token:source.token,mode,orbital:orb.value,iso:iso.value,view:auto.checked?'1':'0'});
   if(live())await refresh();
  }catch(e){if(live())fail(modal,e)}
  finally{busy=false;if(live())update()}
 };
 file();await refresh();
};
})();

