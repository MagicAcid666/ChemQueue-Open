"""Review Gaussian failures locally. This module has no file writer or submission path."""
import re
import secrets
import chem
import retry


# The guidance follows the Gaussian SCF and Opt option semantics.
# https://theochem.mercer.edu/chm295/g09ur/k_scf.htm
# https://gaussian.com/opt/
_GUIDES = {
    'scf': ('SCF 未收敛', '先核对电荷、多重度、初猜与原子间距。可试用 XQC，在常规 SCF 未收敛时加用二次收敛步骤。计算时间可能增加。'),
    'steps': ('优化达到步数上限', '检查末尾能量和力是否趋于收敛。若结构合理且仍有改善，可提高 Opt 的 MaxCycle。'),
    'internal': ('内坐标构建失败', '检查接近共线的键角、断键及约束。普通无约束优化可尝试笛卡尔坐标。'),
    'memory': ('内存分配异常', '核对 PBS 的内存上限、节点可用量和程序需求。可按计划申请量的 85% 设置 %Mem。请另行确认 PBS 申请值及队列限制。'),
    'disk': ('写入或配额异常', '核对临时目录、磁盘剩余容量和用户配额，确认计算目录可写，再决定是否重算。'),
    'syntax': ('输入格式或关键词异常', '检查 QPErr 附近的报错位置、关键词拼写、括号、段落空行和程序版本。'),
    'charge': ('电荷或多重度异常', '核对体系电子数、价态和目标自旋态，必要时确认片段电荷和多重度。'),
    'path': ('依赖文件异常', '核对检查点、基组文件与作业工作目录，确认文件完整、路径正确且能被读取。'),
    'other': ('需要人工排查', '请对照末尾日志和 PBS 错误输出，核对作业时限、资源配额及最终结构。'),
    'normal': ('日志显示正常结束', '请再核对收敛条件和目标结构。'),
    'orca': ('检测到 ORCA 计算', '本助手的输入修改只适用于 Gaussian，请查看 ORCA 日志及对应输入。'),
    'empty': ('等待日志', '导入或粘贴 Gaussian 日志末尾，尽量包含具体报错和终止标记。'),
}
_MODES = ('scf','steps','internal','memory')
_MATCH = (
    ('SCF 未收敛','scf'), ('步数上限','steps'), ('内坐标','internal'), ('内存','memory'),
    ('写入失败','disk'), ('关键词','syntax'), ('电荷、自旋','charge'), ('文件访问','path')
)


def _diagnosis(j,log):
    r=j.get('report') or {}
    if log.strip():
        if len(log.encode('utf-8'))>512*1024 or '\x00' in log:
            raise ValueError('请使用不超过 512 KiB 的纯文本日志末尾。')
        r=chem.analyze(log)
        # Many copied fragments omit the final Lnk1e line. Limit inference
        # to the latest segment after reliable run boundaries.
        if r['status'] not in ('normal','error'):
            fragment=re.split(r'(?im)^[ \t]*(?:entering gaussian system|normal termination of gaussian|--link1--|link1:|scf done:|step number|standard orientation:)',log)[-1]
            if fragment.strip():
                probe=chem._diagnose(fragment.splitlines(),0)
                if any(token in probe for token,_ in _MATCH):
                    r['diagnosis']=probe
    msg=r.get('diagnosis') or ''
    if r.get('program')=='ORCA':
        code='orca'
    elif r.get('status')=='normal':
        code='normal'
    elif not r and not j.get('flag'):
        code='empty'
    else:
        code=next((code for token,code in _MATCH if token in msg),'other')
    title,hint=_GUIDES[code]
    steps=max([0]+[s for s in (r.get('maxSteps'),r.get('steps')) if isinstance(s,int)])
    return dict(code=code,title=title,hint=hint,detail=msg,canDraft=code in _MODES,steps=steps)


def _source(text):
    if not text.strip() or len(text.encode('utf-8'))>1024*1024:
        raise ValueError('请提供非空、最大 1 MiB 的 Gaussian 输入。')
    if re.search(r'[\0-\x08\x0b\x0c\x0e-\x1f\x7f\ufffd]',text):
        raise ValueError('输入文件中存在不可识别的字符，请检查编码。')
    return text.removeprefix('\ufeff').replace('\r\n','\n').replace('\r','\n')


