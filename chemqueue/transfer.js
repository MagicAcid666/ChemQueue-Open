/* Remote file transfers are independent of PBS submissions. */
(() => {
  'use strict';
  const chunkSize=1024*1024;
  const remote=(label,user,path)=>`<div class="transfer-source">
    <div class="row">${icon('Server')}<b>${label}</b>${tag(user)}</div>
    <code>${esc(path)}</code></div>`;

  // Encode only one slice at a time, including for large binary files.
  function encode(slice) {
    return new Promise((resolve,reject)=>{
      const reader=new FileReader();
      reader.onload=()=>resolve(reader.result.split(',')[1]);
      reader.onerror=reader.onabort=()=>reject(Error('无法读取本机文件，请检查文件是否发生变化。'));
      reader.readAsDataURL(slice);
    });
  }

  async function sendFile(user,folder,file,stopped,report) {
    const {token}=await api('uploadBegin',{user,folder,name:file.name,size:String(file.size)});
    if(!token)throw Error('无法开始上传，请重新打开远程目录。');
    let finished=false;
    try{
      let offset=0;
      while(offset<file.size){
        if(stopped())return;
        const end=Math.min(offset+chunkSize,file.size);
        const data=await encode(file.slice(offset,end));
        if(stopped())return;
        const result=await api('uploadChunk',{user,token,offset:String(offset),data});
        if(result.received!==end)throw Error('服务器确认的文件长度不符，已停止传输。');
        offset=end;
        report(offset);
      }
      if(stopped())return;
      report(file.size,true);
      const result=await api('uploadFinish',{user,token});
      if(!result?.path||result.size!==file.size)throw Error('未能确认上传结果，请刷新远程目录核实。');
      finished=true;
      return result;
    }finally{
      if(!finished)await api('uploadAbort',{user,token});
    }
  }

  window.openFileUpload=function(user,folder,onDone) {
    show(modal,'上传文件',`${remote('远程目录',user,folder)}
      <input id="uploadFiles" type="file" multiple hidden>
      <button id="uploadPick" autofocus>${icon('Upload')}<b>选择本机文件</b>
        <span class="muted">可多选或拖入文件 · 每个文件最多 1 GiB</span></button>
      <div class="row transfer-head"><b role="status" id="uploadStatus"></b>
        <button id="uploadClear" class="link" hidden>清空</button></div>
      <progress id="uploadProgress" aria-label="当前文件上传进度" value="0" max="1" hidden></progress>
      <div id="uploadList"></div>
      <p class="note" id="uploadHint">仅上传文件，不提交作业，不覆盖同名文件。请勿上传隐藏文件、密钥或其他凭据。</p>
      ${demo?'<p class="warn">离线演示只在本机模拟上传，不连接服务器，也不保存文件内容。</p>':''}`,
      `<button class="btn" id="uploadCancel" hidden>取消上传</button>
       <button class="btn" id="uploadDone" data-close>返回</button>
       <button class="btn primary" id="uploadStart" disabled>${icon('Upload')}${demo?'模拟上传':'开始上传'}</button>`,
      'transfer-upload');
    const input=$('#uploadFiles'),pick=$('#uploadPick'),list=$('#uploadList'),clear=$('#uploadClear');
    const status=$('#uploadStatus'),progress=$('#uploadProgress'),hint=$('#uploadHint');
    const start=$('#uploadStart'),stop=$('#uploadCancel'),done=$('#uploadDone');
    const files=[];
    let running=false,cancelled=false;
    const stopped=()=>cancelled||!modal.open||!list.isConnected;
    function render(){
      start.disabled=clear.hidden=!files.length;
      status.textContent=files.length?`已选 ${files.length} 个文件 · ${bytes(files.reduce((n,f)=>n+f.size,0))}`:'';
      list.innerHTML=files.map((f,i)=>`<div class="transfer-row">
        ${icon('File')}<span><bdi>${esc(f.name)}</bdi><small>${bytes(f.size)}</small></span>
        <button class="icon" data-remove="${i}" aria-label="移除 ${esc(f.name)}">${icon('X')}</button>
        <span class="transfer-state muted" hidden>等待上传</span></div>`).join('');
    }
    function add(selected){
      if(running)return;
      const names=new Set(files.map(f=>f.name)),issues=[];
      for(const file of selected){
        if(file.size>1024*chunkSize)issues.push(file.name+' 超过 1 GiB');
        else if(names.has(file.name))issues.push(file.name+' 已在列表中');
        else {files.push(file);names.add(file.name)}
      }
      modal.querySelector('.error').textContent=issues.length?`未添加 ${issues.length} 个文件，${issues[0]}`:'';
      render();
    }
    input.onchange=()=>{add(input.files);input.value=''};
    pick.onclick=()=>input.click();
    pick.ondragover=e=>{e.preventDefault();pick.classList.add('dragging')};
    pick.ondragleave=()=>pick.classList.remove('dragging');
    pick.ondrop=e=>{
      e.preventDefault();pick.classList.remove('dragging');
      if(Array.from(e.dataTransfer.items).some(item=>item.webkitGetAsEntry?.()?.isDirectory)){
        return fail(modal,Error('请拖入文件，暂不支持上传整个目录。'));
      }
      add(e.dataTransfer.files);
    };
    clear.onclick=()=>{files.length=0;add([])};
    list.onclick=e=>{
      const button=e.target.closest('[data-remove]');
      if(!running&&button){files.splice(Number(button.dataset.remove),1);add([])}
    };
    stop.onclick=()=>{
      cancelled=true;stop.disabled=true;stop.textContent='正在取消…';
      hint.textContent='正在等待当前请求结束。已保存的文件会保留。';
    };
    start.onclick=async()=>{
      if(running||!files.length)return;
      running=true;
      lockBox(modal,true);
      input.disabled=pick.hidden=start.hidden=clear.hidden=done.hidden=true;
      stop.hidden=progress.hidden=false;
      stop.focus();
      modal.querySelector('.error').textContent='';
      hint.textContent='上传过程中请保持窗口打开。取消时会保留已保存的文件。';
      for(const button of list.querySelectorAll('button'))button.remove();
      const states=list.querySelectorAll('.transfer-state');
      for(const el of states)el.hidden=false;
      let saved=0,failed=0;
      try{
        for(const [i,file] of files.entries()){
          const el=states[i];
          if(stopped()){el.textContent='已取消';continue}
          status.textContent=`正在上传第 ${i+1} 个文件，共 ${files.length} 个`;
          progress.value=0;el.textContent='准备中';
          el.scrollIntoView({block:'nearest'});
          try{
            const result=await sendFile(user,folder,file,stopped,(offset,saving)=>{
              progress.value=file.size?offset/file.size:1;
              el.textContent=saving?'正在保存…':Math.floor(progress.value*100)+'%';
            });
            if(!result){el.textContent='已取消';continue}
            el.textContent=demo?'模拟成功':'已上传';
            el.className='transfer-state success';
            el.title=result.path+(result.sha256?'\nSHA-256 '+result.sha256:'');
            saved++;
          }catch(e){
            el.className='transfer-state failure';el.textContent=e.message||'未确认上传结果';
            failed++;
          }
        }
        const count=files.length-saved-failed;
        status.textContent=[(demo?'模拟成功 ':'已上传 ')+saved+' 个',failed&&'失败 '+failed+' 个',count&&'已取消 '+count+' 个'].filter(Boolean).join(' · ');
        hint.hidden=!failed;
        hint.textContent='请检查失败原因和远程目录，重新选择需要上传的文件。';
      }finally{
        files.length=0;
        stop.hidden=progress.hidden=true;
        done.textContent='完成';done.hidden=false;done.classList.add('primary');
        lockBox(modal,false);done.focus();
      }
      if(saved&&onDone){
        try{await onDone()}catch(e){if(modal.open&&list.isConnected)fail(modal,e);else toast(e.message)}
      }
    };
  };

  window.openFormchk=function(user,f,refresh){
    const folder=f.path.slice(0,f.path.lastIndexOf('/')+1);
    const initial=f.name.slice(0,-4)+'.fchk';
    show(modal,'转换检查点',`${remote('远程 .chk 文件',user,f.path)}
      <label class="fieldlabel">输出文件名<input class="field mono" id="fchkName" value="${esc(initial)}" autocomplete="off"></label>
      <div class="note" id="fchkPath"></div>
      <p class="note">使用服务器上的 <code>formchk</code>，输出到同一目录。请确认计算已停止写入。同名文件不会被覆盖。</p>
      <p class="warn" ${demo?'':'hidden'}>离线演示仅模拟转换。</p><div role="status" id="formatStatus"></div>`,
      cancel+`<button class="btn primary" id="formatStart">${demo?'模拟转换':'开始转换'}</button>`,'transfer-upload');
    const input=$('#fchkName'),start=$('#formatStart'),status=$('#formatStatus');
    input.oninput=()=>{
      start.disabled=!/^[^./\\:*?"<>|\s][^/\\:*?"<>|]*\.fchk$/i.test(input.value);
      $('#fchkPath').textContent=start.disabled?'请输入 .fchk 文件名，不含路径。':'将保存到 '+folder+input.value;
    };
    input.oninput();
    start.onclick=async()=>{
      if(start.disabled)return;
      start.disabled=input.disabled=true;lockBox(modal,true);
      modal.querySelector('.error').textContent='';
      status.innerHTML=spin()+' 正在转换，请保持窗口打开…';
      try{
        const r=await api('formchk',{user,path:f.path,name:input.value,size:String(f.size),mtime:String(f.mtime),confirm:folder+input.value});
        if(!start.isConnected)return;
        show(modal,r.demo?'模拟转换完成':'转换完成',`${remote('远程 .fchk 文件',user,r.path)}
          <p class="note">${bytes(r.size)} · ${r.demo?'演示文件，未写入服务器。':'文件已保存在服务器，原始 .chk 保持不变。'}</p>`,
          `<button class="btn" data-close>完成</button>${r.demo?'':'<button class="btn" id="fchkDownload">下载</button><button class="btn" id="fchkES">用 ES 打开</button>'}<button class="btn primary" id="fchkWave">波函数分析</button>`,'transfer-upload');
        $('#fchkWave').onclick=e=>window.openFileDownload(user,r.path,e.currentTarget,'',false,true);
        if(!r.demo){
          $('#fchkDownload').onclick=e=>window.openFileDownload(user,r.path,e.currentTarget);
          $('#fchkES').onclick=e=>window.remoteES(user,r.path,e.currentTarget);
        }
        refresh();
      }catch(e){status.textContent='';if(start.isConnected)fail(modal,e)}
      finally{lockBox(modal,false);start.disabled=input.disabled=false}
    };
  };

  window.openFileDownload=function(user,path,button,downloadName,es=false,wave=false) {
    const renamed=downloadName&&downloadName!==path.split('/').pop();
    const large=Number(button.closest?.('.file-row')?.dataset.bytes)>=3*1024*1024||/\.(?:cube?|fchk|fch|chk)$/i.test(path);
    show(promptBox,wave?'下载到本机并选择波函数分析':es?'下载并用 ES 打开':'下载文件',`${remote('远程文件',user,path)}
      ${renamed?`<p class="note">本机文件名为 <bdi>${esc(downloadName)}</bdi></p>`:''}
      ${demo?'':`<label class="range-opt"><input type="checkbox" id="rangeOpt" ${large?'checked':''}>断点续传 · 下载前核对空间，完成后校验 SHA-256</label>`}
      <button class="transfer-choice" id="downloadDefault" ${prefs.folder?'':'disabled'}>
        ${icon('Download')}<span><b>保存到默认目录</b>
        <small id="downloadFolder">${esc(prefs.folder||'未设置，可在设置中指定默认目录')}</small></span>${icon('ChevronRight')}</button>
      <button class="transfer-choice" id="downloadAs">${icon('FolderOpen')}
        <span><b>本次另选目录</b><small>在本机选择保存位置，默认目录保持不变</small></span>${icon('ChevronRight')}</button>
      <p id="downloadStatus" role="status"></p>
      ${demo?wave?'<p class="warn">离线演示将载入水分子样例，不下载文件。</p>':'<p class="warn">离线演示不下载文件，请连接服务器后使用。</p>':''}`,
      cancel,'transfer-download');
    const normal=$('#downloadDefault'),choose=$('#downloadAs'),status=$('#downloadStatus');
    async function save(op){
      if($('#rangeOpt')?.checked){
        const opt=$('#rangeOpt');
        normal.disabled=choose.disabled=opt.disabled=true;
        promptBox.querySelector('.error').textContent='';
        status.innerHTML=spin()+' 正在核对远程文件和本机空间…';
        try{
          const plan=await api('rangePlan',{user,path,target:wave?'wave':es?'es':'file',where:op.endsWith('As')?'choose':'default'});
          if(!status.isConnected||!promptBox.open)return;
          if(plan)window.rangeDownloads.preview(plan,op.endsWith('As')?'choose':'default');
          else status.textContent='已取消选择，未下载文件。';
        }catch(e){
          if(status.isConnected&&promptBox.open){status.textContent='';fail(promptBox,e)}
        }finally{normal.disabled=!prefs.folder;choose.disabled=opt.disabled=false}
        return;
      }
      normal.disabled=choose.disabled=button.disabled=true;
      lockBox(promptBox,true);
      promptBox.querySelector('.error').textContent='';
      status.innerHTML=spin()+(op.endsWith('As')?' 请选择本机目录，确认后将自动下载…':' 正在下载…');
      try{
        const result=await api(op,{user,path});
        if(!result){status.textContent='已取消选择，未下载文件。';return}
        if(wave){
          promptBox.close();
          if(modal.open)modal.close();
          window.openWave(result);
          return;
        }
        const message=es?[result.message,result.downloaded&&'已保存到 '+result.downloaded].filter(Boolean).join(' '):'已下载到 '+result.path;
        button.disabled=false;
        promptBox.close();
        if(modal.open&&modal.contains(button)){
          const area=modal.querySelector('.error');
          area.textContent=message;area.style.cssText='color:var(--blue);background:var(--soft)';
        }else toast(message);
      }catch(e){status.textContent='';fail(promptBox,e)}
      finally{
        lockBox(promptBox,false);
        normal.disabled=!prefs.folder;choose.disabled=button.disabled=false;
      }
    }
    normal.onclick=()=>save(wave?'waveRemote':es?'esRemote':'download');
    choose.onclick=()=>save(wave?'waveRemoteAs':es?'esRemoteAs':'downloadAs');
  };
})();
