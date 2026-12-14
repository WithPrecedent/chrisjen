"""Named presets: settings that fill in some of the workers of a project.

A package built on `chrisjen` can offer presets, each a named set of
settings for some of a project's workers (its "stages"). Name a preset in
the "general" section or the project's section, and the sections of its
stages that the project lists (all of them, if it lists no workers) are
filled in. The section of one of those workers can name another preset for
that worker alone. Every setting that is already in the settings wins, so a
preset is a starting point: change one setting and keep the rest.

```py
presets = {'tidy': TidyPreset(name = 'tidy')}
chrisjen.presets.expand_presets(idea, presets, setting = 'preset')
```

Contents:
    Preset: base class for the settings of a named preset.
    expand_presets: fills in the settings of the presets named in a
        project's settings.
    _LISTS: the settings of a project's section that list its workflow.

"""

from __future__ import annotations

import abc
import copy
import dataclasses
from collections.abc import Mapping, MutableMapping, Sequence
from typing import Any

from . import options, utilities

# Settings of a project's section that list the nodes of its workflow, with
# or without the project's name before them (such as "cancer_workers").
_LISTS: tuple[str, ...] = ('workers', 'steps', 'techniques')


@dataclasses.dataclass(frozen = True)
class Preset(abc.ABC):
    """The settings of a named preset.

    A subclass gives the settings of each worker that the preset fills in
    (`stages`) and can give the parameters of techniques
    (`preset_parameters`) and check or add to the settings once they are
    filled in (`finish_settings`).

    Args:
        name: name used to refer to the preset in settings.

    """

    name: str

    """ Properties """

    @property
    @abc.abstractmethod
    def stages(self) -> Mapping[str, Mapping[str, Any]]:
        """Returns the settings of each worker, by the name of its section.

        Returns:
            The settings of each worker that the preset fills in, as they
                would be written in a settings file (with lists as lists).

        """

    """ Public Methods """

    # It does nothing unless a subclass overrides it, so it is not abstract.
    def finish_settings(  # noqa: B027
        self,
        idea: MutableMapping[str, Any],
        stage: str | None) -> None:
        """Checks or adds to the settings once the preset has filled them in.

        It is called after the preset's parameters are filled in: with
        `stage` of `None` for the preset named for the whole project, and
        with the name of the worker for a preset named in a worker's section.
        It does nothing by default.

        Args:
            idea: the settings of the project, which can be changed.
            stage: the worker that the preset was named for, or `None` if it
                was named for the whole project.

        """

    def preset_parameters(
        self,
        idea: Mapping[str, Any]) -> dict[str, dict[str, Any]]:  # noqa: ARG002
        """Returns the parameters of techniques that the preset sets.

        Args:
            idea: the settings of the project.

        Returns:
            Parameters by the name of the technique (or "{technique}_{step}"),
                as in a "{name}_parameters" section. A new `dict`, which can
                be changed. Empty by default.

        """
        return {}

    def techniques_in(self, stage: str) -> set[str]:
        """Returns the names of the techniques that a stage of the preset uses.

        Args:
            stage: the name of a worker that the preset fills in.

        Returns:
            The names in its "techniques" setting and in each of its
                "{step}_techniques" settings.

        """
        names: set[str] = set()
        for key, value in self.stages.get(stage, {}).items():
            if key == 'techniques' or key.endswith('_techniques'):
                names.update(utilities.listify_names(value))
        return names


""" Public Functions """


