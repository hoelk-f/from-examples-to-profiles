"""The unchanged-field extraction family: selectors, variations and expectations."""
from collections import defaultdict
from functools import partial

from pbe_eval import Cell, Check, Plan
from . import behavioral, contract, reference_check
from .io import digest
from .scoring import assertion_key, cells, matches


_OPERANDS = dict.fromkeys(
    ('before', 'after', 'before_last', 'after_last', 'before_inclusive',
     'after_inclusive', 'before_last_inclusive'), (str,))
_OPERANDS.update(trim=(), token=(str, int), token_span=(str, int, int),
                 containing_token=(str, str), from_after_marker_to_next_inclusive=(str, str))


def field_check(case_id, assertion):
    specification = {k: v for k, v in assertion.items() if k not in ('assertion_id', 'base_id')}
    return Check(case_id, partial(matches, specification), assertion.get('base_id'), specification)


def profile_plan(suite):
    """Prepare a generated or saved field suite to score any number of candidates."""
    inputs = {base['base_id']: base['input'] for base in suite['bases']}
    inputs.update((case['case_id'], case['input']) for case in suite['cases'])
    checks, members, applicability = {}, defaultdict(list), []
    for obligation in suite['obligations']:
        entry = {k: obligation[k] for k in
                 ('obligation_id', 'operator_id', 'base_id', 'dimension', 'parameter', 'status')}
        applicability.append(entry)
        if obligation['status'] != 'planned':
            entry['reason'] = obligation['reason']
            continue
        entry.update(case_id=obligation['case_id'], regime=obligation['regime'], checks=[])
        for assertion in obligation['assertions']:
            key = digest(assertion_key(obligation, assertion))
            check = field_check(obligation['case_id'], assertion)
            if key in checks and checks[key].specification != check.specification:
                raise ValueError(f'Conflicting specifications for {key}')
            checks[key] = check
            entry['checks'].append(key)
            for labels in cells(obligation, assertion):
                members[Cell(*labels)].append(key)
    return Plan(inputs, checks, members, applicability=applicability)


def task_plan(task):
    """Generate field variations from a user-supplied selector and two demonstrations."""
    if not isinstance(task, dict) or not isinstance(task.get('id'), str) or not task['id'].strip():
        raise ValueError('The task needs a nonempty string id.')
    selector, examples = task.get('selector'), task.get('examples')
    if not isinstance(selector, list) or not selector:
        raise ValueError('Provide a selector as a nonempty list of operations.')
    for op in selector:
        if not isinstance(op, list) or not op or not isinstance(op[0], str):
            raise ValueError(f'Invalid selector operation: {op!r}')
        if tuple(type(arg) for arg in op[1:]) != _OPERANDS.get(op[0]) or '' in op[1:]:
            raise ValueError(f'Unsupported selector operation or arguments: {op!r}')
    seed = task.get('generation_seed', 0)
    if type(seed) is not int:
        raise ValueError('generation_seed must be an integer.')
    if not isinstance(examples, list) or len(examples) != 2:
        raise ValueError('The field generator requires two demonstrations.')
    for i, example in enumerate(examples, 1):
        if not isinstance(example, dict) or not all(isinstance(example.get(k), str) for k in ('input', 'output')):
            raise ValueError(f'Demonstration {i} needs a string input and output.')
        value = example['input']
        try:
            result = contract.extract(value, selector)
            reference = reference_check.evaluate(value, selector)
        except (TypeError, IndexError, ValueError) as exc:
            raise ValueError(f'Invalid selector for demonstration {i}: {exc}') from exc
        if reference != result or result[0] != example['output']:
            raise ValueError(f'Selector and expected output disagree on demonstration {i}.')
    if examples[0]['input'] == examples[1]['input']:
        raise ValueError('The two demonstrations must have different inputs.')
    record = {
        'task_id': task['id'], 'generation_seed': seed, 'parameters': {'selector': selector},
        'split': {'training': examples},
        'examples': [{'input': [e['input']], 'output': e['output']} for e in examples],
    }
    return profile_plan(behavioral.generate([record], unique_variants=True))
