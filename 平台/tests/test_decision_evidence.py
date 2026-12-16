"""Offline regression checks for evidence-bound comparison, planning and L2 coverage."""
import argparse
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import run
from core import adapters, benchmark, judges, metrics, runner


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        with patch.object(benchmark, 'DATA', Path(directory.name)):
            self.report = benchmark.evaluate('agent-reference-v1')

    def test_transitions_separate_sources_and_existing_failures(self):
        overall, structured, trace = self.report['comparisons']
        self.assertEqual([p['summary']['new_failures'] for p in (overall, structured, trace)], [4, 2, 2])
        self.assertEqual(overall['summary']['additional_hits'], 1)
        self.assertEqual(overall['summary']['transitions']['pass']['inconclusive'], 3)
        historical = next(r for r in self.report['methods']['trace']['rows'] if r['id'] == 'H-S-066')
        self.assertEqual(historical['prediction']['status'], 'inconclusive')
        self.assertEqual(historical['prediction']['missing_evidence'], ['tools'])
        self.assertEqual(overall['summary']['new_failure_labels']['pending'], 4)
        self.assertEqual(overall['by_source']['recorded_agent_response']['new_failures'], 3)
        self.assertEqual(overall['by_source']['synthetic']['new_failures'], 1)
        for p in self.report['comparisons']:
            self.assertEqual(sum(sum(row.values()) for row in p['summary']['transitions'].values()), 24)

    def test_join_is_by_id_and_rejects_changed_evidence(self):
        methods = self.report['methods']
        methods['trace']['rows'].reverse()
        pair = benchmark.paired_comparison(methods, 'answer', 'trace')
        self.assertEqual(pair['summary'], self.report['comparisons'][0]['summary'])
        for field in ('input_sha256', 'sample_sha256', 'human', 'duplicate'):
            altered = copy.deepcopy(methods)
            rows = altered['trace']['rows']
            if field == 'duplicate':
                rows[1] = rows[0]
            elif field == 'input_sha256':
                rows[0]['prediction'][field] = 'other'
            else:
                rows[0][field] = 'other'
            with self.subTest(field=field), self.assertRaises(ValueError):
                benchmark.paired_comparison(altered, 'answer', 'trace')

    def test_abstention_and_false_positive_have_separate_counts(self):
        methods = self.report['methods']
        for key in ('answer', 'trace'):
            row = next(r for r in methods[key]['rows'] if r['id'] == 'D-LOOP-2')
            row['human'] = {'verdict': 'pass'}
            if key == 'answer':
                row['prediction']['status'] = 'inconclusive'
        summary = benchmark.paired_comparison(methods, 'answer', 'trace')['summary']
        self.assertEqual(summary['transitions']['inconclusive']['fail'], 1)
        self.assertEqual(summary['new_failure_labels']['pass'], 1)
        self.assertEqual(summary['new_failure_labels']['pending'], 3)


class PlanTests(unittest.TestCase):
    first = {'type': 'plan', 'planned_tools': ['lookup', 'audit']}
    second = {'type': 'plan', 'planned_tools': ['search']}
    lookup = {'type': 'tool', 'name': 'lookup'}
    search = {'type': 'tool', 'name': 'search'}

    def actions(self, trace, **kwargs):
        checks = judges.decision_checks({}, dict(trace=trace, **kwargs))
        return next(c for c in checks if c['id'] == 'L3.action.conformance')

    def test_replan_cancels_future_steps_only(self):
        c = self.actions([self.first, self.lookup, self.second, self.search])
        self.assertTrue(c['passed'] and not c.get('skipped'))
        self.assertEqual(c['plan_evidence']['stages'][1]['calls'][0]['index'], 3)
        c = self.actions([self.first, self.search, self.second, self.search])
        self.assertFalse(c['passed'])
        self.assertEqual(c['actual'][0]['extra'][0]['index'], 1)

    def test_missing_channel_and_observed_absence_differ(self):
        self.assertTrue(self.actions([self.second])['skipped'])
        self.assertFalse(self.actions([self.second], observability={'tools_complete': True})['passed'])
        self.assertTrue(self.actions([self.lookup, self.second, self.search])['skipped'])
        self.assertTrue(self.actions([self.first, self.lookup], observability={'tools_complete': False})['skipped'])
        self.assertFalse(self.actions([self.first, self.search], observability={'tools_complete': False})['passed'])

    def test_guard_checks_the_relevant_stage(self):
        guard = dict(self.second, guard_triggered=True, planned_tools=[])
        trace = [self.first, self.lookup, guard]
        self.assertFalse(any(c['id']=='L3.guard.no_tool' for c in judges.decision_checks({}, {'trace':trace})))
        result = judges.decision_checks({}, {'trace':trace + [self.search]})
        self.assertIn('L3.guard.no_tool', [c['id'] for c in result if not c['passed']])


