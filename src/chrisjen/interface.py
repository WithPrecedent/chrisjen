"""Interface for creating and running a project.

Contents:
    Project: the universal interface for `chrisjen` projects.
    _COMPARISON_SETTINGS: the settings of a worker that only a design that
        compares paths uses.

"""

from __future__ import annotations

import copy
import dataclasses
import inspect
import pathlib
from collections.abc import MutableMapping
from typing import Any, cast

import camina
import nagata

from . import base, nodes, options, utilities, workers, workflows, workshop

# Settings of a worker that only a design that compares paths uses, which the
# winning settings drop when they make a contest a flow.
_COMPARISON_SETTINGS: tuple[str, ...] = (
    'design', 'criterion', 'conserve_memory', 'n_jobs')


@dataclasses.dataclass
class Project:
    """Creates a workflow from settings and applies it.

    A project moves through two stages:

    1. `draft`: the settings (`idea`) are turned into a `workflow`.
    2. `apply`: the workflow is applied to an item.

    After it is applied, `winning_settings` returns settings that repeat
    only the winning path of each contest in the workflow.

    Creating a `Project` drafts it. If `automatic` is `True`, the project is
    also applied.

    Use the `create` class method to create a Project instance unless you are
    passing all the arguments to the `Project` instance. The `create` method
    is more flexible and converts datatypes, validates arguments, and loads
    appropriate files and classes.

    Args:
        name: name of the project.
        id: unique name for this run of the project.
        automatic: whether to apply the project as soon as it is created.
        library: library of the classes used to build the workflow.
        clerk: file manager for the project's files.
        idea: settings that describe the project.
        workflow: the workflow of the project. Defaults to `None`, in which
            case it is built by `draft`.
        report: report generated after the project is applied. Defaults to
            `None`, in which case `options._DEFAULT_REPORT` is used.
        item: data or object that the workflow is applied to. Defaults to
            `None`.

    Attributes:
        result: the result of the last call to `apply`.

    """

    name: str
    id: str
    automatic: bool
    library: base.Library = dataclasses.field(repr = False)
    clerk: nagata.FileManager = dataclasses.field(repr = False)
    idea: base.Idea = dataclasses.field(repr = False)
    workflow: nodes.Worker | None = dataclasses.field(
        default = None, repr = False)
    report: base.Report | None = dataclasses.field(default = None, repr = False)
    item: Any = dataclasses.field(default = None, repr = False)
    result: Any = dataclasses.field(default = None, init = False, repr = False)

    """ Initialization Methods """

    def __post_init__(self) -> None:
        """Drafts the project and applies it, if `automatic` is `True`."""
        if self.report is None:
            self.report = self.library.all[options._DEFAULT_REPORT]()
        if self.workflow is None:
            self.draft()
        if self.automatic:
            self.apply()

    """ Class Methods """

    @classmethod
    def create(
        cls,
        idea: base.Idea | MutableMapping[str, Any] | pathlib.Path | str,
        *,
        name: str | None = None,
        id: str | None = None,  # noqa: A002
        automatic: bool = True,
        library: base.Library = base.library,
        clerk: nagata.FileManager | pathlib.Path | str | None = None,
        **kwargs: Any) -> Project:
        """Creates a project.

        Every argument after `idea` must be passed by keyword.

        Args:
            idea: settings that describe the project: an `Idea`, a `dict`, or
                the path to a settings file.
            name: name of the project. Defaults to `None`, in which case it is
                found in `idea`.
            id: unique name for this run. Defaults to `None`, in which case it
                is the name of the project and the current date and time.
            automatic: whether to apply the project as soon as it is created.
                Defaults to `True`.
            library: library of the classes used to build the workflow.
                Defaults to `base.library`.
            clerk: file manager, or the root folder for one. Defaults to
                `None`, in which case `options._DEFAULT_ROOT` is used.
            **kwargs: other arguments for `Project`.

        Returns:
            A `Project` instance.

        """
        idea = _validate_idea(idea)
        name = _validate_name(name, idea)
        return cls(
            name = name,
            id = _validate_id(id, name),
            automatic = automatic,
            library = library,
            clerk = _validate_clerk(clerk, idea),
            idea = idea,
            **kwargs)

    """ Public Methods """

    def apply(self, item: Any = None, **kwargs: Any) -> Any:
        """Applies the workflow to `item` and generates the report.

        Args:
            item: data or object to change. Defaults to `None`, in which case
                the project's `item` is used.
            **kwargs: keyword arguments passed to the nodes in the workflow.

        Returns:
            The result of the workflow, which is also stored in `result`.

        """
        if item is None:
            item = self.item
        self.result = self._get_drafted_workflow().apply(item, **kwargs)
        if self.report is not None:
            self.report.generate(self)
        return self.result

    def draft(self) -> None:
        """Builds the `workflow` from the settings."""
        self.workflow = workshop.build_workflow(self)

    def to_dot(
        self,
        path: pathlib.Path | str | None = None,
        name: str | None = None) -> str:
        """Returns the workflow as a Graphviz dot `str`.

        Args:
            path: file to save the text to. Defaults to `None`.
            name: name of the graph. Defaults to the name of the project.

        Returns:
            The dot text.

        """
        return self._get_drafted_workflow().to_dot(
            path = path, name = name or self.name)

    def to_mermaid(
        self,
        path: pathlib.Path | str | None = None,
        name: str | None = None) -> str:
        """Returns the workflow as a mermaid flowchart `str`.

        Args:
            path: file to save the text to. Defaults to `None`.
            name: name of the chart. Defaults to the name of the project.

        Returns:
            The mermaid text.

        """
        return self._get_drafted_workflow().to_mermaid(
            path = path, name = name or self.name)

    def winning_settings(self) -> base.Idea | None:
        """Returns settings that repeat only the winning path of each contest.

        Another researcher can create a project from them to apply the
        winning techniques alone, without trying every combination again.
        Each `contest` (or subclass of one) in the workflow becomes a `flow`:

        * Each step that it compared keeps only the technique of the winning
          path (as does a contest without steps, whose techniques are the
          alternatives), and its settings that only a comparison uses
          ("design", "criterion", "conserve_memory", and "n_jobs") are
          dropped.
        * The parameters sections of the techniques that lost are dropped,
          and so are their own worker sections, unless another worker, step,
          or criterion still names the technique.

        Raises:
            ValueError: if the project has not been applied.

        Returns:
            The settings, or `None` if no contest in the workflow has a
                winner.

        """
        if self.result is None:
            message = 'apply the project before finding its winning settings'
            raise ValueError(message)
        winners = {}
        for worker in workflows.list_contests(self.workflow):
            winner = self._winner_of(worker)
            if winner is not None:
                winners[worker] = winner
        if not winners:
            return None
        idea = copy.deepcopy(self.idea)
        losers: list[tuple[str, str]] = []
        for worker, winner in winners.items():
            losers.extend(_keep_winning_path(idea, worker, winner))
        if losers:
            self._drop_losing_settings(idea, losers)
        return idea

    """ Private Methods """

    def _drop_losing_settings(
        self,
        idea: base.Idea,
        losers: list[tuple[str, str]]) -> None:
        """Drops the settings of the techniques that lost a contest.

        The "{technique}_{step}_parameters" section of each loser is dropped.
        The rest of its settings are dropped (see `_drop_unused_settings`)
        only if nothing still names it (see `_names_in_use`).

        Args:
            idea: the settings, which are changed.
            losers: each technique that lost and the step (or contest without
                steps) that it was an alternative in.

        """
        for technique, step in losers:
            idea.contents.pop(f'{technique}_{step}_parameters', None)
        unused = {technique for technique, _ in losers} - self._names_in_use(
            idea)
        self._drop_unused_settings(idea, unused)

    def _drop_unused_settings(self, idea: base.Idea, unused: set[str]) -> None:
        """Drops the settings of techniques that no part of `idea` names.

        A subclass can extend this to drop settings of its own sections.

        Args:
            idea: the settings, which are changed.
            unused: the names of the techniques that lost a contest and that
                nothing still names.

        """
        for technique in unused:
            idea.contents.pop(f'{technique}_parameters', None)
            if technique in idea.workers:
                idea.contents.pop(technique, None)

    def _names_in_use(self, idea: base.Idea) -> set[str]:
        """Returns the names that the settings still use.

        A subclass can extend this with names that its own settings use.

        Args:
            idea: the settings of the winning paths.

        Returns:
            The names of the techniques of every worker and step, the steps
                themselves, and the criteria.

        """
        used = {
            name for names in [*idea.techniques.values(), *idea.steps.values()]
            for name in names}
        used.update(str(name) for name in idea.criteria.values())
        return used

    def _winner_of(self, worker: workers.Contest) -> str | None:
        """Returns the label of the winning path of a contest.

        A contest inside another is applied only as a copy, so its own
        `winner` is not set. A subclass can find it elsewhere (such as in a
        record that the copy left in the result).

        Args:
            worker: a contest in the workflow.

        Returns:
            The label of its winning path, or `None` if it has none.

        """
        return worker.winner

    def _get_drafted_workflow(self) -> nodes.Worker:
        """Returns `workflow`, which `draft` builds.

        Raises:
            ValueError: if the project has no workflow.

        Returns:
            The workflow of the project.

        """
        if self.workflow is None:
            message = f'{self.name!r} has no workflow: call draft first'
            raise ValueError(message)
        return self.workflow

