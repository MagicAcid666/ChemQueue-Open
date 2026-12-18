"""Truhlar quasi-harmonic entropy at the reported thermochemistry temperature.

Take differences from the imported Gaussian RRHO G. This retains the original
electronic, translational and rotational terms, including an optional SP swap.
Constants match GoodVibes 3.2 for reproducible vibrational increments.
"""
import math

import vibration

_R = 8.3144621
_HC_K = 6.62606957e-34 * 2.99792458e10 / 1.3806488e-23  # K cm
_EH = 4184 * 627.509541  # J/mol


def _value(x, lo, hi):
    return type(x) in (float, int) and lo <= x <= hi


def _parameters(cutoff, scale):
    if not _value(cutoff, 1, 500):
        raise ValueError('低频阈值需在 1 至 500 cm⁻¹ 之间。')
    if not _value(scale, 0.5, 1.5):
        raise ValueError('频率缩放因子需在 0.5 至 1.5 之间。')


def _log(x):
    return math.log(-math.expm1(-x))


def _entropy(x):
    # S/R. The negative exponent also handles the large-x, low-T limit.
    return x * math.exp(-x) / -math.expm1(-x) - _log(x)


def correction(frequencies, temperature, cutoff=100.0, scale=1.0):
    """Return the two additive G corrections in Eh for a single molecule."""
    _parameters(cutoff, scale)
    if not _value(temperature, 1, 5000):
        raise ValueError('缺少有效的原始温度。')
    if (not isinstance(frequencies, (list, tuple)) or not frequencies
            or any(type(v) not in (int, float) or not 1e-6 <= abs(v) <= 1e5 for v in frequencies)
            or sum(v < 0 for v in frequencies) > 1):
        raise ValueError('请核对完整频率表、零频及虚频数。')
    low, shifts, terms = [], [], []
    top = _entropy(_HC_K * cutoff * scale / temperature)
    for v in frequencies:
        if v < 0:
            continue
        x = _HC_K * v / temperature
        if scale != 1:
            # Fvib/RT = x/2 + ln(1-exp(-x)); use a common scale for ZPE and H,S.
            shifts.append(0.5 * x * (scale - 1) + _log(x * scale) - _log(x))
        if v < cutoff:
            low.append(v)
            terms.append(_entropy(x * scale) - top)
    factor = _R * temperature / _EH
    ent = math.fsum(terms) * factor
    shift = math.fsum(shifts) * factor
    return dict(low=low, entropyDelta=ent, scaleDelta=shift, delta=ent+shift)


def _config(plan):
    q = plan['qh']
    if (not isinstance(q,dict) or set(q) - {'method','cutoff','scale','competition'}
            or q.get('method','Truhlar') != 'Truhlar'):
        raise ValueError('请选择 Truhlar 低频熵校正。')
    cutoff, scale = q.get('cutoff',100), q.get('scale',1)
    _parameters(cutoff,scale)
    count = len(plan['channels'])
    c = q.get('competition',{})
    if (not isinstance(c,dict) or set(c) - {'confirmed','degeneracies'}
            or type(c.get('confirmed',False)) is not bool):
        raise ValueError('通道比较设置无效。')
    deg = c.get('degeneracies',[None]*count)
    if (not isinstance(deg,list) or len(deg)!=count
            or any(v is not None and not (_value(v,1,100000) and int(v)==v) for v in deg)):
        raise ValueError('每条通道的路径简并度应为正整数，不确定时请留空。')
    return dict(method='Truhlar',cutoff=cutoff,scale=scale,
                competition=dict(confirmed=c.get('confirmed',False),degeneracies=deg))


def _adjust(src, standard, config):
    import energy_math
    modes = vibration.validate(src)
    base, key, issue = energy_math._free_energy(src,standard,None)
    if issue:
        raise ValueError(issue)
    info = correction(modes,key[0],config['cutoff'],config['scale'])
    info.update(before=base,after=base+info['delta'],temperature=key[0],standard=key[1],
                concentration=1.0 if key[1]=='M' else 101325/(1000*energy_math._R*key[0]),
                positive=sum(v>0 for v in modes),sha256=src['vibration']['sha256'])
    # The profile handles standard-state conversion once, before weighting.
    return dict(src,gibbs=src['gibbs']+info['delta']), info


def evaluate(sources, plan, args, baseline):
    import competition
    import energy_math
    config = _config(plan)
    channels, _, reference, unit, standard = args
    ids = dict.fromkeys(m['id'] for ch in channels for step in ch['steps']
                        for part in step['parts'] for m in part['members'])
    updated, evidence = {}, {}
    for k in ids:
        src = sources[k]
        try:
            updated[k], evidence[k] = _adjust(src,standard,config)
        except ValueError as exc:
            # Keep E independently usable. No fallback to an uncorrected G.
            evidence[k] = dict(issue=str(exc))
            updated[k] = dict(src,gibbs=None,_qh_problem=str(exc))
    result = energy_math._profile(channels,updated,reference,unit,standard,None)
    analysis = competition.analyze(sources,dict(plan,qh=config),baseline,result)
    for path, old in zip(result['channels'],baseline['channels']):
        for state, row in zip(path['steps'],old['steps']):
            state['baseline'] = {k:row[k] for k in ('gibbs','deltaG','forwardG','reverseG')}
    result.update(unit=unit,standard=standard,reference=reference,scan=[],
                  qh=dict(config=config,sources=evidence,competition=analysis))
    result['warnings'].append('Truhlar 校正使用日志原温度和正频率。先逐构象校正，再按简并度重新加权。')
    if plan.get('temperatures'):
        result['warnings'].append('已保留定 H、S 温度扫描设置，关闭低频校正可继续扫描。')
    return result

