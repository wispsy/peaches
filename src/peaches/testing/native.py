"""Native test functions collected into the shared unittest execution suite."""

import hashlib
import importlib
import importlib.util
import inspect
import os
import sys
import unittest
from contextlib import ExitStack
from fnmatch import fnmatchcase
from pathlib import Path

from . import resources
from .fixtures import (
    _acquire_fixture,
    _Fixture,
    _fixture_plan,
    _registered_fixtures,
    _required_arguments,
)
from .parameters import _parameter_cases


class _FunctionCase(unittest.TestCase):
    def __init__(self, name, function, arguments, fixtures):
        super().__init__()
        self.name = name
        self.function = function
        self.arguments = arguments
        self.fixtures = fixtures

    def id(self):
        return self.name

    def prepare(self):
        try:
            self.required = _required_arguments(self.function, self.arguments)
            self.plan = _fixture_plan(self.required, self.fixtures, self.arguments)
        except (TypeError, ValueError) as error:
            raise ValueError(f"{self.name}: {error}") from error

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        values = self.arguments.copy()
        for provider in self.plan:
            values[provider.name] = _acquire_fixture(provider, values, stack)
        self.values = self.arguments | {name: values[name] for name in self.required}

    def runTest(self):
        self.function(**self.values)


def _load_module(path: Path, top: Path):
    parts = path.relative_to(top).with_suffix("").parts
    regular = all(part.isidentifier() for part in parts) and all(
        (top.joinpath(*parts[:depth]) / "__init__.py").is_file()
        for depth in range(1, len(parts))
    )
    if regular:
        name = ".".join(parts)
        if len(parts) > 1:
            importlib.import_module(".".join(parts[:-1]))
    else:
        name = "_peaches_test_" + hashlib.sha256(os.fsencode(path)).hexdigest()
    if name in sys.modules:
        module = sys.modules[name]
        existing = getattr(module, "__file__", None)
        if existing is None or Path(existing).resolve() != path:
            raise ImportError(
                f"Test module {name!r} is already imported from a different path"
            )
        return module
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot import test module {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _directory_fixtures(
    directory: Path, top: Path, cache: dict[Path, dict[str, _Fixture]]
) -> dict[str, _Fixture]:
    if directory not in cache:
        fixtures = (
            _registered_fixtures(resources)
            if directory == top
            else _directory_fixtures(directory.parent, top, cache).copy()
        )
        conftest = directory / "conftest.py"
        if conftest.is_file():
            fixtures.update(_registered_fixtures(_load_module(conftest, top)))
        cache[directory] = fixtures
    return cache[directory]


def _collect_native(
    directory: str, top_level_directory: str, pattern: str
) -> unittest.TestSuite:
    start, top = Path(directory), Path(top_level_directory)
    sys.path.insert(0, str(top))
    suite = unittest.TestSuite()
    scopes: dict[Path, dict[str, _Fixture]] = {}
    for path in sorted(start.rglob("*.py")):
        if (
            path.name == "conftest.py"
            or not path.is_file()
            or not fnmatchcase(path.name, pattern)
        ):
            continue
        inherited = _directory_fixtures(path.parent, top, scopes)
        module = _load_module(path, top)
        fixtures = inherited | _registered_fixtures(module)
        prefix = ".".join(path.relative_to(top).with_suffix("").parts)
        for name, function in vars(module).items():
            if (
                name.startswith("test_")
                and inspect.isfunction(function)
                and function.__module__ == module.__name__
                and not hasattr(function, "__peaches_fixture__")
            ):
                if (
                    inspect.iscoroutinefunction(function)
                    or inspect.isgeneratorfunction(function)
                    or inspect.isasyncgenfunction(function)
                ):
                    raise TypeError(
                        f"Native test {prefix}.{name} must be a synchronous function"
                    )
                for label, arguments in _parameter_cases(function):
                    suite.addTest(
                        _FunctionCase(
                            f"{prefix}.{name}{label}", function, arguments, fixtures
                        )
                    )
    return suite
