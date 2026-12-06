import gc
import tempfile
import unittest
import weakref
from pathlib import Path
from unittest.mock import PropertyMock, patch

from peaches import build_import_graph
from peaches.analysis import SourceContext, analyse_source
from peaches.graph import _module_index


class GraphTests(unittest.TestCase):
    def test_indexing_retains_file_facts_without_source_contexts(self):
        contexts = []

        def track_source(path, raw, feature_version):
            context = analyse_source(path, raw, feature_version)
            contexts.append(weakref.ref(context))
            return context

        def index(entries):
            gc.collect()
            self.assertEqual(len(contexts), 2)
            self.assertTrue(all(context() is None for context in contexts))
            return _module_index(entries)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "a.py").write_text("if option:\n    import b\n")
            (root / "b.py").write_text("raise RuntimeError('target must stay inert')\n")
            with (
                patch("peaches.analysis.analyse_source", side_effect=track_source),
                patch("peaches.graph._module_index", side_effect=index),
                patch.object(SourceContext, "tree", new_callable=PropertyMock) as tree,
            ):
                graph = build_import_graph(source_roots=[root])
                tree.assert_not_called()
            (edge,) = graph.edges
            self.assertTrue(edge.conditional)
            self.assertEqual(edge.candidates[0].name, "b")

    def test_local_namespace_relative_guarded_and_ambiguous_edges(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first, second = root / "first", root / "second"
            fixtures = {
                first / "ns/main.py": (
                    "import os, something_missing\n"
                    "from . import local\n"
                    "from .. import outside\n"
                    "from ns.local import member\n"
                    "from remote.client import connect\n"
                    "if TYPE_CHECKING:\n"
                    "    import ns.extra\n"
                    "try:\n"
                    "    import shared\n"
                    "except ImportError:\n"
                    "    import ns\n"
                    "import ns.absent\n"
                ),
                first / "ns/local.py": "member = 1\n",
                first / "ns/local.pyi": "member: int\n",
                second / "ns/extra.py": "",
                first / "shared.py": "",
                second / "shared.py": "",
            }
            for path, content in fixtures.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
            graph = build_import_graph(
                source_roots=[first, second], external_modules=["remote"]
            )
            self.assertEqual(
                graph,
                build_import_graph(
                    source_roots=[second, first], external_modules=["remote"]
                ),
            )
            edges = {edge.requested: edge for edge in graph.edges}
            self.assertEqual(edges["os"].resolution, "external")
            self.assertEqual(edges["something_missing"].resolution, "unresolved")
            self.assertEqual(edges[".local"].candidates[0].name, "ns.local")
            self.assertTrue(edges[".local"].candidates[0].path.endswith("local.py"))
            self.assertEqual(edges["..outside"].resolution, "unresolved")
            self.assertEqual(edges["ns.local.member"].resolution, "local")
            self.assertEqual(edges["remote.client.connect"].resolution, "external")
            self.assertEqual(edges["shared"].resolution, "ambiguous")
            self.assertEqual(len(edges["shared"].candidates), 2)
            self.assertTrue(edges["shared"].conditional)
            self.assertTrue(edges["ns.extra"].conditional)
            self.assertEqual(edges["ns.extra"].span.start.line, 7)
            self.assertEqual(len(edges["ns"].candidates), 2)
            self.assertEqual(edges["ns.absent"].resolution, "unresolved")

    def test_plain_module_and_regular_package_shadow_namespace_portions(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first, second = root / "first", root / "second"
            fixtures = {
                first
                / "main.py": "import blocked.child, package.shadowed, package.reachable\n",
                first / "blocked.py": "",
                second / "blocked/child.py": "",
                first / "package/shadowed.py": "",
                second / "package/__init__.py": "",
                second / "package/reachable.py": "",
            }
            for path, content in fixtures.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
            graph = build_import_graph(source_roots=[first, second])
            self.assertEqual(
                [(edge.requested, edge.resolution) for edge in graph.edges],
                [
                    ("blocked.child", "unresolved"),
                    ("package.shadowed", "unresolved"),
                    ("package.reachable", "local"),
                ],
            )
