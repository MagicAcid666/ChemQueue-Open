"""Branching of parallel first steps, conditional on equal kinetic prefactors."""
import math
from collections import Counter

import energy_math


def _blocked(reason):
    return dict(issue=reason, rows=[])


def _reactants(step):
    # Count complete ensembles, so 2 A and A + A are equivalent, but an
    # ensemble of two conformers is never confused with two molecules.
    totals = Counter()
    for part in step['parts']:
        ids = tuple(sorted((m['id'], m['deg']) for m in part['members']))
        totals[ids] += part.get('count', 1)
    return totals


def _identity(key, src):
    # Spectators may recur. Only this saddle's own calculation must be unique,
    # including each half of a re-paired result and any renamed copies.
    ids = {('source', key)}
    if src.get('fingerprint'):
        ids.add(('log', src['fingerprint']))
    if 'pair' in src:
        for stage in ('opt', 'freq', 'sp'):
            ids.add(('log', src['pair'][stage]['sha256']))
    return ids


def _shares(rows, field, rt):
    minimum = min(r[field] for r in rows)
    suffix = field.capitalize()
    scores = []
    for row in rows:
        delta = row[field] - minimum
        row['delta'+suffix] = delta
        # Conformer degeneracies are already in the ensemble free energies.
        scores.append(math.log(row['deg']) - delta / rt)
    peak = max(scores)
    weights = [math.exp(s - peak) for s in scores]
    total = math.fsum(weights)
    for row, weight in zip(rows, weights):
        row['share'+suffix] = weight / total


def analyze(sources, plan, before, after, *, target=None):
    """Compare each channel's first min → TS using validated native profiles.

    A missing corrected barrier invalidates the entire comparison. Omitting
    just that row would silently renormalize all remaining branching fractions.
    """
    paths = plan['channels']
    if len(paths) < 2:
        return _blocked('至少需要两条从同一稳定态出发的竞争通道。')
    settings = plan['qh'].get('competition')
    if not isinstance(settings, dict) or settings.get('confirmed') is not True:
        return _blocked('请先确认各通道的动力学假设和简并度。')
    degrees = settings.get('degeneracies')
    if (not isinstance(degrees, list) or len(degrees) != len(paths)
            or any(not energy_math._integer(v, 1, 100000) for v in degrees)):
        return _blocked('请逐条填写路径简并度，取 1 至 100000 的整数。')
    rows, seen = [], set()
    reactants = temperature = None
    for i, path in enumerate(paths):
        steps = path['steps']
        if len(steps) < 2 or (steps[0]['kind'], steps[1]['kind']) != ('min', 'ts'):
            return _blocked(f'通道 {i+1} 的前两步需依次为起始稳定态和过渡态。')
        for step in steps[:2]:
            if not step.get('parts') or any(not p.get('members') for p in step['parts']):
                return _blocked(f'请补全通道 {i+1} 起点与首个过渡态的组分。')
            for part in step['parts']:
                for member in part['members']:
                    if not energy_math._integer(member.get('deg'), 1, 100000):
                        return _blocked(f'请明确通道 {i+1} 起点与首个过渡态的构象简并度。')
        start = _reactants(steps[0])
        if reactants is None:
            reactants = start
        elif start != reactants:
            return _blocked('通道起点不同，请核对起始组分、计量、构象来源和简并度。')
        original = before['channels'][i]['steps'][1]['forwardG']
        channel = after['channels'][i]
        saddle = channel['steps'][1]
        corrected = saddle['forwardG']
        if any(not energy_math._number(v) for v in (original, corrected)):
            return _blocked(f'通道 {i+1} 缺少校正前或校正后有效的正向自由能垒，请核对频率与计算条件。')
        if min(original, corrected) < 0:
            return _blocked(f'通道 {i+1} 的正向自由能垒为负，请复核起点与过渡态。')
        # The plotting zero can be a later step, even one missing a log.
        # Use only the temperature of the actual competing reactants and TSs.
        for step in steps[:2]:
            for part in step['parts']:
                for member in part['members']:
                    key = member['id']
                    src = sources[key]
                    t = src.get('temperature')
                    if not energy_math._number(t, 1, 5000) or temperature not in (None, t):
                        return _blocked('起点与过渡态需有相同且明确的温度。')
                    temperature = t
                    if step['kind'] == 'ts' and src['imaginary']:
                        ids = _identity(key, src)
                        if seen.intersection(ids):
                            return _blocked('首个过渡态日志重复，请合并等价路径并核实路径简并度。')
                        seen.update(ids)
        rows.append(dict(name=channel['name'], ts=saddle['name'], deg=int(degrees[i]),
                         before=original, after=corrected))

    if target is not None:
        # The caller has evaluated both profiles at T using constant H and S.
        # Check the original common temperature first, then evaluate RT at T.
        if not energy_math._number(target,1,5000) or any(
                profile.get('temperature') != target for profile in (before,after)):
            return _blocked('估算温度与通道能垒的温度不一致。')
        temperature = target
    rt = (energy_math._R * temperature / energy_math._J_PER_MOL
          * energy_math._UNITS[plan.get('unit', 'kcal/mol')])
    _shares(rows, 'before', rt)
    _shares(rows, 'after', rt)
    return dict(issue='', temperature=temperature, rows=rows)
