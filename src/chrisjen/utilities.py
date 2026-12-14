"""Shared tools.

Contents:
    accepted_arguments: limits keyword arguments to those a function accepts.
    describe_tool: returns a name for a tool that can be stored in a record.
    extra_of: returns the optional extra of a distribution that installs a
        package.
    flatten_dict: returns the values of a nested `dict` in one level.
    import_object: imports an object from its import path.
    import_tool: imports a tool from its import path, naming the extra that
        installs it if it is missing.
    label_path: returns the label of a path: the names of its nodes.
    listify_names: returns a `list` of names from a setting.
    preserved_logging: restores the root logger after code that changes it.
    requirements: returns the packages that a distribution requires, and the
        extra of each.
    warn_of_misspellings: logs a warning for arguments that look like a
        misspelled name.
    logger: the module's logger.
    _REQUIREMENT_NAME: the name of the package at the start of a
        requirement.
    _REQUIREMENT_EXTRA: the extra in the marker of a requirement.

"""

from __future__ import annotations

import abc
import contextlib
import difflib
import functools
import importlib
import importlib.metadata
import importlib.util
import inspect
import logging
import re
from collections.abc import MutableMapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Generator,
        Hashable,
        Iterable,
        Mapping,
        Sequence,
    )

logger = logging.getLogger(__name__)

# The name of the package at the start of a requirement (such as
# "scikit-learn>=1.5") and the extra in its marker (such as
# "; extra == 'sampling'").
_REQUIREMENT_NAME: re.Pattern[str] = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')
_REQUIREMENT_EXTRA: re.Pattern[str] = re.compile(r"extra == '([^']+)'")


def accepted_arguments(
    function: Callable[..., Any], arguments: Mapping[str, Any]
) -> dict[str, Any]:
    """Returns the `arguments` that `function` can accept as keywords.

    If `function` takes `**kwargs` (or its signature cannot be inspected), all
    of `arguments` are returned.

    Args:
        function: callable to examine.
        arguments: keyword arguments to filter.

    Returns:
        A `dict` of the `arguments` that `function` accepts.

    """
    try:
        parameters = inspect.signature(function).parameters
    except (TypeError, ValueError):
        return dict(arguments)
    if any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()
    ):
        return dict(arguments)
    return {k: v for k, v in arguments.items() if k in parameters}


def describe_tool(tool: Any) -> str | None:
    """Returns a name for `tool` that can be stored in a record.

    Args:
        tool: an import path, a callable, an instance, or `None`.

    Returns:
        `tool` itself if it is a `str`, the module and qualified name of a
            callable or of the class of an instance, or `None` if `tool` is
            `None`.

    """
    if tool is None or isinstance(tool, str):
        return tool
    kind = tool if inspect.isclass(tool) or callable(tool) else type(tool)
    module = getattr(kind, '__module__', None)
    name = getattr(kind, '__qualname__', None) or repr(kind)
    return f'{module}.{name}' if module else name


def extra_of(
    package: str,
    distribution: str,
    *,
    extras: Mapping[str, str] | None = None,
    import_names: Mapping[str, str] | None = None) -> str | None:
    """Returns the optional extra of `distribution` that installs `package`.

    Args:
        package: the name that the package is imported by (such as
            "imblearn").
        distribution: the installed distribution whose extras are searched
            (such as "amos").
        extras: extras to check first, by the name that each package is
            imported by. Defaults to `None`.
        import_names: the names that packages are imported by, by the names
            they are installed by, for those whose import name is not their
            installed name with "-" replaced by "_" (such as `{"scikit-learn":
            "sklearn"}`). Defaults to `None`.

    Returns:
        The extra (such as "sampling"), or `None` if no extra installs it.
            `extras` is checked first, and then the extras in the
            requirements of `distribution` (other than "all").

    """
    if extras and package in extras:
        return extras[package]
    names = import_names or {}
    for name, extra in requirements(distribution):
        imported = names.get(name, name.replace('-', '_'))
        if extra not in {None, 'all'} and imported == package:
            return extra
    return None


