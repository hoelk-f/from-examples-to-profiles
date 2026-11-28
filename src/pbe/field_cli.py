"""Evaluate a local Python function on a new field-extraction task."""
import argparse
import json
import os
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory

from pbe_eval import evaluate
from .field_extraction import task_plan


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('task', type=Path, help='JSON task with id, selector and two examples')
    parser.add_argument('program', type=Path, help='trusted Python file containing the candidate')
    parser.add_argument('--function', default='transform', help='candidate function name (default: transform)')
    parser.add_argument('--output', type=Path, required=True, help='new JSON profile file')
    args = parser.parse_args(argv)
    try:
        if args.output.exists():
            raise FileExistsError(f'Output already exists: {args.output}')
        task = json.loads(args.task.read_text(encoding='utf-8'))
        plan = task_plan(task)
        candidate = runpy.run_path(str(args.program)).get(args.function)
        if not callable(candidate):
            raise ValueError(f'Expected a function named {args.function!r} in {args.program}.')

        def transform(value):
            result = candidate(value)
            if not isinstance(result, str):
                raise TypeError(f'Expected a string, got {type(result).__name__}.')
            return result

        profile = evaluate(plan, transform)
        report = dict(task_id=task['id'], program=args.program.name, function=args.function, **profile.as_dict())
        data = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=args.output.parent) as folder:
            staged = Path(folder) / 'profile.json'
            staged.write_text(data + '\n', encoding='utf-8')
            os.link(staged, args.output)
    except (OSError, ValueError) as exc:
        parser.exit(1, f'{parser.prog}: {exc}\n')
    print(f'{len(profile.verdicts)} checks, {len(profile.cells)} profile cells. Wrote {args.output}')


if __name__ == '__main__':
    main()
