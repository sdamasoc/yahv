"""Build once first (native\\build.cmd) to include the thumbnail DLL tests.

Run with: .venv\\Scripts\\python -m unittest discover tests"""
import ctypes
import os
import shutil
import sys
import tempfile
import time
import unittest
import winreg
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from yahv import shell
from yahv.edits import Edits
from yahv.imaging import export_image, list_images
from yahv.window import MainWindow

app = QApplication.instance() or QApplication([])
RED, GREEN, BLUE, YELLOW = (220, 30, 30), (30, 180, 30), (30, 30, 220), (230, 220, 30)


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def make_photo(self, name="IMG_1.heic", size=(640, 400)):
        """Four colored quadrants: red, green / blue, yellow."""
        w, h = size
        image = Image.new("RGB", size, RED)
        image.paste(GREEN, (w // 2, 0, w, h // 2))
        image.paste(BLUE, (0, h // 2, w // 2, h))
        image.paste(YELLOW, (w // 2, h // 2, w, h))
        exif = Image.Exif()
        exif[0x010F] = "TestCam"
        image.save(self.dir / name, quality=95, exif=exif)
        return self.dir / name

    def assertColor(self, actual, expected):
        self.assertTrue(all(abs(a - b) < 25 for a, b in zip(actual, expected)), (actual, expected))


class EditTests(unittest.TestCase):
    def test_crop_matches_pixels_for_every_rotation(self):
        """Cropping what is displayed equals cropping the rotated pixels."""
        source = Image.new("RGB", (30, 20))
        source.putdata([(x * 8, y * 12, 0) for y in range(20) for x in range(30)])
        ops = {0: None, 1: Image.Transpose.ROTATE_270, 2: Image.Transpose.ROTATE_180,
               3: Image.Transpose.ROTATE_90}

        def render(edits):
            out = source.crop(edits.box(source.size))
            return out.transpose(ops[edits.turns]) if edits.turns else out

        for turns in range(4):
            first = Edits(turns=turns)
            shown = render(first)
            second = first.cropped((2, 3, 15, 14), source.size)
            self.assertEqual(render(second).tobytes(), shown.crop((2, 3, 15, 14)).tobytes())
            third = second.rotated(1).cropped((1, 2, 8, 9), source.size)
            expected = render(second).transpose(ops[1]).crop((1, 2, 8, 9))
            self.assertEqual(render(third).tobytes(), expected.tobytes())
            self.assertEqual(third.output_size(source.size), (7, 7))


class ImageTests(Base):
    def test_natural_order(self):
        for name in ("IMG_10.heic", "IMG_2.HEIC", "IMG_1.heif", "note.txt"):
            (self.dir / name).touch()
        self.assertEqual([p.name for p in list_images(self.dir)],
                         ["IMG_1.heif", "IMG_2.HEIC", "IMG_10.heic"])

    def test_export_rotated_crop(self):
        photo = self.make_photo()
        # Left half (red over blue), turned clockwise: blue is now on the left.
        edits = Edits((0, 0, 320, 400), 1)
        for name in ("out.jpg", "out.png"):
            export_image(photo, self.dir / name, edits)
            with Image.open(self.dir / name) as result:
                self.assertEqual(result.size, (400, 320))
                self.assertColor(result.getpixel((50, 160)), BLUE)
                self.assertColor(result.getpixel((350, 160)), RED)
                self.assertEqual(result.getexif()[0x010F], "TestCam")
                self.assertEqual(result.getexif()[0x0112], 1)

    def test_failed_export_keeps_existing_file(self):
        photo = self.make_photo()
        target = self.dir / "out.txt"
        target.write_text("keep")
        with self.assertRaises(ValueError):
            export_image(photo, target, Edits())
        self.assertEqual(target.read_text(), "keep")
        self.assertFalse(list(self.dir.glob(".yahv-*")))


class ShellTests(unittest.TestCase):
    ROOT = "Software\\YAHVTest\\"  # Scratch key: real associations are untouched.

    def test_register_and_unregister(self):
        self.addCleanup(shell._delete_tree, self.ROOT.rstrip("\\"))
        other = self.ROOT + r"Software\Classes\.heic\OpenWithProgids"
        shell._set(other, "Other.App", "")
        shell.register(self.ROOT, r"C:\My Apps\YAHV.exe")
        command = winreg.QueryValue(
            winreg.HKEY_CURRENT_USER, self.ROOT + shell.EXE_KEY + r"\shell\open\command")
        self.assertEqual(command, r'"C:\My Apps\YAHV.exe" "%1"')
        shell.unregister(self.ROOT)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, other) as key:
            self.assertEqual(winreg.QueryInfoKey(key)[1], 1)
            self.assertEqual(winreg.EnumValue(key, 0)[0], "Other.App")
        with self.assertRaises(FileNotFoundError):
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.ROOT + shell.EXE_KEY)


    def test_thumbnail_registration_restores_previous_provider(self):
        self.addCleanup(shell._delete_tree, self.ROOT.rstrip("\\"))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        source, base = Path(temp.name) / "source", Path(temp.name) / "base"
        source.mkdir()
        with self.assertRaises(FileNotFoundError):  # Incomplete program.
            shell.register_thumbnails(self.ROOT, source, base)
        for pattern in shell.THUMBNAIL_FILES:
            (source / pattern.replace("*", "-1")).write_text("x")
        (base / "thumbnails-0.1").mkdir(parents=True)  # Left by an older version.

        key = shell._thumbnail_key(self.ROOT, ".heic")
        shell._set(key, "", "{OTHER}")
        for _ in range(2):  # Registering twice must not lose the backup.
            shell.register_thumbnails(self.ROOT, source, base)
        self.assertTrue(shell.thumbnails_registered(self.ROOT, base))
        self.assertEqual(shell._get(key), shell.THUMBNAIL_CLSID)
        self.assertEqual([len(list(f.iterdir())) for f in base.iterdir()], [len(shell.THUMBNAIL_FILES)])

        shell.unregister_thumbnails(self.ROOT, base)
        self.assertEqual(shell._get(key), "{OTHER}")
        self.assertIsNone(shell._get(shell._thumbnail_key(self.ROOT, ".heif")))
        self.assertFalse(shell.thumbnails_registered(self.ROOT, base))
        self.assertFalse(base.exists())


DLL = Path(__file__).resolve().parent.parent / "build/native/YAHVThumbnails.dll"


@unittest.skipUnless(DLL.is_file(), "thumbnail DLL not built")
class ThumbnailTests(Base):
    """Calls the DLL through COM, without registering anything."""

    @classmethod
    def setUpClass(cls):
        import pillow_heif
        # Like the packaged program: the DLL sits next to the decoder libraries.
        cls.folder = Path(tempfile.mkdtemp())
        shutil.copy(DLL, cls.folder)
        for library in Path(pillow_heif.__file__).parent.parent.glob("lib*.dll"):
            shutil.copy(library, cls.folder)
        ctypes.oledll.ole32.CoInitialize(None)
        cls.dll = ctypes.WinDLL(str(cls.folder / DLL.name))

    @staticmethod
    def guid(text):
        value = (ctypes.c_byte * 16)()
        ctypes.oledll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), value)
        return value

    @staticmethod
    def call(this, index, *args):
        """Call a COM method by its position in the object's method table."""
        table = ctypes.cast(this, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        types = [a if isinstance(a, type) else type(a) for a in args]
        method = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[index])
        return method(this, *args)

    def thumbnail(self, path, size):
        """Returns (hresult, Pillow image)."""
        factory, init, provider, stream, bitmap = (ctypes.c_void_p() for _ in range(5))
        alpha, ref = ctypes.c_int(), lambda v: ctypes.cast(ctypes.byref(v), ctypes.c_void_p)
        pointer = lambda g: ctypes.cast(g, ctypes.c_void_p)
        self.assertEqual(self.dll.DllGetClassObject(
            self.guid(shell.THUMBNAIL_CLSID), self.guid("{00000001-0000-0000-C000-000000000046}"),
            ctypes.byref(factory)), 0)
        iid_init = self.guid("{b824b49d-22ac-4161-ac8a-9916e8fa3f7f}")
        iid_thumb = self.guid("{e357fccd-a995-4576-b01f-234630154e96}")
        self.assertEqual(self.call(factory, 3, ctypes.c_void_p(), pointer(iid_init), ref(init)), 0)
        self.assertEqual(self.call(init, 0, pointer(iid_thumb), ref(provider)), 0)
        ctypes.oledll.shlwapi.SHCreateStreamOnFileW(ctypes.c_wchar_p(str(path)), 0, ctypes.byref(stream))
        self.assertEqual(self.call(init, 3, stream, ctypes.c_ulong(0)), 0)
        result = self.call(provider, 3, ctypes.c_uint(size), ref(bitmap), ref(alpha))
        for item in (stream, provider, init, factory):
            self.call(item, 2)
        self.assertEqual(self.dll.DllCanUnloadNow(), 0)  # Nothing leaked.
        if result:
            return result, None

        class Bitmap(ctypes.Structure):
            _fields_ = [(n, ctypes.c_long) for n in ("type", "width", "height", "stride")] + [
                ("planes", ctypes.c_ushort), ("depth", ctypes.c_ushort), ("bits", ctypes.c_void_p)]
        info = Bitmap()
        ctypes.windll.gdi32.GetObjectW(bitmap, ctypes.sizeof(info), ctypes.byref(info))
        data = ctypes.string_at(info.bits, info.stride * info.height)
        ctypes.windll.gdi32.DeleteObject(bitmap)
        return 0, Image.frombytes("RGB", (info.width, info.height), data, "raw", "BGRX")

    def test_thumbnail(self):
        result, image = self.thumbnail(self.make_photo(size=(640, 400)), 256)
        self.assertEqual((result, image.size), (0, (256, 160)))
        for position, color in (((40, 40), RED), ((215, 40), GREEN), ((40, 120), BLUE),
                                ((215, 120), YELLOW)):
            self.assertColor(image.getpixel(position), color)

    def test_decoder_is_released(self):
        """The program folder must not stay locked between thumbnails."""
        photo = self.make_photo()
        decoder = next(self.folder.glob("libheif*.dll")).name
        for _ in range(60):
            self.assertEqual(self.thumbnail(photo, 256)[0], 0)
            loaded = [m for m in self.loaded_modules() if m.parent == self.folder]
            self.assertNotIn(decoder, [m.name for m in loaded])

    @staticmethod
    def loaded_modules():
        kernel, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        process, needed = ctypes.c_void_p(kernel.GetCurrentProcess()), ctypes.c_ulong()
        modules = (ctypes.c_void_p * 2048)()
        psapi.EnumProcessModules(process, modules, ctypes.sizeof(modules), ctypes.byref(needed))
        for module in modules[:needed.value // ctypes.sizeof(ctypes.c_void_p)]:
            name = ctypes.create_unicode_buffer(1024)
            if psapi.GetModuleFileNameExW(process, ctypes.c_void_p(module), name, 1024):
                yield Path(name.value)

    def test_small_photo_is_not_enlarged(self):
        self.assertEqual(self.thumbnail(self.make_photo(size=(64, 80)), 256)[1].size, (64, 80))

    def test_damaged_files_fail_cleanly(self):
        good = self.make_photo().read_bytes()
        for data in (b"", b"not a photo", good[:200], good[:len(good) // 2]):
            (self.dir / "bad.heic").write_bytes(data)
            self.assertNotEqual(self.thumbnail(self.dir / "bad.heic", 256)[0], 0)


class WindowTests(Base):
    def setUp(self):
        super().setUp()
        QSettings.setDefaultFormat(QSettings.IniFormat)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(self.dir / "settings"))
        app.setOrganizationName("Test")
        self.window = MainWindow()
        self.window.resize(1000, 700)
        self.window.show()
        self.addCleanup(self.window.close)
        # Qt only prints errors raised in slots: collect them to fail the test.
        self.errors = []
        previous, sys.excepthook = sys.excepthook, lambda *error: self.errors.append(error[1])
        self.addCleanup(setattr, sys, "excepthook", previous)

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def wait(self, condition):
        limit = time.time() + 20
        while not condition():
            self.assertLess(time.time(), limit, "timeout")
            app.processEvents()
            time.sleep(0.005)

    def pixel(self, fx, fy):
        """Color shown at a relative position inside the displayed photo."""
        view = self.window.view
        w, h = (side * view._scale() for side in view._output_size())
        grab = view.grab().toImage()
        ratio = grab.devicePixelRatio()
        color = grab.pixelColor(int((view._origin.x() + w * fx) * ratio),
                                int((view._origin.y() + h * fy) * ratio))
        return color.red(), color.green(), color.blue()

    def test_fast_navigation_loads_the_final_photo(self):
        for i in range(1, 9):
            self.make_photo(f"IMG_{i}.heic")
        win = self.window
        win.open_path(self.dir / "IMG_1.heic")
        for _ in range(20):  # Faster than photos can load.
            win.step(1)
        self.wait(lambda: win.image)
        self.assertEqual(win.current.name, "IMG_5.heic")

    def test_full_session(self):
        for i in (1, 2, 10):
            self.make_photo(f"IMG_{i}.heic")
        (self.dir / "IMG_3.heic").write_bytes(b"not a photo")
        win = self.window
        win.open_path(self.dir / "IMG_2.heic")
        self.wait(lambda: win.image)
        self.assertEqual(win.lbl_position.text(), "2 / 4")
        self.assertColor(self.pixel(.25, .25), RED)

        # Displayed colors follow each rotation.
        win.act_right.trigger()
        self.assertColor(self.pixel(.25, .25), BLUE)
        self.assertColor(self.pixel(.75, .25), RED)
        win.act_left.trigger()
        win.act_left.trigger()
        self.assertColor(self.pixel(.25, .25), GREEN)
        self.assertColor(self.pixel(.25, .75), RED)

        # Crop the default area, then undo everything.
        win.act_crop.trigger()
        self.assertFalse(win.act_next.isEnabled())
        win.view.crop_accepted.emit()
        self.assertEqual(win.lbl_size.text(), "320 × 512")
        self.assertColor(self.pixel(.1, .9), RED)
        win.act_reset.trigger()
        self.assertEqual(win.lbl_size.text(), "640 × 400")

        # Zoom.
        win.act_actual.trigger()
        self.assertEqual(win.lbl_zoom.text(), "100%")
        win.act_zoom_in.trigger()
        self.assertEqual(win.lbl_zoom.text(), "125%")

        # A broken file shows an error and does not block navigation.
        win.act_next.trigger()
        self.wait(lambda: win.current in win._errors)
        self.assertIn("Cannot open", win.view.message)
        win.act_next.trigger()
        self.wait(lambda: win.image)
        self.assertEqual(win.current.name, "IMG_10.heic")
        win.act_next.trigger()
        self.assertEqual(win.current.name, "IMG_1.heic")  # Wraps around.


if __name__ == "__main__":
    unittest.main()