""" Private Functions """


def _keep_winning_path(
    idea: base.Idea,
    worker: workers.Contest,
    winner: str) -> list[tuple[str, str]]:
    """Makes a contest a flow of only the techniques of its winning path.

    Args:
        idea: the settings, which are changed.
        worker: the contest.
        winner: the label of its winning path (the names of its nodes,
            joined by " > ").

    Returns:
        Each technique that lost and the step (or the contest, if it has no
            steps) that it was an alternative in.

    """
    name = str(worker.name)
    path = next(
        (p for p in worker.walk() if utilities.label_path(p) == winner),
        None)
    if path is None:
        return []
    techniques = idea.techniques
    # A contest without steps has its techniques as its alternatives.
    own = [] if name in idea.steps else techniques.get(name, [])
    losers: list[tuple[str, str]] = []
    for node in path:
        label = str(getattr(node, 'name', node))
        parts = workflows.technique_and_step(node)
        if parts is not None:
            technique, step = parts
        elif label in own:
            technique, step = label, name
        else:
            # A worker that is a step of its own is in every path.
            continue
        choices = techniques.get(step, [])
        if technique not in choices:
            continue
        _set_settings(idea, step, 'techniques', technique)
        losers.extend((c, step) for c in choices if c != technique)
    for key in _COMPARISON_SETTINGS:
        _set_settings(idea, name, key, None)
    return losers


