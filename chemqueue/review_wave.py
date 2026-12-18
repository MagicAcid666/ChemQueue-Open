"""Project a completed, locally held comparison into a de-identified evidence record."""
import math
import re
from chem import _ELEMENTS

ROLES=('R','TS','P')
OUTPUTS={'pathcalc.inp':'Multiwfn 菜单','pathcalc.log':'Multiwfn 日志',
         'input.chg':'原子电荷表','bndmat.txt':'完整键级矩阵'}
GRIDS={'density.cub':'电子密度','esp.cub':'静电势','orbital.cub':'分子轨道'}
REFS={'ts':'过渡态','reactant':'反应物','product':'产物','forward':'正向 IRC 末点',
      'reverse':'反向 IRC 末点','optForward':'正向末点优化','optReverse':'反向末点优化'}


def _need(valid):
    if not valid:
        raise ValueError('波函数分析记录不完整，请重新比较三份波函数。')


def _sha(s):
    _need(isinstance(s,str) and re.fullmatch('[a-f0-9]{64}',s))
    return s


def _num(v):
    _need(type(v) in (int,float) and math.isfinite(v))
    return v


def _int(v):
    _need(type(v) is int)
    return v


def _xyz(row,example=False):
    _need(1<=len(row)<=512)
    lines=[str(len(row)),('ChemQueue | synthetic teaching model | angstrom' if example
                          else 'ChemQueue | TS-aligned | angstrom')]
    for atom in row:
        _need(len(atom)==4 and atom[0] in _ELEMENTS[1:])
        lines.append('%s %.10f %.10f %.10f'%(atom[0],*map(_num,atom[1:])))
    return ('\n'.join(lines)+'\n').encode('ascii')


def build(data,view=None,example=False):
    from review_energy import scientific
    from wavepath import DEFINITIONS
    _need(data['definitions']==DEFINITIONS)
    if example:
        _need(data.get('synthetic') is True and view is None)
    else:
        _need(data['confirmed'] is True and not data.get('synthetic'))
    s=data['sources']
    _need(len(s)==len(data['aligned'])==3)
    version=data['version']
    if not re.fullmatch(r'3\.8(?:\(dev\))?(?:, update date: \d{4}-[A-Za-z]{3}-\d{2})?',version):
        version='版本未核实'
    tables=[]
    def table(title,columns,rows):
        if rows:
            tables.append(dict(title=title,columns=columns,rows=rows))
    methods,checks,hashes=[],[],[]
    n=len(data['aligned'][1])
    for i,(role,r) in enumerate(zip(ROLES,s)):
        _need(role==r['role'] and len(data['aligned'][i])==n)
        if example:
            continue
        methods.append([role,scientific('method',r['method']) or '方法已隐藏',
                        scientific('basis',r['basis']) or '基组已隐藏',
                        _int(r['charge']),_int(r['multiplicity']),_int(r['alpha']),_int(r['beta']),
                        '非限制性' if r['unrestricted'] else '限制性',_int(r['orbitals']),_num(data['rmsd'][i])])
        ref=data['references'][i] if data.get('references') else None
        if ref:
            order=list(map(_int,ref['order']))
            _need(sorted(order)==list(range(1,n+1)))
            checks.append([role,REFS[ref['role']],' '.join(map(str,order))])
        hashes.append([role,'格式化检查点',_sha(r['sha256'])])
        for filename,label in OUTPUTS.items():
            hashes.append([role,label,_sha(data['outputSHA256'][role+'/'+filename])])
    series=[]
    charges,bonds,distances=[],[],[]
    for item in data['series']:
        kind=item['kind']
        ids=item['indices']
        _need(kind in ('charge','bond') and len(ids)==(1 if kind=='charge' else 2)
              and all(1<=_int(k)<=n for k in ids))
        symbols=[data['aligned'][1][k-1][0] for k in ids]
        _need(all(s in _ELEMENTS[1:] for s in symbols))
        label='–'.join(s+str(k) for s,k in zip(symbols,ids))
        values=list(map(_num,item['values']))
        a,b,c=values
        series.append(dict(kind=kind,label=label,values=values))
        row=[label,*values,round(b-a,12),round(c-b,12),round(c-a,12)]
        if kind=='charge':
            charges.append(row)
        else:
            bonds.append(row)
            distances.append([label,*map(_num,item['distance'])])
    _need(charges)
    columns=['TS 编号',*ROLES,'TS−R','P−TS','P−R']
    table('Mayer 总键级 · 无量纲',columns,bonds)
    table('Hirshfeld 电荷 · e',columns,charges)
    table('所选原子间距 · Å',['原子对',*ROLES],distances)
    table('计算条件与叠合',['位置','方法','基组','总电荷','多重度','α 电子','β 电子','轨道','每通道轨道数','RMSD / Å'],methods)
    table('TS 与 IRC 参考结构核对',['位置','参考类型','TS 编号对应的参考原子序列'],checks)
    notes=['R、TS、P 分别由使用者指定。已确认三份文件按 TS 编号同序，等价原子和电子态仍需人工复核。',
           '电荷来自内置自由原子密度的归一化 Hirshfeld 分析。取完整 Mayer 矩阵，开壳层读取两个自旋的总键级。',
           '键长以 Å 表示。差值采用后一点减前一点。三点对照本身不能确认反应路径或过渡态。']
    if view:
        p=view['parameters']
        mode=p['mode']
        model={'structure':'结构','mo':'分子轨道','density':'电子密度','esp':'静电势'}[mode]
        rows=[['显示内容',model],['视角','按 TS 编号刚体叠合，共用正交视角和比例']]
        if mode!='structure':
            rows.append(['等值面 / a.u.',('±' if mode=='mo' else '')+str(_num(p['iso']))])
        if mode=='esp':
            rows.append(['静电势色标 / a.u.','±'+str(_num(p['limit']))])
        if mode=='mo':
            rows.append(['自旋',{'alpha':'α','beta':'β','paired':'配对空间轨道'}[p['spin']]])
            for i,role in enumerate(ROLES):
                rows.append([role+' 通道内编号 / 绝对编号',str(_int(p['orbitals'][i]))+' / '+str(_int(p['indices'][i]))])
            notes.append('轨道由用户分别指定，不能仅据编号推断连续性，独立计算的相位可能翻转。')
        table('关联的 VMD 三联视图',['设置','选择'],rows)
        for role in ROLES:
            for name,label in GRIDS.items():
                digest=p['files'].get(role+'/'+name)
                if digest:
                    hashes.append([role,label+'格点',_sha(digest)])
    table('计算文件指纹 · SHA-256',['位置','依据','摘要'],hashes)
    if example:
        provenance=[('来源','SN2 教学示例'),('计算级别','未运行量化计算')]
        notes=['坐标、电荷和键级均为人为构造的教学数据，未运行波函数分析。',notes[-1]]
    else:
        provenance=[('程序','Multiwfn '+version),('计算级别',methods[1][1]+' / '+methods[1][2])]
    summary=[dict(label=label,value=value) for label,value in [*provenance,
        ('选定原子',str(len(charges))),('选定键对',str(len(bonds)))]]
    return dict(format='ChemQueue.evidence.1',kind='wave',example=bool(example),
                title='沿反应路径比较波函数',subtitle='Hirshfeld 电荷与 Mayer 总键级',
                summary=summary,notes=notes,tables=tables,chart=dict(series=series),attachments=[])

