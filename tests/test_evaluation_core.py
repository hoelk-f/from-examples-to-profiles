import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from pbe.field_extraction import profile_plan, task_plan
from pbe_eval import Cell, Check, Observation, Plan, assess, evaluate


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'examples/field_extraction'


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.cell = Cell('Value', 'scale factor', 'double', 'Equivariance')
        self.plan = Plan(
            {'base': 3, 'larger': 6},
            {'scale': Check('larger', lambda value, base: value == 2 * base, 'base')},
            {self.cell: ['scale', 'scale']},
        )

    def test_numeric_family_and_deduplication(self):
        calls = []

        def candidate(value):
            calls.append(value)
            return value * 10

        profile = evaluate(self.plan, candidate)
        self.assertEqual(calls, [3, 6])
        self.assertEqual(profile.cells[self.cell].passed, 1)
        self.assertEqual(profile.verdicts, {'scale': 'passed'})
        self.assertEqual(evaluate(self.plan, lambda value: value + 1).cells[self.cell].accuracy, 0)
        self.assertEqual(assess(self.plan, profile.observations).as_dict(), profile.as_dict())

    def test_incomplete_observations_are_distinct_from_wrong_answers(self):
        variant = Observation('returned', 60)
        cases = [
            ({'larger': variant}, 'pending', None),
            ({'larger': variant, 'base': Observation('unresolved')}, 'unresolved', None),
            ({'larger': variant, 'base': Observation('error')}, 'failed', 0),
            ({'larger': variant, 'base': Observation('returned', 20)}, 'failed', 0),
        ]
        for observations, state, accuracy in cases:
            with self.subTest(state=state):
                profile = assess(self.plan, observations)
                self.assertEqual(profile.verdicts['scale'], state)
                self.assertEqual(profile.cells[self.cell].accuracy, accuracy)
        with self.assertRaisesRegex(ValueError, 'unknown inputs'):
            assess(self.plan, {'typo': variant})
        with self.assertRaisesRegex(ValueError, 'Unknown checks'):
            Plan({}, {}, {self.cell: ['absent']})

    def test_candidate_mutation_and_exceptions(self):
        def destructive(value):
            value.clear()
            raise RuntimeError('cannot transform')

        plan = Plan({'x': [1]}, {'exact': Check('x', lambda value, _: value == 1)},
                    {self.cell: ['exact']})
        profile = evaluate(plan, destructive)
        self.assertEqual(profile.verdicts['exact'], 'failed')
        self.assertIn('cannot transform', profile.observations['x'].error)
        self.assertEqual(plan.inputs['x'], [1])
        self.assertEqual(evaluate(plan, sum).verdicts['exact'], 'passed')


class FieldFamilyTests(unittest.TestCase):
    def test_external_task_without_study_files_or_installed_dependencies(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            for name in ['task.json', 'candidate.py']:
                (folder/name).write_bytes((EXAMPLE/name).read_bytes())
            env = dict(os.environ, PYTHONPATH=str(ROOT/'src'), PBE_ROOT=str(folder/'no-study'))
            command = [sys.executable, '-B', '-S', '-m', 'pbe.field_cli', 'task.json',
                       'candidate.py', '--output', 'profile.json']
            subprocess.run(command, cwd=folder, env=env, check=True, capture_output=True)
            report = json.loads((folder/'profile.json').read_text())
            self.assertEqual(report['task_id'], 'sensor-code')
            self.assertEqual(len(report['inputs']), 36)
            self.assertEqual(len(report['checks']), 64)
            self.assertEqual(len(report['cells']), 17)
            self.assertTrue(all(row['status'] == 'passed' for row in report['checks']))
            self.assertEqual({k for row in report['applicability'] for k in row['checks']},
                             {row['id'] for row in report['checks']})
            original = (folder/'profile.json').read_bytes()
            self.assertNotEqual(subprocess.run(command, cwd=folder, env=env, capture_output=True).returncode, 0)
            self.assertEqual((folder/'profile.json').read_bytes(), original)

    def test_contract_conflict_and_inapplicable_structure(self):
        task = json.loads((EXAMPLE/'task.json').read_text())
        task['examples'][0]['output'] = 'wrong'
        with self.assertRaisesRegex(ValueError, 'disagree'):
            task_plan(task)
        task = {'id': 'trim', 'selector': [['trim']],
                'examples': [{'input': '  aa', 'output': 'aa'}, {'input': 'cc ', 'output': 'cc'}]}
        plan = task_plan(task)
        structure = [o for o in plan.applicability if o['operator_id'] == 'S01']
        self.assertTrue(structure)
        self.assertTrue(all(o['status'] == 'unselected' and o['reason'] for o in structure))
        self.assertFalse(any(cell.dimension == 'Structure' for cell in plan.cells))

    def test_rejects_extra_selector_arguments(self):
        task = json.loads((EXAMPLE/'task.json').read_text())
        task['selector'][0].append('unused')
        with self.assertRaisesRegex(ValueError, 'selector operation'):
            task_plan(task)

    def test_published_t156_cells(self):
        from pbe.assessment import observation
        from pbe_artifact.common import rows, task

        plan = profile_plan(task('T156')['behavioral'])
        program_ids = {f'{method}__r1__n2__T156': method for method in ('merlin', 'prose')}
        observations = {method: {} for method in program_ids.values()}
        for row in rows(ROOT/'records/main.jsonl.gz'):
            method = program_ids.get(row['program_id'])
            if method and row['suite'] in ('training', 'behavioral'):
                observations[method][row['case_id']] = observation(row)
        for method, counts in [('merlin', [(18, 8), (8, 0)]), ('prose', [(26, 0), (0, 8)])]:
            profile = assess(plan, observations[method])
            for dimension, expected in zip(('Value', 'Structure'), counts):
                result = profile.cells[Cell(dimension, 'contract_conformance', 'Valid', 'Exact Output')]
                self.assertEqual((result.passed, result.failed), expected)
