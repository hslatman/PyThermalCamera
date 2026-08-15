import os
import sys
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.helpers.env_checks import isLinuxPlatform, isMacPlatform, isWindowsPlatform
from src.models.envinfo import EnvInfo

class PlatformDetectionTests(unittest.TestCase):
    def test_detects_macos(self):
        self.assertTrue(isMacPlatform("darwin"))
        self.assertFalse(isWindowsPlatform("darwin"))
        self.assertFalse(isLinuxPlatform("darwin"))

    def test_detects_windows(self):
        self.assertTrue(isWindowsPlatform("win32"))
        self.assertFalse(isMacPlatform("win32"))
        self.assertFalse(isLinuxPlatform("win32"))

    def test_detects_linux(self):
        self.assertTrue(isLinuxPlatform("linux"))
        self.assertFalse(isMacPlatform("linux"))
        self.assertFalse(isWindowsPlatform("linux"))

    def test_env_info_exposes_exactly_one_platform(self):
        env = EnvInfo()
        flags = [env.isMac, env.isWindows, env.isLinux]
        self.assertEqual(sum(1 for flag in flags if flag), 1)

if __name__ == "__main__":
    unittest.main()
