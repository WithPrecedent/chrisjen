"""Worker designs.

A worker is a directed graph (a `holden.System`) of nodes. Each design is a
subclass with its own rules for how the nodes are connected (`populate`) and
applied to an item (`apply`). Designs are found by their snake case names,
which are used for the "design" setting.

Contents:
    Flow: nodes are applied one after another.
    Benchmark: the sequence repeats until a criterion is met.
    Comparator: mixin for workers that compare every combination of
        alternatives.
    Contest: tries every combination of alternatives and keeps the best.
    Survey: tries every combination of alternatives and averages the results.

"""

from __future__ import annotations

import abc
import contextlib
import copy
import dataclasses
import importlib
from collections.abc import (
    Callable,
    Hashable,
    Iterable,
    Iterator,
    Mapping,
    MutableMapping,
    Sequence,
)
from typing import TYPE_CHECKING, Any, cast

from . import base, nodes, utilities

if TYPE_CHECKING:
    # Type checkers treat `Comparator` as a worker, since it is only mixed
    # into workers and uses their methods (such as `add` and `walk`).
    _ComparatorBase = nodes.Worker
else:
    _ComparatorBase = abc.ABC


@dataclasses.dataclass
class Flow(nodes.Worker):
    """Applies nodes one after another.

    This is the default design: a rigid, pre-planned sequence. If a step has
    more than one technique, they are applied one after another as well.

    Args:
        name: name used to refer to the worker in a workflow.
        contents: the graph of nodes. Defaults to an empty `dict`.
        parameters: keyword arguments for the worker to use. Defaults to an
            empty `dict`.

    """

    """ Public Methods """

    def apply(self, item: Any, **kwargs: Any) -> Any:
        """Applies each node, in order, to `item`.

        Args:
            item: data or object to change.
            **kwargs: keyword arguments passed to the nodes.

        Returns:
            The result of the last node.

        """
        for path in self.walk():
            item = utilities._apply_path(path, item, **kwargs)
        return item


@dataclasses.dataclass
class Benchmark(Flow):
    """Repeats the sequence of nodes until `criteria` is met.

    After each pass, `criteria` tests the result. The worker stops when the
    test passes or after `max_iterations` passes. In settings, `criteria` is
    named by the "criterion" setting, and "max_iterations" can be set as well.

    Args:
        name: name used to refer to the worker in a workflow.
        contents: the graph of nodes. Defaults to an empty `dict`.
        parameters: keyword arguments for the worker to use. Defaults to an
            empty `dict`.
        criteria: the criteria that decide when to stop. Defaults to `None`.
        max_iterations: most passes to make. If `None`, passes are made until
            `criteria` is met. Defaults to `None`.

    Attributes:
        iterations: number of passes made by the most recent call.

    """

    criteria: base.Criteria | None = None
    max_iterations: int | None = None
    iterations: int = 0

    """ Public Methods """

    def apply(self, item: Any, **kwargs: Any) -> Any:
        """Repeats the sequence until `criteria` is met.

        Args:
            item: data or object to change.
            **kwargs: keyword arguments passed to the nodes.

        Raises:
            ValueError: if there is no `criteria`.

        Returns:
            The result of the last pass.

        """
        if self.criteria is None:
            message = f'benchmark {self.name!r} needs criteria'
            raise ValueError(message)
        self.iterations = 0
        while (
            self.max_iterations is None
            or self.iterations < self.max_iterations):
            item = super().apply(item, **kwargs)
            self.iterations += 1
            if self.criteria.test(item):
                break
        return item


