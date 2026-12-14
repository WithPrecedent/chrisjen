"""Functions that find the parts of a built workflow.

Contents:
    list_contests: returns every contest in a workflow.
    list_nodes: returns every node in a workflow, at every level.
    name_path_positions: returns a name for each position in the paths of a
        worker that holds alternatives.
    technique_and_step: returns the technique that a step wraps and the
        step's own name.

"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from . import base, nodes, workers


def list_contests(workflow: Any) -> list[workers.Contest]:
    """Returns every contest (and subclass of one) in a workflow.

    Args:
        workflow: a `Worker`, or `None`.

    Returns:
        `workflow` itself, if it is a contest, and every contest in it, in
            order.

    """
    found = [workflow, *list_nodes(workflow)]
    return [node for node in found if isinstance(node, workers.Contest)]


def list_nodes(worker: Any) -> list[Any]:
    """Returns every node in a workflow, in order, at every level.

    Args:
        worker: a `Worker`, or another node (or `None`).

    Returns:
        The nodes of `worker` and of the workers and steps inside it. A step
            that wraps a technique or a worker is followed by what it wraps.

    """
    found: list[Any] = []
    if isinstance(worker, nodes.Worker):
        for node in worker:
            found.append(node)
            found.extend(list_nodes(node))
    elif isinstance(getattr(worker, 'contents', None), base.Vertex):
        # A step that wraps a technique or a worker.
        found.append(worker.contents)
        found.extend(list_nodes(worker.contents))
    return found


def name_path_positions(paths: Sequence[Sequence[Any]]) -> dict[int, str]:
    """Returns a name for each position in the paths that holds alternatives.

    A position is named for its step (as in the settings) if it holds steps,
    or else for the genre of the techniques in it (such as "scaler"), or else
    "step_{n}". Positions that hold workers, which are part of every path
    rather than alternatives, are not named. A name that another position
    already has is followed by the position's number.

    Args:
        paths: the paths of a worker, as sequences of nodes.

    Returns:
        The name of each position, by its index in a path.

    """
    names: dict[int, str] = {}
    longest = max((len(path) for path in paths), default = 0)
    for position in range(longest):
        found = [path[position] for path in paths if position < len(path)]
        if all(isinstance(node, nodes.Worker) for node in found):
            continue
        name = None
        for node in found:
            parts = technique_and_step(node)
            if parts is not None:
                name = parts[1]
                break
            if isinstance(node, nodes.Technique):
                name = _genre_of(node)
                if name is not None:
                    break
        name = name or f'step_{position + 1}'
        while name in names.values():
            name = f'{name}_{position + 1}'
        names[position] = name
    return names


def technique_and_step(node: Any) -> tuple[str, str] | None:
    """Returns the technique that a step wraps and the step's own name.

    `chrisjen` names a step that wraps a technique "{technique}_{step}"
    (such as "logit_model").

    Args:
        node: a node in a workflow.

    Returns:
        The name of the technique and of the step (such as "logit" and
            "model"), or `None` if `node` is not a step that wraps a node.

    """
    contents = getattr(node, 'contents', None)
    if not isinstance(node, nodes.Step) or contents is None:
        return None
    technique = str(contents.name)
    return technique, str(node.name).removeprefix(f'{technique}_')


""" Private Functions """


def _genre_of(node: nodes.Technique) -> str | None:
    """Returns the genre of a technique in the library, if it has one.

    Args:
        node: a technique.

    Returns:
        The name of the genre (the innermost abstract class) that the class
            of `node` is in, or `None` if it is not in one.

    """
    try:
        return base.library.classify(type(node))
    except ValueError:
        return None
