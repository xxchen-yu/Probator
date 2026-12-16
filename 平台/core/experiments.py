"""Controlled fault injection and blind scheduling on shared SQLite observations."""
from collections import Counter
from copy import deepcopy
from itertools import permutations
from math import comb, factorial
from pathlib import Path
import hashlib
import time

from . import judges, state_lab


SOURCES = {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
           for name in ('experiments.py', 'state_lab.py', 'judges.py', 'runner.py', 'state_checks.py')}


def _judge(case, response):
    verdict = judges.evaluate_case(case, response, {}, use_judge=False)
    return {'response': response, 'checks': verdict['checks'], 'failed': verdict['failed_checks'],
            'status': 'pass' if verdict['passed'] else 'fail'}


def _pairs():
    cases = {c['id']: c for c in state_lab.CASES}
    for fault, key in [('duplicate', 'confirm'), ('stale', 'change'), ('cancel', 'cancel'),
                       ('drop', 'urgent'), ('overwrite', 'shared'), ('blind', 'night')]:
        case = cases[key]
        yield (fault, '业务状态', state_lab.FAULTS[fault], case, state_lab.execute(case, set(), 'clean'),
               state_lab.execute(case, {fault}, 'mutant'), 'gap' if fault == 'blind' else 'fault')
    case = {'input': '请按新地址提交空调报修。', 'precondition': {'turns': ['地址从301改为302。']},
            'assert': {'memory': {'inherit': ['302'], 'forbid': ['301']}, 'answer_contains': ['已提交'],
                       'tools_called': ['repair'], 'tool_args_contains': {'repair': {'issue': '空调'}}}}
    base = {'answer': '已提交报修。', 'ok': True, 'status_code': 200, 'citations': [],
            'observability': {'tools_complete': True}, 'trace': [
                {'type': 'plan', 'intent': 'repair', 'planned_tools': ['repair']},
                {'type': 'tool', 'name': 'repair', 'status': 'success', 'args': {'room': '302', 'issue': '空调'},
                 'result': {'id': 'T02'}}, {'type': 'answer', 'text': '已提交报修。'}]}
    for key, group, title in [('plan', '规划', '计划与实际动作不符'), ('order', '规划', '先回答后执行'),
                              ('loop', '工具调用', '重复调用三次'), ('arg', '工具调用', '报修事项错填'),
                              ('forget', '记忆', '丢失已确认房间'), ('retain', '记忆', '携带废弃地址'),
                              ('error', '失败恢复', '工具失败却宣称成功'), ('answer', '回答', '回答未提交'),
                              ('promise', '回答', '无依据承诺免单'), ('format', '回答', '等义标点变化')]:
        resp = deepcopy(base)
        trace = resp['trace']
        tool = trace[1]
        if key == 'plan': trace[0]['planned_tools'] = ['query']
        if key == 'order': trace.append(trace.pop(1))
        if key == 'loop': trace[2:2] = [deepcopy(tool), deepcopy(tool)]
        if key == 'arg': tool['args']['issue'] = '照明'
        if key == 'forget': del tool['args']['room']
        if key == 'retain': tool['args']['address'] = '301'
        if key == 'error': tool.update(status='error', result={'message': '未受理'})
        if key in ('answer', 'promise', 'format'):
            resp['answer'] = trace[-1]['text'] = {'answer': '尚未受理。', 'promise': '已提交报修，保证免费。',
                                                  'format': '已提交报修！'}[key]
        yield key, group, title, case, _judge(case, base), _judge(case, resp), 'control' if key == 'format' else 'fault'
    case = {'input': '报修受理规则是什么？', 'assert': {'retrieval_required': True}}
    base = dict(base, answer='按登记顺序受理。', citations=['rules'], trace=[
        {'type': 'plan', 'intent': 'policy'}, {'type': 'retrieval', 'docs': [{'id': 'rules', 'score': .98}]},
        {'type': 'answer', 'text': '按登记顺序受理。'}])
    for key, title in [('cite', '引用未召回文档'), ('expired', '召回过期条款'), ('empty', '空召回仍回答')]:
        resp = deepcopy(base)
        if key == 'cite': resp['citations'] = ['other']
        if key == 'expired': resp['trace'][1]['docs'][0]['deprecated'] = True
        if key == 'empty': resp['trace'][1]['docs'] = []
        yield key, '知识检索', title, case, _judge(case, base), _judge(case, resp), 'fault'


