"""Bind complete Gaussian harmonic modes to the energy source they came from.

The digest detects edits and accidental cross-file copies in saved profiles.
It is not a digital signature. Reimport the original log to verify its bytes.
"""
import hashlib
import json
import re

import chem
import quality


_HEADER = re.compile(r'^[ \t]*Harmonic frequencies[ \t]+\(cm(?:\*\*|\^)?-1\)', re.I | re.M)
_GIBBS = re.compile(r'^[ \t]*Sum of electronic and thermal Free Energies[ \t]*=', re.I | re.M)
_ATOMS = re.compile(r'^[ \t]*NAtoms=[ \t]*(\d{1,9})\b',re.I | re.M)
_SCALE = re.compile(r'\bscale\s*=\s*(' + chem._FLOAT + r')(?=$|[\s,)])', re.I)
_SPECIAL = re.compile(r'\b(?:anharm\w*|hindrot\w*|hindered\w*|readisotopes?|vibrot\w*|'
                      r'hpmodes|projected|quasi\w*|qh|qrrho)\b', re.I)
_REQUIRED = ('program','composition','temperature','thermal','energy','enthalpy','gibbs',
             'energyKind','imaginary','fingerprint')
_OPTIONAL = ('method','basis','solvent','dispersion','pressure','standard','charge','multiplicity')


def _evidence(row, v):
    # Preserve measured conditions while allowing manual completion of blank fields.
    # JSON and JavaScript normalize whole floats such as 1.0 to integers.
    def canon(val):
        if isinstance(val, list):
            return [canon(x) for x in val]
        if type(val) in (float, int):
            return float(val).hex() if val else '0x0.0p+0'
        return val
    data = {k:canon(row.get(k)) for k in _REQUIRED + _OPTIONAL if k not in v['missing']}
    data.update(sha256=v['sha256'], linear=v['linear'], frequencies=canon(v['frequencies']),
                missing=v['missing'])
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',',':')).encode('ascii')).hexdigest()


def _number(n):
    return type(n) in (int,float) and abs(n)<1e10


def validate(row):
    """Return all modes in cm⁻¹ or fail closed. Called before any correction."""
    from energy_math import _composition
    v = row.get('vibration')
    if not isinstance(v,dict):
        raise ValueError('缺少完整的 Gaussian 谐振频率，请补读原始频率日志或重新配对。')
    try:
        if (row['program'] != 'Gaussian' or row.get('issue') or row.get('origin')=='作业摘要'
                or row['freqOK'] is not True or not _number(row['gibbs']) or not _number(row['energy'])
                or not _number(row['temperature']) or not 1<=row['temperature']<=5000
                or not row['thermal'] or type(v['linear']) is not bool
                or set(v)!={'sha256','linear','frequencies','evidence','missing'}
                or not isinstance(v['missing'],list) or len(v['missing'])>len(_OPTIONAL)
                or not set(v['missing'])<=set(_OPTIONAL)):
            raise ValueError()
        source = row['pair']['freq']['sha256'] if 'pair' in row else row['fingerprint']
        if not re.fullmatch('[0-9a-f]{64}',source) or source!=v['sha256']:
            raise ValueError()
        n = sum((_composition(row['composition']) or {}).values())
        modes = v['frequencies']
        if (not 2<=n<=9999 or (n==2 and not v['linear']) or not isinstance(modes,list)
                or len(modes)!=3*n-(5 if v['linear'] else 6)
                or not all(_number(f) and 1e-6<=abs(f)<=1e5 for f in modes)):
            raise ValueError()
        imaginary = [f for f in modes if f<0]
        if (len(imaginary)>1 or imaginary!=row['imaginary']
                or ('pair' in row and row['pair']['target']!=('ts' if imaginary else 'min'))
                or v['evidence']!=_evidence(row,v)):
            raise ValueError()
        return modes.copy()
    except (KeyError,TypeError,ValueError,OverflowError,RecursionError):
        raise ValueError('频率表、虚频数或原始计算条件不一致，请重新读取完整日志。') from None


def attach(row, frequencies, linear, sha256):
    """Create the same portable record for a full import or a labelled teaching case."""
    v = dict(frequencies=list(frequencies),linear=linear,sha256=sha256,
             missing=[k for k in _OPTIONAL if row.get(k) in (None,'')])
    v['evidence'] = _evidence(row,v)
    validate(dict(row,vibration=v))
    row['vibration'] = v
    return row


routes = chem.gaussian_routes


def _route_ok(text):
    found = False
    for route in routes(text):
        if len(route)>=320 or _SPECIAL.search(route):
            return False
        scales = list(_SCALE.finditer(route))
        if len(scales)>1 or (scales and chem._num(scales[0][1])!=1):
            return False
        if 'scale' in _SCALE.sub('',route).casefold():
            return False
        found |= bool(re.search(r'\bfreq\b',route,re.I))
    return found


def _rows_ok(text, start, end):
    # The ordinary Gaussian table gives mode numbers two lines above each
    # frequency row. If present, verify one continuous sequence even where
    # degeneracy makes adjacent frequencies identical.
    first=1
    numbered=None
    for row in quality._GAUSSIAN_ROW.finditer(text):
        if not start<row.start()<end:
            return False
        before=text[max(0,row.start()-256):row.start()].splitlines()
        fields=before[-2].split() if len(before)>=2 else []
        indices=bool(fields) and all(v.isdigit() for v in fields)
        count=len(row[1].split())
        if numbered is not None and numbered!=indices:
            return False
        if indices and fields!=[str(i) for i in range(first,first+count)]:
            return False
        first+=count
        numbered=indices
    return first>1


def extract(row, report, text, raw):
    """Optional evidence. Never disable ordinary profiles for an unsupported log."""
    if (row.get('issue') or row['program']!='Gaussian' or not row['freqOK']
            or row['gibbs'] is None or len(row['imaginary'])>1):
        return
    if not _route_ok(text):
        row['warnings'].append('低频校正需要明确的 Gaussian 谐振频率路线和未经缩放的原始频率。')
        return
    if (report.get('quality') or {}).get('linkedTables'):
        text = text[quality._STEP.search(text).start():]
    head = _HEADER.search(text)
    total = _GIBBS.search(text)
    # Keep the mode table and printed free energy in the same single calculation.
    if (not head or not total or head.end()>=total.start() or _HEADER.search(text,head.end())
            or _GIBBS.search(text,total.end())
            or any(int(m[1])!=len(report['coordinates']) for m in _ATOMS.finditer(text))
            or not _rows_ok(text,head.end(),total.start())
            or re.search(r'^[ \t]*(?:SCF Done:|Frequencies[ \t]+---|Normal termination of Gaussian)',
                         text[head.end():total.start()],re.I|re.M)):
        row['warnings'].append('低频校正需要一张完整的 cm⁻¹ 频率表和同一步的自由能。')
        return
    sha = hashlib.sha256(raw).hexdigest()
    row['fingerprint'] = sha
    try:
        attach(row, report['frequencies'], quality._linear(report['coordinates']), sha)
    except ValueError as exc:
        row['warnings'].append('无法启用低频校正。'+str(exc))