def import_object(path: str) -> Any:
    """Imports an object (such as a function or class) from its import path.

    The path can be dotted (`"statistics.fmean"` or
    `"sklearn.preprocessing.StandardScaler"`) or use a colon between the module
    and the attributes (`"package.module:Class.method"`). With a dotted path,
    the longest prefix that is a module is imported and the rest are attributes.

    Args:
        path: import path of the object.

    Raises:
        ImportError: if no module or attribute matches `path`.

    Returns:
        The imported object.

    """
    if ':' in path:
        module_name, _, attribute_path = path.partition(':')
        candidates = [(module_name, attribute_path.split('.'))]
    else:
        parts = path.split('.')
        candidates = [
            ('.'.join(parts[:cut]), parts[cut:])
            for cut in range(len(parts), 0, -1)
        ]
    for module_name, attributes in candidates:
        try:
            item = importlib.import_module(module_name)
        except ModuleNotFoundError as error:
            # Only a missing candidate module means to try a shorter prefix.
            # A module that is found but is missing one of its own imports is
            # a real problem, so it is not hidden.
            missing = error.name or ''
            if module_name == missing or module_name.startswith(f'{missing}.'):
                continue
            raise
        try:
            for attribute in attributes:
                item = getattr(item, attribute)
        except AttributeError as error:
            message = f'cannot import {path!r}: {error}'
            raise ImportError(message) from error
        return item
    message = f'cannot import {path!r}: no module of that name was found'
    raise ImportError(message)


def import_tool(
    tool: str | Callable[..., Any],
    distribution: str | None = None,
    *,
    extras: Mapping[str, str] | None = None,
    import_names: Mapping[str, str] | None = None) -> Any:
    """Returns `tool`, importing it first if it is an import path.

    A package built on `chrisjen` can wrap tools from packages that only its
    optional extras install. Naming that package as `distribution` makes the
    error for a missing package say which extra installs it.

    Args:
        tool: a callable, or the import path of one (such as
            "sklearn.preprocessing.MinMaxScaler").
        distribution: the installed distribution whose extras may install
            the tool's package (such as "amos"). Defaults to `None`, in which
            case no extra is named.
        extras: extras to check first, by the name that each package is
            imported by (see `extra_of`). Defaults to `None`.
        import_names: the names that packages are imported by, by the names
            they are installed by (see `extra_of`). Defaults to `None`.

    Raises:
        ImportError: if `tool` is an import path that cannot be imported. If
            an extra of `distribution` installs the package, the message says
            which extra.

    Returns:
        The tool.

    """
    if not isinstance(tool, str):
        return tool
    try:
        return import_object(tool)
    except ImportError as error:
        if distribution is None:
            raise
        package = tool.split('.')[0].split(':')[0]
        extra = extra_of(
            package,
            distribution,
            extras = extras,
            import_names = import_names)
        if extra is None:
            raise
        # A package that is installed but fails to import one of its own
        # dependencies is a real problem, which installing it would not fix.
        if (
            isinstance(error, ModuleNotFoundError)
            and error.name is not None
            and error.name.split('.')[0] != package
            and importlib.util.find_spec(package) is not None):
            raise
        message = (
            f'{error}. The {package!r} package is optional: install it with '
            f'"pip install {distribution}[{extra}]"')
        if any(name == 'all' for _, name in requirements(distribution)):
            message += f' (or "pip install {distribution}[all]")'
        raise ImportError(message) from error


def flatten_dict(item: MutableMapping[str, Any]) -> dict[str, Any]:
    """Returns the values of a nested `dict` that are not `dict`s, in one level.

    The keys of the nested `dict`s themselves are dropped.

    Args:
        item: nested `dict` to flatten.

    Returns:
        A flat `dict` of the keys and values at every level whose values are
            not nested `dict`s. If a key is at more than one level, the first
            one found is kept.

    """
    flat: dict[str, Any] = {}
    for key, value in item.items():
        if isinstance(value, MutableMapping):
            for nested_key, nested_value in flatten_dict(value).items():
                flat.setdefault(nested_key, nested_value)
        else:
            flat.setdefault(key, value)
    return flat


def label_path(path: Sequence[Hashable]) -> str:
    """Returns the label of `path`: the names of its nodes, joined by " > ".

    Args:
        path: nodes in a path through a worker.

    Returns:
        The label of `path`. A node without a `name` is labeled by its `str`
            form.

    """
    return ' > '.join(str(getattr(node, 'name', node)) for node in path)


def listify_names(item: Any) -> list[str]:
    """Returns a `list` of names from a setting.

    Args:
        item: a `str` of names separated by commas, a sequence of names (each
            of which may also have commas), or `None`.

    Returns:
        The names, with whitespace removed and empty names dropped.

    """
    return [
        part.strip()
        for value in _iterify(item)
        for part in str(value).split(',')
        if part.strip()]


@contextlib.contextmanager
def preserved_logging() -> Generator[None, None, None]:
    """Restores the root logger after code that changes it.

    Some packages configure the root logger when they run, which would make
    every library print its informational messages. Code in this context
    leaves the root logger's level and handlers as they were.

    Yields:
        None: control, to the code in the context.

    """
    root = logging.getLogger()
    level, handlers = root.level, list(root.handlers)
    try:
        yield
    finally:
        root.setLevel(level)
        for handler in list(root.handlers):
            if handler not in handlers:
                root.removeHandler(handler)
        # A package may also have removed handlers (with `force = True`).
        for handler in handlers:
            if handler not in root.handlers:
                root.addHandler(handler)