def _keyword(route,key,mode,steps):
    # Match whole, top-level Gaussian keywords, including multiline options.
    matches=[]
    depth=0
    for tok in re.finditer(r'[()]|(?<![A-Za-z0-9_])'+key+r'\b',route,re.I):
        if tok[0]=='(':
            depth+=1
        elif tok[0]==')':
            depth-=1
        elif depth==0:
            matches.append(tok)
        if depth<0:
            raise ValueError('路线中的括号不匹配，请人工核对。')
    if depth or len(matches)>1:
        raise ValueError('路线括号不匹配或关键词重复，请人工核对。')
    start=end=len(route)
    options=[]
    if matches:
        start=matches[0].start()
        end=matches[0].end()
        if start and route[start-1] not in '# \t\n':
            raise ValueError('该关键词的上下文需要人工核对。')
        expr=re.match(r'\s*(?:=\s*)?(\([^()]*\)|[a-zA-Z0-9_-]+(?:\s*=\s*\d+)?)',route[end:],re.I)
        suffix=route[end:].lstrip()
        if suffix.startswith(('=', '(')):
            if not expr or expr.end()+end<len(route) and not route[expr.end()+end].isspace():
                raise ValueError('该关键词包含复杂选项，请人工核对。')
            end+=expr.end()
            options=[part.strip() for part in expr[1].strip('()').split(',')]
            if not all(re.fullmatch(r'[a-zA-Z0-9_-]+(?:\s*=\s*[a-zA-Z0-9_.+-]+)?',s) for s in options):
                raise ValueError('该关键词包含无法可靠解析的选项。')
        elif end<len(route) and not route[end].isspace():
            raise ValueError('该关键词的格式需要人工核对。')
    elif key=='Opt':
        raise ValueError('原路线未找到 Opt，无法确认优化类型。')
    names=[o.partition('=')[0].strip().lower() for o in options]
    if mode=='scf':
        if re.search(r'(?i)(?:^|[#\s])ro\w+',route) or any(n not in {
                'tight','verytight','conver','convergence','maxcycle','maxcycles','direct','novaracc',
                'varacc','nosymm','nodiag','noincfock','noinc','incfock','conventional'} for n in names):
            raise ValueError('检测到限制性开壳层或已有特定 SCF 算法。请人工核对 XQC 的兼容性。')
        options.append('XQC')
    elif mode=='internal':
        if any(n not in {'tight','verytight','loose','calcfc','calcall','maxcycle','maxcycles','maxstep','ts','noeigentest'} for n in names):
            raise ValueError('当前 Opt 设置可能包含约束或指定坐标系，请人工核对。')
        options.append('Cartesian')
    else:
        found=[i for i,n in enumerate(names) if n in ('maxcycle','maxcycles','maxcyc')]
        if len(found)>1:
            raise ValueError('输入中有重复的优化步数设置。')
        if found:
            raw=options[found[0]].partition('=')[2].strip()
            if not re.fullmatch(r'\d{1,5}',raw):
                raise ValueError('无法识别原优化步数。')
            steps=max(steps,int(raw))
        target=max(200,steps*2)
        if target>5000:
            raise ValueError('现有优化步数较大，建议人工检查收敛趋势。')
        item='MaxCycle='+str(target)
        if found:
            options[found[0]]=item
        else:
            options.append(item)
    value=key+'='+('('+','.join(options)+')' if len(options)>1 or '=' in options[0] else options[0])
    return route[:start]+('' if matches else '\n')+value+route[end:]


