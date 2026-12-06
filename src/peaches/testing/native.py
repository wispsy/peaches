"""Native test functions collected into the shared unittest execution suite."""

import hashlib
import importlib
import importlib.util
import inspect
import os
import sys
import unittest
from fnmatch import fnmatchcase
from pathlib import Path

from .parameters import _parameter_cases


class _FunctionCase(unittest.TestCase):
    def __init__(self, name, function, arguments):
        super().__init__()
        self.name = name
        self.function = function
        self.arguments = arguments

    def id(self):
        return self.name

    def runTest(self):
        self.function(**self.arguments)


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


def _collect_native(
    directory: str, top_level_directory: str, pattern: str
) -> unittest.TestSuite:
    start, top = Path(directory), Path(top_level_directory)
    sys.path.insert(0, str(top))
    suite = unittest.TestSuite()
    for path in sorted(start.rglob("*.py")):
        if (
            path.name == "conftest.py"
            or not path.is_file()
            or not fnmatchcase(path.name, pattern)
        ):
            continue
        module = _load_module(path, top)
        prefix = ".".join(path.relative_to(top).with_suffix("").parts)
        for name, function in vars(module).items():
            if (
                name.startswith("test_")
                and inspect.isfunction(function)
                and function.__module__ == module.__name__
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
                        _FunctionCase(f"{prefix}.{name}{label}", function, arguments)
                    )
    return suite
