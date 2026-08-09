import os
import sys
import unittest
import numpy as np

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.capture.frameassembly import assembleFrameFromUyvy, frameSizeBytes

class FrameSizeTests(unittest.TestCase):
    def test_frame_size_for_ts001_geometry(self):
        self.assertEqual(frameSizeBytes(width=256, totalRows=384), 196608)

class UyvyAssemblyTests(unittest.TestCase):
    def test_reshapes_buffer_to_expected_layout(self):
        buffer = bytes(frameSizeBytes(width=256, totalRows=384))

        frame = assembleFrameFromUyvy(buffer, width=256, totalRows=384)

        self.assertEqual(frame.shape, (384, 256, 2))
        self.assertEqual(frame.dtype, np.uint8)

    def test_swaps_byte_pairs_from_uyvy_to_yuyv(self):
        # One 2x1 frame: pixel 0 is (0xAA, 0xBB), pixel 1 is (0xCC, 0xDD) in UYVY order.
        buffer = bytes([0xAA, 0xBB, 0xCC, 0xDD])

        frame = assembleFrameFromUyvy(buffer, width=2, totalRows=1)

        np.testing.assert_array_equal(frame[0, 0], [0xBB, 0xAA])
        np.testing.assert_array_equal(frame[0, 1], [0xDD, 0xCC])

    def test_decodes_to_expected_celsius(self):
        # Build a 2-row frame whose thermal row decodes to a known temperature.
        # Target raw value 19200 -> (19200 / 64) - 273.15 = 26.85 C.
        # raw = byte0 + (byte1 << 8) after normalization, so byte0 = 0, byte1 = 75.
        # In UYVY the pair is stored swapped, so the buffer holds (75, 0).
        buffer = bytes([0, 0, 75, 0])

        frame = assembleFrameFromUyvy(buffer, width=1, totalRows=2)
        thermalRow = frame[1:, :, :]
        raw = int(thermalRow[0, 0, 0]) + (int(thermalRow[0, 0, 1]) << 8)

        self.assertEqual(raw, 19200)
        self.assertAlmostEqual((raw / 64.0) - 273.15, 26.85, places=2)

    def test_returns_a_writable_contiguous_array(self):
        buffer = bytes(frameSizeBytes(width=4, totalRows=2))

        frame = assembleFrameFromUyvy(buffer, width=4, totalRows=2)
        frame[0, 0, 0] = 5

        self.assertTrue(frame.flags["C_CONTIGUOUS"])
        self.assertEqual(frame[0, 0, 0], 5)

    def test_rejects_a_buffer_of_the_wrong_size(self):
        with self.assertRaises(ValueError):
            assembleFrameFromUyvy(bytes(10), width=256, totalRows=384)

if __name__ == "__main__":
    unittest.main()
