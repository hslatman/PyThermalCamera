import logging
import subprocess
import threading
from typing import Callable

from numpy.typing import NDArray

from src.capture.errors import CameraAccessDeniedError, CaptureError, CaptureStartupError
from src.capture.frameassembly import assembleFrameFromUyvy, frameSizeBytes
from src.capture.framesource import FrameSource
from src.models.deviceinfo import DeviceInfo

BACKEND_NAME = "ffmpeg/avfoundation"
PIXEL_FORMAT = "uyvy422"
STDERR_TAIL_LINES = 20
DEFAULT_STARTUP_TIMEOUT_SECONDS = 5.0
DEFAULT_READ_TIMEOUT_SECONDS = 0.2
PROCESS_SHUTDOWN_TIMEOUT_SECONDS = 2.0
STDERR_SETTLE_TIMEOUT_SECONDS = 0.5

PERMISSION_DENIED_SIGNALS = ("input/output error", "operation not permitted")
UNSUPPORTED_MODE_SIGNAL = "not supported by the device"

PERMISSION_DENIED_MESSAGE = (
    "macOS denied access to the camera. Grant camera access in "
    "System Settings > Privacy & Security > Camera, then run the program again. "
    "The permission is granted to the terminal application you launch from, not to Python itself."
)

def buildFfmpegArgs(ffmpegPath: str, deviceInfo: DeviceInfo, deviceIndex: int) -> list[str]:
    """
    Builds the ffmpeg command that streams raw UYVY frames from an AVFoundation device to stdout.
    All geometry comes from the device JSON so this stays correct for any supported camera.
    """
    width = deviceInfo.specs.imaging.ir_resolution_width_px
    totalRows = deviceInfo.specs.imaging.ir_resolution_height_px * 2
    frameRate = deviceInfo.specs.imaging.frame_rate_hz

    return [
        ffmpegPath,
        "-hide_banner",
        "-f", "avfoundation",
        "-pixel_format", PIXEL_FORMAT,
        "-video_size", f"{width}x{totalRows}",
        "-framerate", str(frameRate),
        "-i", str(deviceIndex),
        "-f", "rawvideo",
        "-pix_fmt", PIXEL_FORMAT,
        "-",
    ]

def diagnoseStartupFailure(stderrTail: str) -> CaptureError:
    """
    Turns ffmpeg's stderr output into a specific, actionable error.

    This is pattern matching on another program's messages, which is inherently fragile;
    the PyObjC/AVFoundation backend described in the design spec's Future Work replaces it
    with a real permission API.
    """
    lowered = stderrTail.lower()

    if any(signal in lowered for signal in PERMISSION_DENIED_SIGNALS):
        return CameraAccessDeniedError(PERMISSION_DENIED_MESSAGE)

    if UNSUPPORTED_MODE_SIGNAL in lowered:
        return CaptureStartupError(
            "The camera rejected the requested capture mode. Check that --device-index points at the "
            f"thermal camera and that the device JSON matches it.\n\nffmpeg reported:\n{stderrTail}")

    return CaptureStartupError(
        f"ffmpeg did not produce a usable frame.\n\nffmpeg reported:\n{stderrTail}")

def readExactly(stream, count: int) -> bytes | None:
    """
    Reads exactly count bytes from a stream, reassembling across partial reads.
    Returns None if the stream ended before count bytes arrived.
    """
    chunks: list[bytes] = []
    remaining = count

    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)

    return b"".join(chunks)

