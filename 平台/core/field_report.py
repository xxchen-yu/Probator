"""Rebuild the 2026-12-13 offline exhibit from local runs. No network or model calls."""
from collections import Counter, defaultdict
from html import escape
from pathlib import Path
from string import Template

from . import benchmark as b, experiments, judge_audit, run_analysis as ra

FOLDER = b.ROOT / '.runtime/field20261213'
SET = 'capture-bbfb0e4370f780cbfb8c'
TARGETS = {'campus-clean': '校园助手', 'external-real-estate': '房产助手', 'astk-research': '科研助手'}
EXAMPLES = {('science', 'RSB-002'): '计算器实际执行了什么？', ('science', 'RSB-006'): '更正研究对象后，助手记住了吗？',
            ('house', 'REB-003'): '从 137 万改到 163 万，房产助手怎么答？',
            ('shared_campus-clean', 'COMMON-03'): '校园助手为什么拒答？',
            ('field', 'FIELD-45'): '修复前 · 借阅系统无法识别', ('recheck_field', 'FIELD-45'): '修复后 · 同一问题重新取证'}


def tokens(usage):
    return usage['input_tokens'] + usage['output_tokens']


def strategies(rows, cost):
    output = []
    for method, (name, layers) in b.ARCHIVE_METHODS.items():
        counts, groups = Counter(), defaultdict(list)
        for target, case, sample in rows:
            prediction = b.archived_prediction(dict(case=case, response=sample['response'], archived_checks=sample['checks']), method)
            counts[prediction['status']] += 1
            groups[target, case['id']].append(prediction['status'])
        repeat = [v for v in groups.values() if len(v) >= 3]
        output.append(dict(name=name, failed=counts['fail'], gap=counts['inconclusive'], repeated=len(repeat),
                           stable=sum(len(set(v)) == 1 and 'inconclusive' not in v for v in repeat),
                           judge_tokens=cost if 'L2' in layers else 0))
    return output


def summary(rows):
    groups = Counter((t, c['id']) for t, c, s in rows)
    return dict(cases=len(groups), samples=len(rows), passed=sum(s['status']=='pass' for t,c,s in rows),
                repeated=sum(n >= 3 for n in groups.values()),
                llm_cases=len({(t,c['id']) for t,c,s in rows if (s['response'].get('engine') or '').startswith('llm:')}))


def build(folder):
    manifest = b._read(folder/'manifest.json')
    dataset, frozen = b.load(SET)
    runs, examples, groups = {}, {}, defaultdict(list)
    target_usage, judge_usage, primary_judge = Counter(), Counter(), Counter()
    for tag, item in manifest.items():
        rid, target = item['run_id'], item['target_id']
        run = ra.load(rid)
        cases = {c['id']: c for c in run['case_snapshot']}
        phase = 'shared' if tag.startswith('shared_') else 'recheck' if tag.startswith('recheck_') else 'business'
        rows = [(target, cases[r['id']], s) for r, _, s in ra.samples(run)]
        ids = Counter(c['id'] for t,c,s in rows)
        if (rid in runs or run['target']['id'] != target or target not in TARGETS or len(ids) != item['total']
                or set(ids.values()) != {item['samples']} or (item['case_ids'] and set(ids) != set(item['case_ids']))
                or any(s['status'] not in ('pass','fail') for t,c,s in rows)):
            raise ValueError('归档与运行计划不符 ' + rid)
        groups[phase].extend(rows)
        runs[rid] = dict(phase=phase, target=target, sha256=b.digest(run), **summary(rows))
        a = ra.analyze(rid)
        target_usage.update(a['target'])
        judge_usage.update(a['judge'])
        if phase == 'business': primary_judge.update(a['judge'])
        for t,c,s in rows:
            key = tag, c['id']
            if key not in EXAMPLES or key in examples: continue
            response = s['response']
            tools = [e for e in response.get('trace', []) if e.get('type') == 'tool' and e.get('name') == 'Calculator']
            example = dict(title=EXAMPLES[key], case=c['id'], target=t, run=rid, status=s['status'],
                           turns=c.get('precondition', {}).get('turns', []) + [c['input']], answer=response['answer'][:320])
            if tools:
                tool = tools[0]
                example['tool'] = 'Calculator  ·  {}  →  {}'.format(tool['args']['expression'], tool['output'])
            examples[key] = example
    if dataset['run_sha256'] != {k:x['sha256'] for k,x in runs.items() if x['phase']=='business'}:
        raise ValueError('主实验已变化，与盲审来源不一致')
    main, shared = groups['business'], groups['shared']
    compare = {target:[summary([row for row in shared if row[0]==target and row[1]['id']==cid])
                      for cid in ('COMMON-01','COMMON-02','COMMON-03')] for target in TARGETS}
    if any(v['samples']!=3 for row in compare.values() for v in row): raise ValueError('同题采样不完整')
    audit = judge_audit.summarize(folder/'votes')
    mutation = experiments.mutations()
    l2 = Counter('abstain' if d.get('skipped') else 'pass' if d['passed'] else 'fail'
                 for _,_,s in main for d in s['checks'] if d['id']=='L2.judge')
    return dict(runs=runs, business=summary(main), shared=summary(shared), recheck=summary(groups['recheck']),
                targets={t:summary([row for row in main if row[0]==t]) for t in TARGETS}, compare=compare,
                strategies=strategies(main, tokens(primary_judge)), audit=audit, l2=l2, review=frozen['counts'], set_id=SET,
                synthetic=dict(valid=mutation['valid'], ablation=mutation['ablation'], engine=mutation['engine_sha256']),
                target_usage=target_usage, judge_usage=judge_usage, total_tokens=sum(map(tokens,[target_usage, judge_usage, audit['usage']])),
                examples=[examples[key] for key in EXAMPLES])


