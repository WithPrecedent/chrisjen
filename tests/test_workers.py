"""Tests the worker designs."""

from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import math
from typing import Any

import pytest

import chrisjen


def technique(name: str, function: Any) -> chrisjen.Technique:
    return chrisjen.Technique(name = name, contents = function)


def worker(design: type, nodes: list[Any], **kwargs: Any) -> Any:
    built = design(name = 'w', **kwargs)
    built.populate(nodes)
    return built


""" Flow """


def test_flow_applies_nodes_in_order() -> None:
    flow = worker(
        chrisjen.Flow,
        [
            technique('add', lambda x: x + 1),
            technique('double', lambda x: x * 2),
        ])
    assert flow.apply(1) == 4


def test_flow_passes_keyword_arguments_to_its_nodes() -> None:
    def shift(item: Any, amount: int = 0) -> Any:
        return item + amount

    flow = worker(chrisjen.Flow, [technique('shift', shift)])
    assert flow.apply(1, amount = 5) == 6
    flow.parameters = {'amount': 2}
    assert flow.apply(1) == 3


def test_a_list_in_a_flow_is_applied_in_order() -> None:
    flow = worker(
        chrisjen.Flow,
        [
            technique('add', lambda x: x + 1),
            [
                technique('double', lambda x: x * 2),
                technique('neg', lambda x: -x),
            ],
        ])
    assert [[node.name for node in path] for path in flow.walk()] == [
        ['add', 'double', 'neg']]
    assert flow.apply(1) == -4


def test_an_empty_flow_returns_the_item() -> None:
    assert chrisjen.Flow(name = 'empty').apply(5) == 5


def test_workers_of_workers() -> None:
    inner = worker(chrisjen.Flow, [technique('add', lambda x: x + 1)])
    inner.name = 'inner'
    outer = worker(
        chrisjen.Flow, [inner, technique('negate', lambda x: -x)])
    assert outer.apply(1) == -2


""" Benchmark """


def test_benchmark_repeats_until_the_criteria_is_met() -> None:
    bench = worker(
        chrisjen.Benchmark,
        [technique('double', lambda x: x * 2)],
        criteria = chrisjen.Criteria(contents = lambda x: x > 100))
    assert bench.apply(1) == 128
    assert bench.iterations == 7


def test_benchmark_stops_at_max_iterations() -> None:
    bench = worker(
        chrisjen.Benchmark,
        [technique('add', lambda x: x + 1)],
        criteria = chrisjen.Criteria(contents = lambda x: False),
        max_iterations = 3)
    assert bench.apply(0) == 3
    assert bench.iterations == 3


def test_benchmark_needs_criteria() -> None:
    with pytest.raises(ValueError, match = 'needs criteria'):
        chrisjen.Benchmark(name = 'b').apply(1)


""" Contest """


def test_contest_keeps_the_best_path() -> None:
    contest = worker(
        chrisjen.Contest,
        [[technique('half', lambda x: x / 2), chrisjen.NullVertex()]],
        criteria = chrisjen.Criteria(contents = lambda x: x))
    assert contest.apply(10) == 10
    assert contest.winner == 'none'
    assert contest.results == {'half': 5.0, 'none': 10}


def test_contest_tries_every_combination() -> None:
    contest = worker(
        chrisjen.Contest,
        [
            [
                technique('add', lambda x: x + 1),
                technique('double', lambda x: x * 2),
            ],
            [technique('negate', lambda x: -x), chrisjen.NullVertex()],
        ],
        criteria = chrisjen.Criteria(contents = lambda x: x))
    assert contest.apply(3) == 6
    assert contest.results == {
        'add > negate': -4,
        'add > none': 4,
        'double > negate': -6,
        'double > none': 6,
    }
    assert contest.winner == 'double > none'


def test_each_path_uses_its_own_copies_of_the_nodes() -> None:
    @dataclasses.dataclass
    class Counter(chrisjen.Technique):
        calls: int = 0

        def apply(self, item: Any, **kwargs: Any) -> Any:
            self.calls += 1
            return self.calls

    counter = Counter(name = 'counter')
    survey = worker(
        chrisjen.Survey,
        [counter, [technique('a', lambda x: x), technique('b', lambda x: x)]])
    assert survey.results == {}
    assert survey.apply(0) == 1
    assert survey.results == {'counter > a': 1, 'counter > b': 1}
    assert counter.calls == 0


