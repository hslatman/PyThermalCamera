import numpy as np
from numpy.typing import NDArray

# Packed YUV422 formats carry two bytes per pixel.
BYTES_PER_PIXEL: int = 2

def frameSizeBytes(width: int, totalRows: int) -> int:
    """
    Returns the exact number of bytes in one packed YUV422 frame.
    """
    return width * totalRows * BYTES_PER_PIXEL

def assembleFrameFromUyvy(buffer: bytes, width: int, totalRows: int) -> NDArray:
    """
    Converts a raw UYVY frame buffer into the YUYV-ordered array the rest of the program expects.

    macOS/AVFoundation delivers packed YUV422 as UYVY ([U, Y0, V, Y1]) while Windows and
    Linux deliver YUYV ([Y0, U, Y1, V]). The two hold the same four bytes with each pair
    swapped, so reversing the last axis converts UYVY to YUYV without losing any thermal data.
    """
    expectedSize = frameSizeBytes(width=width, totalRows=totalRows)
    if len(buffer) != expectedSize:
        raise ValueError(
            f"Expected a {expectedSize}-byte frame buffer for {width}x{totalRows}, got {len(buffer)} bytes."
        )

    frame = np.frombuffer(buffer, dtype=np.uint8).reshape(totalRows, width, BYTES_PER_PIXEL)

    # Reverse the byte pairs (UYVY -> YUYV) and copy, since frombuffer returns a read-only view.
    return np.ascontiguousarray(frame[:, :, ::-1])