def _draft(source,diag,memory,manual=False):
    text=_source(source)
    if not diag['canDraft'] and (not manual or diag['code'] in ('normal','orca','empty')):
        raise ValueError('没有足够依据修改此输入，请先核对错误类型。')
    if re.search(r'(?im)^[ \t]*(?:@|--link1--|!|\\)',text):
        raise ValueError('多段 Link1、注释和外部引用请逐项人工核对。')
    rows=text.split('\n')
    i=0
    while i<len(rows) and not rows[i].strip():
        i+=1
    header={}
    while i<len(rows) and rows[i].lstrip().startswith('%'):
        m=re.fullmatch(r'\s*%(chk|mem|nprocshared|nproc)\s*=\s*(\S+)\s*',rows[i],re.I)
        if not m or m[1].lower() in header:
            raise ValueError('仅支持单一 %Chk、%Mem 及核数指令，其他 Link 0 参数请人工核对。')
        if m[1].lower().startswith('nproc') and (not re.fullmatch(r'[1-9]\d*',m[2]) or
                any(k.startswith('nproc') for k in header)):
            raise ValueError('请先核对重复或无效的核数指令。')
        if (m[1].lower()=='mem' and (manual or diag['code']!='memory')
                and not re.fullmatch(r'[1-9]\d*[kmgt]?[bw]?',m[2],re.I)):
            raise ValueError('请先核对原有 %Mem 指令。')
        header[m[1].lower()]=(i,m[2])
        i+=1
    if i>=len(rows) or not rows[i].lstrip().startswith('#'):
        raise ValueError('未找到以 # 开头的 Gaussian 路线。')
    first=i
    while i<len(rows) and rows[i].strip():
        i+=1
    route='\n'.join(rows[first:i])
    if len(route)>8000 or '!' in route or re.search(
            r'(?i)(external|restart|allcheck|checkp|chkbas|readfc|readisotopes|readguess|oldchk|'
            r'\b(?:t?check|chk)\b|guess\s*=?\s*\(?[^)]*?\bread\b|qst[23]|oniom|iop\s*\()',
            ' '.join(route.split())):
        raise ValueError('复杂路线、检查点依赖或外部程序需要人工核对。')
    tail='\n'.join(rows[i+1:])
    parts=re.split(r'\n[ \t]*\n',tail,maxsplit=2)
    if len(parts)<2 or not parts[0].strip() or not re.match(r'^[ \t]*[+-]?\d+[ \t]+[1-9]\d*[ \t]*\n',parts[1]) or len(parts[1].strip().splitlines())<2:
        raise ValueError('请提供含标题、电荷、多重度和分子坐标的完整单段输入。')
    if re.search(r'(?m)^[ \t]*[%#]',tail):
        raise ValueError('路线之后出现了其他指令，请人工核对。')
    changes=[]
    def change(before,after):
        changes.append(dict(before=before,after=after))
    if 'chk' in header:
        k,chk=header['chk']
        if not re.fullmatch(r'[a-zA-Z0-9_+.-]+\.chk',chk,re.I):
            raise ValueError('检查点路径需要人工核对。')
        new='%Chk=retry_'+secrets.token_hex(6)+'.chk'
        change(rows[k],new)
        rows[k]=new
    mode='manual' if manual else diag['code']
    if mode=='memory':
        if not re.fullmatch(r'[1-9][0-9]{0,3}',memory) or int(memory)>8192:
            raise ValueError('请填写计划向 PBS 申请的整数内存，范围 1–8192 GiB。')
        new='%Mem='+str(int(memory)*1024*85//100)+'MB'
        if 'mem' in header:
            k=header['mem'][0]
            if re.sub(r'\s+','',rows[k]).lower()==new.lower():
                raise ValueError('%Mem 已是目标值，请另行核对 PBS 限制和程序需求。')
            change(rows[k],new)
            rows[k]=new
        else:
            change('',new)
            rows.insert(first,new)
    elif not manual:
        if mode=='internal':
            number=r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[EeDd][+-]?\d+)?'
            if re.search(r'(?i)modred|gic|freeze|scan|redundant|z-matrix|geom\s*[=(]',route) or (
                    len(parts)>2 and parts[2].strip()) or not all(
                    re.fullmatch(r'\s*(?:[A-Za-z]{1,2}|\d{1,3})(?:\s+'+number+r'){3}\s*',line)
                    for line in parts[1].strip().splitlines()[1:]):
                raise ValueError('只有无约束的普通直角坐标输入可切换坐标系，请人工检查约束和附加段。')
        new=_keyword(route,'SCF' if mode=='scf' else 'Opt',mode,diag['steps'])
        change(route,new)
        rows[first:i]=new.split('\n')
    content='\n'.join(rows)
    if not content.endswith('\n\n'):
        content=content.rstrip('\n')+'\n\n'
    return dict(content=content,changes=changes)


def handle(services,b):
    action=b.get('action')
    j=services.job_record(b) if b.get('id') or b.get('user') else {}
    if action in ('scan','input'):
        if not j:
            raise ValueError('请先选择作业。')
        if action=='scan':
            files=services.job_files(j)['files']
            return [dict(path=f['path'],name=f['name']) for f in files if f['kind']=='input'
                    and f['name'].lower().endswith(('.gjf','.com'))]
        path=b.get('path','')
        if not path.lower().endswith(('.gjf','.com')):
            raise ValueError('请选择 Gaussian 输入文件。')
        return _source(services.read_input(j,path))
    if action not in ('diagnose','preview'):
        raise ValueError('未知的排查操作。')
    log=b.get('log','')
    diag=_diagnosis(j,log)
    if action=='diagnose':
        return diag
    if b.get('geometry','original') not in ('original','last') or b.get('repair','auto') not in ('auto','manual'):
        raise ValueError('请选择修正方式和起始结构。')
    manual=b.get('repair')=='manual'
    draft=_draft(b.get('content',''),diag,b.get('memory',''),manual)
    structure_log=None
    source=''
    if b.get('geometry')=='last':
        if log.strip():
            structure_log=log
            source='本地日志'
        elif j:
            structure_log,source=retry.job_log(services,j)
        else:
            raise ValueError('请导入对应的 Gaussian 日志。')
    structure=retry.geometry(draft,structure_log,source)
    return dict(draft,diagnosis=diag,structure=structure,project=j.get('project',''),
                canRetry=not j or (not j.get('active') and j.get('flag')!='normal'))

