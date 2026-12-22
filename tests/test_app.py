"""Build once first (native\\build.cmd) to include the thumbnail DLL tests.

Run with: .venv\\Scripts\\python -m unittest discover tests"""
import ctypes
import hashlib
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import winreg
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageCms
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from yahv import __version__, shell, updates
from yahv.edits import Edits
from yahv.formats import IMAGE_EXTENSIONS
from yahv.imaging import export_image, list_images, load_image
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
        for name in ("IMG_10.heic", "IMG_2.JPG", "IMG_1.png", "IMG_3.WebP", "note.txt", "IMG_1.mov"):
            (self.dir / name).touch()
        self.assertEqual([p.name for p in list_images(self.dir)],
                         ["IMG_1.png", "IMG_2.JPG", "IMG_3.WebP", "IMG_10.heic"])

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


def shown(path, fx, fy):
    """Color prepared for display at a relative position."""
    level = load_image(path).levels[0]
    color = level.pixelColor(int(level.width() * fx), int(level.height() * fy))
    return color.red(), color.green(), color.blue(), color.alpha()


class FormatTests(Base):
    def quadrants(self, size=(64, 40)):
        with Image.open(self.make_photo("base.heic", (640, 400))) as image:
            return image.convert("RGB").resize(size)

    def assertQuadrants(self, path):
        for fx, fy, color in ((.2, .2, RED), (.8, .2, GREEN), (.2, .8, BLUE), (.8, .8, YELLOW)):
            self.assertColor(shown(path, fx, fy), color)

    def test_every_extension_opens_and_exports(self):
        image = self.quadrants()
        for extension in IMAGE_EXTENSIONS:
            with self.subTest(extension):
                path = self.dir / f"photo{extension}"
                image.save(path, **({} if extension in (".gif", ".bmp") else {"quality": 95}))
                self.assertQuadrants(path)
                target = self.dir / "out.png"
                export_image(path, target, Edits((0, 0, 32, 40), 1))
                with Image.open(target) as result:
                    self.assertEqual(result.size, (40, 32))
                    self.assertColor(result.convert("RGB").getpixel((5, 16)), BLUE)

    def test_all_exif_orientations(self):
        """Photos must look the same whatever orientation the camera recorded."""
        T = Image.Transpose
        stored = {1: None, 2: T.FLIP_LEFT_RIGHT, 3: T.ROTATE_180, 4: T.FLIP_TOP_BOTTOM,
                  5: T.TRANSPOSE, 6: T.ROTATE_90, 7: T.TRANSVERSE, 8: T.ROTATE_270}
        image = self.quadrants()
        for orientation, operation in stored.items():
            with self.subTest(orientation):
                exif = Image.Exif()
                exif[0x0112] = orientation
                path = self.dir / f"o{orientation}.jpg"
                raw = image.transpose(operation) if operation is not None else image
                raw.save(path, exif=exif, quality=95, subsampling=0)
                self.assertEqual(load_image(path).size, (64, 40))
                self.assertQuadrants(path)
                export_image(path, self.dir / "out.jpg", Edits())
                self.assertQuadrants(self.dir / "out.jpg")  # Not turned twice.

    def test_transparency(self):
        rgba = self.quadrants().convert("RGBA")
        rgba.paste((0, 0, 0, 0), (0, 0, 32, 20))
        palette = rgba.quantize(16)
        for name, image in (("a.png", rgba), ("a.webp", rgba), ("a.gif", rgba), ("p.png", palette)):
            with self.subTest(name):
                image.save(self.dir / name)
                self.assertEqual(shown(self.dir / name, .2, .2)[3], 0)
                self.assertEqual(shown(self.dir / name, .8, .8)[3], 255)
                export_image(self.dir / name, self.dir / "out.jpg", Edits())
                self.assertColor(shown(self.dir / "out.jpg", .2, .2), (255, 255, 255))
                export_image(self.dir / name, self.dir / "out.png", Edits())
                self.assertEqual(shown(self.dir / "out.png", .2, .2)[3], 0)

    def test_unusual_pixel_types(self):
        gray = Image.new("L", (40, 40), 128)
        deep = Image.new("I;16", (40, 40), 128 * 257)
        real = Image.new("F", (40, 40), 0.0)
        real.paste(1.0, (20, 0, 40, 40))
        cases = {"l.png": (gray, 128), "la.png": (gray.convert("LA"), 128), "16.png": (deep, 128),
                 "16.tif": (deep, 128), "1.png": (Image.new("1", (40, 40), 1), 255),
                 "f.tif": (real, 0), "cmyk.jpg": (Image.new("CMYK", (40, 40), (0, 0, 0, 127)), 128)}
        for name, (image, level) in cases.items():
            with self.subTest(name):
                image.save(self.dir / name)
                self.assertColor(shown(self.dir / name, .2, .5), (level,) * 3)
                export_image(self.dir / name, self.dir / "out.jpg", Edits())
                self.assertColor(shown(self.dir / "out.jpg", .2, .5), (level,) * 3)
        self.assertColor(shown(self.dir / "f.tif", .8, .5), (255,) * 3)

    def test_unusable_color_profiles_are_ignored(self):
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes()
        for number, data in enumerate((b"broken", profile)):
            path = self.dir / f"{number}.jpg"
            self.quadrants().save(path, icc_profile=data, quality=95)
            self.assertQuadrants(path)

    def test_animation_shows_first_picture(self):
        first = self.quadrants()
        first.save(self.dir / "a.gif", save_all=True, append_images=[Image.new("RGB", first.size)] * 3)
        self.assertQuadrants(self.dir / "a.gif")

    def test_tiff_details_are_kept_without_storage_tags(self):
        exif = Image.Exif()
        exif[0x010F] = "TestCam"
        exif[0x8769] = {0x9003: "2026:01:02 03:04:05"}
        stored = Image.Exif()
        stored.load(exif.tobytes())  # The TIFF writer needs data read from a file.
        self.quadrants().save(self.dir / "a.tif", exif=stored)
        export_image(self.dir / "a.tif", self.dir / "out.jpg", Edits((0, 0, 10, 20)))
        with Image.open(self.dir / "out.jpg") as result:
            tags = result.getexif()
            self.assertEqual(tags[0x010F], "TestCam")
            self.assertEqual(tags.get_ifd(0x8769)[0x9003], "2026:01:02 03:04:05")
            self.assertEqual(tags.get_ifd(0x8769)[0xA002], 10)
            for storage in (0x0100, 0x0103, 0x0111, 0x0117):
                self.assertNotIn(storage, tags)

    def test_shooting_settings_and_gps_are_kept(self):
        exif = Image.Exif()
        exif[0x8769] = {0x9003: "2026:01:02 03:04:05", 0x829A: 0.01, 0x927C: b"maker note"}
        exif[0x8825] = {1: "N", 2: (50.0, 51.0, 1.5)}
        for name in ("a.heic", "a.jpg", "a.png", "a.webp"):
            for target in ("out.jpg", "out.png"):
                with self.subTest(name, target=target):
                    self.quadrants().save(self.dir / name, exif=exif)
                    export_image(self.dir / name, self.dir / target, Edits())
                    with Image.open(self.dir / target) as result:
                        tags = result.getexif()
                        settings, gps = tags.get_ifd(0x8769), tags.get_ifd(0x8825)
                    self.assertEqual(settings[0x9003], "2026:01:02 03:04:05")
                    self.assertAlmostEqual(float(settings[0x829A]), 0.01)
                    self.assertEqual(settings[0x927C], b"maker note")
                    self.assertEqual((gps[1], tuple(map(float, gps[2]))), ("N", (50.0, 51.0, 1.5)))

    def test_export_never_replaces_the_original(self):
        path = self.dir / "photo.jpg"
        self.quadrants().save(path)
        before = path.read_bytes()
        with self.assertRaises(ValueError):
            export_image(path, self.dir / "PHOTO.JPG", Edits(turns=1))
        self.assertEqual(path.read_bytes(), before)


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
        for extension in IMAGE_EXTENSIONS:
            self.assertIsNotNone(shell._get(
                self.ROOT + rf"Software\Classes\{extension}\OpenWithProgids", shell.PROG_ID))
        with mock.patch.object(sys, "executable", r"C:\My Apps\YAHV.exe"):
            self.assertTrue(shell.is_registered(self.ROOT))
            shell._delete_value(self.ROOT + r"Software\Classes\.jpg\OpenWithProgids", shell.PROG_ID)
            self.assertFalse(shell.is_registered(self.ROOT))  # As left by version 1.0.0.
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


    def test_refresh_after_update(self):
        """Options chosen in an older version are upgraded, others stay off."""
        self.addCleanup(shell._delete_tree, self.ROOT.rstrip("\\"))
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.object(sys, "executable", r"C:\My Apps\YAHV.exe"):
            source, base = Path(temp) / "source", Path(temp) / "base"
            source.mkdir()
            for pattern in shell.THUMBNAIL_FILES:
                (source / pattern.replace("*", "-1")).write_text("x")
            shell.refresh(self.ROOT, source, base)
            self.assertFalse(shell.is_registered(self.ROOT))
            self.assertFalse(shell.thumbnails_registered(self.ROOT, base))

            shell.register(self.ROOT, sys.executable)
            shell._delete_value(self.ROOT + r"Software\Classes\.jpg\OpenWithProgids", shell.PROG_ID)
            for version, upgraded in (("999.0.0", False), ("1.0.0", True)):
                with mock.patch.object(shell, "__version__", version):
                    shell.register_thumbnails(self.ROOT, source, base)
                shell.refresh(self.ROOT, source, base)
                self.assertEqual(shell.thumbnails_registered(self.ROOT, base), upgraded)
            self.assertTrue(shell.is_registered(self.ROOT))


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