def expand_presets(
    idea: MutableMapping[str, Any],
    presets: Mapping[str, Preset],
    *,
    setting: str = 'preset',
    name: str | None = None) -> dict[str, Preset]:
    """Fills in the settings of the presets named in `idea`.

    A preset named (by `setting`) in the "general" section or the project's
    section fills in the stages that the project lists (all of them, if it
    lists no workers, and a project section is added if there is none). A
    preset named in the section of one of its stages fills in that worker
    instead. Every setting already in `idea` is kept, so calling this again
    changes nothing. The parameters of a preset named for a worker win over
    those of the preset named for the project, for the techniques of that
    worker, but never over the parameters in `idea`.

    Sections are replaced rather than changed in place, so a section that
    `idea` shares with other settings is not changed.

    Args:
        idea: the settings of a project, which are changed.
        presets: the presets that can be named, by their names.
        setting: the name of the setting that names a preset. Defaults to
            "preset".
        name: the name of the project. Defaults to `None`, in which case it
            is found as `chrisjen` finds it: from the first section whose
            name ends in "_project", or the first other section that is not
            special, a stage, or parameters.

    Raises:
        ValueError: if a preset is not in `presets`, or is named in the
            section of a worker that is not one of its stages.

    Returns:
        The presets that were used, by the name of the worker that each
            filled in.

    """
    general = idea.get('general', {})
    stages = {stage for preset in presets.values() for stage in preset.stages}
    project = _project_section(idea, name, stages)
    chosen = (
        _named(idea[project], project, presets, setting)
        if project is not None else None)
    chosen = chosen or _named(general, 'general', presets, setting)
    used: dict[str, Preset] = {}
    if chosen is not None:
        if project is None:
            project = f'{name or chosen.name}_project'
            idea[project] = {}
        for stage in _project_workers(idea, project, list(chosen.stages)):
            if stage in chosen.stages:
                used[stage] = chosen
    for key, section in list(idea.items()):
        if key in {'general', project} or not isinstance(section, Mapping):
            continue
        own = _named(section, key, presets, setting)
        if own is None:
            continue
        if key not in own.stages:
            message = (
                f'a {setting} is named in the {key!r} section, but only the '
                f'"general" section, the project\'s section, and the '
                f'sections of the {", ".join(own.stages)} can name one')
            raise ValueError(message)
        used[key] = own
    if not used:
        return used
    for stage, preset in used.items():
        idea[stage] = {
            **copy.deepcopy(dict(preset.stages[stage])),
            **idea.get(stage, {})}
    # The parameters sections in the settings before the presets filled any
    # in, which the presets never overwrite.
    user_parameters = {
        key: dict(value) for key, value in idea.items()
        if key.endswith('_parameters') and isinstance(value, Mapping)}
    if chosen is not None:
        for technique, values in chosen.preset_parameters(idea).items():
            key = f'{technique}_parameters'
            idea[key] = {**values, **user_parameters.get(key, {})}
        chosen.finish_settings(idea, None)
    for stage, preset in used.items():
        if preset is chosen:
            continue
        stage_names = preset.techniques_in(stage)
        for technique, values in preset.preset_parameters(idea).items():
            key = f'{technique}_parameters'
            if technique in stage_names:
                idea[key] = {
                    **idea.get(key, {}), **values,
                    **user_parameters.get(key, {})}
            else:
                idea[key] = {**values, **idea.get(key, {})}
        preset.finish_settings(idea, stage)
    return used


""" Private Functions """


def _named(
    section: Mapping[str, Any],
    key: str,
    presets: Mapping[str, Preset],
    setting: str) -> Preset | None:
    """Returns the preset named in a section of the settings, if any.

    Args:
        section: the section.
        key: the name of the section, for an error message.
        presets: the presets that can be named, by their names.
        setting: the name of the setting that names a preset.

    Raises:
        ValueError: if the name is not in `presets`.

    Returns:
        The preset named by the section's `setting`, or `None` if it has
            none.

    """
    value = section.get(setting)
    if value is None:
        return None
    preset = presets.get(str(value).strip())
    if preset is None:
        message = (
            f'there is no {setting} named {value!r} (in the {key!r} '
            f'section): the {setting}s are {", ".join(presets)}')
        raise ValueError(message)
    return preset


def _project_section(
    idea: Mapping[str, Any],
    name: str | None,
    stages: set[str]) -> str | None:
    """Returns the name of the project's section of the settings.

    Args:
        idea: the settings of the project.
        name: the name of the project, or `None` to find it.
        stages: the workers that the presets fill in, whose sections are
            not the project's.

    Returns:
        "{name}_project" or `name`, if `name` is given and has a section.
            Otherwise, the first section whose name ends in "_project", or
            the first other section that is not special (such as "general"),
            a stage, or parameters. `None` if there is no such section.

    """
    sections = [
        key for key, value in idea.items() if isinstance(value, Mapping)]
    if name is not None:
        return next(
            (key for key in (f'{name}_project', name) if key in sections),
            None)
    for key in sections:
        if key.endswith('_project'):
            return key
    return next(
        (key for key in sections
         if not options.is_special_setting(key)
         and key not in stages
         and not key.endswith('_parameters')),
        None)


def _project_workers(
    idea: MutableMapping[str, Any],
    project: str,
    default: Sequence[str]) -> list[str]:
    """Returns the workers of the project, listing `default` if it has none.

    Args:
        idea: the settings of the project. If the project's section lists no
            workers, steps, or techniques, it is replaced by one that lists
            `default` as its workers.
        project: the name of the project's section.
        default: the workers to list if the project lists none.

    Returns:
        The names that the project's section lists.

    """
    prefix = project.removesuffix('_project')
    section = dict(idea[project])
    for key, value in section.items():
        if key.removeprefix(f'{prefix}_') in _LISTS:
            return utilities.listify_names(value)
    section[f'{prefix}_workers'] = list(default)
    idea[project] = section
    return list(default)