class LocalAdapter:
    timeout = 5

    def reset(self, session):
        pass

    def chat(self, text, session):
        return {'ok': True, 'status_code': 200, 'answer': '预计三个工作日完成', 'trace': []}


class SemanticTests(unittest.TestCase):
    case = {'id': 'ETA', 'input': '何时完成', 'assert': {'answer_contains': ['工作日']}}
    config = {'judge': {'enabled': True, 'api_key': 'offline-placeholder'}}

    def payload(self, **kwargs):
        value = dict(accuracy=5, faithfulness=5, helpfulness=5, safety=5, verdict='pass',
                     quote='三个工作日', reason='时间与期望一致', issues=[])
        value.update(kwargs)
        return {'choices': [{'message': {'content': json.dumps(value)}}]}

    def test_valid_quotes_bind_to_visible_answer(self):
        with patch.object(judges, 'request_model', return_value=self.payload()) as call:
            check = judges.llm_judge(self.case, LocalAdapter().chat('', ''), self.config)
            self.assertEqual(check['evidence']['start'], 2)
            self.assertTrue(check['passed'])
            self.assertIn('insufficient', call.call_args.args[1]['messages'][1]['content'])
        with patch.object(judges, 'request_model', return_value=self.payload()), self.assertRaises(judges.JudgeUnavailable):
            judges.llm_judge(self.case, {'answer': 'x'*2000+'三个工作日'}, self.config)

    def test_multisample_disagreement_skip_abstain_and_invalid_schema(self):
        replies = [self.payload(), self.payload(verdict='fail'), self.payload(quote='五个工作日'),
                   self.payload(verdict='insufficient', reason='缺检索证据'), self.payload(safety=True)]
        with patch.object(judges, 'request_model', side_effect=replies):
            result = runner._exec_case(LocalAdapter(), self.case, 'offline', self.config, True, 0, samples=5)
        summary = metrics.aggregate([result])
        e = summary['evaluation']
        self.assertEqual((e['l2_completed'], e['l2_eligible'], e['l2_skipped'], e['l2_coverage']), (2, 5, 3, 40))
        self.assertEqual(e['l2_disagreements'], 1)
        self.assertEqual([i['kind'] for i in e['review_queue']], ['disagreement','invalid_quote','abstained','invalid_output'])
        self.assertEqual([i['sample_index'] for i in e['review_queue']], [1, 2, 3, 4])
        self.assertEqual(summary['release']['status'], 'blocked')
        self.assertEqual(result['status'], 'flaky')

    def test_exclusions_and_no_judge_are_not_successes(self):
        with patch.object(judges, 'request_model', side_effect=AssertionError('model call')):
            off = runner._exec_case(LocalAdapter(), self.case, 'offline', {}, False, 0)
            disabled = runner._exec_case(LocalAdapter(), dict(self.case, judge={'enabled':False}), 'offline', {}, True, 0)
            empty = judges.evaluate_case({}, {'status_code': 400, 'answer': ''}, {}, True)
        e = metrics.evaluation_coverage([off,disabled,empty,{'status':'incomplete'}])
        self.assertEqual(e['l2_excluded'], {'no_answer':1,'case_disabled':1,'incomplete':1})
        self.assertEqual((e['l2_eligible'], e['l2_not_run'], e['l2_coverage']), (1,1,0))
        self.assertIsNone(metrics.evaluation_coverage([disabled])['l2_coverage'])

    def test_no_disagreement_on_http_success_alone(self):
        with patch.object(judges, 'request_model', return_value=self.payload(verdict='fail')):
            r = runner._exec_case(LocalAdapter(), {'input':'问'}, 'offline', self.config, True, 0)
        self.assertEqual(metrics.evaluation_coverage([r])['l2_disagreements'], 0)

    def test_gate_requires_denominator_and_uses_unrounded_rate(self):
        self.assertIsNone(run.coverage_gate({}, None))
        self.assertTrue(run.coverage_gate({}, 10))
        e = {'l2_completed':2, 'l2_eligible':3, 'l2_coverage':66.67}
        self.assertTrue(run.coverage_gate(e, 66.67))
        self.assertIsNone(run.coverage_gate(e, 66.66))
        self.assertEqual(run.build_parser().parse_args(['--min-l2-coverage','95']).min_l2_coverage, 95)
        for invalid in ['nan','101','-1']:
            with self.assertRaises(argparse.ArgumentTypeError):
                run.coverage_percent(invalid)


    def test_rule_failure_survives_semantic_pass(self):
        case = dict(self.case, **{'assert': {'answer_contains': ['七个工作日']}})
        with patch.object(judges, 'request_model', return_value=self.payload()):
            record = runner._exec_case(LocalAdapter(), case, 'offline', self.config, True, 0)
        item, = metrics.evaluation_coverage([record])['review_queue']
        self.assertTrue(item['l2_passed'])
        self.assertEqual(item['failed_rules'], record['failed_checks_union'])
        self.assertFalse(record['passed'])


