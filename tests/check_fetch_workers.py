"""Проверка worker-скриптов чтения страниц и картинок без сети: нормализация картинок и поиск картинок в HTML.

    python tests/check_fetch_workers.py
"""
import base64
import importlib.util
import io
import sys
import unittest
from pathlib import Path

WORKER = Path(__file__).resolve().parent.parent / "tools" / "sandbox" / "worker"
sys.path.insert(0, str(WORKER))


def load(name):
    spec = importlib.util.spec_from_file_location(name, WORKER / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from PIL import Image  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("нет Pillow")
        cls.worker = load("fetch_image")

    def make(self, mode, size, fmt, color):
        from PIL import Image
        image = Image.new(mode, size, color)
        buffer = io.BytesIO()
        image.save(buffer, fmt)
        return buffer.getvalue()

    def test_small_jpeg_is_kept_as_is(self):
        content = self.make("RGB", (640, 480), "JPEG", (200, 30, 30))
        display, mime, size, vision = self.worker.normalize(content)
        self.assertEqual((display, mime, size), (content, "image/jpeg", (640, 480)))
        self.assertTrue(vision.startswith(b"\xff\xd8"))

    def test_large_picture_is_scaled_and_vision_copy_is_small(self):
        content = self.make("RGB", (4000, 3000), "PNG", (10, 120, 200))
        display, mime, size, vision = self.worker.normalize(content)
        self.assertEqual(mime, "image/jpeg")
        self.assertLessEqual(max(size), 2048)
        from PIL import Image
        self.assertLessEqual(max(Image.open(io.BytesIO(vision)).size), 1280)
        self.assertLessEqual(len(vision), 1_500_000)

    def test_transparent_png_stays_png(self):
        content = self.make("RGBA", (300, 200), "PNG", (0, 0, 0, 0))
        display, mime, size, vision = self.worker.normalize(content)
        self.assertEqual(mime, "image/png")
        from PIL import Image
        self.assertEqual(Image.open(io.BytesIO(display)).mode, "RGBA")
        self.assertTrue(vision.startswith(b"\xff\xd8"))  # для модели — JPEG на белом фоне

    def test_gif_becomes_jpeg(self):
        content = self.make("P", (100, 100), "GIF", 3)
        display, mime, size, vision = self.worker.normalize(content)
        self.assertEqual(mime, "image/jpeg")

    def test_not_an_image_is_rejected(self):
        with self.assertRaises(Exception):
            self.worker.normalize(b"<html>not an image</html>")

    def test_file_names_are_unique_per_url(self):
        first = self.worker.file_name("https://a.example/img/photo.jpg?x=1", "image/jpeg")
        second = self.worker.file_name("https://b.example/img/photo.jpg", "image/jpeg")
        self.assertNotEqual(first, second)
        self.assertTrue(first.startswith("photo-") and first.endswith(".jpg"))
        self.assertTrue(self.worker.file_name("https://a.example/", "image/png").endswith(".png"))


class PageImagesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import bs4  # noqa: F401
            import lxml  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("нет beautifulsoup4/lxml (в образе песочницы они есть)")
        cls.worker = load("fetch_url")

    def test_images_are_found_resolved_and_filtered(self):
        html = b"""<html><head><title>T</title>
        <meta property="og:image" content="/img/cover.jpg"></head><body><article>
        <p>Text about something long enough to be an article body.</p>
        <img src="photo1.jpg" alt="First" width="640" height="480">
        <img src="https://cdn.example/photo2.png" alt="Second">
        <img src="data:image/gif;base64,AAAA" alt="inline">
        <img src="icon.svg" alt="svg"><img src="pixel.gif" width="1" height="1">
        <img data-src="/lazy/photo3.webp" alt="Lazy"><img src="photo1.jpg" alt="dup">
        </article></body></html>"""
        title, text, images = self.worker.html_to_text(html, "https://site.example/news/page.html")
        urls = [i["url"] for i in images]
        self.assertEqual(urls, ["https://site.example/img/cover.jpg", "https://site.example/news/photo1.jpg",
                                "https://cdn.example/photo2.png", "https://site.example/lazy/photo3.webp"])
        self.assertEqual(images[1]["alt"], "First")


if __name__ == "__main__":
    unittest.main(verbosity=2)
