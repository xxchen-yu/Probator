import http.client
from pathlib import Path
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

from core import benchmark as b, field_report as field, judge_audit, model_api, run_analysis


class FieldTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_interrupt_is_not_a_success(self):
        with patch('core.model_api.open_url') as request, model_api.measure() as usage:
            request.return_value.__enter__.return_value.read.side_effect = http.client.IncompleteRead(b'x')
            with self.assertRaises(urllib.error.URLError):
                model_api.request_model('http://localhost/test', {}, '')
            self.assertEqual((usage['unknown'],usage['errors']), (1,1))

    def test_pair_majorities_and_missing_votes(self):
        plan = []
        for evidence, votes in enumerate([('ppp','ppp'),('fff','fff'),('ppf','fff'),('pfa','ppp')]):
            for model, sequence in zip(('A','B'), votes):
                for i, v in enumerate(sequence):
                    src = dict(model=model, evidence=str(evidence), repeat=i, rubric='same')
                    plan.append(src)
                    b._write(self.folder/(b.digest(src)+'.json'),dict(source=src,usage={},reason='interrupted',
                             status={'p':'pass','f':'fail','a':'abstain'}[v]))
        def report(tasks):
            b._write(self.folder/'plan.json',tasks)
            return judge_audit.summarize(self.folder)
        self.assertEqual(report(plan)['agreement'],dict(numerator=2,denominator=3,rate=0.6667))
        self.assertEqual(report(plan)['kappa'],0.4)
        self.assertIsNone(report(plan[:6])['kappa'])
        self.assertIsNone(report(plan[-6:])['agreement']['rate'])
        for invalid in [plan + plan[:1],plan[:-1],[]]:
            with self.assertRaises(ValueError): report(invalid)
        (self.folder/(b.digest(plan[0])+'.json')).unlink()
        with self.assertRaises(ValueError): report(plan)

    def test_family_shared_between_services_without_losing_identical_answers(self):
        runs = {}
        cases = [dict(id=str(i),input='q'+str(i)) for i in range(2)]
        for rid in ('A','B'):
            check = dict(id='L2.judge',layer='L2',skipped=True,passed=True)
            sample = dict(status='pass',response={'answer':'same'},checks=[check])
            runs[rid] = dict(run_id=rid,case_snapshot=cases,target={'id':rid,'name':rid},
                             results=[dict(id=c['id'],sample_results=[sample,sample]) for c in cases])
        with patch.object(b,'DATA',self.folder), patch.object(run_analysis,'load',side_effect=runs.get):
            frozen = b.capture_many({k:b.digest(r) for k,r in runs.items()})
            self.assertEqual(frozen['counts'],dict(development=2,validation=2,total=4,families=2))
            sid = frozen['set_id']
            judge = b.evaluate(sid)['judge_only']
            self.assertEqual(judge['inconclusive'],2)
            self.assertIsNone(judge['kappa'])
            with self.assertRaises(ValueError): b.evaluate(sid,'validation')

    def test_strategies_separate_abstentions_and_explicit_failures(self):
        rows = [('A',{'id':'1'},dict(status='pass',checks=[dict(id='L1.contains',layer='L1',severity='major',passed=True)],response={}))]*3
        stats = field.strategies(rows,100)
        self.assertEqual((stats[0]['stable'],stats[0]['judge_tokens']),(1,0))
        self.assertEqual((stats[1]['stable'],stats[1]['gap'],stats[1]['judge_tokens']),(0,3,100))
        self.assertEqual(field.summary(rows)['cases'],1)
        self.assertEqual(field.summary(rows)['llm_cases'],0)

    def test_example_escapes_output(self):
        x = field.replay(dict(title='a',case='b',target='astk-research',status='pass',turns=['<b>'],answer='<script>',run='test'))
        self.assertNotIn('<script>',x)
        self.assertIn('&lt;b&gt;',x)