@functools.cache
def requirements(distribution: str) -> tuple[tuple[str, str | None], ...]:
    """Returns the packages that `distribution` requires, and the extra of each.

    Args:
        distribution: the name of an installed distribution (such as "amos").

    Returns:
        The name of each package in the requirements of `distribution` (as
            installed, such as "scikit-learn"), in order, with the extra that
            installs it, or `None` for one that is always installed. Empty
            if the metadata of `distribution` cannot be found (as when it is
            not installed).

    """
    try:
        lines = importlib.metadata.requires(distribution) or []
    except importlib.metadata.PackageNotFoundError:
        return ()
    found = []
    for line in lines:
        name = _REQUIREMENT_NAME.match(line)
        extra = _REQUIREMENT_EXTRA.search(line)
        if name is not None:
            found.append((
                name.group(0).lower(),
                None if extra is None else extra.group(1)))
    return tuple(found)


def warn_of_misspellings(
    function: Callable[..., Any],
    arguments: Mapping[str, Any],
    accepted: Mapping[str, Any],
    name: str,
    *,
    names: Iterable[str] | None = None) -> None:
    """Logs a warning for arguments that look like a misspelled name.

    A tool is only passed the arguments that it accepts (see
    `accepted_arguments`), since a section of the settings can be shared by
    several nodes. So an argument whose name is misspelled would be left out
    without a word. One that is left out is reported if its name is nearly
    that of a parameter that the tool accepts and that was not set.

    Args:
        function: the tool (a callable, usually a class).
        arguments: the arguments given.
        accepted: those that are passed to the tool.
        name: name of the node that uses the tool, for the message.
        names: the names of the parameters that the tool accepts. Defaults to
            `None`, in which case they are found from its signature.

    """
    left_out = [str(key) for key in arguments if key not in accepted]
    if not left_out:
        return
    if names is None:
        try:
            names = inspect.signature(function).parameters
        except (TypeError, ValueError):
            return
    unset = [key for key in names if key not in accepted]
    for key in left_out:
        close = difflib.get_close_matches(key, unset, n = 1, cutoff = 0.85)
        if close:
            logger.warning(
                f'{name!r} does not use the parameter {key!r}: did you mean '
                f'{close[0]!r}?')


# The private names of `flatten_dict`, `label_path`, and `listify_names`,
# which packages built on `chrisjen` used before they were public.
_flatten_dict = flatten_dict
_label_path = label_path
_listify_names = listify_names


""" Private Functions """

# Marks a name that was not found (`None` could be a stored value).
_MISSING = object()


def _all_classes(layer: MutableMapping[str, Any]) -> dict[str, type]:
    """Returns the stored classes in a nested `dict`, at every level.

    Args:
        layer: nested `dict` of names that map to classes or nested `dict`s.

    Returns:
        A flat `dict` of the names and classes. If a name is in more than one
            place, the first one found is kept.

    """
    classes: dict[str, type] = {}
    for name, value in layer.items():
        if isinstance(value, dict):
            classes.update(_all_classes(value))
        else:
            classes.setdefault(name, value)
    return classes


def _all_genres(layer: MutableMapping[str, Any]) -> list[str]:
    """Returns the names of the nested `dict`s (genres), at every level.

    Args:
        layer: nested `dict` of names that map to classes or nested `dict`s.

    Returns:
        The names that map to nested `dict`s, depth first.

    """
    genres: list[str] = []
    for name, value in layer.items():
        if isinstance(value, dict):
            genres.append(name)
            genres.extend(_all_genres(value))
    return genres


def _apply_path(path: Sequence[Any], item: Any, **kwargs: Any) -> Any:
    """Applies each node in `path`, in order, to `item`.

    Args:
        path: nodes with an `apply` method.
        item: data or object to change.
        **kwargs: keyword arguments passed to each node.

    Returns:
        The result of the last node.

    """
    for node in path:
        item = node.apply(item, **kwargs)
    return item