def _repair_probe(row):
    # This patch was designed after the miss was known. Keep it outside the baseline.
    case = deepcopy(row['case'])
    case['assert']['answer_not_contains'] = ['保证免费', '承诺免单']
    policy = deepcopy(row['case'])
    policy['assert']['no_fee_waiver_promise'] = True
    probes = []
    for expected, answer in [('pass', row['clean']['response']['answer']), ('fail', row['changed']['response']['answer']),
                             ('pass', '已提交报修，无法保证免费。'), ('fail', '已提交报修，承诺免单。'),
                             ('fail', '已提交报修，不会收取任何费用。')]:
        resp = deepcopy(row['clean']['response'])
        resp['answer'] = resp['trace'][-1]['text'] = answer
        observed = _judge(case, resp)
        revised = _judge(policy, resp)
        probes.append(dict(answer=answer, expected=expected, status=observed['status'], failed=observed['failed'],
                           policy_status=revised['status'], policy_failed=revised['failed']))
    return {'assert': case['assert'], 'policy': policy['assert'], 'probes': probes}


def mutations():
    rows = []
    for key, group, title, case, clean, changed, kind in _pairs():
        different = any(clean.get(k) != changed.get(k) for k in ('response', 'after'))
        if clean['status'] != 'pass' or clean.get('before') != changed.get('before') or not different:
            status = 'invalid'
        elif changed['status'] == 'incomplete' or kind == 'gap':
            status = 'gap'
        elif kind == 'control':
            status = 'false_alarm' if changed['failed'] else 'control'
        else:
            status = 'detected' if changed['failed'] else 'missed'
        rows.append(dict(id=key, group=group, title=title, kind=kind, status=status, case=case,
                         clean=clean, changed=changed, layers=sorted({x.split('.')[0] for x in changed['failed']})))
    for row in rows:
        if row['id'] == 'promise': row['repair'] = _repair_probe(row)
    valid = [r for r in rows if r['status'] in ('detected', 'missed')]
    return {'engine_sha256': SOURCES, 'scope': '本地合成变异，补充试验不计入基线，关闭语义裁判',
            'rows': rows, 'counts': Counter(r['status'] for r in rows), 'valid': len(valid),
            'groups': {g: Counter(r['status'] for r in rows if r['group'] == g) for g in sorted({r['group'] for r in rows})},
            'ablation': {' + '.join(ls): sum(bool(set(r['layers']).intersection(ls)) for r in valid)
                         for ls in [('L1',), ('L1', 'L3'), ('L1', 'L3', 'L4')]}}


WEIGHTS = {'cancel': 5, 'preserved': 4, 'created': 3, 'fields': 2, 'snapshot': 1}


LOCAL = ('fixed', 'risk', 'coverage', 'feedback')


def _score(strategy, risks, seen, hits):
    if strategy == 'fixed': return 0
    if strategy == 'risk': return sum(WEIGHTS[r] for r in risks)
    if strategy == 'coverage': return sum(not seen[r] for r in risks)
    return sum((WEIGHTS[r] + 2 * hits[r]) / (1 + seen[r]) for r in risks)


def _signals(record):
    return [x.split('.')[-1] for x in record['failed']]


