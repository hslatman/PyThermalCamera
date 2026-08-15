import os
import sys
import logging
import threading
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.capture.frameassembly import frameSizeBytes
from src.capture.ffmpegsource import FfmpegFrameSource
from src.controllers.thermalcameracontroller import ThermalCameraController
from src.defaults.keybinds import KEY_RECORD, KEY_ROTATE, KEY_STOP
from src.models.deviceinfo import DeviceInfo

TS001_JSON_PATH = os.path.join(PROJECT_ROOT, "devices", "TS001.json")

def createSilentLogger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.handlers = [logging.NullHandler()]
    logger.propagate = False
    return logger

class StubGuiController:
    """Minimal stand-in for GuiController, capturing only what the recording controls touch."""

    def __init__(self):
        self.recordingStartTime = None
        self.recordingDuration = None
        self.last_snapshot_time = None
        self.scaledWidth = 256
        self.scaledHeight = 192
        self.outputWidth = 256
        self.outputHeight = 192
        self.rotationQuarterTurns = 0
        self.resizeCalls = 0

    def handleKeyPresses(self, keyPress, deviceInfo):
        pass

    def resizeWindowToOutput(self):
        self.resizeCalls += 1

class StubVideoWriter:
    def __init__(self):
        self.released = False
        self.frames = 0

    def write(self, frame):
        self.frames += 1

    def release(self):
        self.released = True

class RecordingControlTests(unittest.TestCase):
    def setUp(self):
        self.controller = ThermalCameraController.__new__(ThermalCameraController)
        self.controller.logger = createSilentLogger("RecordingControlTests")
        self.controller._deviceInfo = DeviceInfo.createFromJson(TS001_JSON_PATH)
        self.controller._guiController = StubGuiController()
        self.controller._isRecording = False
        self.controller._videoOut = None
        self.controller._temperatureUnit = None

        self.writer = StubVideoWriter()
        self.controller._record = lambda: self.writer

    def pressKey(self, key: str):
        self.controller._checkForKeyPress(keyPress=ord(key), img=None)

    def test_record_key_starts_recording(self):
        self.pressKey(KEY_RECORD)

        self.assertTrue(self.controller._isRecording)
        self.assertIs(self.controller._videoOut, self.writer)

    def test_stop_key_stops_recording(self):
        self.pressKey(KEY_RECORD)
        self.pressKey(KEY_STOP)

        self.assertFalse(self.controller._isRecording)

    def test_stop_key_finalizes_the_video_file(self):
        self.pressKey(KEY_RECORD)
        self.pressKey(KEY_STOP)

        self.assertTrue(self.writer.released)
        self.assertIsNone(self.controller._videoOut)

    def test_recording_can_be_restarted_after_stopping(self):
        self.pressKey(KEY_RECORD)
        self.pressKey(KEY_STOP)

        secondWriter = StubVideoWriter()
        self.controller._record = lambda: secondWriter
        self.pressKey(KEY_RECORD)

        self.assertTrue(self.controller._isRecording)
        self.assertIs(self.controller._videoOut, secondWriter)

    def test_stop_key_is_safe_when_not_recording(self):
        self.pressKey(KEY_STOP)

        self.assertFalse(self.controller._isRecording)

class RotationControlTests(RecordingControlTests):
    def test_rotate_key_cycles_orientation(self):
        for expected in (1, 2, 3, 0):
            self.pressKey(KEY_ROTATE)
            self.assertEqual(self.controller._guiController.rotationQuarterTurns, expected)

    def test_rotate_key_resizes_the_window(self):
        self.pressKey(KEY_ROTATE)

        self.assertEqual(self.controller._guiController.resizeCalls, 1)

    def test_rotation_is_refused_while_recording(self):
        # A VideoWriter is fixed to its opening frame size, so a quarter turn mid-recording
        # would silently drop every frame.
        self.pressKey(KEY_RECORD)
        self.pressKey(KEY_ROTATE)

        self.assertEqual(self.controller._guiController.rotationQuarterTurns, 0)
        self.assertEqual(self.controller._guiController.resizeCalls, 0)

    def test_rotation_works_again_after_recording_stops(self):
        self.pressKey(KEY_RECORD)
        self.pressKey(KEY_ROTATE)
        self.pressKey(KEY_STOP)
        self.pressKey(KEY_ROTATE)

        self.assertEqual(self.controller._guiController.rotationQuarterTurns, 1)

class CaptureShutdownTests(unittest.TestCase):
    """Releasing a source must not raise inside its worker threads."""

    def setUp(self):
        self.deviceInfo = DeviceInfo.createFromJson(TS001_JSON_PATH)
        self.logger = createSilentLogger("CaptureShutdownTests")
        self.frameBytes = frameSizeBytes(width=256, totalRows=384)

    def test_release_does_not_raise_in_worker_threads(self):
        import io

        class BlockingStream:
            """Blocks in read() until closed, like a live pipe with no data ready."""

            def __init__(self, data: bytes):
                self._data = data
                self._position = 0
                self._closed = threading.Event()

            def read(self, count: int) -> bytes:
                if self._position < len(self._data):
                    end = min(self._position + count, len(self._data))
                    chunk = self._data[self._position:end]
                    self._position = end
                    return chunk
                self._closed.wait(timeout=5)
                raise ValueError("I/O operation on closed file")

            def readline(self) -> bytes:
                self._closed.wait(timeout=5)
                raise ValueError("I/O operation on closed file")

            def close(self):
                self._closed.set()

        class BlockingProcess:
            def __init__(self, stdoutData: bytes):
                self.stdout = BlockingStream(stdoutData)
                self.stderr = BlockingStream(b"")
                self.returncode = None

            def poll(self):
                return self.returncode

            def terminate(self):
                self.returncode = -15

            def wait(self, timeout=None):
                return self.returncode

            def kill(self):
                self.returncode = -9

        errors = []
        originalHook = threading.excepthook
        threading.excepthook = lambda args: errors.append(args.exc_type)

        try:
            source = FfmpegFrameSource(
                deviceInfo=self.deviceInfo,
                deviceIndex=0,
                logger=self.logger,
                ffmpegPath="/bin/ffmpeg",
                processFactory=lambda args: BlockingProcess(bytes(self.frameBytes)),
                startupTimeoutSeconds=5.0)

            source.open()
            source.release()
            # Give any faulting thread a moment to surface through the hook.
            for _ in range(50):
                if errors:
                    break
                threading.Event().wait(0.01)
        finally:
            threading.excepthook = originalHook

        self.assertEqual(errors, [], f"worker threads raised during shutdown: {errors}")

if __name__ == "__main__":
    unittest.main()