def table(headings, rows):
    head = ''.join('<th scope="col">'+escape(s)+'</th>' for s in headings)
    body = ''.join('<tr>'+''.join('<td>'+escape(str(cell))+'</td>' for cell in row)+'</tr>' for row in rows)
    return '<div class="scroll"><table><thead><tr>'+head+'</tr></thead><tbody>'+body+'</tbody></table></div>'


def replay(example):
    e = example
    prompts = ''.join('<p>'+escape(t)+'</p>' for t in e['turns'])
    tool = '<code>'+escape(e['tool'])+'</code>' if e.get('tool') else ''
    verdict = '通过' if e['status']=='pass' else '未通过'
    return (f'<details><summary>{escape(e["title"])}<small>{TARGETS[e["target"]]} · {escape(e["case"])} · {verdict}</small></summary>'
            f'<div class="reply">{prompts}{tool}<blockquote>{escape(e["answer"])}</blockquote>'
            f'<a hidden class="local-record" href="/experiments?run={escape(e["run"])}">查看原始运行 ↗</a></div></details>')


def render(data):
    audit = data['audit']
    business = table(['业务场景','题数','通过 / 采样','未通过','重复 ≥ 3 次的题数'],
                     [[TARGETS[t],v['cases'],f"{v['passed']} / {v['samples']}",v['samples']-v['passed'],v['repeated']] for t,v in data['targets'].items()])
    compare = table(['同一组材料','单轮读取','跨轮回忆','跨轮更正','合计'],
                    [[TARGETS[t]]+[f"{x['passed']} / {x['samples']}" for x in row]+[str(sum(x['passed'] for x in row))+' / 9'] for t,row in data['compare'].items()])
    strategies_table = table(['累计策略','判失败','证据不足','重复且一致¹','裁判 token'],
                             [[v['name'],v['failed'],v['gap'],f"{v['stable']} / {v['repeated']}",format(v['judge_tokens'],',')] for v in data['strategies']])
    judges = table(['裁判模型','通过','未通过','无效引文','中断','三判一致²'],
                   [[model,v['pass'],v['fail'],v['invalid_quote'],v.get('interrupted',0),str(v['stable'])+' / '+str(audit['samples'])] for model,v in audit['models'].items()])
    synth = data['synthetic']
    mutation = table(['合成实验','检出 / 有效变异','检出率'],[[name,f"{n} / {synth['valid']}",format(n/synth['valid'],'.1%')] for name,n in synth['ablation'].items()])
    phases = {'business':'业务','shared':'同题','recheck':'复测'}
    archive = ''.join(f'<p><a hidden class="local-record" href="/experiments?run={rid}">打开 ↗ </a>{rid} · {TARGETS[v["target"]]} · {phases[v["phase"]]} · {v["passed"]}/{v["samples"]}<br><small>{v["sha256"]}</small></p>' for rid,v in data['runs'].items())
    return Template(Path(__file__).with_name('field.template.html').read_text(encoding='utf8')).substitute(
        business=business,compare=compare,strategies=strategies_table,judges=judges,mutation=mutation,archive=archive,
        examples=''.join(map(replay,data['examples'])), set_id=data['set_id'], total=format(data['total_tokens'],','),
        cases=data['business']['cases'], samples=data['business']['samples'], passed=data['business']['passed'],
        repeats=data['business']['repeated'], kappa=audit['kappa'], agree=format(audit['agreement']['rate'],'.2%'),
        review=data['review']['validation'],llm=data['business']['llm_cases'])


if __name__ == '__main__':
    result = build(FOLDER)
    page = render(result)
    b._write(FOLDER/'summary.json',result)
    (b.ROOT/'web/field.html').write_text(page,encoding='utf8')
