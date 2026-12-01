"""File-output regressions with synthetic images and an explicit Scribus mock.

Run with: python3 -m unittest discover -s . -p test_crop_images.py
Requires Pillow. Does not run Scribus or the script's main/venv setup.
"""
import hashlib
import importlib.util
from pathlib import Path
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch

from PIL import Image, ImageOps


class ScribusMock(ModuleType):
    UNIT_POINTS, UNIT_INCHES = 0, 2

    def __init__(self, directory, source):
        super().__init__('scribus')
        self.directory, self.unit = directory, self.UNIT_POINTS
        self.files = {'left/frame': str(source), 'right frame': str(source)}
        self.offsets = {'left/frame': 0, 'right frame': -60}
        self.attributes, self.loads = {}, []

    def getImageFile(self, item): return self.files[item]
    def getUnit(self): return self.unit
    def setUnit(self, value): self.unit = value
    def getSize(self, item):
        return (60 / 72, 60 / 72) if self.unit == self.UNIT_INCHES else (60, 60)
    def getProperty(self, item, name):
        return {'imageXOffset': self.offsets[item], 'imageYOffset': 0,
                'imageXScale': 1, 'imageYScale': 1}[name]
    def getDocName(self): return str(self.directory / 'synthetic.sla')
    def setObjectAttributes(self, value, item): self.attributes[item] = value
    def loadImage(self, filename, item):
        self.files[item] = filename
        self.loads.append(filename)
    def setScaleImageToFrame(self, *args): pass


class CropOutputTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        spec = importlib.util.spec_from_file_location(
            'crop_images_under_test', Path(__file__).with_name('crop_images.py'))
        self.script = importlib.util.module_from_spec(spec)
        with patch.dict('sys.modules', {'scribus': ModuleType('scribus')}):
            spec.loader.exec_module(self.script)

    def fixture(self, filename='shared.png'):
        source = self.directory / filename
        image = Image.new('RGB', (120, 60), 'red')
        image.paste('blue', (60, 0, 120, 60))
        image.save(source)
        self.source, self.original_bytes = source, source.read_bytes()
        self.scribus = ScribusMock(self.directory, source)
        self.script.scribus = self.scribus
        return source

    def crop(self, item):
        self.script.crop_image(item, Image, ImageOps)
        return Path(self.scribus.files[item])

    def assert_source_preserved(self):
        self.assertEqual(self.source.read_bytes(), self.original_bytes)

    def test_same_source_different_crops_do_not_change_first_file(self):
        self.fixture()
        first = self.crop('left/frame')
        first_bytes = first.read_bytes()
        second = self.crop('right frame')
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), first_bytes)
        for path, expected in [(first, (255, 0, 0)), (second, (0, 0, 255))]:
            with Image.open(path) as image:
                self.assertEqual(image.size, (60, 60))
                self.assertEqual(image.getpixel((30, 30)), expected)
        self.assert_source_preserved()
        self.assertEqual(self.scribus.unit, self.scribus.UNIT_POINTS)

    def test_preexisting_files_are_not_replaced(self):
        self.fixture()
        target = self.directory / self.script.IMAGES_FOLDER
        target.mkdir()
        frame_id = hashlib.sha256(b'left/frame').hexdigest()[:12]
        names = ['shared.png', f'shared-frame-{frame_id}.png',
                 f'shared-frame-{frame_id}-1.png']
        for name in names:
            (target / name).write_bytes(b'existing sentinel')
        output = self.crop('left/frame')
        self.assertEqual(output.name, f'shared-frame-{frame_id}-2.png')
        for name in names:
            self.assertEqual((target / name).read_bytes(), b'existing sentinel')
        self.assert_source_preserved()

    def test_long_unicode_basename_keeps_extension_and_valid_utf8(self):
        self.fixture('界' * 83 + '.png')  # 253 UTF-8 bytes; valid before suffixing.
        first, second = self.crop('left/frame'), self.crop('right frame')
        self.assertNotEqual(first, second)
        for path in [first, second]:
            self.assertLessEqual(len(path.name.encode('utf-8')), 255)
            self.assertEqual(path.suffix, '.png')
            self.assertNotIn('\ufffd', path.name)
            with Image.open(path) as image:
                self.assertEqual(image.size, (60, 60))
        self.assert_source_preserved()

    def test_failed_save_removes_only_new_partial_output(self):
        self.fixture()
        target = self.directory / self.script.IMAGES_FOLDER
        target.mkdir()
        frame_id = hashlib.sha256(b'left/frame').hexdigest()[:12]
        sentinel = target / f'shared-frame-{frame_id}.png'
        sentinel.write_bytes(b'existing sentinel')

        def fail_save(image, output, **kwargs):
            output.write(b'partial PNG')
            raise OSError('synthetic encoding failure')

        with patch.object(Image.Image, 'save', fail_save):
            with self.assertRaisesRegex(OSError, 'synthetic encoding failure'):
                self.crop('left/frame')
        self.assertEqual(list(target.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b'existing sentinel')
        self.assertEqual(self.scribus.loads, [])
        self.assert_source_preserved()


if __name__ == '__main__':
    unittest.main()
