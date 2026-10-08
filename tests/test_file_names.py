import tempfile
from pathlib import Path
import unittest

from studio.file_names import NameAllocator, render_name


class FileNameTests(unittest.TestCase):
    def test_tokens_and_display_units(self):
        self.assertEqual(render_name('[cell size (mm)]([target density (%)])', {'cell': 2.5, 'rd': .2}), '2.5(20)')
        self.assertEqual(render_name('[cell]_[Target Density].stl', {'cell': 5., 'rd': .3}), '5_30')
        self.assertEqual(render_name('[Structure]', {'kind': 'strut'}), 'Strut')
        self.assertEqual(render_name('[Structure]', {'type': 'both'}, 'sheet'), 'Sheet')

    def test_reject_unsafe_or_incomplete_names(self):
        for name in ('', '../test', 'test/name', 'test\\name', 'CON', 'aux.stl', 'test?', '[unknown]', '[cell', 'x' * 252):
            with self.subTest(name=name), self.assertRaises(ValueError):
                render_name(name, {})

    def test_sequence_and_collision_preserve_existing_files(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            existing = folder / 'TPMS2.STL'
            existing.write_bytes(b'keep')
            allocator = NameAllocator(folder)
            self.assertEqual(allocator.allocate({}).name, 'tpms3.stl')
            self.assertEqual(allocator.allocate({}).name, 'tpms4.stl')
            args = {'cell': 2.5, 'rd': .2}
            template = '[cell]([rd])'
            self.assertEqual(allocator.allocate(args, False, template).name, '2.5(20).stl')
            self.assertEqual(allocator.allocate(args, False, template).name, '2.5(20)_2.stl')
            self.assertEqual(existing.read_bytes(), b'keep')


if __name__ == '__main__':
    unittest.main()
