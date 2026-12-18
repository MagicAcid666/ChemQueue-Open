"""Read-only stage evidence for a project matrix.

The matrix is a plan, not an energy importer. It records successful
execution and checks basic stage evidence. Matching structures, choosing a
level of theory and validating the reaction are separate analyses.
"""
import re

import quality


_STAGES = ('opt', 'freq', 'sp', 'ircF', 'ircR')
_DIRECTION = {'forward': 'ircF', 'reverse': 'ircR'}
_LABEL = dict(opt='优化', freq='频率', sp='单点', ircF='正向 IRC', ircR='反向 IRC')
_IRC = re.compile(r'\birc\b', re.I)
_OPT_DONE = re.compile(r'^[ \t]*(?:Optimization completed\b|(?:\*+[ \t]*)?(?:THE )?'
                       r'OPTIMIZATION HAS CONVERGED\b)', re.M | re.I)
_UNSUPPORTED = re.compile(r'\b(?:scan|neb|saddle|counterpoise|oniom|td|tda|cis|casscf)\b', re.I)


def has_identity(job):
    """Older PBS summaries lack runKey. Caller pins all four fallback fields."""
    return bool(job.get('runKey')) or all(
        isinstance(job.get(k), str) and job[k].strip()
        for k in ('name', 'submitted', 'workdir', 'stdout'))


def enrich(q, text, report):
    """Quality extraction has already isolated the last complete run.

    Keep only compact facts. Neither raw logs nor trajectory coordinates are
    retained in the database. A route keyword alone never completes an IRC.
    """
    route = q.get('optRoute') or report.get('route') or ''
    if q.get('target'):
        q['optConverged'] = bool(_OPT_DONE.search(text)) and not q.get('optimizationStopped')
    if _IRC.search(route) and report['program'] == 'Gaussian':
        import irc_reader
        result = irc_reader.read(text)
        q['ircPaths'] = {_DIRECTION[p['direction']]: p['complete'] and not result['warnings']
                         for p in result['paths'] if p['direction'] in _DIRECTION}


def _planned(pipeline):
    spec = pipeline.get('spec') or {}
    if spec.get('end') not in ('sp', 'freq') or spec.get('target') not in ('ts', 'min'):
        return []
    return ['opt', 'freq'] + (['sp'] if spec['end'] == 'sp' else [])


def _directions(route, q):
    # Prefer actual directions over an ambiguous or implicit bidirectional
    # request. Never infer the direction from a path number or filename.
    paths = q.get('ircPaths') or {}
    if paths:
        return [k for k in ('ircF', 'ircR') if k in paths]
    m = re.search(r'\birc\s*=?\s*(?:\(([^)]*)\)|(forward|reverse|both)\b)', route, re.I)
    if not m:
        return []
    flags = set(re.findall(r'\b(?:forward|reverse|both)\b', (m[1] or m[2]).lower()))
    return [v for k, v in _DIRECTION.items() if k in flags or 'both' in flags]


def suggest(job, pipeline=None):
    """Stage hints for a picker. Hints don't imply completion or row identity."""
    if job.get('pipelineIssue'):
        return []
    if pipeline is None:
        pipeline = job.get('pipeline')
    if pipeline is not None:
        return _planned(pipeline)
    report = job.get('report') or {}
    q = report.get('quality') or {}
    route = q.get('optRoute') or report.get('route') or ''
    if report.get('sourceConflict') or q.get('mixed') or _UNSUPPORTED.search(route):
        return []
    if _IRC.search(route):
        return _directions(route, q)
    steps = []
    if quality._target(route):
        steps.append('opt')
    if re.search(r'\b(?:freq|numfreq|anfreq)\b', route, re.I) or report.get('hasFreq'):
        steps.append('freq')
    if re.search(r'\bsp\b', route, re.I):
        # SCF Done or FINAL SINGLE POINT ENERGY can appear during other jobs too.
        return [] if steps else ['sp']
    return steps


def _result(state, reason):
    return dict(state=state, reason=reason)


def _review(reason):
    return _result('review', reason)


def _pipeline(job, stage, target, pipeline):
    if not job.get('runKey'):
        return _review('多步作业缺少运行标识，无法核对阶段记录。')
    keys = _planned(pipeline)
    if stage not in keys:
        return _review('多步计划未包含该计算步骤。')
    planned = pipeline['spec']['target']
    if target != 'any' and target != planned:
        return _review('多步作业的驻点类型与该行计划不一致。')
    current = pipeline.get('status')
    if not current or current.get('demo'):
        if job['active']:
            return _result('queued', '多步作业在队，尚未核对阶段进度。')
        return _review('需补读多步进度，主日志不能证明各步结果。')
    if (any((current.get('job') or {}).get(k) != job[k] for k in ('user', 'id', 'runKey'))
            or not job.get('workdir') or current.get('workdir') != job['workdir']):
        return _review('阶段记录与当前作业或工作目录不符。')
    steps = current.get('steps') or []
    if (not isinstance(steps, list)
            or any(not isinstance(item, dict) or item.get('state') not in ('WAIT', 'RUNNING', 'OK', 'FAILED')
                   or not isinstance(item.get('reason'), str) for item in steps)
            or [item.get('key') for item in steps] != keys + ['archive']):
        return _review('阶段记录不完整或顺序异常。')
    index = keys.index(stage)
    step = steps[index]
    if any(s['state'] == 'FAILED' for s in steps[:index]):
        return _review('前序步骤失败，此步已跳过。')
    if step['state'] == 'FAILED':
        return _result('failed', '多步进度确认' + _LABEL[stage] + '失败。')
    if step['state'] in ('RUNNING', 'WAIT'):
        if job['active']:
            return _result('queued', '阶段正在运行。' if step['state']=='RUNNING' else '多步作业在队，尚未进入此阶段。')
        return _review('已离队，未读到此阶段结束记录。')
    if step['state'] != 'OK' or any(s['state'] != 'OK' for s in steps[:index]):
        return _review('没有可用的阶段成功记录。')
    if steps[-1]['state'] == 'OK' and not job['active'] and (
            job.get('flag') == 'error' or job.get('exitStatus') not in (0, None)):
        return _review('阶段归档成功，但与作业退出状态冲突。')
    # The multi-step runner reports OK only after its Gaussian checks. Keep
    # already passed stages even when a later stage fails or is interrupted.
    detail = step.get('reason') or ''
    if stage == 'freq':
        modes = re.fullmatch(r'modes-[1-9][0-9]{0,5}-imaginary-([01])', detail)
        if not modes or int(modes[1]) != int(planned == 'ts'):
            return _review('频率阶段缺少符合目标的振动模式和虚频记录。')
        label = '频率核验通过，' + modes[1] + ' 个虚频'
    elif stage == 'opt' and detail == 'converged':
        label = '优化已收敛'
    elif stage == 'sp' and detail == 'normal':
        label = '单点正常结束'
    else:
        return _review('阶段状态与校验详情不一致。')
    return _result('done', '多步进度确认' + label + ('。' if steps[-1]['state'] == 'OK' else '，归档未完成。'))