def test_contest_ties_go_to_the_first_path() -> None:
    contest = worker(
        chrisjen.Contest,
        [[technique('a', lambda x: x), technique('b', lambda x: x)]],
        criteria = chrisjen.Criteria(contents = lambda x: 0))
    contest.apply(1)
    assert contest.winner == 'a'


def test_contest_does_not_change_the_input() -> None:
    def append(item: list[int]) -> list[int]:
        item.append(1)
        return item

    contest = worker(
        chrisjen.Contest,
        [[technique('a', append), technique('b', append)]],
        criteria = chrisjen.Criteria(contents = len))
    original: list[int] = []
    assert contest.apply(original) == [1]
    assert original == []


def test_contest_scores_every_path() -> None:
    contest = worker(
        chrisjen.Contest,
        [[technique('half', lambda x: x / 2), chrisjen.NullVertex()]],
        criteria = chrisjen.Criteria(contents = lambda x: -x))
    assert contest.apply(10) == 5.0
    assert contest.scores == {'half': -5.0, 'none': -10}


def test_contest_that_conserves_memory_keeps_only_the_winner() -> None:
    contest = worker(
        chrisjen.Contest,
        [[
            technique('half', lambda x: x / 2),
            chrisjen.NullVertex(),
            technique('third', lambda x: x / 3),
        ]],
        criteria = chrisjen.Criteria(contents = lambda x: x),
        conserve_memory = True)
    assert contest.apply(12) == 12
    assert contest.winner == 'none'
    assert contest.results == {'none': 12}
    assert contest.scores == {'half': 6.0, 'none': 12, 'third': 4.0}


def test_a_design_can_observe_each_result_before_it_is_dropped() -> None:
    @dataclasses.dataclass
    class Noting(chrisjen.Contest):
        notes: dict[str, Any] = dataclasses.field(default_factory = dict)

        def _observe(self, label: str, result: Any) -> None:
            self.notes[label] = (result, self.scores[label])

    contest = worker(
        Noting,
        [[technique('half', lambda x: x / 2), chrisjen.NullVertex()]],
        criteria = chrisjen.Criteria(contents = lambda x: -x),
        conserve_memory = True)
    assert contest.apply(10) == 5.0
    assert contest.results == {'half': 5.0}
    assert contest.notes == {'half': (5.0, -5.0), 'none': (10, -10)}



def test_a_score_that_is_not_a_number_ranks_last() -> None:
    contest = worker(
        chrisjen.Contest,
        [[
            technique('nan', lambda x: math.nan),
            technique('low', lambda x: 1.0),
            technique('high', lambda x: 2.0)]],
        criteria = chrisjen.Criteria(contents = lambda x: x))
    assert contest.apply(0) == 2.0
    assert contest.winner == 'high'
    contest = worker(
        chrisjen.Contest,
        [[technique('nan', lambda x: math.nan), technique('one', lambda x: 1)]],
        criteria = chrisjen.Criteria(contents = lambda x: x))
    assert contest.apply(0) == 1
    assert contest.winner == 'one'


def leave_out(item: Any) -> Any:
    message = 'the data do not suit this path'
    raise chrisjen.SkippedPathError(message)


def test_a_node_can_leave_its_path_out() -> None:
    contest = worker(
        chrisjen.Contest,
        [[technique('skip', leave_out), technique('one', lambda x: x + 1)]],
        criteria = chrisjen.Criteria(contents = lambda x: x))
    assert contest.apply(1) == 2
    assert contest.scores == {'one': 2}
    assert contest.excluded == {'skip': 'the data do not suit this path'}


def test_a_comparison_that_leaves_out_every_path_raises() -> None:
    contest = worker(
        chrisjen.Contest,
        [[technique('skip', leave_out)]],
        criteria = chrisjen.Criteria(contents = lambda x: x))
    with pytest.raises(
        chrisjen.SkippedPathError, match = 'left out every path: skip'):
        contest.apply(1)
    survey = worker(chrisjen.Survey, [[technique('skip', leave_out)]])
    with pytest.raises(chrisjen.SkippedPathError, match = 'every path'):
        survey.apply(1)
    survey = worker(
        chrisjen.Survey,
        [[technique('skip', leave_out), technique('two', lambda x: 2)]])
    assert survey.apply(1) == 2
    assert survey.excluded == {'skip': 'the data do not suit this path'}


