import os
import sys
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.capture.devicelist import CameraDevice, parseAvfoundationDevices

# Real output captured from ffmpeg -f avfoundation -list_devices true -i "" on macOS 26.3.
SAMPLE_OUTPUT = """[AVFoundation indev @ 0x76a804140] AVFoundation video devices:
[AVFoundation indev @ 0x76a804140] [0] FaceTime HD Camera
[AVFoundation indev @ 0x76a804140] [1] USB Camera
[AVFoundation indev @ 0x76a804140] [2] Herman’s iPhone Camera
[AVFoundation indev @ 0x76a804140] [3] Herman’s iPhone Desk View Camera
[AVFoundation indev @ 0x76a804140] [4] Capture screen 0
[AVFoundation indev @ 0x76a804140] AVFoundation audio devices:
[AVFoundation indev @ 0x76a804140] [0] Microsoft Teams Audio
[AVFoundation indev @ 0x76a804140] [1] Herman’s iPhone Microphone
[AVFoundation indev @ 0x76a804140] [2] MacBook Pro Microphone
[in#0 @ 0x76a804000] Error opening input: Input/output error
"""

class ParseAvfoundationDevicesTests(unittest.TestCase):
    def test_parses_only_video_devices(self):
        devices = parseAvfoundationDevices(SAMPLE_OUTPUT)

        self.assertEqual(len(devices), 5)
        self.assertEqual(devices[0], CameraDevice(index=0, name="FaceTime HD Camera"))
        self.assertEqual(devices[1], CameraDevice(index=1, name="USB Camera"))

    def test_stops_before_audio_devices(self):
        devices = parseAvfoundationDevices(SAMPLE_OUTPUT)

        names = [device.name for device in devices]
        self.assertNotIn("MacBook Pro Microphone", names)
        self.assertNotIn("Microsoft Teams Audio", names)

    def test_keeps_non_ascii_names_intact(self):
        devices = parseAvfoundationDevices(SAMPLE_OUTPUT)

        self.assertEqual(devices[2].name, "Herman’s iPhone Camera")

    def test_returns_empty_list_when_no_video_header(self):
        self.assertEqual(parseAvfoundationDevices("some unrelated output"), [])

    def test_returns_empty_list_for_empty_input(self):
        self.assertEqual(parseAvfoundationDevices(""), [])

if __name__ == "__main__":
    unittest.main()