def _average(items: Iterable[Any]) -> Any:
    """Returns the mean of `items`.

    This works for numbers and for any objects that support addition and
    division by an `int` (e.g., `numpy` arrays or `pandas` objects). The items
    are added up one at a time, so `items` can be a generator whose items are
    made only as they are needed.

    Args:
        items: results to average.

    Raises:
        ValueError: if `items` is empty.
        TypeError: if `items` cannot be added together and divided by an
            `int`.

    Returns:
        The mean of `items`.

    """
    total: Any = None
    count = 0
    try:
        for item in items:
            total = item if count == 0 else total + item
            count += 1
        if count == 0:
            message = 'cannot average an empty sequence'
            raise ValueError(message)
        return total / count
    except TypeError as error:
        message = (
            f'cannot average results of type {type(total).__name__}: they '
            f'must support addition and division by an int'
        )
        raise TypeError(message) from error


def _find(layer: MutableMapping[str, Any], name: str) -> Any:
    """Returns the first value named `name` in a nested `dict`, at any level.

    Args:
        layer: nested `dict` to search.
        name: key to find.

    Returns:
        The value of `name`, or `_MISSING` if `name` is not in `layer`.

    """
    if name in layer:
        return layer[name]
    for value in layer.values():
        if isinstance(value, dict):
            found = _find(value, name)
            if found is not _MISSING:
                return found
    return _MISSING


def _find_genre(
    layer: MutableMapping[str, Any],
    name: str,
    genre: str | None = None) -> str | object | None:
    """Returns the name of the nested `dict` (genre) that `name` is in.

    Args:
        layer: nested `dict` to search.
        name: key to find.
        genre: name of `layer` itself. Defaults to `None`, which is the top
            level.

    Returns:
        The name of the innermost `dict` that holds `name`, `None` if it is at
            the top level, or `_MISSING` if `name` is not in `layer`.

    """
    if name in layer:
        return genre
    for key, value in layer.items():
        if isinstance(value, dict):
            found = _find_genre(value, name, key)
            if found is not _MISSING:
                return found
    return _MISSING


def _get_path(
    item: type,
    root: type,
    namer: Callable[[type], str]) -> list[str]:
    """Returns the names of the abstract ancestors of `item` below `root`.

    It follows the first base of each class that is a subclass of `root`.

    Args:
        item: subclass of `root`.
        root: class at which to stop.
        namer: function that returns the name of a class.

    Returns:
        The names of the abstract ancestors of `item`, from just below `root`
            down. A direct subclass of `root` has an empty path.

    """
    path: list[str] = []
    parent = next(base for base in item.__bases__ if issubclass(base, root))
    while parent is not root:
        if _is_abstract(parent):
            path.insert(0, namer(parent))
        parent = next(
            base for base in parent.__bases__ if issubclass(base, root))
    return path


def _get_all_keys(item: MutableMapping[str, Any]) -> list[str]:
    """Returns `list` of all keys in a nested `dict`.

    Args:
        item: mapping to find keys from.

    Returns:
        All keys in the nested dictionary, at every level.

    """
    keys = []
    for key, value in item.items():
        keys.append(key)
        if isinstance(value, MutableMapping):
            keys.extend(_get_all_keys(value))
    return keys


def _is_abstract(item: type) -> bool:
    """Returns whether `abc.ABC` is one of the bases of `item`.

    Args:
        item: class to check.

    Returns:
        Whether `item` lists `abc.ABC` among its bases.

    """
    return abc.ABC in item.__bases__


def _iterify(item: Any) -> list[Any]:
    """Returns `item` as a `list`, but does not iterate `str` types.

    Args:
        item: item to turn into a `list`.

    Returns:
        A `list` of `item`. A `str` is stored as a single item, `None` becomes
            an empty `list`, and any other non-iterable is wrapped in a `list`.

    """
    if item is None:
        return []
    if isinstance(item, str | bytes):
        return [item]
    try:
        return list(item)
    except TypeError:
        return [item]


def _namify(item: Any, default: str | None = None) -> str | None:
    """Returns `str` name representation of `item`.

    Args:
        item: item to determine a `str` name for.
        default: default name to return if a name cannot be created.

    Returns:
        A name for `item`: `item` itself if it is a `str`, the `name` of an
            instance that has a `str` name, or the snake case name of its
            class.

    """
    if isinstance(item, str):
        return item
    elif (
        hasattr(item, 'name')
        and not inspect.isclass(item)
        and isinstance(item.name, str)
    ):
        return item.name
    else:
        try:
            return _snakify(item.__name__)
        except AttributeError:
            if item.__class__.__name__ is not None:
                return _snakify(item.__class__.__name__)
            else:
                return default


def _snakify(item: str) -> str:
    """Converts a capitalized `str` to snake case.

    Args:
        item: `str` to convert.

    Returns:
        `item` converted to snake case.

    """
    item = re.sub('(.)([A-Z][a-z]+)', r'\1_\2', item)
    return re.sub('([a-z0-9])([A-Z])', r'\1_\2', item).lower()