def test_paths_can_be_applied_at_once() -> None:
    nodes = [[
        technique('one', lambda x: x + 1),
        technique('skip', leave_out),
        technique('three', lambda x: x + 3)]]
    criteria = chrisjen.Criteria(contents = lambda x: -x)
    sequential = worker(chrisjen.Contest, nodes, criteria = criteria)
    parallel = worker(
        chrisjen.Contest, nodes, criteria = criteria, n_jobs = 2)
    assert parallel.apply(1) == sequential.apply(1) == 2
    assert parallel.scores == sequential.scores == {'one': -2, 'three': -4}
    assert parallel.excluded == sequential.excluded
    survey = worker(chrisjen.Survey, nodes, n_jobs = 2)
    assert survey.apply(1) == 3


_BRANCH: contextvars.ContextVar[str] = contextvars.ContextVar(
    '_BRANCH', default = '')


@contextlib.contextmanager
def _labeled(label: str) -> Any:
    token = _BRANCH.set(label)
    try:
        yield
    finally:
        _BRANCH.reset(token)


def test_each_path_is_applied_in_the_state_that_the_design_gives() -> None:

    @dataclasses.dataclass
    class Labeling(chrisjen.Contest):
        """A contest that applies each path with its label in a variable."""

        def _path_state(self) -> Any:
            return 'run'

        @staticmethod
        def _restored_path_state(
            state: Any,
            label: str) -> contextlib.AbstractContextManager[Any]:
            return _labeled(f'{state}: {label}')

    nodes = [[
        technique('a', lambda x: f'{x}{_BRANCH.get()}'),
        technique('bb', lambda x: f'{x}{_BRANCH.get()}')]]
    contest = worker(
        Labeling, nodes, criteria = chrisjen.Criteria(contents = len))
    assert contest.apply('>') == '>run: bb'
    assert contest.results == {'a': '>run: a', 'bb': '>run: bb'}
    assert _BRANCH.get() == ''


class Big:
    """A result that counts how many of its kind are in memory."""

    alive = 0
    most = 0

    def __init__(self, size: int) -> None:
        self.size = size
        Big.alive += 1
        Big.most = max(Big.most, Big.alive)

    def __del__(self) -> None:
        Big.alive -= 1

    def __add__(self, other: Big) -> Big:
        return Big(self.size + other.size)

    def __truediv__(self, count: int) -> float:
        return self.size / count


def most_in_memory(design: type, conserve_memory: bool, **kwargs: Any) -> int:
    built = worker(
        design,
        [[technique(str(n), lambda x, n = n: Big(n)) for n in range(6)]],
        conserve_memory = conserve_memory,
        **kwargs)
    Big.alive = Big.most = 0
    built.apply(0)
    return Big.most


def test_conserving_memory_drops_results_as_paths_are_applied() -> None:
    criteria = chrisjen.Criteria(contents = lambda x: x.size % 4)
    assert most_in_memory(chrisjen.Contest, False, criteria = criteria) == 6
    assert most_in_memory(chrisjen.Contest, True, criteria = criteria) == 2
    # The running total and the newest result.
    assert most_in_memory(chrisjen.Survey, True) <= 3


def test_contest_errors() -> None:
    with pytest.raises(ValueError, match = 'no paths'):
        chrisjen.Contest(name = 'c').apply(1)
    contest = worker(chrisjen.Contest, [technique('a', lambda x: x)])
    with pytest.raises(ValueError, match = 'needs criteria'):
        contest.apply(1)


""" Survey """


def test_survey_averages_the_paths() -> None:
    survey = worker(
        chrisjen.Survey,
        [[technique('half', lambda x: x / 2), chrisjen.NullVertex()]])
    assert survey.apply(4) == 3.0
    assert survey.average == 3.0
    assert survey.results == {'half': 2.0, 'none': 4}


def test_survey_that_conserves_memory_keeps_no_results() -> None:
    survey = worker(
        chrisjen.Survey,
        [[technique('half', lambda x: x / 2), chrisjen.NullVertex()]],
        conserve_memory = True)
    assert survey.apply(4) == 3.0
    assert survey.results == {}


def test_survey_of_paths_with_several_nodes() -> None:
    inner = worker(
        chrisjen.Flow,
        [technique('add', lambda x: x + 1), technique('add2', lambda x: x + 2)])
    inner.name = 'inner'
    survey = worker(chrisjen.Survey, [[inner, chrisjen.NullVertex()]])
    assert survey.apply(1) == 2.5
