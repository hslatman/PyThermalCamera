import os
import sys
import logging
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.capture.factory import createFrameSource
from src.capture.ffmpegsource import FfmpegFrameSource
from src.capture.opencvsource import OpenCvFrameSource
from src.models.deviceinfo import DeviceInfo
from src.models.envinfo import EnvInfo

TS001_JSON_PATH = os.path.join(PROJECT_ROOT, "devices", "TS001.json")

def createSilentLogger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.handlers = [logging.NullHandler()]
    logger.propagate = False
    return logger

class CreateFrameSourceTests(unittest.TestCase):
    def setUp(self):
        self.deviceInfo = DeviceInfo.createFromJson(TS001_JSON_PATH)
        self.logger = createSilentLogger("CreateFrameSourceTests")

    def build(self, env: EnvInfo):
        return createFrameSource(
            deviceInfo=self.deviceInfo,
            deviceIndex=1,
            environment=env,
            logger=self.logger,
            ffmpegPath=sys.executable)

    def test_macos_gets_the_ffmpeg_source(self):
        env = EnvInfo(isPi=False, isMac=True, isWindows=False, isLinux=False)

        self.assertIsInstance(self.build(env), FfmpegFrameSource)

    def test_windows_gets_the_opencv_source(self):
        env = EnvInfo(isPi=False, isMac=False, isWindows=True, isLinux=False)

        self.assertIsInstance(self.build(env), OpenCvFrameSource)

    def test_linux_gets_the_opencv_source(self):
        env = EnvInfo(isPi=False, isMac=False, isWindows=False, isLinux=True)

        self.assertIsInstance(self.build(env), OpenCvFrameSource)

    def test_raspberry_pi_gets_the_opencv_source(self):
        env = EnvInfo(isPi=True, isMac=False, isWindows=False, isLinux=True)

        self.assertIsInstance(self.build(env), OpenCvFrameSource)

if __name__ == "__main__":
    unittest.main()
