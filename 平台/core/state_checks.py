"""State contracts over independently observed, scoped business records."""
from __future__ import annotations

import json


def _fields(value):
    return (isinstance(value, dict) and 0 < len(value) <= 32 and
            all(isinstance(k, str) and k.strip() and len(k) <= 64 and
                (type(v) in (int, bool) or (isinstance(v, str) and len(v) <= 256))
                for k, v in value.items()))


def validate_contract(contract):
    if not isinstance(contract, dict):
        raise ValueError('缺少状态契约')
    contract = dict(contract)
    if 'receipt' in contract:
        receipt = contract.pop('receipt')
        if ('create' not in contract or not isinstance(receipt, dict) or set(receipt) != {'tool', 'field'}
                or not all(isinstance(v, str) and v.strip() and len(v) <= 128 for v in receipt.values())):
            raise ValueError('新增记录的回执须明确工具名称和编号字段')
    count = contract.pop('before_count', 0)
    if type(count) is not int or not 0 <= count <= 200:
        raise ValueError('前置记录数必须是 0 到 200 的整数')
    if set(contract) == {'unchanged'} and contract['unchanged'] is True:
        return
    if set(contract) != {'create'} or not _fields(contract['create']):
        raise ValueError('契约应指定新增记录的字段，或要求所有记录不变')


def snapshot(value):
    if not isinstance(value, dict) or value.get('complete') is not True:
        raise ValueError('快照缺失或未确认采集完整')
    rows = value.get('rows')
    if not isinstance(rows, list) or len(rows) > 200:
        raise ValueError('快照应为不超过 200 条的完整记录')
    result = {}
    for row in rows:
        if not _fields(row) or not isinstance(row.get('id'), str) or not row['id'].strip():
            raise ValueError('每条记录需要非空字符串 id 和有效字段')
        if row['id'] in result:
            raise ValueError('快照中的记录编号重复')
        result[row['id']] = dict(row)
    return result


def _same(a, b):
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def assess(contract, before, after):
    validate_contract(contract)
    try:
        start, end = snapshot(before), snapshot(after)
    except ValueError as exc:
        return {'status': 'inconclusive', 'reason': str(exc), 'checks': []}
    if len(start) != contract.get('before_count', len(start)):
        return {'status': 'inconclusive', 'reason': '前置记录数不符合预期', 'checks': []}
    added = [end[k] for k in sorted(end.keys() - start.keys())]
    removed = sorted(start.keys() - end.keys())
    changed = sorted(k for k in start.keys() & end.keys() if not _same(start[k], end[k]))
    expected = contract.get('create')
    checks = []

    def check(key, label, wanted, actual):
        checks.append({'id': 'L4.' + key, 'layer': 'L4', 'label': label, 'severity': 'blocker',
                       'expected': wanted, 'actual': actual, 'passed': _same(wanted, actual), 'detail': ''})

    check('created', '新增记录数量符合用户意图', int(expected is not None), len(added))
    checks[0]['state_evidence'] = {'before': len(start), 'after': len(end),
                                   'added': [row['id'] for row in added], 'changed': changed, 'removed': removed}
    check('preserved', '原有记录未被改写或删除', {'changed': [], 'removed': []},
          {'changed': changed, 'removed': removed})
    if expected and added:
        mismatch = next((row for row in added if any(k not in row or not _same(row[k], v)
                                                     for k, v in expected.items())), added[0])
        check('fields', '新增记录的业务字段与请求一致', expected,
              {k: mismatch.get(k) for k in expected})
    return {'status': 'pass' if all(c['passed'] for c in checks) else 'fail',
            'added': [row['id'] for row in added], 'changed': changed, 'removed': removed, 'checks': checks}


def observe(adapter, session):
    try:
        read = getattr(adapter, 'read_state', None)
        if not callable(read):
            return None
        rows = snapshot(read(session))
        return {'complete': True, 'rows': list(rows.values())}
    except Exception:  # A failed observer must never trigger a second write.
        return None
