import cv2
import numpy as np
from numpy.typing import NDArray

QUARTER_TURNS_IN_A_FULL_TURN: int = 4
DEGREES_PER_QUARTER_TURN: int = 90

# Clockwise rotation, so that a quarter turn moves the picture the same way the
# camera moves when you rotate it clockwise in your hand.
_OPENCV_ROTATIONS = {
    1: cv2.ROTATE_90_CLOCKWISE,
    2: cv2.ROTATE_180,
    3: cv2.ROTATE_90_COUNTERCLOCKWISE,
}

def normalizeQuarterTurns(quarterTurns: int) -> int:
    """
    Wraps any number of quarter turns into the range 0-3.
    """
    return quarterTurns % QUARTER_TURNS_IN_A_FULL_TURN

def cycleQuarterTurns(quarterTurns: int) -> int:
    """
    Returns the next orientation in the cycle 0 -> 1 -> 2 -> 3 -> 0.
    """
    return normalizeQuarterTurns(quarterTurns + 1)

def degreesToQuarterTurns(degrees: int) -> int:
    """
    Converts a rotation in degrees into quarter turns.
    Raises ValueError for anything that is not a multiple of 90.
    """
    if degrees % DEGREES_PER_QUARTER_TURN != 0:
        raise ValueError(f"Rotation must be a multiple of {DEGREES_PER_QUARTER_TURN} degrees, got {degrees}.")

    return normalizeQuarterTurns(degrees // DEGREES_PER_QUARTER_TURN)

def rotatedDimensions(width: int, height: int, quarterTurns: int) -> tuple[int, int]:
    """
    Returns the (width, height) that an image of this size has after rotation.
    Quarter turns swap the two; half turns leave them alone.
    """
    if normalizeQuarterTurns(quarterTurns) % 2 == 1:
        return height, width

    return width, height

def rotateImage(img: NDArray, quarterTurns: int) -> NDArray:
    """
    Rotates a displayable image (BGR or single channel) clockwise by whole quarter turns.
    """
    turns = normalizeQuarterTurns(quarterTurns)
    if turns == 0:
        return img

    return cv2.rotate(img, _OPENCV_ROTATIONS[turns])

def rotateFrameData(data: NDArray, quarterTurns: int) -> NDArray:
    """
    Rotates raw frame data clockwise by whole quarter turns, leaving the trailing
    byte-pair axis untouched.

    Thermal data arrives as (rows, cols, 2), where the last axis holds the low and high
    bytes of a 16-bit reading. Rotating only the first two axes keeps every reading intact
    while moving it to the position it occupies on screen, which is what keeps the floating
    minimum and maximum markers aligned with the rotated picture.
    """
    turns = normalizeQuarterTurns(quarterTurns)
    if turns == 0:
        return data

    # np.rot90 turns counter-clockwise for positive k, so negate to match rotateImage.
    return np.ascontiguousarray(np.rot90(data, k=-turns, axes=(0, 1)))