def wait_for(condition):
    limit = time.time() + 20
    while not condition():
        if time.time() > limit:
            raise AssertionError("timeout")
        app.processEvents()
        time.sleep(0.005)


class UpdateTests(Base):
    CONTENT = b"new program" * 50_000

    def setUp(self):
        super().setUp()
        test = self
        self.files = {}  # Path -> (status, body), served by a local web server.

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                status, body = test.files.get(self.path, (404, b""))
                self.send_response(status)
                if status == 302:
                    self.send_header("Location", body.decode())
                    body = b""
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.site = f"http://127.0.0.1:{server.server_port}"
        for name, value in (("API_URL", self.site + "/latest"), ("DOWNLOAD_PREFIX", self.site + "/dl/")):
            patch = mock.patch.object(updates, name, value)
            patch.start()
            self.addCleanup(patch.stop)

        self.exe = self.dir / "YAHV.exe"
        self.exe.write_bytes(b"old program")
        self.updater, self.events = updates.Updater(), []
        for name in ("checked", "check_failed", "downloaded", "download_failed"):
            getattr(self.updater, name).connect(lambda value, name=name: self.events.append((name, value)))

    def release(self, version="99.0.0", **changes):
        asset = {"name": "YAHV.exe", "size": len(self.CONTENT),
                 "digest": "sha256:" + hashlib.sha256(self.CONTENT).hexdigest(),
                 "browser_download_url": self.site + "/dl/YAHV.exe"} | changes
        return json.dumps({"tag_name": f"v{version}", "draft": False, "prerelease": False,
                           "assets": [asset]}).encode()

    def result(self, action):
        self.events.clear()
        action()
        wait_for(lambda: self.events)
        self.assertFalse(self.updater.busy)
        return self.events[0]

    def test_version_comparison(self):
        for tag, newer in (("1.2.0", False), ("1.1.9", False), ("1.2.1", True), ("1.10.0", True), ("2.0.0", True)):
            self.assertEqual(bool(updates.newer_release(self.release(tag), "1.2.0")), newer, tag)
        self.assertEqual(updates.parse_version(__version__), updates.parse_version("v" + __version__))

    def test_unsafe_releases_are_refused(self):
        for changes in ({"digest": None}, {"digest": "md5:1"}, {"size": 10 ** 10}, {"size": 0},
                        {"browser_download_url": "https://example.com/YAHV.exe"}):
            with self.subTest(changes), self.assertRaises(ValueError):
                updates.newer_release(self.release(**changes), "1.0.0")
        self.assertIsNone(updates.newer_release(self.release(name="other.zip"), "1.0.0"))

    def test_failed_checks(self):
        self.assertEqual(self.result(self.updater.check)[0], "check_failed")  # 404
        for body in (b"", b"<html>", b"[]", b"{}", b'{"tag_name": "beta", "assets": []}'):
            self.files["/latest"] = 200, body
            self.assertEqual(self.result(self.updater.check)[0], "check_failed", body)

    def test_update_from_start_to_finish(self):
        self.files["/latest"] = 200, self.release()
        self.files["/dl/YAHV.exe"] = 302, (self.site + "/storage").encode()  # As GitHub does.
        self.files["/storage"] = 200, self.CONTENT
        name, update = self.result(self.updater.check)
        self.assertEqual((name, update.version), ("checked", "99.0.0"))
        name, path = self.result(lambda: self.updater.download(update, updates.download_path(self.exe)))
        self.assertEqual(name, "downloaded")

        updates.install(path, self.exe)
        self.assertEqual(self.exe.read_bytes(), self.CONTENT)
        self.assertEqual(len(list(self.dir.iterdir())), 2)  # New and old.
        updates.clean_up(self.exe)
        self.assertEqual(list(self.dir.iterdir()), [self.exe])

    def test_bad_downloads_leave_nothing(self):
        update = updates.newer_release(self.release(), "1.0.0")
        for status, body in ((200, self.CONTENT[:-1] + b"!"), (200, self.CONTENT[:1000]),
                             (200, self.CONTENT * 2), (500, b"error"), (404, b"")):
            with self.subTest(status=status, size=len(body)):
                self.files["/dl/YAHV.exe"] = status, body
                event = self.result(lambda: self.updater.download(update, updates.download_path(self.exe)))
                self.assertEqual(event[0], "download_failed")
                self.assertEqual(list(self.dir.iterdir()), [self.exe])
        missing = self.dir / "missing" / "YAHV.new"
        self.assertEqual(self.result(lambda: self.updater.download(update, missing))[0], "download_failed")

    def test_install_waits_for_a_busy_file(self):
        new = updates.download_path(self.exe)
        new.write_bytes(b"new")
        reader = open(self.exe, "rb")  # Like an antivirus: blocks renaming.
        timer = threading.Timer(0.5, reader.close)
        timer.start()
        updates.install(new, self.exe)
        timer.join()
        self.assertEqual(self.exe.read_bytes(), b"new")

    def test_failed_install_restores_the_program(self):
        with self.assertRaises(OSError):
            updates.install(self.dir / "absent", self.exe)
        self.assertEqual(self.exe.read_bytes(), b"old program")
        self.assertEqual(list(self.dir.iterdir()), [self.exe])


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

    def test_update_is_offered_and_can_be_skipped(self):
        update = updates.Update("99.0.0", "url", 1, "0" * 64)
        win = self.window
        with mock.patch.object(win, "_offer_update") as offer:
            win._on_update_checked(None)
            offer.assert_not_called()
            win._on_update_checked(update)
            offer.assert_called_once_with(update)
            win._settings.setValue("skipped_version", "99.0.0")
            win._on_update_checked(update)
            offer.assert_called_once()
            win._manual_check = True  # An explicit request ignores the skip.
            win._on_update_checked(update)
            self.assertEqual(offer.call_count, 2)

    def test_automatic_check_runs_once_a_day_unless_disabled(self):
        win = self.window
        with (mock.patch.object(win, "check_updates") as check, mock.patch("yahv.shell.refresh"),
              mock.patch("yahv.updates.clean_up")):
            win._after_start()
            self.assertEqual(check.call_count, 1)
            win._settings.setValue("last_update_check", int(time.time()) - 3600)
            win._after_start()
            self.assertEqual(check.call_count, 1)
            win._settings.setValue("last_update_check", int(time.time()) - 90000)
            win._after_start()
            self.assertEqual(check.call_count, 2)
            win.toggle_auto_update()
            win._after_start()
            self.assertEqual(check.call_count, 2)

    def test_browsing_mixed_formats(self):
        with Image.open(self.make_photo("a1.heic")) as image:
            for name in ("a2.jpg", "a3.png", "a4.webp", "a5.tif"):
                image.convert("RGB").save(self.dir / name)
        clear = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
        clear.save(self.dir / "a6.png")
        (self.dir / "a7.mov").touch()
        win, seen = self.window, []
        win.open_path(self.dir / "a3.png")
        for _ in range(6):
            self.wait(lambda: win.image)
            seen.append(win.current.name)
            if win.current.name == "a6.png":
                self.assertGreater(min(self.pixel(.5, .5)), 200)  # Light checkerboard.
            else:
                self.assertColor(self.pixel(.25, .25), RED)
            win.act_next.trigger()
        self.assertEqual(seen, ["a3.png", "a4.webp", "a5.tif", "a6.png", "a1.heic", "a2.jpg"])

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