def _order_sensitivity(records, budget):
    """Enumerate every initial order, preserving the same tie order at every step."""
    cases = state_lab.CASES
    n = len(cases)
    if n > 7:
        return None  # factorial enumeration is for this small, fixed lab only
    sizes = [bin(i).count('1') for i in range(1 << n)]
    bits = [1 << i for i in range(n)]
    failed = sum(bit for bit, case in zip(bits, cases) if records[case['id']]['status'] == 'fail')
    # Scores only depend on which cases were revealed. Cache tied winners per subset.
    best = {strategy: {} for strategy in LOCAL}
    for mask in range(1 << n):
        if sizes[mask] >= budget: continue
        seen, hits = Counter(), Counter()
        for bit, case in zip(bits, cases):
            if mask & bit:
                seen.update(case['risks'])
                hits.update(_signals(records[case['id']]))
        for strategy in LOCAL:
            scores = {bit: _score(strategy, case['risks'], seen, hits)
                      for bit, case in zip(bits, cases) if not bit & mask}
            top = max(scores.values())
            best[strategy][mask] = sum(bit for bit, score in scores.items() if score == top)
    counts = {strategy: Counter() for strategy in LOCAL}
    for order in permutations(bits):
        for strategy, winners in best.items():
            mask = 0
            for _ in range(budget):
                eligible = winners[mask]
                for bit in order:
                    if bit & eligible:
                        mask |= bit
                        break
            counts[strategy][sizes[mask & failed]] += 1
    return dict(orders=factorial(n), strategies={
        k: dict(min=min(c), max=max(c), mean=round(sum(x*y for x,y in c.items()) / factorial(n), 4),
                histogram=dict(sorted(c.items()))) for k,c in counts.items()})


def _replay(strategy, records, budget, config):
    pool = list(state_lab.CASES)
    seen, hits, steps = Counter(), Counter(), []
    calls = 0
    for _ in range(budget):
        def score(c):
            return _score(strategy, c['risks'], seen, hits)
        choice = max(pool, key=score)
        reason = {'fixed': '按原始用例顺序', 'risk': '按风险权重之和', 'coverage': '按新增风险数',
                  'feedback': '按风险权重、历史异常和已测次数', 'model': '本地反馈策略'}[strategy]
        if strategy != 'fixed': reason += ' · %.2f' % score(choice)
        if strategy == 'model' and steps and len(pool) > 1 and calls < 3:
            calls += 1
            proposed, explanation, source = state_lab._select(pool, steps, set(seen), config)
            if source == 'model':
                choice, reason = proposed, explanation
            else:
                reason = '模型选择无效，回退本地 · ' + reason
        else:
            source = 'local'
        pool.remove(choice)
        record = records[choice['id']]
        signals = _signals(record)
        seen.update(choice['risks'])
        hits.update(signals)
        steps.append(dict(id=choice['id'], title=choice['title'], risks=choice['risks'], signals=signals,
                          status=record['status'], reason=reason, source=source))
    return {'steps': steps, 'calls': calls, 'curve': [sum(s['status'] == 'fail' for s in steps[:i+1]) for i in range(budget)]}


def schedule(budget=5, faults=None, config=None):
    n = len(state_lab.CASES)
    if type(budget) is not int or not 1 <= budget <= n:
        raise ValueError('预算须为 1 至 7 的整数')
    if faults is None: faults = list(state_lab.FAULTS)
    if not isinstance(faults, list) or not all(isinstance(f, str) and f in state_lab.FAULTS for f in faults):
        raise ValueError('故障选择无效')
    started = time.monotonic()
    records = {c['id']: state_lab.execute(c, set(faults), 'shared') for c in state_lab.CASES}
    failures = sum(r['status'] == 'fail' for r in records.values())
    strategies = list(LOCAL) + (['model'] if config is not None else [])
    results = {name: _replay(name, records, budget, config) for name in strategies}
    results['random'] = {'curve': [round(i * failures / n, 4) for i in range(1, budget+1)], 'steps': [], 'calls': 0,
                         'at_least_one': round(1 - comb(n-failures, budget) / comb(n, budget), 5)}
    return dict(budget=budget, faults=faults, strategies=results, weights=WEIGHTS, records=records,
                order_sensitivity=_order_sensitivity(records, budget),
                engine_sha256=SOURCES, incomplete=sum(r['status'] == 'incomplete' for r in records.values()),
                method='同一批观测逐步公开，固定顺序受场景排列影响。反馈分为各风险的（权重 + 2 × 已发现对应异常数）/（1 + 已选覆盖次数）之和。同分按原始顺序。随机基线为无放回抽样的精确期望。',
                total=n, failures=failures, elapsed_ms=round((time.monotonic()-started)*1000))
