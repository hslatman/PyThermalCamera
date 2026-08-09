import os
import sys
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.capture.errors import FfmpegNotFoundError
from src.capture.ffmpegbinary import resolveFfmpegPath

class ResolveFfmpegPathTests(unittest.TestCase):
    def test_override_wins_when_it_exists(self):
        # sys.executable is guaranteed to exist and be executable.
        resolved = resolveFfmpegPath(
            override=sys.executable,
            whichFn=lambda name: "/usr/bin/ffmpeg",
            imageioResolver=lambda: "/bundled/ffmpeg")

        self.assertEqual(resolved, sys.executable)

    def test_override_that_does_not_exist_raises(self):
        with self.assertRaises(FfmpegNotFoundError):
            resolveFfmpegPath(
                override="/nonexistent/path/to/ffmpeg",
                whichFn=lambda name: "/usr/bin/ffmpeg",
                imageioResolver=lambda: "/bundled/ffmpeg")

    def test_prefers_imageio_ffmpeg_over_path(self):
        resolved = resolveFfmpegPath(
            override=None,
            whichFn=lambda name: "/usr/bin/ffmpeg",
            imageioResolver=lambda: "/bundled/ffmpeg")

        self.assertEqual(resolved, "/bundled/ffmpeg")

    def test_falls_back_to_path_when_imageio_is_unavailable(self):
        def failingResolver():
            raise ImportError("no imageio_ffmpeg")

        resolved = resolveFfmpegPath(
            override=None,
            whichFn=lambda name: "/usr/bin/ffmpeg",
            imageioResolver=failingResolver)

        self.assertEqual(resolved, "/usr/bin/ffmpeg")

    def test_raises_when_nothing_resolves(self):
        def failingResolver():
            raise ImportError("no imageio_ffmpeg")

        with self.assertRaises(FfmpegNotFoundError) as context:
            resolveFfmpegPath(
                override=None,
                whichFn=lambda name: None,
                imageioResolver=failingResolver)

        self.assertIn("imageio-ffmpeg", str(context.exception))

if __name__ == "__main__":
    unittest.main()
