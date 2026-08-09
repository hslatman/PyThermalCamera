from abc import ABC, abstractmethod

from numpy.typing import NDArray

class FrameSource(ABC):
    """
    A platform-independent source of raw camera frames.

    Every implementation returns frames in the same layout so that all downstream
    temperature and GUI code is platform-independent:

        shape (2H, W, 2), dtype uint8, YUYV byte order

    where W and H are the device's IR resolution. The top H rows are the visible
    image and the bottom H rows are the raw thermal data.
    """

    @property
    @abstractmethod
    def backendName(self) -> str:
        """
        A short human-readable name for the backend, used in logs.
        """

    @property
    @abstractmethod
    def isOpen(self) -> bool:
        """
        Whether the source is currently streaming.
        """

    @abstractmethod
    def open(self) -> None:
        """
        Starts streaming. Raises a CaptureError subclass on failure.
        """

    @abstractmethod
    def read(self) -> NDArray | None:
        """
        Returns the most recent frame, or None if no frame is available.
        """

    @abstractmethod
    def release(self) -> None:
        """
        Stops streaming and releases all resources. Safe to call more than once.
        """