# `eq` is `False` so that the mixin does not set `__hash__` to `None`, which
# would stop workers that use it from being hashed by name.
@dataclasses.dataclass(eq = False)
class Comparator(_ComparatorBase):
    """Mixin for workers that compare every combination of alternatives.

    The techniques of each step are alternatives to each other, and the paths
    through the graph are every combination of one technique from each step
    (see `populate`). A worker without steps has one path for each of its
    techniques. List the mixin before `Worker` in the bases of a design.

    If `conserve_memory` is true, a design keeps only the results that it
    still needs (such as the best one so far) while it tries the paths, so
    that a worker with many paths, or large results, does not have every
    result in memory at once. It can be set for every worker in the "general"
    section of the settings (see `options._GENERAL_SETTINGS`).

    If `n_jobs` is more than 1 (or -1, for one for each processor), that many
    paths are applied at once, each in its own process, with `joblib` (which
    the "parallel" extra installs). The results are still given back in the
    order of the paths, so they are compared as they are one at a time. Each
    process holds a copy of the item and of what its path makes, so memory
    grows with `n_jobs`.

    A node can leave its path out by raising a `base.SkippedPathError`: the
    path is not compared, and the reason is kept in `excluded`.

    Args:
        contents: the graph of nodes. Defaults to an empty `dict`.
        name: name used to refer to the worker in a workflow. Defaults to
            `None`.
        parameters: keyword arguments for the worker to use. Defaults to an
            empty `dict`.
        criteria: the criteria used to score the result of each path.
            Defaults to `None`.
        conserve_memory: whether to keep only the results that the design
            still needs, rather than the result of every path, in `results`.
            Defaults to `False`.
        n_jobs: how many paths to apply at once (-1 for one for each
            processor). Defaults to 1, which applies one path at a time.

    Attributes:
        results: the result of each path in the most recent call, by the
            names of the nodes in the path (joined by " > "). If
            `conserve_memory` is true, only the results that the design kept.
        excluded: why each path that was left out in the most recent call
            was left out, by its label.

    """
    contents: MutableMapping[Hashable, set[Hashable]] = dataclasses.field(
        default_factory = dict)
    name: str | None = dataclasses.field(default = None)
    parameters: base.GenericDict = dataclasses.field(default_factory = dict)
    criteria: base.Criteria | None = None
    conserve_memory: bool = False
    n_jobs: int | None = 1
    results: dict[str, Any] = dataclasses.field(default_factory = dict)
    excluded: dict[str, str] = dataclasses.field(default_factory = dict)

    """ Public Methods """

    def compare(self, items: Sequence[Any]) -> list[Any]:
        """Returns the score of each item in `items`.

        Args:
            items: results to score.

        Raises:
            ValueError: if there is no `criteria`.

        Returns:
            The scores, in the same order as `items`.

        """
        if self.criteria is None:
            message = f'{self.name!r} needs criteria to compare results'
            raise ValueError(message)
        return [self.criteria.score(item) for item in items]

    def populate(
        self,
        nodes: Sequence[base.Vertex | Sequence[base.Vertex]]) -> None:
        """Adds `nodes` so that every combination of alternatives is a path.

        Each item in `nodes` is a list of alternatives (such as the techniques
        of a step) or a single vertex. Every vertex in an item is connected to
        every vertex in the next item, so the paths through the graph are every
        combination of one vertex from each item.

        Args:
            nodes: vertexes and lists of alternative vertexes, in order.

        """
        previous: list[base.Vertex] = []
        for item in nodes:
            layer = cast(
                'list[base.Vertex]',
                item if isinstance(item, list) else [item])
            for node in layer:
                self.add(node)
                for before in previous:
                    self.connect((before, node))
            previous = layer

    def each_path(
        self,
        item: Any,
        **kwargs: Any) -> Iterator[tuple[str, Any]]:
        """Applies each path to its own copy of `item`.

        Each path also uses its own copies of its nodes, so that nothing they
        store (such as a fitted model) carries over from one path to another.
        With `n_jobs` of 1 (or `None`), nothing is kept: a path is applied
        only when the next result is asked for, so a design can drop each
        result once it is done with it. Otherwise, the paths are applied in
        other processes, at most `n_jobs` at once, and their results are
        given back in the order of the paths.

        Each path is applied in the state that `_path_state` returns, which
        `_restored_path_state` restores (in the path's own process, if it has
        one). A path in which a node raises a `base.SkippedPathError` gives no
        result, and why it was left out is kept in `excluded`.

        Args:
            item: data or object to change. It is not changed itself.
            **kwargs: keyword arguments passed to the nodes.

        Raises:
            ValueError: if there are no paths.

        Yields:
            tuple[str, Any]: the label of each path (the names of its nodes,
                joined by " > ") and its result.

        """
        paths = self.walk()
        if not paths:
            message = f'{self.name!r} has no paths to compare'
            raise ValueError(message)
        self.excluded = {}
        state = self._path_state()
        restore = type(self)._restored_path_state
        results: Iterable[Any]
        if self.n_jobs in (None, 1):
            results = (
                _apply_path_copy(path, item, kwargs, state, restore)
                for path in paths)
        else:
            joblib = _import_joblib()
            parallel = joblib.Parallel(
                n_jobs = self.n_jobs, return_as = 'generator')
            results = parallel(
                joblib.delayed(_apply_path_copy)(
                    path, item, kwargs, state, restore)
                for path in paths)
        # `zip` would keep its last tuple (and so the last result) for reuse,
        # so the results are taken from an iterator instead.
        ordered = iter(results)
        for path in paths:
            result = next(ordered)
            label = utilities.label_path(path)
            if isinstance(result, _SkippedPath):
                self.excluded[label] = result.reason
                continue
            yield label, result
            # Lets the design drop the result before the next path makes its
            # own.
            del result

    def try_paths(self, item: Any, **kwargs: Any) -> dict[str, Any]:
        """Applies every path to its own copy of `item`.

        Unlike `each_path`, this keeps the result of every path, whether or
        not `conserve_memory` is true.

        Args:
            item: data or object to change. It is not changed itself.
            **kwargs: keyword arguments passed to the nodes.

        Raises:
            ValueError: if there are no paths.

        Returns:
            The result of each path, which is also stored in `results`.

        """
        self.results = {}
        for label, result in self.each_path(item, **kwargs):
            self.results[label] = result
        return self.results

    """ Private Methods """

    def _observe(self, label: str, result: Any) -> None:
        """Notes what a design needs from the result of a path.

        `Contest` and `Survey` call this with each result as soon as its path
        is applied (and, in a contest, scored), before the result may be
        dropped if `conserve_memory` is true. It does nothing by default:
        subclasses can override it to keep a summary of each result.

        Args:
            label: the label of the path.
            result: the result of the path.

        """

    def _path_state(self) -> Any:
        """Returns the state that each path is applied in.

        `each_path` calls this once, before it applies the paths, and passes
        the state to `_restored_path_state` for each path. A path that is
        applied in another process does not share the context (such as the
        context variables) of this one, so a subclass can return what the
        paths need of it here. The state must be picklable if `n_jobs` is
        not 1.

        Returns:
            The state. `None` by default, which restores nothing.

        """
        return None

    @staticmethod
    def _restored_path_state(
        state: Any,  # noqa: ARG004
        label: str) -> contextlib.AbstractContextManager[Any]:  # noqa: ARG004
        """Returns a context in which a path is applied in `state`.

        It is a static method so that it can be sent to another process
        without the worker (and the results that it holds).

        Args:
            state: the state that `_path_state` returned.
            label: the label of the path.

        Returns:
            A context manager. By default, one that does nothing.

        """
        return contextlib.nullcontext()


