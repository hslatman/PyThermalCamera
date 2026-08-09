import logging
import sys
from typing import Callable

import cv2
from numpy.typing import NDArray

from src.capture.framelayout import splitFrameData
from src.capture.framesource import FrameSource
from src.models.deviceinfo import DeviceInfo
from src.models.envinfo import EnvInfo

BACKEND_NAME = "opencv"
PRIMING_ATTEMPTS = 5

class OpenCvFrameSource(FrameSource):
    """
    Captures raw frames through OpenCV on Windows and Linux.

    Some backends ignore CAP_PROP_CONVERT_RGB and return 3-channel BGR, which destroys the
    thermal data, so several backends are probed and only one that yields a splittable
    2-channel frame is accepted.
    """

    def __init__(self,
                 deviceInfo: DeviceInfo,
                 deviceIndex: int,
                 environment: EnvInfo,
                 logger: logging.Logger,
                 captureFactory: Callable[[object, int], object] | None = None):
        self._deviceInfo = deviceInfo
        self._deviceIndex = deviceIndex
        self._env = environment
        self.logger = logger
        self._captureFactory = captureFactory or self._createCapture
        self._cap = None
        self._captureBackend = None
        self._warningState: dict = {}

    @property
    def backendName(self) -> str:
        return BACKEND_NAME

    @property
    def isOpen(self) -> bool:
        return self._cap is not None and self._cap.isOpened()

    def _createCapture(self, target, backend: int):
        return cv2.VideoCapture(target, backend)

    def _configureCapture(self, cap) -> None:
        """
        Apply capture properties required to preserve thermal bytes.
        """
        self.logger.info(f"Configuring video capture with backend {self._captureBackend} to preserve thermal data")

        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'YUY2'))
        # Keep raw bytes; many platforms treat any non-zero as True.
        cap.set(cv2.CAP_PROP_CONVERT_RGB, 0)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self._deviceInfo.specs.imaging.ir_resolution_width_px)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self._deviceInfo.specs.imaging.ir_resolution_height_px * 2)
        cap.set(cv2.CAP_PROP_FPS, self._deviceInfo.specs.imaging.frame_rate_hz)

    def open(self) -> None:
        self.logger.info("Opening video capture and searching for a backend that provides raw thermal data frames")

        backends: list[int]
        if sys.platform.startswith("win"):
            backends = [cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY]
        elif self._env.isPi:
            # Prefer V4L2 on Pi/Linux to preserve raw YUY2 bytes.
            backends = [cv2.CAP_V4L2, cv2.CAP_ANY]
        else:
            backends = [cv2.CAP_V4L2, cv2.CAP_ANY]

        lastOpenedCap = None

        for backend in backends:
            if self._env.isPi:
                # On the Pi, we have to use the V4L2 backend to get raw frames
                cap = self._captureFactory(f"/dev/video{self._deviceIndex}", backend)
            else:
                cap = self._captureFactory(self._deviceIndex, backend)
            if cap is None or not cap.isOpened():
                continue

            lastOpenedCap = cap
            self._captureBackend = backend
            self._configureCapture(cap)

            # Prime the capture and validate the layout.
            ok = False
            for attempt in range(PRIMING_ATTEMPTS):
                ret, frame = cap.read()
                if not ret:
                    self.logger.debug(f"Backend {backend} attempt {attempt}: failed to read frame")
                    continue
                self.logger.debug(f"Backend {backend} attempt {attempt}: frame shape={frame.shape}, dtype={frame.dtype}")
                imdata, thdata = splitFrameData(
                    frame, self._deviceInfo, self.logger, logWarnings=False)
                if imdata is not None and thdata is not None and thdata.ndim == 3 and thdata.shape[2] == 2:
                    self.logger.debug(f"Backend {backend} SUCCESS: thermal data shape={thdata.shape}")
                    ok = True
                    break

            if ok:
                self._cap = cap
                # Ensure our settings are applied even if the backend changes behavior after opening.
                self._configureCapture(cap)
                return

            cap.release()

        # If we got here, nothing produced a usable raw frame.
        if lastOpenedCap is not None:
            lastOpenedCap.release()
        raise RuntimeError(
            f"Opened device index {self._deviceIndex} but could not obtain a raw YUY2 frame (2-channel). "
            f"Tried backends: {backends}. "
            "This usually means OpenCV is converting to BGR/MJPG, which breaks thermal temperature decoding.")

    def read(self) -> NDArray | None:
        if self._cap is None:
            return None

        ret, frame = self._cap.read()
        if not ret:
            return None
        return frame

    def release(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None
