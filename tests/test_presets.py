"""Tests named presets of settings."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, MutableMapping
from typing import Any

import pytest

import chrisjen
from chrisjen import presets


@dataclasses.dataclass(frozen = True)
class Tidy(chrisjen.Preset):
    """A preset that fills in a cleaner and a summarizer."""

    cleaner: Mapping[str, Any] = dataclasses.field(
        default_factory = lambda: {'techniques': ['drop_negatives']})
    summarizer: Mapping[str, Any] = dataclasses.field(
        default_factory = lambda: {
            'steps': ['total'],
            'total_techniques': ['sum', 'mean']})
    parameters: Mapping[str, Mapping[str, Any]] = dataclasses.field(
        default_factory = lambda: {
            'drop_negatives': {'floor': 0},
            'sum': {'start': 0}})
    finished: list[str | None] = dataclasses.field(default_factory = list)

    @property
    def stages(self) -> dict[str, Mapping[str, Any]]:
        return {'cleaner': self.cleaner, 'summarizer': self.summarizer}

    def finish_settings(
        self,
        idea: MutableMapping[str, Any],
        stage: str | None) -> None:
        self.finished.append(stage)

    def preset_parameters(
        self,
        idea: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        return {name: dict(values) for name, values in self.parameters.items()}


def test_a_preset_fills_in_the_stages_of_the_project() -> None:
    tidy = Tidy(name = 'tidy')
    idea: dict[str, Any] = {
        'general': {'preset': 'tidy'},
        'sum_parameters': {'start': 10}}
    used = presets.expand_presets(idea, {'tidy': tidy})
    assert used == {'cleaner': tidy, 'summarizer': tidy}
    assert idea['tidy_project'] == {'tidy_workers': ['cleaner', 'summarizer']}
    assert idea['cleaner'] == {'techniques': ['drop_negatives']}
    assert idea['summarizer']['total_techniques'] == ['sum', 'mean']
    assert idea['drop_negatives_parameters'] == {'floor': 0}
    # The settings already there win.
    assert idea['sum_parameters'] == {'start': 10}
    assert tidy.finished == [None]


def test_a_preset_keeps_the_settings_already_there() -> None:
    idea: dict[str, Any] = {
        'demo_project': {'preset': 'tidy', 'workers': 'summarizer'},
        'summarizer': {'total_techniques': ['mean']}}
    used = presets.expand_presets(idea, {'tidy': Tidy(name = 'tidy')})
    assert list(used) == ['summarizer']
    assert 'cleaner' not in idea
    assert idea['summarizer'] == {
        'steps': ['total'], 'total_techniques': ['mean']}
    before = {key: dict(value) for key, value in idea.items()}
    presets.expand_presets(idea, {'tidy': Tidy(name = 'tidy')})
    assert idea == before


def test_a_preset_named_for_one_worker() -> None:
    general = Tidy(name = 'general')
    own = Tidy(
        name = 'own',
        summarizer = {'techniques': ['sum']},
        parameters = {'sum': {'start': 5}, 'drop_negatives': {'floor': 9}})
    idea: dict[str, Any] = {
        'general': {'option': 'general'},
        'summarizer': {'option': 'own'}}
    used = presets.expand_presets(
        idea, {'general': general, 'own': own}, setting = 'option')
    assert used == {'cleaner': general, 'summarizer': own}
    assert idea['summarizer'] == {'techniques': ['sum'], 'option': 'own'}
    # The worker's preset wins for its own techniques, but not for others.
    assert idea['sum_parameters'] == {'start': 5}
    assert idea['drop_negatives_parameters'] == {'floor': 0}
    assert general.finished == [None]
    assert own.finished == ['summarizer']


def test_settings_without_a_preset_are_not_changed() -> None:
    idea: dict[str, Any] = {'demo_project': {'workers': 'cleaner'}}
    assert presets.expand_presets(idea, {'tidy': Tidy(name = 'tidy')}) == {}
    assert idea == {'demo_project': {'workers': 'cleaner'}}


def test_preset_errors() -> None:
    with pytest.raises(ValueError, match = 'no preset named'):
        presets.expand_presets(
            {'general': {'preset': 'other'}}, {'tidy': Tidy(name = 'tidy')})
    with pytest.raises(ValueError, match = 'sections of the cleaner'):
        presets.expand_presets(
            {'demo_project': {}, 'other': {'preset': 'tidy'}},
            {'tidy': Tidy(name = 'tidy')})


def test_the_techniques_of_a_stage() -> None:
    tidy = Tidy(name = 'tidy')
    assert tidy.techniques_in('summarizer') == {'sum', 'mean'}
    assert tidy.techniques_in('other') == set()
    assert chrisjen.Preset.preset_parameters(tidy, {}) == {}
