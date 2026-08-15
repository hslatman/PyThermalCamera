import os
import sys
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.parsers.cli_parser import createParser

class CliParserTests(unittest.TestCase):
    def setUp(self):
        self.parser = createParser()

    def test_cameras_subcommand_is_available(self):
        args = self.parser.parse_args(["cameras"])

        self.assertEqual(args.subcommand, "cameras")

    def test_ffmpeg_path_defaults_to_none(self):
        args = self.parser.parse_args(["device", "devices/TS001.json"])

        self.assertIsNone(args.ffmpeg_path)

    def test_ffmpeg_path_can_be_set_on_the_device_subcommand(self):
        args = self.parser.parse_args(
            ["device", "devices/TS001.json", "--ffmpeg-path", "/usr/local/bin/ffmpeg"])

        self.assertEqual(args.ffmpeg_path, "/usr/local/bin/ffmpeg")

    def test_rotate_defaults_to_zero(self):
        args = self.parser.parse_args(["device", "devices/TS001.json"])

        self.assertEqual(args.rotate, 0)

    def test_rotate_accepts_right_angles(self):
        for degrees in (0, 90, 180, 270):
            with self.subTest(degrees=degrees):
                args = self.parser.parse_args(
                    ["device", "devices/TS001.json", "--rotate", str(degrees)])

                self.assertEqual(args.rotate, degrees)

    def test_rotate_rejects_other_angles(self):
        with self.assertRaises(SystemExit):
            self.parser.parse_args(["device", "devices/TS001.json", "--rotate", "45"])

    def test_device_index_is_parsed(self):
        args = self.parser.parse_args(["device", "devices/TS001.json", "-i", "1"])

        self.assertEqual(args.device_index, 1)

if __name__ == "__main__":
    unittest.main()
