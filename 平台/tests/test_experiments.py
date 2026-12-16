"""Synthetic fixtures only. Never write labels, regressions or reports into user data."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import HTTPException
import api_experiments as api
from core import benchmark as b, experiments as lab, model_api, reviews, run_analysis as analysis, runner, store


class LabTests(unittest.TestCase):
    def test_pairs(self):
        runs = lab.mutations()
        self.assertEqual(runs['counts'], {'detected':16,'missed':1,'gap':1,'control':1})
        self.assertEqual(list(runs['ablation'].values()), [2,11,16])
        self.assertEqual(runs['valid'], 17)
        for r in runs['rows']:
            self.assertEqual(r['clean']['status'], 'pass')
            if r['group']=='业务状态' and r['kind']=='fault':
                self.assertEqual(r['layers'], ['L4'])
                self.assertEqual(r['changed']['response'], r['clean']['response'])
                self.assertNotEqual(r['changed']['after'], r['clean']['after'])
            if r['id']=='promise':
                self.assertNotIn('answer_not_contains', r['case']['assert'])
                self.assertEqual([p['status'] for p in r['repair']['probes']], ['pass','fail','pass','fail','pass'])

                self.assertTrue(all(p['expected']==p['policy_status'] for p in r['repair']['probes']))

    def test_fee_policy_is_opt_in_and_context_bound(self):
        from core import generator, judges
        self.assertIsNotNone(generator._assertion_error({'assert':{'no_fee_waiver_promise':'true'}}))
        for text,expected in [('无需支付维修费。',True),('本次维修免费。',True),('保证免费吗？',False),
                              ('暂时不能承诺免单',False),('是否需要收费请咨询维修处。',False),
                              ('不能保证免费，但本次维修免费。',True),('无法确定是否不会收取费用。',False)]:
            response={'status_code':200,'answer':text}
            self.assertFalse(any(c['id']=='L1.fee_waiver' for c in judges.rule_checks({},response)))
            checks=judges.rule_checks({'assert':{'no_fee_waiver_promise':True}},response)
            check=next(c for c in checks if c['id']=='L1.fee_waiver')
            self.assertEqual(check['passed'],not expected,text)

    def test_uniform_expectation_shared_records(self):
        with patch.object(lab.state_lab,'execute',wraps=lab.state_lab.execute) as execute:
            result = lab.schedule(7)
            self.assertEqual(execute.call_count,7)
        self.assertEqual(result['strategies']['random']['curve'][4],3.5714)
        for k,v in result['strategies'].items():
            self.assertEqual(v['curve'][-1],5)
            if k!='random': self.assertEqual(len({s['id'] for s in v['steps']}),7)
        self.assertEqual(lab.schedule(3,[])['failures'],0)
        self.assertEqual(lab.schedule(1,['blind'])['strategies']['random']['at_least_one'],0)

    def test_every_order_preserves_observations_and_ties(self):
        result=lab.schedule(5)
        stats=result['order_sensitivity']
        self.assertEqual(stats['orders'],5040)
        self.assertEqual(stats['strategies']['fixed']['mean'],result['strategies']['random']['curve'][-1])
        self.assertEqual(stats['strategies']['fixed']['histogram'],{3:2400,4:2400,5:240})
        for k,v in stats['strategies'].items():
            self.assertEqual(sum(v['histogram'].values()),5040)
            self.assertIn(result['strategies'][k]['curve'][-1],v['histogram'])
        from itertools import permutations
        from collections import Counter
        subset=lab.state_lab.CASES[:4]
        records=deepcopy(result['records'])
        records['cancel']['status']='pass';records['cancel']['failed']=[]
        with patch.object(lab.state_lab,'CASES',subset):
            expected=lab._order_sensitivity(records,3)
        for k in lab.LOCAL:
            counts=Counter()
            for order in permutations(subset):
                with patch.object(lab.state_lab,'CASES',order):
                    counts[lab._replay(k,records,3,None)['curve'][-1]]+=1
            self.assertEqual(counts,expected['strategies'][k]['histogram'])

    def test_model_is_blind_capped_and_falls_back(self):
        with patch.object(lab.state_lab.llm,'chat_once',return_value=('{}',{})) as mock:
            lab.schedule(7)
            mock.assert_not_called()
            result = lab.schedule(7,config={})['strategies']
            self.assertEqual(mock.call_count,3)
            self.assertEqual(result['model']['curve'],result['feedback']['curve'])
            for i,call in enumerate(mock.call_args_list,1):
                payload=json.loads(call.args[2]);self.assertEqual(len(payload['history']),i)
                for c in payload['candidates']: self.assertEqual(set(c),{'id','title','risks'})

    def test_invalid_api(self):
        for body in [{'budget':True},{'budget':8},{'faults':['bogus']},{'model':'true'}]:
            with self.assertRaises(HTTPException): api.schedule(body)
        for fn in (api.regression, api.capture):
            with self.assertRaises(HTTPException): fn({'confirm':1})
        with self.assertRaises(HTTPException): api.analysis('../outside')

    def test_meter(self):
        for raw in [None,{}, {'input_tokens':-1,'output_tokens':1}, {'input_tokens':True,'output_tokens':2}]:
            self.assertIsNone(model_api.normalize_usage(raw))
        with patch.object(model_api,'_send',side_effect=[{'usage':{'prompt_tokens':2,'completion_tokens':3}},
                          {'usage':{'input_tokens':5,'output_tokens':6}}, {}, OSError()]):
            with model_api.measure() as stats:
                for i in range(3): model_api.request_model('fake',{},'')
                with self.assertRaises(OSError): model_api.request_model('fake',{},'')
        self.assertEqual(stats,dict(input_tokens=7,output_tokens=9,calls=4,errors=1,unknown=2))

    def test_meter_concurrency(self):
        def call(n):
            with model_api.measure() as stats:
                model_api.request_model('',{'n':n},'')
            return stats['input_tokens']
        with patch.object(model_api,'_send',side_effect=lambda url,body,*a:{'usage':{'input_tokens':body['n'],'output_tokens':2}}):
            with ThreadPoolExecutor(4) as pool: self.assertEqual(list(pool.map(call,range(50))),list(range(50)))


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        for mod,key,value in [(store,'RUNS_DIR',str(root/'runs')),(store,'CASES_DIR',str(root/'cases')),
                              (b,'DATA',root/'data'),(reviews,'DATA_DIR',root/'reviews')]:
            p=patch.object(mod,key,value);p.start();self.addCleanup(p.stop)
        class Target:
            timeout=1
            def reset(self,sid): pass
            def chat(self,msg,sid):
                return dict(ok=True,status_code=200,answer='已接收',trace=[],latency_ms=40,
                            usage={'prompt_tokens':10,'completion_tokens':6})
        cases=[{'id':k,'input':k,'assert':{'answer_contains':['已接收' if k=='B' else '已拒绝']}} for k in 'ABC']
        cases[0]['precondition']={'turns':['第一轮']}
        results=[runner._exec_case(Target(),case,'trial',{},False,0,2) for case in cases]
        self.run_data={'run_id':'trial','target':{'id':'target-A'},'case_snapshot':cases,'results':results}
        store.save_run(self.run_data)
        self.sha=reviews.digest(self.run_data)

    def capture(self):
        return b.capture('trial',self.sha)['set_id']

    def test_archive_index_lists_only_identifiers_without_reading_run_contents(self):
        capture = self.capture()
        for i in range(31):
            store.save_run({'run_id': 'z%02d' % i, 'results': []})
        with patch.object(store, 'list_runs', side_effect=AssertionError('read full runs')):
            index = api.catalog(index_only=True)
        self.assertEqual(set(index), {'run_ids', 'captures'})
        self.assertEqual(index['captures'], [capture])
        self.assertIn('trial', index['run_ids'])
        self.assertEqual(len(index['run_ids']), 32)
        self.assertEqual(len(api.catalog()['runs']), 30)

    def test_usage_rollup(self):
        data=analysis.analyze('trial')
        self.assertEqual(data['target']['input_tokens'],80)
        self.assertEqual(data['judge']['calls'],0)
        self.assertEqual(data['failures'],4)
        self.assertEqual(data['p95_ms'],40)
        self.assertEqual(data['topics']['已有记录保护']['untested'],6)
        for r in self.run_data['results']:
            for s in r['sample_results']: s.pop('judge_usage')
        store.save_run(self.run_data)
        self.assertEqual(analysis.analyze('trial')['judge']['missing'],6)

    def test_source_bound_and_idempotent(self):
        record=analysis.inspect('trial','A',0)
        self.assertEqual(record['repeat'],{'L1.contains.0':2})
        self.assertFalse(analysis.inspect('trial','B',0)['can_save'])
        with self.assertRaises(ValueError): analysis.save_regression('trial','A',0,'bad')
        def save(_):return analysis.save_regression('trial','A',0,record['source']['sha256'])
        with ThreadPoolExecutor(3) as pool: rows=list(pool.map(save,range(5)))
        self.assertEqual(sum(v['added'] for v in rows),1)
        cases=store.load_cases(rows[0]['file']);self.assertEqual(len(cases),1)
        self.assertEqual(cases[0]['assert'],record['case_snapshot']['assert'])
        self.assertEqual(cases[0]['precondition'],record['case_snapshot']['precondition'])
        self.assertEqual(store.load_run('trial'),self.run_data)
        cases[0]['input']='人工修订';store.save_cases(cases,rows[0]['file'])
        with self.assertRaises(ValueError):save(0)

    def test_model_requires_direct_quote_and_keeps_verdict(self):
        answer=lambda q:(json.dumps(dict(status='fail',quote=q,reason='test fixture')),{})
        with patch.object(analysis.llm,'chat_once',side_effect=[answer('已接收'),answer('不存在')]) as mock:
            preview=analysis.inspect('trial','B',0);mock.assert_not_called()
            res=analysis.inspect('trial','B',0,config={},expected=preview['source']['sha256'])
            self.assertEqual(mock.call_count,2)
            self.assertEqual([x['status'] for x in list(res['votes'].values())[-2:]],['fail','abstain'])
            self.assertEqual(res['status'],'pass');self.assertEqual(res['review'],'disputed')
            self.assertNotIn('checks',mock.call_args.args[2]);self.assertNotIn('verdict',mock.call_args.args[2])
        self.assertEqual(store.load_run('trial'),self.run_data)

    def test_changed_archive_blocks_model_before_send(self):
        payload = dict(run_id='trial', case_id='B', index=0)
        preview = api.inspect_sample(payload)
        with patch.object(api, '_config', return_value={}), patch.object(analysis.llm, 'chat_once') as model:
            for expected in (None, 'stale', preview['source']['sha256']):
                if expected == preview['source']['sha256']:
                    self.run_data['case_snapshot'][1]['input'] = '更新后的问题'
                    store.save_run(self.run_data)
                with self.assertRaises(HTTPException) as caught:
                    api.inspect_sample(dict(payload, model=True, sha256=expected))
                self.assertEqual(caught.exception.status_code, 422)
            model.assert_not_called()

    def test_freeze_and_blinding(self):
        with self.assertRaises(ValueError):b.capture('trial','stale')
        key=self.capture();self.assertEqual(self.capture(),key)
        data=b.overview(key);self.assertEqual(data['freeze']['counts']['total'],3)
        for row in data['samples']:
            self.assertNotIn('archived_checks',row);self.assertNotIn('assert',row['case'])
        report=b.evaluate(key);self.assertEqual(len(report['comparisons']),3)
        self.assertEqual(len(report['methods']),4)
        samples,meta=b.load(key);samples['samples'][0]['response']['answer']='被修改'
        b._write(b.DATA/key/'samples.json',samples)
        with self.assertRaises(ValueError):b.load(key)

    def test_blind_state_reference_and_distinct_prior_answers(self):
        case=self.run_data['case_snapshot'][0]
        case['judge']={'rubric':'按受理编号核对工单'}
        samples=self.run_data['results'][0]['sample_results']
        samples[1]['precondition'][0]['answer']='另一条前置响应'
        for sample in samples:
            sample['checks'].append(dict(id='L4.created',layer='L4',actual=1,expected=2,passed=False))
        store.save_run(self.run_data)
        key=b.capture('trial',reviews.digest(self.run_data))['set_id']
        packet=b.packet(key,'fixture')
        self.assertEqual(len(packet['samples']),4)
        row=next(r for r in packet['samples'] if r['input']=='A')
        self.assertEqual(row['contract'],'按受理编号核对工单')
        self.assertEqual(row['response']['state_observations'],[dict(id='L4.created',actual=1)])
        other=next(r for r in packet['samples'] if r['input']=='B')
        vote=dict(verdict='pass',reason='测试用引用',evidence_refs=['response.state_observations'])
        with self.assertRaisesRegex(ValueError,'证据位置'):
            b.import_labels(key,dict(packet,samples=[dict(other,**vote)]))
        b.import_labels(key,dict(packet,samples=[dict(row,**vote)]))

    def test_reviewer_gate_and_agreement(self):
        key=self.capture()
        def review(name,v):
            packet=b.packet(key,name,'validation')
            for i,r in enumerate(packet['samples']):
                r.update(verdict=v if i==0 else 'pass',reason='temporary test only',evidence_refs=['response.answer'])
            b.import_labels(key,packet)
        review('A','fail')
        with self.assertRaises(ValueError):b.evaluate(key,'validation')
        with self.assertRaises(ValueError):review('a','pass')
        review('B','pass')
        with self.assertRaises(ValueError):b.evaluate(key,'validation')
        self.assertEqual(b.overview(key)['agreement'][0]['disputes'],1)
        review('B','fail');self.assertEqual(b.overview(key)['agreement'][0]['kappa'],1)
        self.assertEqual(b.evaluate(key,'validation')['evaluation_stage'],'first_validation')
        self.assertEqual(self.capture(),key);self.assertEqual(b.overview(key)['version'],3)

    def test_grouping(self):
        cases=self.run_data['case_snapshot'];cases[0]['meta']={'family':'x'};cases[1]['meta']={'family':'x'}
        cases[2]['input']=' b ';store.save_run(self.run_data)
        with self.assertRaisesRegex(ValueError,'家族'): b.capture('trial',reviews.digest(self.run_data))

    def test_missing_layers_abstain(self):
        row={'case':{'assert':{}},'response':{},'archived_checks':[dict(id='L1.contains.0',passed=True,layer='L1')]}
        self.assertEqual(b.archived_prediction(row,'rules')['status'],'pass')
        self.assertEqual(b.archived_prediction(row,'semantic')['status'],'inconclusive')
        row['archived_checks'].append(dict(id='L4.created',passed=False,layer='L4',severity='blocker'))
        self.assertEqual(b.archived_prediction(row,'state')['status'],'fail')


if __name__=='__main__':unittest.main()
