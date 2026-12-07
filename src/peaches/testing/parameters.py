"""Parameter expansion and exception assertions for native tests."""

import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import product


@dataclass
class ExceptionInfo:
    value: BaseException | None = None


@contextmanager
def raises(
    exception: type[BaseException] | tuple[type[BaseException], ...],
    *,
    match: str | re.Pattern[str] | None = None,
) -> Iterator[ExceptionInfo]:
    """Assert that the block raises the expected exception and matches its text."""
    types = exception if isinstance(exception, tuple) else (exception,)
    if not types or not all(
        isinstance(item, type) and issubclass(item, BaseException) for item in types
    ):
        raise TypeError(
            "raises expects an exception type or a tuple of exception types"
        )
    info = ExceptionInfo()
    try:
        yield info
    except types as error:
        if match is not None and re.search(match, str(error)) is None:
            raise AssertionError(
                f"Exception text {str(error)!r} did not match {match!r}"
            ) from error
        info.value = error
    else:
        expected = ", ".join(item.__name__ for item in types)
        raise AssertionError(f"Expected {expected} to be raised")


@dataclass(frozen=True)
class _Parameters:
    names: tuple[str, ...]
    rows: tuple[tuple[object, ...], ...]
    labels: tuple[str, ...]


def _default_label(value: object, name: str, index: int) -> str:
    if isinstance(value, str) and len(value) <= 100:
        return value.encode("unicode_escape").decode("ascii")
    if value is None or isinstance(value, (int, float)):
        return str(value)
    return f"{name}{index}"


def parametrize(
    names: str | Iterable[str], values: Iterable, *, ids: Iterable[str] | None = None
):
    """Expand a test into cases for the supplied parameter values."""
    names = (
        tuple(name.strip() for name in names.split(","))
        if isinstance(names, str)
        else tuple(names)
    )
    if (
        not names
        or len(set(names)) != len(names)
        or any(not name.isidentifier() for name in names)
    ):
        raise ValueError("Parameter names must be distinct identifiers")
    rows = tuple((value,) if len(names) == 1 else tuple(value) for value in values)
    if not rows:
        raise ValueError("Parametrization requires at least one row")
    if any(len(row) != len(names) for row in rows):
        raise ValueError("Each parameter row must match the named parameters")
    labels = (
        tuple(ids)
        if ids is not None
        else tuple(
            "-".join(
                _default_label(value, name, index)
                for name, value in zip(names, row, strict=True)
            )
            for index, row in enumerate(rows)
        )
    )
    if len(labels) != len(rows) or any(not isinstance(label, str) for label in labels):
        raise ValueError("Provide one string ID per parameter row")
    parameters = _Parameters(names, rows, labels)

    def decorate(function):
        groups = getattr(function, "__peaches_parameters__", ())
        if any(set(group.names).intersection(names) for group in groups):
            raise ValueError("A parameter may only be supplied by one parametrization")
        function.__peaches_parameters__ = (*groups, parameters)
        return function

    return decorate


def _parameter_cases(function) -> Iterator[tuple[str, dict[str, object]]]:
    groups = getattr(function, "__peaches_parameters__", ())
    if not groups:
        yield "", {}
        return
    used = set()
    for cases in product(*(range(len(group.rows)) for group in groups)):
        label = "-".join(
            group.labels[index] for group, index in zip(groups, cases, strict=True)
        )
        unique = label
        suffix = 0
        while unique in used:
            unique = f"{label}_{suffix}"
            suffix += 1
        used.add(unique)
        arguments = {
            name: value
            for group, index in zip(groups, cases, strict=True)
            for name, value in zip(group.names, group.rows[index], strict=True)
        }
        yield f"[{unique}]", arguments