@dataclasses.dataclass
class Contest(Comparator, nodes.Worker):
    """Tries every combination of alternatives and keeps the best result.

    Each path (every combination of one technique from each step) is applied
    to its own copy of the item, and the result with the highest score from
    `criteria` is kept. Each result is scored as soon as its path is applied,
    so if `conserve_memory` is true, only the best result so far is kept:
    at most two results are in memory at once, however many paths there are.
    A score that is not a number (NaN) ranks below every other score.

    Args:
        name: name used to refer to the worker in a workflow.
        contents: the graph of nodes. Defaults to an empty `dict`.
        parameters: keyword arguments for the worker to use. Defaults to an
            empty `dict`.
        criteria: the criteria used to score each result. Higher scores are
            better. Defaults to `None`.
        conserve_memory: whether to keep only the best result in `results`.
            Defaults to `False`.
        n_jobs: how many paths to apply at once (-1 for one for each
            processor). Defaults to 1, which applies one path at a time.

    Attributes:
        scores: the score of each path in the most recent call.
        winner: label of the path with the best result in the most recent
            call.

    """

    scores: dict[str, Any] = dataclasses.field(default_factory = dict)
    winner: str | None = None

    """ Public Methods """

    def apply(self, item: Any, **kwargs: Any) -> Any:
        """Returns the result of the path with the best score.

        Args:
            item: data or object to change.
            **kwargs: keyword arguments passed to the nodes.

        Raises:
            SkippedPathError: if every path was left out (see
                `base.SkippedPathError`).
            ValueError: if there are no paths or no `criteria`.

        Returns:
            The best result. Ties go to the first path.

        """
        self.results = {}
        self.scores = {}
        winner, best = None, None
        for label, result in self.each_path(item, **kwargs):
            self.scores[label] = self.compare([result])[0]
            self._observe(label, result)
            if _is_better_score(self.scores[label], winner, self.scores):
                if self.conserve_memory:
                    self.results.clear()
                winner, best = label, result
                self.results[label] = result
            elif not self.conserve_memory:
                self.results[label] = result
            # Lets a result that was not kept go before the next path makes
            # its own.
            del result
        self.winner = winner
        if winner is None:
            raise base.SkippedPathError(_every_path_left_out(self))
        return best


