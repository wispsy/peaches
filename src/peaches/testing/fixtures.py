"""Resolve test-scoped fixture providers and manage their lifetimes."""

import inspect
from collections.abc import Callable, Generator, Iterable
from contextlib import ExitStack
from dataclasses import dataclass
from types import ModuleType


@dataclass(frozen=True)
class _Fixture:
    name: str
    function: Callable
    dependencies: tuple[str, ...]


def _required_arguments(
    function: Callable, supplied: Iterable[str] = ()
) -> tuple[str, ...]:
    parameters = inspect.signature(function).parameters
    keywords = {
        name: parameter
        for name, parameter in parameters.items()
        if parameter.kind in (parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY)
    }
    provided = set(supplied)
    if unknown := provided - keywords.keys():
        raise ValueError(
            f"{function.__name__} has no keyword parameters {sorted(unknown)!r}"
        )
    if any(
        parameter.kind == parameter.POSITIONAL_ONLY
        and parameter.default is parameter.empty
        for parameter in parameters.values()
    ):
        raise TypeError(f"{function.__name__} has required positional-only parameters")
    return tuple(
        name
        for name, parameter in keywords.items()
        if name not in provided and parameter.default is parameter.empty
    )


def fixture(function: Callable | None = None, *, name: str | None = None):
    """Register a named, test-scoped provider for native tests."""

    def decorate(provider: Callable):
        fixture_name = provider.__name__ if name is None else name
        if not fixture_name.isidentifier():
            raise ValueError("Fixture names must be identifiers")
        if inspect.iscoroutinefunction(provider) or inspect.isasyncgenfunction(
            provider
        ):
            raise TypeError(f"Fixture {fixture_name!r} must be synchronous")
        provider.__peaches_fixture__ = _Fixture(
            fixture_name, provider, _required_arguments(provider)
        )
        return provider

    return decorate if function is None else decorate(function)


def _registered_fixtures(module: ModuleType) -> dict[str, _Fixture]:
    registered = {}
    for value in vars(module).values():
        if not inspect.isfunction(value) or value.__module__ != module.__name__:
            continue
        if provider := getattr(value, "__peaches_fixture__", None):
            previous = registered.setdefault(provider.name, provider)
            if previous is not provider:
                raise ValueError(
                    f"Duplicate fixture {provider.name!r} in {module.__name__}"
                )
    return registered


def _fixture_plan(
    names: Iterable[str], fixtures: dict[str, _Fixture], supplied: Iterable[str]
) -> tuple[_Fixture, ...]:
    available = set(supplied)
    chain: list[str] = []
    ordered: list[_Fixture] = []

    def visit(name: str):
        if name in available:
            return
        if name in chain:
            cycle = " -> ".join([*chain[chain.index(name) :], name])
            raise ValueError(f"Fixture dependency cycle: {cycle}")
        if name not in fixtures:
            dependency = " -> ".join([*chain, name])
            raise ValueError(
                f"Unknown fixture {name!r} in dependency path {dependency}"
            )
        provider = fixtures[name]
        chain.append(name)
        for dependency in provider.dependencies:
            visit(dependency)
        chain.pop()
        ordered.append(provider)
        available.add(name)

    for name in names:
        visit(name)
    return tuple(ordered)


def _finish_fixture(name: str, generator: Generator) -> None:
    try:
        next(generator)
    except StopIteration:
        return
    finally:
        generator.close()
    raise RuntimeError(f"Fixture {name!r} yielded more than once")


def _acquire_fixture(provider: _Fixture, values: dict[str, object], stack: ExitStack):
    result = provider.function(**{name: values[name] for name in provider.dependencies})
    if not inspect.isgeneratorfunction(provider.function):
        return result
    try:
        value = next(result)
    except StopIteration:
        raise RuntimeError(f"Fixture {provider.name!r} did not yield a value") from None
    stack.callback(_finish_fixture, provider.name, result)
    return value
