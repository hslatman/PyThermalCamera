import io
import os
import sys
import logging
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.capture.errors import CameraAccessDeniedError, CaptureStartupError
from src.capture.ffmpegsource import FfmpegFrameSource, buildFfmpegArgs, diagnoseStartupFailure, readExactly
from src.capture.frameassembly import frameSizeBytes
from src.models.deviceinfo import DeviceInfo

TS001_JSON_PATH = os.path.join(PROJECT_ROOT, "devices", "TS001.json")

def createSilentLogger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.handlers = [logging.NullHandler()]
    logger.propagate = False
    return logger

class ChunkedStream:
    """A stream that returns data in small pieces, to exercise partial-read handling."""

    def __init__(self, data: bytes, chunkSize: int):
        self._data = data
        self._chunkSize = chunkSize
        self._position = 0

    def read(self, count: int) -> bytes:
        if self._position >= len(self._data):
            return b""
        end = min(self._position + min(count, self._chunkSize), len(self._data))
        chunk = self._data[self._position:end]
        self._position = end
        return chunk

    def close(self):
        pass

class FakeProcess:
    """A stand-in for subprocess.Popen driven entirely from memory."""

    def __init__(self, stdoutData: bytes, stderrData: bytes = b"", returncode=None):
        self.stdout = ChunkedStream(stdoutData, chunkSize=4096)
        self.stderr = io.BytesIO(stderrData)
        self.returncode = returncode
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def wait(self, timeout=None):
        self.returncode = self.returncode if self.returncode is not None else 0
        return self.returncode

    def kill(self):
        self.terminated = True
        self.returncode = -9

class BuildFfmpegArgsTests(unittest.TestCase):
    def setUp(self):
        self.deviceInfo = DeviceInfo.createFromJson(TS001_JSON_PATH)

    def test_builds_expected_argument_list(self):
        args = buildFfmpegArgs(ffmpegPath="/bin/ffmpeg", deviceInfo=self.deviceInfo, deviceIndex=1)

        self.assertEqual(args[0], "/bin/ffmpeg")
        self.assertIn("avfoundation", args)
        self.assertIn("uyvy422", args)
        self.assertIn("256x384", args)
        self.assertIn("-i", args)
        self.assertEqual(args[args.index("-i") + 1], "1")
        self.assertEqual(args[-1], "-")

    def test_uses_device_frame_rate(self):
        args = buildFfmpegArgs(ffmpegPath="/bin/ffmpeg", deviceInfo=self.deviceInfo, deviceIndex=0)

        self.assertEqual(args[args.index("-framerate") + 1], "25")

class DiagnoseStartupFailureTests(unittest.TestCase):
    def test_maps_io_error_to_permission_denied(self):
        error = diagnoseStartupFailure("[in#0] Error opening input: Input/output error")

        self.assertIsInstance(error, CameraAccessDeniedError)
        self.assertIn("Privacy & Security", str(error))

    def test_maps_operation_not_permitted_to_permission_denied(self):
        error = diagnoseStartupFailure("Operation not permitted")

        self.assertIsInstance(error, CameraAccessDeniedError)

    def test_maps_unsupported_mode_to_startup_error_with_modes(self):
        stderr = (
            "Selected video size (256x384) is not supported by the device.\n"
            "Supported modes:\n"
            "  256x192@[25.000000 25.000000]fps\n")

        error = diagnoseStartupFailure(stderr)

        self.assertIsInstance(error, CaptureStartupError)
        self.assertIn("256x192", str(error))

    def test_unknown_failure_falls_back_to_startup_error(self):
        error = diagnoseStartupFailure("something else went wrong")

        self.assertIsInstance(error, CaptureStartupError)
        self.assertIn("something else went wrong", str(error))

class ReadExactlyTests(unittest.TestCase):
    def test_reassembles_across_partial_reads(self):
        stream = ChunkedStream(bytes(range(256)) * 4, chunkSize=7)

        data = readExactly(stream, 1024)

        self.assertEqual(len(data), 1024)

    def test_returns_none_at_end_of_stream(self):
        stream = ChunkedStream(b"", chunkSize=16)

        self.assertIsNone(readExactly(stream, 10))

    def test_returns_none_on_a_truncated_final_frame(self):
        stream = ChunkedStream(b"12345", chunkSize=2)

        self.assertIsNone(readExactly(stream, 10))

class FfmpegFrameSourceTests(unittest.TestCase):
    def setUp(self):
        self.deviceInfo = DeviceInfo.createFromJson(TS001_JSON_PATH)
        self.logger = createSilentLogger("FfmpegFrameSourceTests")
        self.frameBytes = frameSizeBytes(width=256, totalRows=384)

    def createSource(self, process) -> FfmpegFrameSource:
        return FfmpegFrameSource(
            deviceInfo=self.deviceInfo,
            deviceIndex=1,
            logger=self.logger,
            ffmpegPath="/bin/ffmpeg",
            processFactory=lambda args: process,
            startupTimeoutSeconds=5.0)

    def test_reads_a_frame_in_the_expected_layout(self):
        process = FakeProcess(stdoutData=bytes(self.frameBytes * 2))
        source = self.createSource(process)

        source.open()
        frame = source.read()
        source.release()

        self.assertIsNotNone(frame)
        self.assertEqual(frame.shape, (384, 256, 2))

    def test_normalizes_uyvy_byte_order(self):
        # Fill every pixel pair with (0xAA, 0xBB) in UYVY order; expect (0xBB, 0xAA) out.
        payload = bytes([0xAA, 0xBB]) * (self.frameBytes // 2)
        process = FakeProcess(stdoutData=payload)
        source = self.createSource(process)

        source.open()
        frame = source.read()
        source.release()

        self.assertEqual(int(frame[0, 0, 0]), 0xBB)
        self.assertEqual(int(frame[0, 0, 1]), 0xAA)

    def test_open_raises_permission_error_when_ffmpeg_reports_io_error(self):
        process = FakeProcess(
            stdoutData=b"",
            stderrData=b"[in#0] Error opening input: Input/output error",
            returncode=1)
        source = self.createSource(process)

        with self.assertRaises(CameraAccessDeniedError):
            source.open()

    def test_release_is_idempotent(self):
        process = FakeProcess(stdoutData=bytes(self.frameBytes))
        source = self.createSource(process)

        source.open()
        source.release()
        source.release()

        self.assertTrue(process.terminated)
        self.assertFalse(source.isOpen)

    def test_backend_name_is_reported(self):
        source = self.createSource(FakeProcess(stdoutData=bytes(self.frameBytes)))

        self.assertEqual(source.backendName, "ffmpeg/avfoundation")

if __name__ == "__main__":
    unittest.main()