@dataclasses.dataclass
class Survey(Comparator, nodes.Worker):
    """Tries every combination of alternatives and averages the results.

    Each path (every combination of one technique from each step) is applied
    to its own copy of the item. The results must support addition and
    division by an `int`, as numbers, `numpy` arrays, and `pandas` objects do.
    Each result is added to a running total as soon as its path is applied,
    so if `conserve_memory` is true, no result is kept.

    Args:
        name: name used to refer to the worker in a workflow.
        contents: the graph of nodes. Defaults to an empty `dict`.
        parameters: keyword arguments for the worker to use. Defaults to an
            empty `dict`.
        conserve_memory: whether to leave `results` empty. Defaults to
            `False`.
        n_jobs: how many paths to apply at once (-1 for one for each
            processor). Defaults to 1, which applies one path at a time.

    Attributes:
        average: the average result of the most recent call.

    """

    average: Any = None

    """ Public Methods """

    def apply(self, item: Any, **kwargs: Any) -> Any:
        """Returns the mean of the results of every path.

        Args:
            item: data or object to change.
            **kwargs: keyword arguments passed to the nodes.

        Raises:
            SkippedPathError: if every path was left out (see
                `base.SkippedPathError`).
            ValueError: if there are no paths.

        Returns:
            The average result.

        """
        self.results = {}
        count = 0

        def kept(label: str, result: Any) -> Any:
            nonlocal count
            count += 1
            self._observe(label, result)
            if not self.conserve_memory:
                self.results[label] = result
            return result

        try:
            self.average = utilities._average(
                kept(label, result)
                for label, result in self.each_path(item, **kwargs))
        except ValueError:
            if count == 0 and self.excluded:
                raise base.SkippedPathError(
                    _every_path_left_out(self)) from None
            raise
        return self.average


""" Private Functions """


@dataclasses.dataclass(frozen = True)
class _SkippedPath:
    """The result of a path that was left out of a comparison.

    Args:
        reason: why it was left out.

    """

    reason: str


def _apply_path_copy(
    path: Sequence[Any],
    item: Any,
    kwargs: Mapping[str, Any],
    state: Any,
    restore: Callable[..., contextlib.AbstractContextManager[Any]]) -> Any:
    """Applies copies of the nodes of a path to a copy of `item`.

    This may run in another process, so it first restores the state that the
    worker's `_path_state` returned, with the worker's `_restored_path_state`.

    Args:
        path: the nodes of the path.
        item: data or object to change. It is not changed itself.
        kwargs: keyword arguments passed to the nodes.
        state: the state that the path is applied in.
        restore: returns a context that applies the path in `state`, from
            `state` and the label of the path.

    Returns:
        The result of the last node, or a `_SkippedPath` with the reason if a
            node left the path out (see `base.SkippedPathError`).

    """
    result = copy.deepcopy(item)
    with restore(state, utilities.label_path(path)):
        try:
            for node in path:
                result = copy.deepcopy(node).apply(result, **kwargs)
        except base.SkippedPathError as error:
            return _SkippedPath(reason = str(error))
    return result


def _every_path_left_out(worker: Comparator) -> str:
    """Returns the message of the error that every path was left out.

    Args:
        worker: the worker whose paths were all left out.

    Returns:
        The message, with the reason that each path was left out.

    """
    reasons = '; '.join(
        f'{label}: {reason}' for label, reason in worker.excluded.items())
    return f'{worker.name!r} left out every path: {reasons}'


def _import_joblib() -> Any:
    """Returns the `joblib` module, which applies paths at once.

    Raises:
        ImportError: if `joblib` is not installed, naming the extra that
            installs it.

    Returns:
        The `joblib` module.

    """
    try:
        return importlib.import_module('joblib')
    except ImportError as error:
        message = (
            'applying paths at once (n_jobs other than 1) needs joblib: '
            'install it with "pip install chrisjen[parallel]"')
        raise ImportError(message) from error


def _is_better_score(
    score: Any,
    winner: str | None,
    scores: Mapping[str, Any]) -> bool:
    """Returns whether `score` beats the score of the current winner.

    A score that is not a number (NaN) ranks below every other score, so a
    path that could not be scored never beats one that was.

    Args:
        score: the score of a path.
        winner: the label of the current winner, or `None` if there is none.
        scores: the score of each path so far, by its label.

    Returns:
        Whether `score` is better than the winner's score. Ties go to the
            winner.

    """
    if winner is None:
        return True
    best = scores[winner]
    if _is_nan(score):
        return False
    if _is_nan(best):
        return True
    return bool(score > best)


def _is_nan(value: Any) -> bool:
    """Returns whether `value` is a number that is not a number (NaN).

    Args:
        value: a score.

    Returns:
        Whether `value` is NaN: the only value that is not equal to itself.

    """
    try:
        return bool(value != value)  # noqa: PLR0124
    except (TypeError, ValueError):
        return False
