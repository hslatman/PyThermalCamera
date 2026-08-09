import os
import sys
import unittest
import cv2
import numpy as np

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.helpers.rotation import (
    cycleQuarterTurns,
    degreesToQuarterTurns,
    normalizeQuarterTurns,
    rotateFrameData,
    rotateImage,
    rotatedDimensions,
)

class QuarterTurnMathTests(unittest.TestCase):
    def test_normalizes_into_range(self):
        self.assertEqual(normalizeQuarterTurns(0), 0)
        self.assertEqual(normalizeQuarterTurns(4), 0)
        self.assertEqual(normalizeQuarterTurns(5), 1)
        self.assertEqual(normalizeQuarterTurns(-1), 3)

    def test_cycles_forward(self):
        self.assertEqual(cycleQuarterTurns(0), 1)
        self.assertEqual(cycleQuarterTurns(3), 0)

    def test_converts_degrees(self):
        self.assertEqual(degreesToQuarterTurns(0), 0)
        self.assertEqual(degreesToQuarterTurns(90), 1)
        self.assertEqual(degreesToQuarterTurns(180), 2)
        self.assertEqual(degreesToQuarterTurns(270), 3)

    def test_rejects_angles_that_are_not_right_angles(self):
        with self.assertRaises(ValueError):
            degreesToQuarterTurns(45)

class RotatedDimensionsTests(unittest.TestCase):
    def test_keeps_dimensions_for_half_turns(self):
        self.assertEqual(rotatedDimensions(256, 192, 0), (256, 192))
        self.assertEqual(rotatedDimensions(256, 192, 2), (256, 192))

    def test_swaps_dimensions_for_quarter_turns(self):
        self.assertEqual(rotatedDimensions(256, 192, 1), (192, 256))
        self.assertEqual(rotatedDimensions(256, 192, 3), (192, 256))

class RotateImageTests(unittest.TestCase):
    def test_no_rotation_returns_equal_image(self):
        img = np.arange(24, dtype=np.uint8).reshape(4, 6)

        np.testing.assert_array_equal(rotateImage(img, 0), img)

    def test_quarter_turn_swaps_shape(self):
        img = np.zeros((192, 256, 3), dtype=np.uint8)

        self.assertEqual(rotateImage(img, 1).shape, (256, 192, 3))
        self.assertEqual(rotateImage(img, 2).shape, (192, 256, 3))
        self.assertEqual(rotateImage(img, 3).shape, (256, 192, 3))

    def test_four_quarter_turns_returns_to_start(self):
        img = np.arange(24, dtype=np.uint8).reshape(4, 6)

        rotated = img
        for _ in range(4):
            rotated = rotateImage(rotated, 1)

        np.testing.assert_array_equal(rotated, img)

class RotateFrameDataTests(unittest.TestCase):
    def test_preserves_the_byte_pair_axis(self):
        # Thermal data is (rows, cols, 2) where the last axis is the two bytes of a
        # 16-bit reading. Rotation must never reorder that axis or temperatures break.
        data = np.zeros((192, 256, 2), dtype=np.uint8)
        data[10, 20, 0] = 7
        data[10, 20, 1] = 75

        rotated = rotateFrameData(data, 1)

        self.assertEqual(rotated.shape, (256, 192, 2))
        # The value must survive intact somewhere in the rotated array.
        matches = np.argwhere((rotated[..., 0] == 7) & (rotated[..., 1] == 75))
        self.assertEqual(len(matches), 1)

    def test_moves_a_marked_pixel_the_same_way_as_the_display(self):
        # This is the invariant that keeps min/max markers aligned with the picture:
        # rotating the thermal array and rotating the displayed image must agree,
        # because marker positions are computed on the array and drawn on the image.
        for turns in (0, 1, 2, 3):
            with self.subTest(turns=turns):
                marker = np.zeros((192, 256), dtype=np.uint8)
                marker[10, 20] = 255

                viaImage = rotateImage(marker, turns)
                viaData = rotateFrameData(marker[..., np.newaxis], turns)[..., 0]

                np.testing.assert_array_equal(viaData, viaImage)

    def test_no_rotation_returns_equal_data(self):
        data = np.arange(16, dtype=np.uint8).reshape(2, 4, 2)

        np.testing.assert_array_equal(rotateFrameData(data, 0), data)

if __name__ == "__main__":
    unittest.main()
