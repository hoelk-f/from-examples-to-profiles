"""Assess a fixed program against a task-family test plan."""
from collections.abc import Callable, Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from typing import NamedTuple


class Cell(NamedTuple):
    dimension: str
    regime_family: str
    regime: str
    expectation: str


@dataclass(frozen=True)
class Check:
    case_id: str
    matches: Callable[[object, object], bool]
    base_id: str | None = None
    specification: Mapping = field(default_factory=dict)


class Plan:
    """Families supply inputs, predicates and membership in taxonomy cells."""

    def __init__(self, inputs: Mapping, checks: Mapping[str, Check],
                 cells: Mapping[Cell, Iterable[str]], *, applicability=()):
        self.inputs = dict(inputs)
        self.checks = dict(checks)
        self.cells = {cell: tuple(dict.fromkeys(ids)) for cell, ids in cells.items()}
        self.applicability = tuple(applicability)
        for check_id, check in self.checks.items():
            if check.case_id not in self.inputs or (
                check.base_id is not None and check.base_id not in self.inputs
            ):
                raise ValueError(f'Unknown input in check {check_id!r}')
        for cell, ids in self.cells.items():
            if missing := set(ids).difference(self.checks):
                raise ValueError(f'Unknown checks in {cell!r}: {sorted(missing)}')


@dataclass(frozen=True)
class Observation:
    """An execution error belongs to the candidate; unresolved denotes missing evidence."""

    status: str
    actual: object = None
    error: str | None = None

    def __post_init__(self):
        if self.status not in ('returned', 'error', 'unresolved'):
            raise ValueError(f'Unknown observation status: {self.status!r}')


def verdict(check, variant, base=None):
    if variant is None:
        return 'pending'
    if variant.status == 'unresolved':
        return 'unresolved'
    if check.base_id is not None:
        if base is None:
            return 'pending'
        if base.status == 'unresolved':
            return 'unresolved'
        if base.status == 'error':
            return 'failed'
    if variant.status == 'error':
        return 'failed'
    return 'passed' if check.matches(variant.actual, base.actual if base else None) else 'failed'


@dataclass(frozen=True)
class CellResult:
    passed: int
    failed: int
    pending: int
    unresolved: int

    @property
    def accuracy(self):
        completed = self.passed + self.failed
        return self.passed / completed if completed and not (self.pending or self.unresolved) else None


@dataclass
class Profile:
    plan: Plan
    observations: dict
    verdicts: dict[str, str]
    cells: dict[Cell, CellResult]

    def as_dict(self):
        inputs = []
        for key, value in self.plan.inputs.items():
            observation = self.observations.get(key)
            row = dict(id=key, input=value, status=observation.status if observation else 'pending')
            if observation:
                row.update(actual=observation.actual, error=observation.error)
            inputs.append(row)
        return {
            'inputs': inputs,
            'checks': [dict(id=key, case_id=c.case_id, base_id=c.base_id,
                            specification=dict(c.specification), status=self.verdicts[key])
                       for key, c in self.plan.checks.items()],
            'cells': [dict(**cell._asdict(), **vars(result), accuracy=result.accuracy,
                           checks=list(self.plan.cells[cell])) for cell, result in self.cells.items()],
            'applicability': list(self.plan.applicability),
        }


def assess(plan: Plan, observations: Mapping[str, Observation]) -> Profile:
    """Score a single candidate; omitted inputs remain pending."""
    observations = dict(observations)
    if unexpected := observations.keys() - plan.inputs.keys():
        raise ValueError(f'Observations for unknown inputs: {sorted(unexpected)}')
    states = {key: verdict(check, observations.get(check.case_id), observations.get(check.base_id))
              for key, check in plan.checks.items()}
    cells = {}
    for cell, ids in plan.cells.items():
        counts = dict.fromkeys(('passed', 'failed', 'pending', 'unresolved'), 0)
        for key in ids:
            counts[states[key]] += 1
        cells[cell] = CellResult(**counts)
    return Profile(plan, observations, states, cells)


def evaluate(plan: Plan, program: Callable) -> Profile:
    """Call a trusted, deterministic program once per input ID."""
    observations = {}
    for key, value in plan.inputs.items():
        value = deepcopy(value)
        try:
            output = program(value)
        except Exception as exc:
            observations[key] = Observation('error', error=f'{type(exc).__name__}: {exc}')
        else:
            observations[key] = Observation('returned', output)
    return assess(plan, observations)