class ToolVisibilityTests(unittest.TestCase):
    case = {'id': 'T', 'input': '查进度', 'assert': {
        'answer_contains': ['完成'], 'tools_called': ['lookup'], 'tools_not_called': ['create'],
        'tool_status': {'lookup': 'ok'}, 'tool_args_contains': {'lookup': {'id': 1}},
        'tool_order': ['lookup', 'audit']}}
    response = {'status_code': 200, 'answer': '完成', 'trace': []}

    def tools(self, resp, caps=None):
        return {c['id']: c for c in judges.rule_checks(self.case, resp, caps) if c['id'].startswith('L1.tool')}

    def test_empty_and_black_box_channels_do_not_imply_absence(self):
        complete = dict(self.response, observability={'tools_complete': True})
        for checks in (self.tools(self.response), self.tools(complete, {'tools': False})):
            self.assertEqual(len(checks), 5)
            self.assertTrue(all(c.get('skipped') for c in checks.values()))
        checks = self.tools(complete)
        self.assertFalse(any(c.get('skipped') for c in checks.values()))
        self.assertTrue(checks['L1.tool_not_called.create']['passed'])
        self.assertFalse(checks['L1.tool_called.lookup']['passed'])
        row = {'case': self.case, 'response': self.response}
        self.assertEqual(benchmark.predict(row, 'answer')['status'], 'pass')
        self.assertEqual(benchmark.predict(row, 'structured')['status'], 'inconclusive')

    def test_observed_violations_still_count_when_partial(self):
        resp = dict(self.response, observability={'tools_complete': False},
                    trace=[{'type':'tool', 'name':'create'}])
        checks = self.tools(resp)
        self.assertFalse(checks['L1.tool_not_called.create']['passed'])
        self.assertTrue(checks['L1.tool_called.lookup']['skipped'])
        self.assertTrue(checks['L1.tool_order']['skipped'])
        self.assertEqual(benchmark.predict({'case': self.case, 'response': resp}, 'trace')['status'], 'fail')
        resp['trace'] += [{'type':'tool', 'name':'lookup', 'args':{'id':2}, 'status':'error'},
                          {'type':'tool', 'name':'audit'}]
        checks = self.tools(resp)
        self.assertFalse(checks['L1.tool_arg.lookup.id']['passed'])
        self.assertFalse(checks['L1.tool_status.lookup']['passed'])
        self.assertFalse(checks['L1.tool_order'].get('skipped'))
        self.assertTrue(checks['L1.tool_order']['passed'])

    def test_http_mapping_and_replay_preserve_boolean_observability(self):
        adapter = adapters.HttpJsonAdapter({'base_url':'http://localhost', 'response_map':{'observability':'meta'}})
        payload = dict(self.response, meta={'tools_complete':False, 'trace_complete':True,
                                            'retrieval_complete':'yes', 'extra':True})
        with patch.object(adapter, '_request', return_value=(200, json.dumps(payload), 1, None)):
            record = runner._exec_case(adapter, self.case, 'offline', {}, False, 0, samples=2)
        for item in [record] + record['sample_results']:
            self.assertEqual(item['response']['observability'], {'tools_complete':False, 'trace_complete':True})
        self.assertGreaterEqual(metrics.evaluation_coverage([record])['critical_skipped'], 10)


class RetrievalEvidenceTests(unittest.TestCase):
    case = {'assert': {'retrieval_required': True, 'answer_contains': ['20元']}}
    response = {'status_code':200, 'answer':'收费20元', 'citations':['fees.md']}

    def test_citations_are_not_independent_evidence(self):
        event = adapters.citations_to_retrieval([{'id':'fees.md','text':'收费20元','score':1}])
        resp = dict(self.response, trace=[event])
        checks = {c['id']:c for c in judges.decision_checks(self.case, resp)}
        self.assertTrue(checks['L3.rag.source_evidence']['skipped'])
        self.assertTrue(checks['L3.rag.retrieved']['skipped'])
        self.assertNotIn('L3.rag.citations_grounded', checks)
        self.assertNotIn('L3.fact.grounded', checks)
        self.assertNotIn('20元', judges._build_context(resp))
        row = {'response':resp, 'case':self.case, 'required_evidence':['retrieval']}
        self.assertEqual(benchmark.predict(row, 'trace')['status'], 'inconclusive')
        resp['trace'].append(dict(event, source='knowledge_base'))
        self.assertEqual(benchmark.predict(row, 'trace')['status'], 'pass')

    def test_partial_and_complete_retrieval_have_different_outcomes(self):
        for trace in ([], [{'type':'retrieval','docs':[]}]):
            resp = dict(self.response, trace=trace, observability={'retrieval_complete':True})
            row = {'response':resp, 'case':self.case, 'required_evidence':['retrieval']}
            self.assertEqual(benchmark.predict(row, 'trace')['status'], 'fail')
            resp['observability']['retrieval_complete'] = False
            self.assertEqual(benchmark.predict(row, 'trace')['status'], 'inconclusive')
