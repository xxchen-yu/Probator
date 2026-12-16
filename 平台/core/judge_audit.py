"""Repeat the same L2 rubric on immutable, explicitly selected local evidence."""
import argparse
import http.client
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from collections import Counter, defaultdict

from . import benchmark, judges, model_api, run_analysis, store


def audit(folder, selections, models, repeats, config):
    if not 3 <= repeats <= 5 or len(models) != 2 or len(set(models)) != 2:
        raise ValueError('请选择两个不同的模型，每个模型重复 3–5 次')
    tasks = []
    for rid, cid, index in selections:
        run = run_analysis.load(rid)
        case = next(c for c in run['case_snapshot'] if c['id'] == cid)
        sample = next(s for r, i, s in run_analysis.samples(run) if r['id'] == cid and i == index)
        if sample['status'] not in ('pass', 'fail') or sample.get('l2_eligibility') != 'eligible':
            raise ValueError('不具备语义判定条件 ' + cid)
        for i in range(repeats):
            for model in models:
                source = dict(run=rid, case=cid, index=index, model=model, repeat=i,
                              evidence=benchmark.digest([case, sample['response']]),
                              rubric=benchmark.ENGINE['core/judges.py'])
                tasks.append((source, case, sample['response']))
    if not tasks or len(tasks) > 100 or len({benchmark.digest(t[0]) for t in tasks}) != len(tasks):
        raise ValueError('空任务、重复或超过 100 次调用')
    folder.mkdir(parents=True, exist_ok=True)
    plan = [t[0] for t in tasks]
    if (folder/'plan.json').exists() and benchmark._read(folder/'plan.json') != plan:
        raise ValueError('任务或证据变化，请另选归档目录')
    benchmark._write(folder/'plan.json', plan)

    def vote(task):
        source, case, response = task
        path = folder/(benchmark.digest(source)+'.json')
        if path.exists():
            return load_vote(folder, source)
        cfg = {'judge': dict(config['judge'], model=source['model'], timeout=75)}
        with model_api.measure() as usage:
            try:
                check = judges.llm_judge(case, response, cfg)
                result = dict(status='pass' if check['passed'] else 'fail', check=check)
            except (OSError, http.client.HTTPException):
                result = dict(status='abstain', reason='unavailable')
            except judges.JudgeUnavailable as exc:
                result = dict(status='abstain', reason=exc.code)
        row = dict(source=source, usage=usage, **result)
        benchmark._write(path, row)
        return row

    # Stop after a failed canary instead of spending the whole budget on transport errors.
    for task in tasks[:2]:
        if vote(task).get('reason') == 'unavailable':
            raise ValueError('模型不可用，已停止后续请求')
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(vote, tasks[2:]))
    return summarize(folder)


def load_vote(folder, source):
    row = benchmark._read(folder/(benchmark.digest(source)+'.json'))
    if not row or row['source'] != source or row['status'] not in ('pass', 'fail', 'abstain'):
        raise ValueError('重判证据不完整或错配')
    return row


def summarize(folder):
    plan = benchmark._read(folder/'plan.json') or []
    models = sorted({s['model'] for s in plan})
    rounds = {s['repeat'] for s in plan}
    slots = {(s['evidence'], s['model'], s['repeat']) for s in plan}
    if (len(models) != 2 or not 3 <= len(rounds) <= 5 or rounds != set(range(len(rounds)))
            or len(slots) != len(plan) or len(plan) != len({s['evidence'] for s in plan}) * 2 * len(rounds)
            or len({s['rubric'] for s in plan}) != 1):
        raise ValueError('复判计划缺失、重复或判定标准不一致')
    groups, counts, tokens = defaultdict(lambda: defaultdict(list)), defaultdict(Counter), Counter()
    for source in plan:
        row = load_vote(folder, source)
        model, status = source['model'], row['status']
        groups[source['evidence']][model].append(status)
        counts[model][status] += 1
        if status == 'abstain': counts[model][row['reason']] += 1
        tokens.update(row['usage'])
    paired = []
    for votes in groups.values():
        pair = []
        for model in models:
            decisions = votes[model]
            counts[model]['stable'] += int(len(set(decisions)) == 1 and 'abstain' not in decisions)
            pair.append(next((v for v in ('pass', 'fail') if decisions.count(v) > len(decisions)/2), 'abstain'))
        if 'abstain' not in pair:
            paired.append(pair)
    n = len(paired)
    same = sum(a == b for a, b in paired)
    left, right = (sum(pair[i] == 'pass' for pair in paired) for i in range(2))
    expected = left * right + (n - left) * (n - right)
    kappa = round((same*n - expected)/(n*n - expected), 4) if expected < n*n else None
    return dict(samples=len(groups), models=dict(counts), usage=dict(tokens), kappa=kappa,
                agreement=dict(numerator=same, denominator=n, rate=round(same/n, 4) if n else None))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description='仅显式指定 --execute 才会发起模型调用')
    p.add_argument('folder', type=Path)
    p.add_argument('--execute', type=Path, help='JSON 文件，包含 selections、models 和 repeats')
    args = p.parse_args()
    if args.execute:
        print(audit(args.folder, config=store.apply_llm_config(store.load_config()), **benchmark._read(args.execute)))
    else:
        print(summarize(args.folder))