def _frequency(report, q, target):
    values = report.get('imaginary')
    if (not report.get('hasFreq') or q.get('modeCountOK') is not True or q.get('modeIssue') != ''
            or not isinstance(values, list) or not all(type(x) in (float, int) and -1e10 < x < 0 for x in values)
            or type(q.get('modes')) is not int or q['modes'] <= 0
            or q['modes'] != q.get('expectedModes') or len(values) > q['modes']):
        return _review('振动模式表缺失或不完整，请补读并核实频率。')
    count = len(values)
    if target == 'any':
        target = q.get('target')
    if target in ('min', 'ts'):
        expected = int(target == 'ts')
        if count != expected:
            return _result('failed', f'频率核验未通过，预期 {expected} 个虚频，读到 {count} 个。')
    elif count > 1:
        return _review(f'出现 {count} 个虚频，请核对驻点类型。')
    return _result('done', f'振动模式表完整，{count} 个虚频。')


def classify(job, stage, target='any', pipeline=None):
    """Assess a single linked candidate. The caller owns matching and selection."""
    if stage not in _STAGES or target not in ('min', 'ts', 'any'):
        return _review('请核对计算阶段和驻点类型。')
    if not job.get('user') or not job.get('id') or not has_identity(job) or type(job.get('active')) is not bool:
        return _review('缺少作业运行标识或队列状态。')
    report = job.get('report') or {}
    q = report.get('quality') or {}
    if job.get('pipelineIssue'):
        return _review(job['pipelineIssue'])
    if report.get('sourceConflict') or (
            job.get('batchLog') and report.get('path') and job['batchLog'] != report['path']):
        return _review('日志来源存在冲突，需核对原作业。')
    if pipeline is None:
        pipeline = job.get('pipeline')
    if pipeline is not None:
        return _pipeline(job, stage, target, pipeline)
    stages = suggest(job)
    if stages and stage not in stages:
        return _review('日志识别的计算类型或方向与此格不符。')
    if job['active']:
        return _result('queued', '最近一次队列刷新仍有此作业。')
    if stage == 'opt' and q.get('optimizationStopped') and not q.get('mixed'):
        return _result('failed', '日志明确提示优化未收敛。')
    if (job.get('flag') == 'error' or report.get('status') == 'error'
            or job.get('exitStatus') not in (None, 0)):
        if len(stages) > 1 or q.get('mixed'):
            return _review('作业异常结束，请核实具体失败的步骤。')
        return _result('failed', '作业异常终止或 PBS 退出码非零。')
    if job.get('flag') != 'normal' or report.get('status') != 'normal':
        return _review('已离队，尚未确认计算正常结束。')
    route = q.get('optRoute') or report.get('route') or ''
    if report.get('clipped') or not q.get('v') or not route or len(route) >= 320:
        return _review('日志或计算关键词不完整，请补读质检信息。')
    if not report.get('path') or report.get('program') not in ('Gaussian', 'ORCA'):
        return _review('缺少可核实的计算程序或日志路径。')
    if q.get('mixed') or stage not in stages:
        return _review('多步结果混杂或无法从日志确认该步骤。')
    if stage in ('ircF', 'ircR'):
        if (q.get('ircPaths') or {}).get(stage) is not True:
            return _review('未核实该方向的 IRC 路径点与完成标记，请补读。')
        return _result('done', _LABEL[stage] + ' 路径已完成，仍需另核对端点。')
    if q.get('optimizationStopped'):
        return _review('日志提示优化未收敛，请核对后续计算。')
    if q.get('geometryNote') in ('末张坐标表不完整', '首末元素顺序或原子数不同', '存在重叠或过近原子'):
        return _review('结构需核实，' + q['geometryNote'] + '。')
    if q.get('target') in ('min', 'ts') and target not in ('any', q['target']):
        return _review('优化路线与该行的驻点类型不符。')
    if stage == 'freq':
        return _frequency(report, q, target)
    if stage == 'opt':
        if q.get('optConverged') is not True or not report.get('composition'):
            return _review('缺少明确的优化收敛标记或末态结构，请补读。')
        return _result('done', '优化已收敛，驻点性质需结合频率核对。')
    import energy_sources
    issue = energy_sources.from_report('sp', report).get('issue')
    if issue:
        return _review(issue + '。')
    return _result('done', '单点正常结束，已读到电子能。')
