"""Discover and run trusted Python tests."""

from .contracts import TestEvent, TestReport
from .runner import run_tests

__all__ = ["TestEvent", "TestReport", "run_tests"]
