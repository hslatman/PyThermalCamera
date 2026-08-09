import os
import sys
import logging
import unittest
import numpy as np

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.capture.framelayout import splitFrameData
from src.capture.opencvsource import OpenCvFrameSource
from src.models.deviceinfo import DeviceInfo
from src.models.envinfo import EnvInfo

TS001_JSON_PATH = os.path.join(PROJECT_ROOT, "devices", "TS001.json")

def createSilentLogger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.handlers = [logging.NullHandler()]
    logger.propagate = False
    return logger

class FakeCapture:
    """A stand-in for cv2.VideoCapture."""

    def __init__(self, frames, opened=True):
        self._frames = list(frames)
        self._opened = opened
        self.released = False

    def isOpened(self):
        return self._opened

    def set(self, prop, value):
        return True

    def get(self, prop):
        return 0

    def read(self):
        if not self._frames:
            return False, None
        return True, self._frames.pop(0)

    def release(self):
        self.released = True
        self._opened = False

class SplitFrameDataTests(unittest.TestCase):
    def setUp(self):
        self.deviceInfo = DeviceInfo.createFromJson(TS001_JSON_PATH)
        self.logger = createSilentLogger("SplitFrameDataTests")

    def test_splits_a_well_formed_frame(self):
        frame = np.zeros((384, 256, 2), dtype=np.uint8)

        imdata, thdata = splitFrameData(frame, self.deviceInfo, self.logger)

        self.assertEqual(imdata.shape, (192, 256, 2))
        self.assertEqual(thdata.shape, (192, 256, 2))

    def test_rejects_a_converted_bgr_frame(self):
        frame = np.zeros((384, 256, 3), dtype=np.uint8)

        imdata, thdata = splitFrameData(frame, self.deviceInfo, self.logger)

        self.assertIsNone(imdata)
        self.assertIsNone(thdata)

    def test_rejects_an_empty_frame(self):
        imdata, thdata = splitFrameData(None, self.deviceInfo, self.logger)

        self.assertIsNone(imdata)
        self.assertIsNone(thdata)

class OpenCvFrameSourceTests(unittest.TestCase):
    def setUp(self):
        self.deviceInfo = DeviceInfo.createFromJson(TS001_JSON_PATH)
        self.logger = createSilentLogger("OpenCvFrameSourceTests")

    def test_read_returns_the_frame_when_capture_succeeds(self):
        frame = np.zeros((384, 256, 2), dtype=np.uint8)
        # Two frames: open() consumes one while priming, read() returns the other.
        capture = FakeCapture([frame, frame])
        source = OpenCvFrameSource(
            deviceInfo=self.deviceInfo,
            deviceIndex=0,
            environment=EnvInfo(),
            logger=self.logger,
            captureFactory=lambda index, backend: capture)

        source.open()
        result = source.read()

        self.assertIsNotNone(result)
        self.assertEqual(result.shape, (384, 256, 2))

    def test_read_returns_none_when_capture_fails(self):
        # Only one frame, consumed by open()'s priming loop, so read() finds nothing.
        capture = FakeCapture([np.zeros((384, 256, 2), dtype=np.uint8)])
        source = OpenCvFrameSource(
            deviceInfo=self.deviceInfo,
            deviceIndex=0,
            environment=EnvInfo(),
            logger=self.logger,
            captureFactory=lambda index, backend: capture)

        source.open()

        self.assertIsNone(source.read())

    def test_release_releases_the_capture(self):
        capture = FakeCapture([np.zeros((384, 256, 2), dtype=np.uint8)])
        source = OpenCvFrameSource(
            deviceInfo=self.deviceInfo,
            deviceIndex=0,
            environment=EnvInfo(),
            logger=self.logger,
            captureFactory=lambda index, backend: capture)

        source.open()
        source.release()

        self.assertTrue(capture.released)
        self.assertFalse(source.isOpen)

    def test_open_raises_when_no_backend_yields_raw_frames(self):
        bgrFrame = np.zeros((384, 256, 3), dtype=np.uint8)
        source = OpenCvFrameSource(
            deviceInfo=self.deviceInfo,
            deviceIndex=0,
            environment=EnvInfo(),
            logger=self.logger,
            captureFactory=lambda index, backend: FakeCapture([bgrFrame] * 10))

        with self.assertRaises(RuntimeError):
            source.open()

if __name__ == "__main__":
    unittest.main()