class FfmpegFrameSource(FrameSource):
    """
    Captures raw frames on macOS by running ffmpeg against an AVFoundation input.

    OpenCV's AVFoundation backend rejects CAP_PROP_CONVERT_RGB and CAP_PROP_FOURCC and
    always returns converted BGR, which destroys the thermal half of the frame. Reading
    raw UYVY from ffmpeg is the way to keep those bytes intact.
    """

    def __init__(self,
                 deviceInfo: DeviceInfo,
                 deviceIndex: int,
                 logger: logging.Logger,
                 ffmpegPath: str,
                 processFactory: Callable[[list[str]], object] | None = None,
                 startupTimeoutSeconds: float = DEFAULT_STARTUP_TIMEOUT_SECONDS):
        self._deviceInfo = deviceInfo
        self._deviceIndex = deviceIndex
        self.logger = logger
        self._ffmpegPath = ffmpegPath
        self._processFactory = processFactory or self._spawnProcess
        self._startupTimeoutSeconds = startupTimeoutSeconds

        self._width = deviceInfo.specs.imaging.ir_resolution_width_px
        self._totalRows = deviceInfo.specs.imaging.ir_resolution_height_px * 2
        self._frameBytes = frameSizeBytes(width=self._width, totalRows=self._totalRows)

        self._process = None
        self._readerThread: threading.Thread | None = None
        self._stderrThread: threading.Thread | None = None
        self._stopEvent = threading.Event()
        self._frameLock = threading.Lock()
        self._frameAvailable = threading.Event()
        self._latestFrame: NDArray | None = None
        self._stderrLines: list[str] = []
        self._stderrLock = threading.Lock()
        self._isOpen = False

    @property
    def backendName(self) -> str:
        return BACKEND_NAME

    @property
    def isOpen(self) -> bool:
        return self._isOpen

    def _spawnProcess(self, args: list[str]):
        return subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)

    def _stderrTail(self) -> str:
        with self._stderrLock:
            return "\n".join(self._stderrLines[-STDERR_TAIL_LINES:])

    def _drainStderrLoop(self) -> None:
        """
        Continuously drains ffmpeg's stderr. This is required for correctness, not just logging:
        ffmpeg writes to stderr throughout the stream, and if nothing drains it the pipe fills
        and ffmpeg blocks forever mid-capture.
        """
        stream = self._process.stderr
        if stream is None:
            return

        try:
            for rawLine in iter(stream.readline, b""):
                if self._stopEvent.is_set():
                    break
                line = rawLine.decode("utf-8", errors="replace").rstrip()
                if not line:
                    continue
                self.logger.debug(f"ffmpeg: {line}")
                with self._stderrLock:
                    self._stderrLines.append(line)
                    if len(self._stderrLines) > STDERR_TAIL_LINES * 2:
                        del self._stderrLines[:-STDERR_TAIL_LINES]
        except (ValueError, OSError) as error:
            # release() closes the pipes to unblock ffmpeg, which makes an in-flight
            # readline fail. That is a normal part of shutdown, not an error.
            if not self._stopEvent.is_set():
                self.logger.warning(f"ffmpeg stderr stream failed: {error}")

    def _readerLoop(self) -> None:
        """
        Reads whole frames from ffmpeg's stdout and keeps only the newest one.

        Dropping older frames is deliberate: the GUI loop consumes slower than 25 fps at times,
        and buffering every frame would grow latency without bound.
        """
        stream = self._process.stdout

        while not self._stopEvent.is_set():
            try:
                buffer = readExactly(stream, self._frameBytes)
            except (ValueError, OSError) as error:
                # release() closes the pipes to unblock ffmpeg, which makes an in-flight
                # read fail. That is a normal part of shutdown, not an error.
                if not self._stopEvent.is_set():
                    self.logger.warning(f"ffmpeg stdout stream failed: {error}")
                break

            if buffer is None:
                self.logger.info("ffmpeg stdout ended; stopping reader loop.")
                break

            frame = assembleFrameFromUyvy(buffer, width=self._width, totalRows=self._totalRows)
            with self._frameLock:
                self._latestFrame = frame
            self._frameAvailable.set()

        self._isOpen = False
        self._frameAvailable.set()

    def open(self) -> None:
        args = buildFfmpegArgs(
            ffmpegPath=self._ffmpegPath, deviceInfo=self._deviceInfo, deviceIndex=self._deviceIndex)
        self.logger.info(f"Starting capture with: {' '.join(args)}")

        self._process = self._processFactory(args)
        self._stopEvent.clear()
        self._frameAvailable.clear()
        self._isOpen = True

        self._stderrThread = threading.Thread(
            target=self._drainStderrLoop, name="ffmpeg-stderr", daemon=True)
        self._stderrThread.start()

        self._readerThread = threading.Thread(
            target=self._readerLoop, name="ffmpeg-reader", daemon=True)
        self._readerThread.start()

        if not self._frameAvailable.wait(timeout=self._startupTimeoutSeconds):
            self.release()
            raise CaptureStartupError(
                f"No frame arrived from the camera within {self._startupTimeoutSeconds} seconds.\n\n"
                f"ffmpeg reported:\n{self._stderrTail()}")

        with self._frameLock:
            gotFrame = self._latestFrame is not None

        if not gotFrame:
            # The reader thread can finish before the stderr drain has caught up, so give the
            # drain a moment to land; otherwise the diagnosis is made against an empty tail.
            if self._stderrThread is not None:
                self._stderrThread.join(timeout=STDERR_SETTLE_TIMEOUT_SECONDS)
            stderrTail = self._stderrTail()
            self.release()
            raise diagnoseStartupFailure(stderrTail)

        self.logger.info(f"Capture started on backend {self.backendName}, device index {self._deviceIndex}.")

    def read(self) -> NDArray | None:
        """
        Returns the most recent frame, waiting briefly for a new one so the caller's loop
        paces itself to the camera instead of spinning.
        """
        if not self._frameAvailable.wait(timeout=DEFAULT_READ_TIMEOUT_SECONDS):
            return None

        with self._frameLock:
            frame = self._latestFrame

        self._frameAvailable.clear()
        return frame

    def release(self) -> None:
        self._stopEvent.set()
        self._isOpen = False

        if self._process is not None:
            # Close the pipes first. Once we stop draining stdout, ffmpeg blocks writing to a
            # full pipe and cannot service SIGTERM, so terminate() alone would stall until the
            # timeout expires on every shutdown. Closing makes its next write fail so it exits.
            for stream in (self._process.stdout, self._process.stderr):
                try:
                    if stream is not None:
                        stream.close()
                except Exception:
                    pass

            try:
                if self._process.poll() is None:
                    self._process.terminate()
                    self._process.wait(timeout=PROCESS_SHUTDOWN_TIMEOUT_SECONDS)
            except Exception as error:
                self.logger.warning(f"ffmpeg did not exit on terminate, killing it: {error}")
                try:
                    self._process.kill()
                    self._process.wait(timeout=PROCESS_SHUTDOWN_TIMEOUT_SECONDS)
                except Exception:
                    pass

        for thread in (self._readerThread, self._stderrThread):
            if thread is not None and thread.is_alive():
                thread.join(timeout=PROCESS_SHUTDOWN_TIMEOUT_SECONDS)

        self._readerThread = None
        self._stderrThread = None
        self._process = None
