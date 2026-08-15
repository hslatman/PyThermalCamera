import os
import sys
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.capture.errors import CameraAccessDeniedError, CaptureError, CaptureStartupError, FfmpegNotFoundError
from src.capture.framesource import FrameSource

class FrameSourceContractTests(unittest.TestCase):
    def test_cannot_instantiate_abstract_source(self):
        with self.assertRaises(TypeError):
            FrameSource()

    def test_concrete_subclass_satisfies_the_interface(self):
        class StubSource(FrameSource):
            @property
            def backendName(self) -> str:
                return "stub"

            @property
            def isOpen(self) -> bool:
                return True

            def open(self) -> None:
                pass

            def read(self):
                return None

            def release(self) -> None:
                pass

        source = StubSource()
        self.assertEqual(source.backendName, "stub")
        self.assertTrue(source.isOpen)
        self.assertIsNone(source.read())

class CaptureErrorTests(unittest.TestCase):
    def test_all_capture_errors_share_a_base(self):
        self.assertTrue(issubclass(FfmpegNotFoundError, CaptureError))
        self.assertTrue(issubclass(CameraAccessDeniedError, CaptureError))
        self.assertTrue(issubclass(CaptureStartupError, CaptureError))
        self.assertTrue(issubclass(CaptureError, RuntimeError))

if __name__ == "__main__":
    unittest.main()
