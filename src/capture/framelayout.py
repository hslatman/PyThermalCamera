import logging

import numpy as np
from numpy.typing import NDArray

from src.models.deviceinfo import DeviceInfo

def splitFrameData(
        frame: NDArray | None,
        deviceInfo: DeviceInfo,
        logger: logging.Logger,
        logWarnings: bool = True,
        warningState: dict | None = None) -> tuple[NDArray | None, NDArray | None]:
    """
    Splits a frame into visible-image and thermal-data halves, handling backend-specific layouts.

    warningState is an optional dict used to log each layout warning only once across calls;
    pass the same dict every time for a given capture session.
    """
    if warningState is None:
        warningState = {}

    def warnOnce(message: str) -> None:
        if logWarnings and not warningState.get("didLogFrameLayoutWarning"):
            logger.warning(message)
            warningState["didLogFrameLayoutWarning"] = True

    logger.debug(f"Splitting frame data with shape {getattr(frame, 'shape', None)}")
    if frame is None or frame.size == 0:
        logger.warning("Received empty frame. Cannot split frame data.")
        return None, None

    parsedFrame = frame

    # If OpenCV has already converted to BGR/RGB (3 channels) we can no longer recover thermal bytes.
    # Fail fast with a clear warning rather than producing nonsense temperatures.
    if parsedFrame.ndim == 3 and parsedFrame.shape[2] != 2:
        warnOnce(
            "OpenCV returned a converted frame (not raw YUY2). "
            f"shape={parsedFrame.shape}, dtype={parsedFrame.dtype}. "
            "Thermal bytes are not available; try a different backend (DSHOW vs MSMF) or disable RGB conversion.")
        return None, None

    width = deviceInfo.specs.imaging.ir_resolution_width_px
    height = deviceInfo.specs.imaging.ir_resolution_height_px
    totalRows = height * 2

    # Some Linux/V4L2 paths can expose packed YUY2 as a 2D uint16 image
    # where each uint16 encodes the two bytes we need for thermal decoding.
    if parsedFrame.ndim == 2 and parsedFrame.dtype == np.uint16:
        rows, cols = parsedFrame.shape
        if rows >= totalRows and cols >= width:
            parsedFrame = parsedFrame.view(np.uint8).reshape(rows, cols, 2)

    # Some backends return flattened buffers (often with padded row stride).
    if parsedFrame.ndim == 2:
        flattened = parsedFrame.reshape(-1)
        if flattened.size % totalRows == 0:
            bytesPerRow = flattened.size // totalRows
            if bytesPerRow % 2 == 0:
                pixelsPerRow = bytesPerRow // 2
                if pixelsPerRow >= width:
                    parsedFrame = flattened.reshape((totalRows, pixelsPerRow, 2))
                    parsedFrame = parsedFrame[:, :width, :]

    if parsedFrame.ndim == 3 and parsedFrame.shape[0] >= totalRows:
        imageData = parsedFrame[:height, :, :]
        thermalData = parsedFrame[height:totalRows, :, :]
        return imageData, thermalData

    if parsedFrame.ndim == 3 and parsedFrame.shape[0] >= 2:
        imageData, thermalData = np.array_split(parsedFrame, 2, axis=0)
        return imageData, thermalData

    warnOnce(f"Unsupported frame layout from OpenCV: shape={parsedFrame.shape}, dtype={parsedFrame.dtype}")

    return None, None