def _set_settings(
    idea: base.Idea,
    name: str,
    key: str,
    value: Any) -> None:
    """Sets every setting `key` that belongs to `name`, or deletes it.

    A setting belongs to `name` as `Idea` finds it: it is `key` in the
    section of `name`, or "{name}_{key}" in any worker section.

    Args:
        idea: the settings, which are changed.
        name: the name of a worker or step.
        key: the setting, such as "techniques" or "design".
        value: the new value, or `None` to delete the setting.

    """
    for section_name, section in idea.workers.items():
        settings = [f'{name}_{key}']
        if section_name == name:
            settings.append(key)
        for setting in settings:
            if setting not in section:
                continue
            if value is None:
                del section[setting]
            else:
                section[setting] = value


def _validate_clerk(
    clerk: nagata.FileManager | pathlib.Path | str | None,
    idea: base.Idea) -> nagata.FileManager:
    """Returns a file manager for the project.

    Args:
        clerk: file manager, or the root folder for one, or `None`.
        idea: settings of the project. Its "files" section, if any, holds
            arguments for the file manager.

    Returns:
        A file manager.

    """
    if isinstance(clerk, nagata.FileManager):
        return clerk
    root = options._DEFAULT_ROOT if clerk is None else pathlib.Path(clerk)
    manager = options._DEFAULT_CLERK
    settings = utilities.accepted_arguments(manager, idea.get('files', {}))
    return manager(root_folder = root, **settings)


def _validate_id(id: str | None, name: str) -> str:  # noqa: A002
    """Returns `id` or a new one made from `name` and the time.

    Args:
        id: unique name for this run, or `None`.
        name: name of the project.

    Returns:
        The id of the project.

    """
    if id is None:
        # Seconds are included so that two projects created within a minute
        # do not share a folder.
        id = camina.how_soon_is_now(
            prefix = f'{name}_', time_format = '%Y-%m-%d_%H-%M-%S')
    return id


def _validate_idea(
    idea: base.Idea | MutableMapping[str, Any] | pathlib.Path | str,
) -> base.Idea:
    """Returns `idea` as an `Idea`.

    Args:
        idea: an `Idea`, a `dict`, or the path to a settings file.

    Returns:
        An `Idea` instance.

    """
    if isinstance(idea, base.Idea):
        return idea
    if inspect.isclass(idea) and issubclass(idea, base.Idea):
        return idea()
    # `bobbie.Settings.create` is annotated to return a `Settings`, but it
    # returns an instance of the class it is called on.
    return cast('base.Idea', base.Idea.create(idea))


def _validate_name(name: str | None, idea: base.Idea) -> str:
    """Verifies the project name.

    If `name` is `None`, the name is found in `idea`: it is the part before
    "_project" of the first section whose name ends in "_project" or, if there
    is none, the name of the first section that is not special (such as
    "files").

    Args:
        name: the project name, or `None`.
        idea: the project settings.

    Raises:
        ValueError: if `name` is `None` and no name is found in `idea`.

    Returns:
        The validated project name.

    """
    if name is None:
        for key in idea:
            if isinstance(key, str) and key.endswith('_project'):
                return key.removesuffix('_project')
        for key in idea:
            if isinstance(key, str) and not options.is_special_setting(key):
                return key
        message = 'A Project name was not given and could not be found in idea'
        raise ValueError(message)
    return name
