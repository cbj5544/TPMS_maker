"""Final STL rejection must participate in generation retries."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import trimesh

from mesh_validation import (
    MeshValidationError, export_validated_stl, generate_validated_mesh, inspect_mesh,
)


class ValidationRetryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "result.stl"
        self.output = io.StringIO()
        self.redirect = contextlib.redirect_stdout(self.output)
        self.redirect.__enter__()
        self.addCleanup(self.redirect.__exit__, None, None, None)

    def candidate(self, crossing=False):
        mesh = trimesh.creation.box()
        if crossing:
            other = trimesh.creation.box()
            other.apply_translation([.25, .25, .25])
            mesh = trimesh.util.concatenate([mesh, other])
        return mesh, inspect_mesh(mesh, check_self_intersection=False)

    def test_actual_crossing_retries_and_publishes_only_valid_candidate(self):
        self.path.write_bytes(b"previous STL")
        def build(index):
            # Even after rejecting candidate 1, the original output survives.
            self.assertEqual(self.path.read_bytes(), b"previous STL")
            return self.candidate(crossing=index == 0)
        build = Mock(side_effect=build)
        mesh, status = generate_validated_mesh(
            build, [(0,), (1,), (2,)], trimesh.creation.box().bounds, self.path)
        self.assertEqual(build.call_count, 2)
        self.assertTrue(status.valid)
        self.assertFalse(status.self_intersection)
        self.assertEqual(len(trimesh.load_mesh(self.path).faces), len(mesh.faces))
        self.assertIn("[Attempt rejected]", self.output.getvalue())
        self.assertEqual(list(self.path.parent.glob(".*.tmp.stl")), [])

    def test_all_crossings_fail_without_replacing_existing_file(self):
        self.path.write_bytes(b"previous STL")
        build = Mock(side_effect=lambda *_: self.candidate(crossing=True))
        with self.assertRaisesRegex(MeshValidationError, "self-intersecting"):
            generate_validated_mesh(build, [(0,), (1,), (2,)],
                                    trimesh.creation.box().bounds, self.path)
        self.assertEqual(build.call_count, 3)
        self.assertEqual(self.path.read_bytes(), b"previous STL")
        self.assertNotIn("[Final validation] valid", self.output.getvalue())
        self.assertEqual(list(self.path.parent.glob(".*.tmp.stl")), [])

    def test_unsaved_mesh_also_retries_exact_failure(self):
        build = Mock(side_effect=lambda index: self.candidate(crossing=index == 0))
        _, status = generate_validated_mesh(build, [(0,), (1,)], trimesh.creation.box().bounds)
        self.assertEqual(build.call_count, 2)
        self.assertTrue(status.valid)
        self.assertFalse(status.self_intersection)
        self.assertFalse(self.path.exists())

    def test_io_failure_does_not_retry_generation(self):
        build = Mock(side_effect=lambda *_: self.candidate())
        with patch("mesh_validation.export_validated_stl", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                generate_validated_mesh(build, [(0,), (1,)], trimesh.creation.box().bounds, self.path)
        self.assertEqual(build.call_count, 1)

    def test_both_engines_retry_and_preserve_periodic_stl(self):
        import sheet
        import solid
        from studio.model import Design
        from domain_geometry import inspect_periodic_boundaries
        for kind, engine in (("sheet", sheet), ("strut", solid)):
            with self.subTest(kind=kind):
                calls = []
                def reject_first(mesh, *args, **kwargs):
                    calls.append(mesh)
                    if len(calls) == 1:
                        raise MeshValidationError("injected final rejection")
                    return export_validated_stl(mesh, *args, **kwargs)
                design = Design(kind=kind, cell=2.5, nx=1, ny=1, nz=1,
                                res=32, rd=.3, match_periodic_boundaries=True)
                statuses = []
                with patch("mesh_validation.export_validated_stl", side_effect=reject_first):
                    engine.main(design.engine_args(self.path), result_callback=lambda **kw: None,
                                validation_callback=statuses.append)
                self.assertGreaterEqual(len(calls), 2)
                self.assertEqual(len(statuses), 1)
                self.assertTrue(statuses[0].valid)
                self.assertFalse(statuses[0].self_intersection)
                mesh = trimesh.load_mesh(self.path)
                periodic = inspect_periodic_boundaries(mesh, mesh.bounds, (0, 1, 2))
                self.assertTrue(all(item["matched"] for item in periodic.values()), periodic)

    def test_periodic_rejection_is_never_bypassed_even_non_strict(self):
        build = Mock(side_effect=lambda *_: self.candidate())
        # Force a reported serialized boundary mismatch on every attempt.
        def with_axes(*parameters):
            mesh, status = build(*parameters)
            mesh.metadata["periodic_axes"] = [0]
            return mesh, status
        with patch("domain_geometry.inspect_periodic_boundaries",
                   return_value={"X": {"matched": False}}):
            with self.assertRaisesRegex(MeshValidationError, "periodic boundaries"):
                generate_validated_mesh(with_axes, [(0,), (1,)],
                                        trimesh.creation.box().bounds, self.path, strict=False)
        self.assertEqual(build.call_count, 2)
        self.assertFalse(self.path.exists())
