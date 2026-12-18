/* A rectangular, filterable table. Keep additive quantities on state rows
 * only. A source can participate in many states, scans and ensembles. */
(()=>{
 'use strict';
 const has=(obj,k)=>obj!=null&&Object.prototype.hasOwnProperty.call(obj,k);
 const list=v=>Array.isArray(v)?v.join(' ｜ '):v;
 const yes=v=>v===true?'是':v===false?'否':'';
 const stateName=v=>v==='atm'?'1 atm':v==='M'||v==='1M'?'1 mol/L':v==='native'?'原标准态':v;
 function cell(v){
  if(v==null||v==='')return '';
  // Only actual numbers are safe to write unquoted (including negative E).
  if(typeof v==='number')return Number.isFinite(v)?String(v):'';
  let s=String(v).replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]+/gu,' ');
  // Quoting protects the CSV structure but does not disable spreadsheet
  // formulas. Check invisible prefixes and full-width signs as well.
  if(/^[\s\p{Cf}]*[=+@-]/u.test(s.normalize('NFKC')))s="'"+s;
  return '"'+s.replaceAll('"','""')+'"';
 }
 const fields={
  type:'记录类型',dataset:'数据类别',temperatureType:'温度类型',temperature:'温度 (K)',
  channelIndex:'通道序号',channel:'通道',stepIndex:'状态序号',step:'状态',kind:'驻点类型',zero:'指定零点',
  unit:'相对能及能垒单位',deltaE:'ΔE',deltaG:'ΔG',forwardE:'正向 ΔE‡',forwardG:'正向 ΔG‡',
  reverseE:'逆向 ΔE‡',reverseG:'逆向 ΔG‡',energy:'状态总 E (Eh)',gibbs:'状态总 G (Eh)',
  issues:'问题',warnings:'提醒',part:'组分序号',count:'计量系数',member:'构象序号',
  deg:'简并度',weight:'组分内构象权重 (0–1)',id:'来源 ID',name:'来源名称',
  target:'标准态处理',reference:'零点位置',title:'图名',origin:'来源类别',user:'服务器账号',job:'作业 ID',
  runKey:'作业运行标识',fingerprint:'日志 SHA-256',manual:'手工核对（原值 → 采用值）',
  program:'程序',energyKind:'能量类型',method:'方法',basis:'基组',solvent:'溶剂设置',
  dispersion:'色散设置',thermal:'热化学处理',standard:'来源标准态',sourceTemperature:'来源温度 (K)',
  pressure:'来源压力 (atm)',composition:'元素组成',charge:'电荷',multiplicity:'自旋多重度',
  freqOK:'频率已核实',imaginary:'虚频 (cm⁻¹)',sourceEnergy:'来源 E (Eh)',enthalpy:'来源 H (Eh)',sourceGibbs:'来源 G (Eh)'
 };
 const pairFields={
  formula:'组合公式',pairId:'配对指纹 SHA-256',pairTarget:'配对目标',deviation:'最大原子偏差 (Å)',
  batch:'批次号',folder:'作业目录名',manifest:'归档清单 SHA-256',optName:'优化日志',optHash:'优化日志 SHA-256',
  freqName:'频率日志',freqHash:'频率日志 SHA-256',freqKind:'频率能量类型',freqMethod:'频率方法',
  freqBasis:'频率基组',freqSolvent:'频率溶剂设置',freqDispersion:'频率色散设置',
  freqTemperature:'频率原始温度 (K)',freqPressure:'频率原始压力 (atm)',freqStandard:'频率原始标准态',
  freqThermal:'频率热化学处理',freqE:'频率 E (Eh)',freqH:'频率 H (Eh)',freqG:'频率 G (Eh)',
  spName:'单点日志',spHash:'单点日志 SHA-256',spKind:'单点能量类型',spMethod:'单点方法',
  spBasis:'单点基组',spSolvent:'单点溶剂设置',spDispersion:'单点色散设置',spE:'单点 E (Eh)',
  correction:'频率 G − 频率 E (Eh)',combinedG:'组合 G (Eh，原始条件)'
 };
 function sourceRow(src,id){
  const manual=src.manual||{},job=src.job||{};
  const row={type:'来源',id,origin:src.origin,user:job.user,job:job.id,runKey:job.runKey,
   fingerprint:src.fingerprint,issues:src.issue,warnings:list(src.warnings)};
  const edits=[];
  const label=v=>v==null||v===''?'未提供':String(v);
  // Explicit allowlist: no coordinates, raw logs, credentials or file paths.
  for(const k of ['name','program','energyKind','method','basis','solvent','dispersion','thermal',
   'standard','temperature','pressure','composition','charge','multiplicity','freqOK','imaginary',
   'energy','enthalpy','gibbs']){
   const col=({temperature:'sourceTemperature',energy:'sourceEnergy',gibbs:'sourceGibbs'})[k]||k;
   const show=v=>k==='standard'?stateName(v):k==='freqOK'?yes(v):
    k==='imaginary'?(Array.isArray(v)&&v.length===1?v[0]:list(v)):v;
   const changed=has(manual,k);
   row[col]=show(changed?manual[k]:src[k]);
   if(changed)edits.push(fields[col]+' '+label(show(src[k]))+' → '+label(row[col]));
  }
  row.manual=list(edits);
  if(src.pair){
   // Keep the constituent log hashes separate from the derived fingerprint.
   // The source row reports the native G, before concentration or temperature adjustments.
   const {opt,freq,sp,target,deviation}=src.pair,remote=src.pair.remote||{};
   const nameOnly=v=>typeof v==='string'?v.split(/[\\/]/).pop():'';
   Object.assign(row,{
    fingerprint:'',pairId:src.fingerprint,formula:'E单点 + (G频率 − E频率)',
    pairTarget:target==='ts'?'过渡态':'稳定态',deviation,
    batch:remote.batch,folder:nameOnly(remote.folder),manifest:remote.manifest,
    optName:nameOnly(opt.name),optHash:opt.sha256,
    freqName:nameOnly(freq.name),freqHash:freq.sha256,freqKind:freq.energyKind,
    freqMethod:freq.method,freqBasis:freq.basis,freqSolvent:freq.solvent,freqDispersion:freq.dispersion,
    freqTemperature:freq.temperature,freqPressure:freq.pressure,freqStandard:stateName(freq.standard),
    freqThermal:freq.thermal,freqE:freq.energy,freqH:freq.enthalpy,freqG:freq.gibbs,
    spName:nameOnly(sp.name),spHash:sp.sha256,spKind:sp.energyKind,spMethod:sp.method,
    spBasis:sp.basis,spSolvent:sp.solvent,spDispersion:sp.dispersion,spE:sp.energy,
    correction:Number.isFinite(freq.gibbs)&&Number.isFinite(freq.energy)?freq.gibbs-freq.energy:null,
    combinedG:src.gibbs
   });
  }
  return row;
 }
 window.energyCSV=function(result,sources,plan={},example=false){
  const [rc,rs]=result.reference;
  const ref=result.channels[rc],reference=(rc+1)+'/'+(rs+1)+' '+ref.name+' · '+ref.steps[rs].name;
  const unit=result.unit,target=stateName(result.standard);
  const common={dataset:example?'教学示例':'计算数据'};
  // Preserve the original CSV schema when none of the used inputs is a pair.
  const paired=result.channels.some(c=>c.steps.some(s=>s.parts.some(p=>p.members.some(m=>sources[m.id]?.pair))));
  const q=result.qh;
  const columns=paired?{...fields,...pairFields}:{...fields};
  if(q){
   Object.assign(columns,{
    scheme:'低频校正',cutoff:'原频率阈值 (cm⁻¹)',scale:'振动缩放因子',concentration:'目标浓度 (mol/L)',
    baseG:'未校正状态 G (Eh)',baseRel:'未校正 ΔG',baseF:'未校正正向 ΔG‡',baseR:'未校正逆向 ΔG‡',
    vibHash:'振动来源 SHA-256',positive:'正频数',low:'受校正频率 (cm⁻¹)',rawG:'同标准态原 G (Eh)',
    correctedG:'同标准态校正 G (Eh)',scalePart:'缩放贡献 (Eh)',entropyPart:'低频熵贡献 (Eh)',
    pathDeg:'路径简并度',gap0:'未校正 ΔΔG‡',gap1:'校正 ΔΔG‡',fraction0:'未校正首步比例 (0–1)',
    fraction1:'校正首步比例 (0–1)',assumption:'竞争通道假设'
   });
   Object.assign(common,{scheme:q.config.method,cutoff:q.config.cutoff,scale:q.config.scale});
  }
  const keys=Object.keys(columns);
  const rows=[Object.values(columns).map(cell).join(',')];
  function append(data){
   const row={...common,...data};
   rows.push(keys.map(k=>cell(row[k])).join(','));
  }
  const used=new Map(),profiles=[result,...(result.scan||[])];
  profiles.forEach((profile,index)=>{
   const temp={temperatureType:index?'扫描 '+index:'原始',temperature:profile.temperature};
   append({...temp,type:'温度条件',unit,target,reference,title:plan.title,
    issues:list(profile.issues),warnings:list(profile.warnings)});
   profile.channels.forEach((channel,ci)=>{
    channel.steps.forEach((s,si)=>{
     const loc={...temp,temperature:has(s,'temperature')?s.temperature:temp.temperature,
                channelIndex:ci+1,channel:channel.name,stepIndex:si+1,step:s.name};
     append({...loc,type:'状态',kind:s.kind==='ts'?'过渡态':'稳定态',zero:yes(ci===rc&&si===rs),
      unit,target,reference,energy:s.energy,gibbs:s.gibbs,deltaE:s.deltaE,deltaG:s.deltaG,
      forwardE:s.forwardE,forwardG:s.forwardG,reverseE:s.reverseE,reverseG:s.reverseG,
      baseG:s.baseline?.gibbs,baseRel:s.baseline?.deltaG,baseF:s.baseline?.forwardG,baseR:s.baseline?.reverseG,
      issues:list(s.issues),warnings:list(s.warnings)});
     s.parts.forEach((part,pi)=>{
      const details={...loc,type:'组分构象',part:pi+1,count:part.count};
      if(!part.members.length)append(details);
      part.members.forEach((m,mi)=>{
       if(!used.has(m.id)){
        if(!has(sources,m.id))throw Error('来源已变更，请重新计算后导出。');
        used.set(m.id,sourceRow(sources[m.id],m.id));
       }
       append({...details,member:mi+1,deg:m.deg,weight:m.weight,id:m.id,name:used.get(m.id).name});
      });
     });
    });
   });
  });
  for(const row of used.values()){
   const info=q?.sources[row.id];
   if(info?.issue)row.issues=[row.issues,info.issue].filter(Boolean).join(' ｜ ');
   else if(info)Object.assign(row,{vibHash:info.sha256,positive:info.positive,low:list(info.low),
    concentration:info.concentration,rawG:info.before,correctedG:info.after,scalePart:info.scaleDelta,
    entropyPart:info.entropyDelta,target:stateName(info.standard)});
   append(row);
  }
  if(q){
   const {rows,issue,temperature}=q.competition;
   const assumptions='共同起点平行竞争，首步决定分支，指前因子和传输系数相同。ΔΔG‡ 相对各自最低势垒。比例不代表实验产率。';
   if(issue)append({type:'首步竞争待核实',issues:issue});
   else rows.forEach((r,i)=>append({type:'首步竞争',temperature,unit,target,channelIndex:i+1,
    channel:r.name,step:r.ts,pathDeg:r.deg,baseF:r.before,forwardG:r.after,gap0:r.deltaBefore,
    gap1:r.deltaAfter,fraction0:r.shareBefore,fraction1:r.shareAfter,assumption:assumptions}));
  }
  return '\uFEFF'+rows.join('\r\n')+'\r\n';
 };
 window.energyCSV.cell=cell;
})();
