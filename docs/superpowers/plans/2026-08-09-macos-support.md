# macOS Capture Support Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make macOS a first-class platform for capturing video and thermal data from the TOPDON TS001/TC001, alongside the existing Windows and Linux support.

**Architecture:** Capture moves out of `ThermalCameraController` into a new `src/capture/` package behind a `FrameSource` interface. Windows and Linux keep their existing OpenCV code path, moved verbatim behind an adapter. macOS gets a new source that runs `ffmpeg` as a subprocess reading raw `uyvy422` frames from an AVFoundation input, because OpenCV's AVFoundation backend cannot deliver unconverted frames. Every source returns frames in the same YUYV byte order, so all downstream temperature and GUI code is unchanged.

**Tech Stack:** Python 3.10, NumPy, OpenCV (`opencv-python`), `imageio-ffmpeg` (new), `unittest`, PyInstaller.

**Design spec:** `docs/superpowers/specs/2026-08-09-macos-support-design.md`

## Global Constraints

- **Windows and Linux behaviour must not change.** The OpenCV capture logic is moved verbatim, not rewritten. This work targets an upstream PR to `m-riley04/PyThermalCamera-Windows`.
- **Do not modify `devices/*.json`.** The device JSON describes the camera, which is identical on every OS. Setting `thermal_byte_order` to `LSB_BYTE_1` would fix macOS and break Windows.
- **The frame contract:** `FrameSource.read()` returns a `(2H, W, 2)` uint8 NumPy array in **YUYV** byte order, or `None`. `W` = `deviceInfo.specs.imaging.ir_resolution_width_px`, `H` = `deviceInfo.specs.imaging.ir_resolution_height_px`.
- **macOS delivers UYVY**, which is YUYV with each 2-byte pixel pair swapped. The macOS source normalizes to YUYV internally.
- **Naming conventions:** camelCase for functions, methods and variables; PascalCase for classes; lowercase module filenames. Match the surrounding code.
- **Tests use `unittest`** (not pytest) and must be hardware-free. Run them with `venv/bin/python3 -m unittest discover -s tests -t . -v` from the project root.
- **Frame geometry:** 256x384 total, 2 bytes per pixel, 196608 bytes per frame, 25 fps. Always derive these from `DeviceInfo`, never hardcode.
- **Target environment:** macOS 26.3 (Darwin 25.3.0), Apple Silicon. Camera enumerates as `USB Camera`, AVFoundation index `1`.

---

### Task 1: Repair the test harness

The existing test suite does not run at all. `tests/test_temperature_calculations.py` inserts `src/` on `sys.path` and imports `from controllers.thermalcameracontroller import ...`, but that module internally imports `from src.enums...`, which needs the *project root* on the path instead. Separately, `setUp` builds the controller with `__new__` and sets `_width`/`_height`, attributes the controller no longer uses — it reads `self._deviceInfo.specs.imaging.*` and `self.logger`.

TDD is impossible until this runs, so it is the first task.

**Files:**
- Modify: `tests/test_temperature_calculations.py:1-24` (imports and `setUp`)

**Interfaces:**
- Consumes: nothing.
- Produces: a working test runner command, `venv/bin/python3 -m unittest discover -s tests -t . -v`, used by every later task.

- [ ] **Step 1: Confirm the current failure**

Run: `venv/bin/python3 -m unittest discover -s tests -t . -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'controllers'`

- [ ] **Step 2: Fix the import root and setUp**

Replace lines 1-24 of `tests/test_temperature_calculations.py` with:

```python
import os
import sys
import logging
import unittest
import numpy as np

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.controllers.thermalcameracontroller import ThermalCameraController
from src.enums.TemperatureUnitEnum import TemperatureUnit
from src.helpers.conversions import convertTemperatureDeltaForDisplay, convertTemperatureForDisplay
from src.models.deviceinfo import DeviceInfo

TS001_JSON_PATH = os.path.join(PROJECT_ROOT, "devices", "TS001.json")

def createSilentLogger(name: str) -> logging.Logger:
    """Builds a logger that discards output, for use in tests."""
    logger = logging.getLogger(name)
    logger.handlers = [logging.NullHandler()]
    logger.propagate = False
    return logger

class TemperatureCalculationTests(unittest.TestCase):
    def setUp(self):
        self.controller = ThermalCameraController.__new__(ThermalCameraController)
        self.controller.logger = createSilentLogger("TemperatureCalculationTests")
        self.controller._deviceInfo = DeviceInfo.createFromJson(TS001_JSON_PATH)
        self.controller._didLogFrameLayoutWarning = False
        self.controller._didLogThermalByteOrder = False
        self._width = self.controller._deviceInfo.specs.imaging.ir_resolution_width_px
        self._height = self.controller._deviceInfo.specs.imaging.ir_resolution_height_px
```

- [ ] **Step 3: Update the one test that referenced the removed attributes**

In `test_split_frame_data_handles_padded_flattened_buffer`, replace `self.controller._height` with `self._height` and `self.controller._width` with `self._width`:

```python
    def test_split_frame_data_handles_padded_flattened_buffer(self):
        paddedWidth = 264
        totalRows = self._height * 2
        flatSize = totalRows * paddedWidth * 2
        frame = np.zeros((1, flatSize), dtype=np.uint8)

        # Lower half contains thermal data; write center thermal bytes for expected raw temp.
        thermalCenterRow = self._height + (self._height // 2)
        thermalCenterCol = self._width // 2
        baseIndex = ((thermalCenterRow * paddedWidth) + thermalCenterCol) * 2
        frame[0, baseIndex] = 10
        frame[0, baseIndex + 1] = 2

        imdata, thdata = self.controller._splitFrameData(frame)

        self.assertEqual(imdata.shape, (192, 256, 2))
        self.assertEqual(thdata.shape, (192, 256, 2))
        self.assertEqual(self.controller.calculateRawTemperature(thdata), 522)
```

- [ ] **Step 4: Run the suite**

Run: `venv/bin/python3 -m unittest discover -s tests -t . -v`
Expected: PASS, 8 tests

- [ ] **Step 5: Commit**

```bash
git add tests/test_temperature_calculations.py
git commit -m "fix: repair test harness import root and setUp"
```

---

### Task 2: Platform flags on EnvInfo

**Files:**
- Modify: `src/models/envinfo.py`
- Modify: `src/helpers/env_checks.py`
- Test: `tests/test_env_info.py` (create)

**Interfaces:**
- Consumes: nothing.
- Produces: `EnvInfo` with boolean fields `isPi`, `isMac`, `isWindows`, `isLinux`. Consumed by Task 9's factory.

- [ ] **Step 1: Write the failing test**

Create `tests/test_env_info.py`:

```python
import os
import sys
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.helpers.env_checks import isLinuxPlatform, isMacPlatform, isWindowsPlatform
from src.models.envinfo import EnvInfo

class PlatformDetectionTests(unittest.TestCase):
    def test_detects_macos(self):
        self.assertTrue(isMacPlatform("darwin"))
        self.assertFalse(isWindowsPlatform("darwin"))
        self.assertFalse(isLinuxPlatform("darwin"))

    def test_detects_windows(self):
        self.assertTrue(isWindowsPlatform("win32"))
        self.assertFalse(isMacPlatform("win32"))
        self.assertFalse(isLinuxPlatform("win32"))

    def test_detects_linux(self):
        self.assertTrue(isLinuxPlatform("linux"))
        self.assertFalse(isMacPlatform("linux"))
        self.assertFalse(isWindowsPlatform("linux"))

    def test_env_info_exposes_exactly_one_platform(self):
        env = EnvInfo()
        flags = [env.isMac, env.isWindows, env.isLinux]
        self.assertEqual(sum(1 for flag in flags if flag), 1)

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `venv/bin/python3 -m unittest tests.test_env_info -v`
Expected: FAIL with `ImportError: cannot import name 'isMacPlatform'`

- [ ] **Step 3: Add the platform helpers**

Append to `src/helpers/env_checks.py`:

```python
import sys

def isMacPlatform(platform: str = sys.platform) -> bool:
    """Checks if we're running on macOS."""
    return platform.startswith("darwin")

def isWindowsPlatform(platform: str = sys.platform) -> bool:
    """Checks if we're running on Windows."""
    return platform.startswith("win")

def isLinuxPlatform(platform: str = sys.platform) -> bool:
    """Checks if we're running on Linux (including Raspberry Pi OS)."""
    return platform.startswith("linux")
```

Note: `import io` already exists at the top of that file; add `import sys` next to it rather than mid-file.

- [ ] **Step 4: Extend EnvInfo**

Replace the body of `src/models/envinfo.py`:

```python
from dataclasses import dataclass, field

from src.helpers.env_checks import is_raspberrypi, isLinuxPlatform, isMacPlatform, isWindowsPlatform

@dataclass
class EnvInfo:
    """
    A dataclass to hold information about the environment the program is running in.
    This can be used to adjust behavior based on the environment, such as if we're running on a Raspberry Pi or not.
    """
    isPi: bool = field(default_factory=is_raspberrypi)
    isMac: bool = field(default_factory=isMacPlatform)
    isWindows: bool = field(default_factory=isWindowsPlatform)
    isLinux: bool = field(default_factory=isLinuxPlatform)
```

Note the change from `is_raspberrypi()` evaluated once at class-definition time to `default_factory`, so the check runs per instance.

- [ ] **Step 5: Run tests**

Run: `venv/bin/python3 -m unittest discover -s tests -t . -v`
Expected: PASS, 12 tests

- [ ] **Step 6: Commit**

```bash
git add src/helpers/env_checks.py src/models/envinfo.py tests/test_env_info.py
git commit -m "feat: add platform detection flags to EnvInfo"
```

---

### Task 3: Capture package skeleton — errors and the FrameSource interface

**Files:**
- Create: `src/capture/__init__.py`
- Create: `src/capture/errors.py`
- Create: `src/capture/framesource.py`
- Test: `tests/test_frame_source.py` (create)

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `CaptureError(RuntimeError)`, `FfmpegNotFoundError(CaptureError)`, `CameraAccessDeniedError(CaptureError)`, `CaptureStartupError(CaptureError)`
  - `FrameSource` abstract base with `backendName: str` (property), `isOpen: bool` (property), `open() -> None`, `read() -> NDArray | None`, `release() -> None`

- [ ] **Step 1: Write the failing test**

Create `tests/test_frame_source.py`:

```python
import os
import sys
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.capture.errors import CameraAccessDeniedError, CaptureError, CaptureStartupError, FfmpegNotFoundError
from src.capture.framesource import FrameSource

class FrameSourceContractTests(unittest.TestCase):
    def test_cannot_instantiate_abstract_source(self):
        with self.assertRaises(TypeError):
            FrameSource()

    def test_concrete_subclass_satisfies_the_interface(self):
        class StubSource(FrameSource):
            @property
            def backendName(self) -> str:
                return "stub"

            @property
            def isOpen(self) -> bool:
                return True

            def open(self) -> None:
                pass

            def read(self):
                return None

            def release(self) -> None:
                pass

        source = StubSource()
        self.assertEqual(source.backendName, "stub")
        self.assertTrue(source.isOpen)
        self.assertIsNone(source.read())

class CaptureErrorTests(unittest.TestCase):
    def test_all_capture_errors_share_a_base(self):
        self.assertTrue(issubclass(FfmpegNotFoundError, CaptureError))
        self.assertTrue(issubclass(CameraAccessDeniedError, CaptureError))
        self.assertTrue(issubclass(CaptureStartupError, CaptureError))
        self.assertTrue(issubclass(CaptureError, RuntimeError))

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `venv/bin/python3 -m unittest tests.test_frame_source -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.capture'`

- [ ] **Step 3: Create the package and errors**

Create `src/capture/__init__.py` as an empty file.

Create `src/capture/errors.py`:

```python
class CaptureError(RuntimeError):
    """Base class for all capture failures. Subclasses RuntimeError so existing callers that catch RuntimeError keep working."""

class FfmpegNotFoundError(CaptureError):
    """Raised when no usable ffmpeg binary could be resolved."""

class CameraAccessDeniedError(CaptureError):
    """Raised when the operating system denied access to the camera."""

class CaptureStartupError(CaptureError):
    """Raised when a capture backend opened but never produced a usable frame."""
```

- [ ] **Step 4: Create the interface**

Create `src/capture/framesource.py`:

```python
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
        """A short human-readable name for the backend, used in logs."""

    @property
    @abstractmethod
    def isOpen(self) -> bool:
        """Whether the source is currently streaming."""

    @abstractmethod
    def open(self) -> None:
        """Starts streaming. Raises a CaptureError subclass on failure."""

    @abstractmethod
    def read(self) -> NDArray | None:
        """Returns the most recent frame, or None if no frame is available."""

    @abstractmethod
    def release(self) -> None:
        """Stops streaming and releases all resources. Safe to call more than once."""
```

- [ ] **Step 5: Run tests**

Run: `venv/bin/python3 -m unittest discover -s tests -t . -v`
Expected: PASS, 15 tests

- [ ] **Step 6: Commit**

```bash
git add src/capture tests/test_frame_source.py
git commit -m "feat: add capture package with FrameSource interface and error types"
```

---

### Task 4: UYVY frame assembly

This is the module that makes macOS thermal data decode correctly. A UYVY buffer is byte-pair-swapped relative to YUYV: `UYVY = [U, Y0, V, Y1]` where `YUYV = [Y0, U, Y1, V]`. Reversing the last axis of a `(rows, width, 2)` view converts one to the other.

**Files:**
- Create: `src/capture/frameassembly.py`
- Test: `tests/test_frame_assembly.py` (create)

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `BYTES_PER_PIXEL: int` (= 2)
  - `frameSizeBytes(width: int, totalRows: int) -> int`
  - `assembleFrameFromUyvy(buffer: bytes, width: int, totalRows: int) -> NDArray`

- [ ] **Step 1: Write the failing test**

Create `tests/test_frame_assembly.py`:

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `venv/bin/python3 -m unittest tests.test_frame_assembly -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.capture.frameassembly'`

- [ ] **Step 3: Write the implementation**

Create `src/capture/frameassembly.py`:

```python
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
```

- [ ] **Step 4: Run tests**

Run: `venv/bin/python3 -m unittest discover -s tests -t . -v`
Expected: PASS, 21 tests

- [ ] **Step 5: Commit**

```bash
git add src/capture/frameassembly.py tests/test_frame_assembly.py
git commit -m "feat: add UYVY to YUYV frame assembly for macOS capture"
```

---

### Task 5: ffmpeg binary resolution

**Files:**
- Create: `src/capture/ffmpegbinary.py`
- Test: `tests/test_ffmpeg_binary.py` (create)

**Interfaces:**
- Consumes: `FfmpegNotFoundError` from `src.capture.errors`.
- Produces: `resolveFfmpegPath(override: str | None = None, whichFn=shutil.which, imageioResolver=...) -> str`

- [ ] **Step 1: Write the failing test**

Create `tests/test_ffmpeg_binary.py`:

```python
import os
import sys
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.capture.errors import FfmpegNotFoundError
from src.capture.ffmpegbinary import resolveFfmpegPath

class ResolveFfmpegPathTests(unittest.TestCase):
    def test_override_wins_when_it_exists(self):
        # sys.executable is guaranteed to exist and be executable.
        resolved = resolveFfmpegPath(
            override=sys.executable,
            whichFn=lambda name: "/usr/bin/ffmpeg",
            imageioResolver=lambda: "/bundled/ffmpeg")

        self.assertEqual(resolved, sys.executable)

    def test_override_that_does_not_exist_raises(self):
        with self.assertRaises(FfmpegNotFoundError):
            resolveFfmpegPath(
                override="/nonexistent/path/to/ffmpeg",
                whichFn=lambda name: "/usr/bin/ffmpeg",
                imageioResolver=lambda: "/bundled/ffmpeg")

    def test_prefers_imageio_ffmpeg_over_path(self):
        resolved = resolveFfmpegPath(
            override=None,
            whichFn=lambda name: "/usr/bin/ffmpeg",
            imageioResolver=lambda: "/bundled/ffmpeg")

        self.assertEqual(resolved, "/bundled/ffmpeg")

    def test_falls_back_to_path_when_imageio_is_unavailable(self):
        def failingResolver():
            raise ImportError("no imageio_ffmpeg")

        resolved = resolveFfmpegPath(
            override=None,
            whichFn=lambda name: "/usr/bin/ffmpeg",
            imageioResolver=failingResolver)

        self.assertEqual(resolved, "/usr/bin/ffmpeg")

    def test_raises_when_nothing_resolves(self):
        def failingResolver():
            raise ImportError("no imageio_ffmpeg")

        with self.assertRaises(FfmpegNotFoundError) as context:
            resolveFfmpegPath(
                override=None,
                whichFn=lambda name: None,
                imageioResolver=failingResolver)

        self.assertIn("imageio-ffmpeg", str(context.exception))

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `venv/bin/python3 -m unittest tests.test_ffmpeg_binary -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.capture.ffmpegbinary'`

- [ ] **Step 3: Write the implementation**

Create `src/capture/ffmpegbinary.py`:

```python
import os
import shutil
from typing import Callable

from src.capture.errors import FfmpegNotFoundError

FFMPEG_MISSING_MESSAGE = (
    "No usable ffmpeg binary was found. Install one with 'pip install imageio-ffmpeg' "
    "(recommended, no system packages needed), or 'brew install ffmpeg', "
    "or point at an existing binary with --ffmpeg-path."
)

def _resolveFromImageio() -> str:
    """
    Returns the path to the ffmpeg binary bundled with imageio-ffmpeg.
    Raises ImportError if the package is not installed.
    """
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()

def resolveFfmpegPath(
        override: str | None = None,
        whichFn: Callable[[str], str | None] = shutil.which,
        imageioResolver: Callable[[], str] = _resolveFromImageio) -> str:
    """
    Resolves which ffmpeg binary to use, in priority order:

      1. An explicit --ffmpeg-path override.
      2. The binary bundled with imageio-ffmpeg, which requires no system packages.
      3. An ffmpeg on PATH.

    The resolver functions are injectable so this can be tested without touching the filesystem.
    """
    if override is not None:
        if not os.path.isfile(override):
            raise FfmpegNotFoundError(f"The ffmpeg path provided does not exist: {override}")
        return override

    try:
        bundled = imageioResolver()
        if bundled:
            return bundled
    except Exception:
        # imageio-ffmpeg is optional; fall through to PATH.
        pass

    fromPath = whichFn("ffmpeg")
    if fromPath:
        return fromPath

    raise FfmpegNotFoundError(FFMPEG_MISSING_MESSAGE)
```

- [ ] **Step 4: Run tests**

Run: `venv/bin/python3 -m unittest discover -s tests -t . -v`
Expected: PASS, 26 tests

- [ ] **Step 5: Commit**

```bash
git add src/capture/ffmpegbinary.py tests/test_ffmpeg_binary.py
git commit -m "feat: add ffmpeg binary resolution with imageio-ffmpeg preference"
```

---

### Task 6: AVFoundation device listing

**Files:**
- Create: `src/capture/devicelist.py`
- Test: `tests/test_device_list.py` (create)

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces:
  - `CameraDevice` frozen dataclass with fields `index: int`, `name: str`
  - `parseAvfoundationDevices(stderrText: str) -> list[CameraDevice]`
  - `listMacosCameras(ffmpegPath: str) -> list[CameraDevice]`

The parser fixture below is real output captured from the target machine. Note that ffmpeg prints video and audio devices under separate headers with overlapping index numbers, so the parser must stop at the audio header. Device names may contain spaces and non-ASCII characters.

- [ ] **Step 1: Write the failing test**

Create `tests/test_device_list.py`:

```python
import os
import sys
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.capture.devicelist import CameraDevice, parseAvfoundationDevices

# Real output captured from ffmpeg -f avfoundation -list_devices true -i "" on macOS 26.3.
SAMPLE_OUTPUT = """[AVFoundation indev @ 0x76a804140] AVFoundation video devices:
[AVFoundation indev @ 0x76a804140] [0] FaceTime HD Camera
[AVFoundation indev @ 0x76a804140] [1] USB Camera
[AVFoundation indev @ 0x76a804140] [2] Herman’s iPhone Camera
[AVFoundation indev @ 0x76a804140] [3] Herman’s iPhone Desk View Camera
[AVFoundation indev @ 0x76a804140] [4] Capture screen 0
[AVFoundation indev @ 0x76a804140] AVFoundation audio devices:
[AVFoundation indev @ 0x76a804140] [0] Microsoft Teams Audio
[AVFoundation indev @ 0x76a804140] [1] Herman’s iPhone Microphone
[AVFoundation indev @ 0x76a804140] [2] MacBook Pro Microphone
[in#0 @ 0x76a804000] Error opening input: Input/output error
"""

class ParseAvfoundationDevicesTests(unittest.TestCase):
    def test_parses_only_video_devices(self):
        devices = parseAvfoundationDevices(SAMPLE_OUTPUT)

        self.assertEqual(len(devices), 5)
        self.assertEqual(devices[0], CameraDevice(index=0, name="FaceTime HD Camera"))
        self.assertEqual(devices[1], CameraDevice(index=1, name="USB Camera"))

    def test_stops_before_audio_devices(self):
        devices = parseAvfoundationDevices(SAMPLE_OUTPUT)

        names = [device.name for device in devices]
        self.assertNotIn("MacBook Pro Microphone", names)
        self.assertNotIn("Microsoft Teams Audio", names)

    def test_keeps_non_ascii_names_intact(self):
        devices = parseAvfoundationDevices(SAMPLE_OUTPUT)

        self.assertEqual(devices[2].name, "Herman’s iPhone Camera")

    def test_returns_empty_list_when_no_video_header(self):
        self.assertEqual(parseAvfoundationDevices("some unrelated output"), [])

    def test_returns_empty_list_for_empty_input(self):
        self.assertEqual(parseAvfoundationDevices(""), [])

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `venv/bin/python3 -m unittest tests.test_device_list -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.capture.devicelist'`

- [ ] **Step 3: Write the implementation**

Create `src/capture/devicelist.py`:

```python
import re
import subprocess
from dataclasses import dataclass

AVFOUNDATION_VIDEO_HEADER = "AVFoundation video devices:"
AVFOUNDATION_AUDIO_HEADER = "AVFoundation audio devices:"

# Matches lines like: [AVFoundation indev @ 0x76a804140] [1] USB Camera
DEVICE_LINE_PATTERN = re.compile(r"^\[[^\]]*\]\s*\[(\d+)\]\s+(.+?)\s*$")

DEVICE_LIST_TIMEOUT_SECONDS = 10

@dataclass(frozen=True)
class CameraDevice:
    """One video capture device as reported by AVFoundation."""
    index: int
    name: str

def parseAvfoundationDevices(stderrText: str) -> list[CameraDevice]:
    """
    Extracts the video devices from ffmpeg's AVFoundation device listing.

    ffmpeg prints video devices and audio devices under separate headers, and the two
    lists restart their numbering, so parsing must stop at the audio header.
    """
    devices: list[CameraDevice] = []
    insideVideoSection = False

    for line in stderrText.splitlines():
        if AVFOUNDATION_VIDEO_HEADER in line:
            insideVideoSection = True
            continue
        if AVFOUNDATION_AUDIO_HEADER in line:
            break
        if not insideVideoSection:
            continue

        match = DEVICE_LINE_PATTERN.match(line)
        if match:
            devices.append(CameraDevice(index=int(match.group(1)), name=match.group(2)))

    return devices

def listMacosCameras(ffmpegPath: str) -> list[CameraDevice]:
    """
    Asks ffmpeg to enumerate AVFoundation video devices.

    ffmpeg always exits non-zero for a device listing (there is no input to open) and
    writes the list to stderr, so the return code is deliberately ignored.
    """
    completed = subprocess.run(
        [ffmpegPath, "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
        capture_output=True,
        text=True,
        timeout=DEVICE_LIST_TIMEOUT_SECONDS)

    return parseAvfoundationDevices(completed.stderr)
```

- [ ] **Step 4: Run tests**

Run: `venv/bin/python3 -m unittest discover -s tests -t . -v`
Expected: PASS, 31 tests

- [ ] **Step 5: Verify against the real camera**

Run:
```bash
venv/bin/python3 -c "
import sys; sys.path.insert(0, '.')
from src.capture.ffmpegbinary import resolveFfmpegPath
from src.capture.devicelist import listMacosCameras
for d in listMacosCameras(resolveFfmpegPath()): print(d.index, d.name)
"
```
Expected: a list including `1 USB Camera`. This requires `imageio-ffmpeg` or a system ffmpeg to be installed; if neither is, do Task 12's requirements change first.

- [ ] **Step 6: Commit**

```bash
git add src/capture/devicelist.py tests/test_device_list.py
git commit -m "feat: add AVFoundation camera listing"
```

---

### Task 7: The macOS ffmpeg frame source

The largest task. Two threads are non-negotiable: a stdout reader that keeps only the newest frame (otherwise any GUI hitch below 25 fps accumulates pipe latency forever and the display drifts behind reality), and a stderr drain (otherwise the stderr pipe fills and ffmpeg deadlocks mid-stream).

**Files:**
- Create: `src/capture/ffmpegsource.py`
- Test: `tests/test_ffmpeg_source.py` (create)

**Interfaces:**
- Consumes: `assembleFrameFromUyvy`, `frameSizeBytes` (Task 4); `FrameSource` (Task 3); `CameraAccessDeniedError`, `CaptureStartupError` (Task 3).
- Produces:
  - `buildFfmpegArgs(ffmpegPath: str, deviceInfo: DeviceInfo, deviceIndex: int) -> list[str]`
  - `diagnoseStartupFailure(stderrTail: str) -> CaptureError`
  - `readExactly(stream, count: int) -> bytes | None`
  - `FfmpegFrameSource(deviceInfo, deviceIndex, logger, ffmpegPath, processFactory=None, startupTimeoutSeconds=5.0)`

- [ ] **Step 1: Write the failing test**

Create `tests/test_ffmpeg_source.py`:

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `venv/bin/python3 -m unittest tests.test_ffmpeg_source -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.capture.ffmpegsource'`

- [ ] **Step 3: Write the implementation**

Create `src/capture/ffmpegsource.py`:

```python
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

    def _readerLoop(self) -> None:
        """
        Reads whole frames from ffmpeg's stdout and keeps only the newest one.

        Dropping older frames is deliberate: the GUI loop consumes slower than 25 fps at times,
        and buffering every frame would grow latency without bound.
        """
        stream = self._process.stdout

        while not self._stopEvent.is_set():
            buffer = readExactly(stream, self._frameBytes)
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
            try:
                if self._process.poll() is None:
                    self._process.terminate()
                    self._process.wait(timeout=PROCESS_SHUTDOWN_TIMEOUT_SECONDS)
            except Exception as error:
                self.logger.warning(f"Failed to terminate ffmpeg cleanly: {error}")
                try:
                    self._process.kill()
                except Exception:
                    pass

        for thread in (self._readerThread, self._stderrThread):
            if thread is not None and thread.is_alive():
                thread.join(timeout=PROCESS_SHUTDOWN_TIMEOUT_SECONDS)

        self._readerThread = None
        self._stderrThread = None
        self._process = None
```

- [ ] **Step 4: Run tests**

Run: `venv/bin/python3 -m unittest discover -s tests -t . -v`
Expected: PASS, 45 tests

- [ ] **Step 5: Commit**

```bash
git add src/capture/ffmpegsource.py tests/test_ffmpeg_source.py
git commit -m "feat: add ffmpeg/AVFoundation frame source for macOS"
```

---

### Task 8: Extract frame splitting and wrap the OpenCV path

Windows and Linux capture logic moves behind the same interface. `_splitFrameData` moves to a shared module because the OpenCV source needs it to validate candidate backends, and the controller needs it for every frame. The controller keeps a `_splitFrameData` method that delegates, so the existing test keeps passing.

**Files:**
- Create: `src/capture/framelayout.py`
- Create: `src/capture/opencvsource.py`
- Modify: `src/controllers/thermalcameracontroller.py:276-408` (remove `_splitFrameData` body, `_configureCapture`, `_openCapture`)
- Test: `tests/test_opencv_source.py` (create)

**Interfaces:**
- Consumes: `FrameSource` (Task 3), `EnvInfo` (Task 2).
- Produces:
  - `splitFrameData(frame, deviceInfo, logger, logWarnings=True, warningState=None) -> tuple[NDArray | None, NDArray | None]`
  - `OpenCvFrameSource(deviceInfo, deviceIndex, environment, logger, captureFactory=None)`

- [ ] **Step 1: Write the failing test**

Create `tests/test_opencv_source.py`:

```python
import os
import sys
import logging
import unittest
import numpy as np

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.capture.framelayout import splitFrameData
from src.capture.opencvsource import OpenCvFrameSource
from src.models.deviceinfo import DeviceInfo
from src.models.envinfo import EnvInfo

TS001_JSON_PATH = os.path.join(PROJECT_ROOT, "devices", "TS001.json")

def createSilentLogger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.handlers = [logging.NullHandler()]
    logger.propagate = False
    return logger

class FakeCapture:
    """A stand-in for cv2.VideoCapture."""

    def __init__(self, frames, opened=True):
        self._frames = list(frames)
        self._opened = opened
        self.released = False

    def isOpened(self):
        return self._opened

    def set(self, prop, value):
        return True

    def get(self, prop):
        return 0

    def read(self):
        if not self._frames:
            return False, None
        return True, self._frames.pop(0)

    def release(self):
        self.released = True
        self._opened = False

class SplitFrameDataTests(unittest.TestCase):
    def setUp(self):
        self.deviceInfo = DeviceInfo.createFromJson(TS001_JSON_PATH)
        self.logger = createSilentLogger("SplitFrameDataTests")

    def test_splits_a_well_formed_frame(self):
        frame = np.zeros((384, 256, 2), dtype=np.uint8)

        imdata, thdata = splitFrameData(frame, self.deviceInfo, self.logger)

        self.assertEqual(imdata.shape, (192, 256, 2))
        self.assertEqual(thdata.shape, (192, 256, 2))

    def test_rejects_a_converted_bgr_frame(self):
        frame = np.zeros((384, 256, 3), dtype=np.uint8)

        imdata, thdata = splitFrameData(frame, self.deviceInfo, self.logger)

        self.assertIsNone(imdata)
        self.assertIsNone(thdata)

    def test_rejects_an_empty_frame(self):
        imdata, thdata = splitFrameData(None, self.deviceInfo, self.logger)

        self.assertIsNone(imdata)
        self.assertIsNone(thdata)

class OpenCvFrameSourceTests(unittest.TestCase):
    def setUp(self):
        self.deviceInfo = DeviceInfo.createFromJson(TS001_JSON_PATH)
        self.logger = createSilentLogger("OpenCvFrameSourceTests")

    def test_read_returns_the_frame_when_capture_succeeds(self):
        frame = np.zeros((384, 256, 2), dtype=np.uint8)
        # Two frames: open() consumes one while priming, read() returns the other.
        capture = FakeCapture([frame, frame])
        source = OpenCvFrameSource(
            deviceInfo=self.deviceInfo,
            deviceIndex=0,
            environment=EnvInfo(),
            logger=self.logger,
            captureFactory=lambda index, backend: capture)

        source.open()
        result = source.read()

        self.assertIsNotNone(result)
        self.assertEqual(result.shape, (384, 256, 2))

    def test_read_returns_none_when_capture_fails(self):
        # Only one frame, consumed by open()'s priming loop, so read() finds nothing.
        capture = FakeCapture([np.zeros((384, 256, 2), dtype=np.uint8)])
        source = OpenCvFrameSource(
            deviceInfo=self.deviceInfo,
            deviceIndex=0,
            environment=EnvInfo(),
            logger=self.logger,
            captureFactory=lambda index, backend: capture)

        source.open()

        self.assertIsNone(source.read())

    def test_release_releases_the_capture(self):
        capture = FakeCapture([np.zeros((384, 256, 2), dtype=np.uint8)])
        source = OpenCvFrameSource(
            deviceInfo=self.deviceInfo,
            deviceIndex=0,
            environment=EnvInfo(),
            logger=self.logger,
            captureFactory=lambda index, backend: capture)

        source.open()
        source.release()

        self.assertTrue(capture.released)
        self.assertFalse(source.isOpen)

    def test_open_raises_when_no_backend_yields_raw_frames(self):
        bgrFrame = np.zeros((384, 256, 3), dtype=np.uint8)
        source = OpenCvFrameSource(
            deviceInfo=self.deviceInfo,
            deviceIndex=0,
            environment=EnvInfo(),
            logger=self.logger,
            captureFactory=lambda index, backend: FakeCapture([bgrFrame] * 10))

        with self.assertRaises(RuntimeError):
            source.open()

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `venv/bin/python3 -m unittest tests.test_opencv_source -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.capture.framelayout'`

- [ ] **Step 3: Create the shared frame layout module**

Create `src/capture/framelayout.py`. This is the body of `ThermalCameraController._splitFrameData` (currently at `src/controllers/thermalcameracontroller.py:276-332`) moved verbatim, with `self._deviceInfo` becoming a `deviceInfo` parameter, `self.logger` becoming a `logger` parameter, and the `_didLogFrameLayoutWarning` flag becoming an optional mutable `warningState` dict so the once-only warning behaviour survives:

```python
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
```

- [ ] **Step 4: Create the OpenCV source**

Create `src/capture/opencvsource.py`. The backend lists, the five-attempt priming loop and the `RuntimeError` message are moved verbatim from `_openCapture`/`_configureCapture`:

```python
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
        """Apply capture properties required to preserve thermal bytes."""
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
```

- [ ] **Step 5: Delete the moved methods from the controller and delegate**

In `src/controllers/thermalcameracontroller.py`, delete `_splitFrameData` (lines 276-332), `_configureCapture` (lines 334-343) and `_openCapture` (lines 345-408), and add this delegating method in their place so the existing test keeps working:

```python
    def _splitFrameData(self, frame: NDArray, *, logWarnings: bool = True) -> tuple[NDArray | None, NDArray | None]:
        """
        Splits frame into visible-image and thermal-data halves, handling backend-specific layouts.
        """
        imdata, thdata = splitFrameData(
            frame,
            self._deviceInfo,
            self.logger,
            logWarnings=logWarnings,
            warningState=self._frameLayoutWarningState)
        self._didLogFrameLayoutWarning = bool(
            self._frameLayoutWarningState.get("didLogFrameLayoutWarning"))
        return imdata, thdata
```

Add the import at the top of the file:

```python
from src.capture.framelayout import splitFrameData
```

And in `__init__`, next to `self._didLogFrameLayoutWarning = False` (line 67), add:

```python
        self._frameLayoutWarningState: dict = {}
```

- [ ] **Step 6: Run tests**

Run: `venv/bin/python3 -m unittest discover -s tests -t . -v`
Expected: PASS, 52 tests

- [ ] **Step 7: Commit**

```bash
git add src/capture/framelayout.py src/capture/opencvsource.py src/controllers/thermalcameracontroller.py tests/test_opencv_source.py
git commit -m "refactor: move OpenCV capture behind the FrameSource interface"
```

---

### Task 9: The frame source factory

**Files:**
- Create: `src/capture/factory.py`
- Test: `tests/test_capture_factory.py` (create)

**Interfaces:**
- Consumes: `OpenCvFrameSource` (Task 8), `FfmpegFrameSource` (Task 7), `resolveFfmpegPath` (Task 5), `EnvInfo` (Task 2).
- Produces: `createFrameSource(deviceInfo, deviceIndex, environment, logger, ffmpegPath=None) -> FrameSource`

- [ ] **Step 1: Write the failing test**

Create `tests/test_capture_factory.py`:

```python
import os
import sys
import logging
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.capture.factory import createFrameSource
from src.capture.ffmpegsource import FfmpegFrameSource
from src.capture.opencvsource import OpenCvFrameSource
from src.models.deviceinfo import DeviceInfo
from src.models.envinfo import EnvInfo

TS001_JSON_PATH = os.path.join(PROJECT_ROOT, "devices", "TS001.json")

def createSilentLogger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.handlers = [logging.NullHandler()]
    logger.propagate = False
    return logger

class CreateFrameSourceTests(unittest.TestCase):
    def setUp(self):
        self.deviceInfo = DeviceInfo.createFromJson(TS001_JSON_PATH)
        self.logger = createSilentLogger("CreateFrameSourceTests")

    def build(self, env: EnvInfo):
        return createFrameSource(
            deviceInfo=self.deviceInfo,
            deviceIndex=1,
            environment=env,
            logger=self.logger,
            ffmpegPath=sys.executable)

    def test_macos_gets_the_ffmpeg_source(self):
        env = EnvInfo(isPi=False, isMac=True, isWindows=False, isLinux=False)

        self.assertIsInstance(self.build(env), FfmpegFrameSource)

    def test_windows_gets_the_opencv_source(self):
        env = EnvInfo(isPi=False, isMac=False, isWindows=True, isLinux=False)

        self.assertIsInstance(self.build(env), OpenCvFrameSource)

    def test_linux_gets_the_opencv_source(self):
        env = EnvInfo(isPi=False, isMac=False, isWindows=False, isLinux=True)

        self.assertIsInstance(self.build(env), OpenCvFrameSource)

    def test_raspberry_pi_gets_the_opencv_source(self):
        env = EnvInfo(isPi=True, isMac=False, isWindows=False, isLinux=True)

        self.assertIsInstance(self.build(env), OpenCvFrameSource)

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `venv/bin/python3 -m unittest tests.test_capture_factory -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.capture.factory'`

- [ ] **Step 3: Write the implementation**

Create `src/capture/factory.py`:

```python
import logging

from src.capture.ffmpegbinary import resolveFfmpegPath
from src.capture.ffmpegsource import FfmpegFrameSource
from src.capture.framesource import FrameSource
from src.capture.opencvsource import OpenCvFrameSource
from src.models.deviceinfo import DeviceInfo
from src.models.envinfo import EnvInfo

def createFrameSource(
        deviceInfo: DeviceInfo,
        deviceIndex: int,
        environment: EnvInfo,
        logger: logging.Logger,
        ffmpegPath: str | None = None) -> FrameSource:
    """
    Builds the right capture backend for the current platform.

    macOS uses ffmpeg against an AVFoundation input because OpenCV's AVFoundation backend
    always converts frames to BGR, which destroys the thermal data. Windows and Linux keep
    using OpenCV directly.
    """
    if environment.isMac:
        resolvedPath = resolveFfmpegPath(override=ffmpegPath)
        logger.info(f"Using the ffmpeg capture backend on macOS with binary: {resolvedPath}")
        return FfmpegFrameSource(
            deviceInfo=deviceInfo,
            deviceIndex=deviceIndex,
            logger=logger.getChild("FfmpegFrameSource"),
            ffmpegPath=resolvedPath)

    logger.info("Using the OpenCV capture backend.")
    return OpenCvFrameSource(
        deviceInfo=deviceInfo,
        deviceIndex=deviceIndex,
        environment=environment,
        logger=logger.getChild("OpenCvFrameSource"))
```

- [ ] **Step 4: Run tests**

Run: `venv/bin/python3 -m unittest discover -s tests -t . -v`
Expected: PASS, 56 tests

- [ ] **Step 5: Commit**

```bash
git add src/capture/factory.py tests/test_capture_factory.py
git commit -m "feat: add platform-dispatching frame source factory"
```

---

### Task 10: Wire the controller to the frame source

**Files:**
- Modify: `src/controllers/thermalcameracontroller.py` (`__init__`, `run`, `_record`)

**Interfaces:**
- Consumes: `createFrameSource` (Task 9).
- Produces: a `ThermalCameraController` that accepts `ffmpegPath: str | None` and captures through a `FrameSource`.

This task also fixes a pre-existing crash: `_record` reads `self._deviceInfo.fps`, but `DeviceInfo` has no `fps` attribute (its fields are `id`, `name`, `description`, `manufacturer`, `specs`, `misc`). Recording currently raises `AttributeError` on every platform. The correct value is `self._deviceInfo.specs.imaging.frame_rate_hz`.

- [ ] **Step 1: Add the ffmpegPath parameter and the frame source field**

In `__init__`, add `ffmpegPath: str | None = None` as the final parameter, and replace the OpenCV init block (lines 64-69) with:

```python
        # Capture init
        self._ffmpegPath = ffmpegPath
        self._frameSource = None
        self._videoOut = None
        self._didLogFrameLayoutWarning = False
        self._frameLayoutWarningState: dict = {}
        self._didLogThermalByteOrder = False
```

Add the import at the top of the file:

```python
from src.capture.factory import createFrameSource
```

- [ ] **Step 2: Fix the recording frame rate**

In `_record`, replace `self._deviceInfo.fps` with `self._deviceInfo.specs.imaging.frame_rate_hz`:

```python
        self._videoOut = cv2.VideoWriter(
            f"{self._mediaOutputPath}/{currentTimeStr}-output.avi",
            cv2.VideoWriter_fourcc(*'YUY2'),
            self._deviceInfo.specs.imaging.frame_rate_hz,
            (self._guiController.scaledWidth, self._guiController.scaledHeight))
```

- [ ] **Step 3: Replace capture in the run loop**

In `run`, replace the initialization block (lines 416-427) with:

```python
        # Initialize video
        self._frameSource = createFrameSource(
            deviceInfo=self._deviceInfo,
            deviceIndex=self._deviceIndex,
            environment=self._env,
            logger=self.logger,
            ffmpegPath=self._ffmpegPath)
        self._frameSource.open()
        self.logger.info(f"Capture opened using the {self._frameSource.backendName} backend.")

        # Start main runtime loop
        self.logger.info("Starting main runtime loop")
        while self._frameSource.isOpen:
            frame = self._frameSource.read()
            if frame is not None:
```

The remainder of the loop body is unchanged; it was already nested under `if ret == True:` at the same indentation level.

- [ ] **Step 4: Release the source on quit**

In the quit branch inside the loop, add the release call:

```python
                keyPress = cv2.waitKey(KEY_PRESS_DELAY) & 0xFF
                if keyPress == ord(KEY_QUIT):
                    # Check for recording and close out
                    self.logger.info("Quit key pressed. Exiting main loop.")
                    if self._isRecording == True:
                        self._videoOut.release()
                    self._frameSource.release()
                    return
```

- [ ] **Step 5: Run tests**

Run: `venv/bin/python3 -m unittest discover -s tests -t . -v`
Expected: PASS, 56 tests

- [ ] **Step 6: Commit**

```bash
git add src/controllers/thermalcameracontroller.py
git commit -m "refactor: capture through FrameSource and fix recording frame rate lookup"
```

---

### Task 11: CLI support

The `list` subcommand's help currently claims it "Lists all available video devices and their indices", but it actually lists supported device JSON files. The new `cameras` subcommand does what that text describes, so `list`'s help is corrected at the same time.

**Files:**
- Modify: `src/parsers/cli_parser.py`
- Modify: `main.py`
- Test: `tests/test_cli_parser.py` (create)

**Interfaces:**
- Consumes: `listMacosCameras` (Task 6), `resolveFfmpegPath` (Task 5).
- Produces: a parser accepting `--ffmpeg-path` and a `cameras` subcommand.

- [ ] **Step 1: Write the failing test**

Create `tests/test_cli_parser.py`:

```python
import os
import sys
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.parsers.cli_parser import createParser

class CliParserTests(unittest.TestCase):
    def setUp(self):
        self.parser = createParser()

    def test_cameras_subcommand_is_available(self):
        args = self.parser.parse_args(["cameras"])

        self.assertEqual(args.subcommand, "cameras")

    def test_ffmpeg_path_defaults_to_none(self):
        args = self.parser.parse_args(["device", "devices/TS001.json"])

        self.assertIsNone(args.ffmpeg_path)

    def test_ffmpeg_path_can_be_set_on_the_device_subcommand(self):
        args = self.parser.parse_args(
            ["device", "devices/TS001.json", "--ffmpeg-path", "/usr/local/bin/ffmpeg"])

        self.assertEqual(args.ffmpeg_path, "/usr/local/bin/ffmpeg")

    def test_device_index_is_parsed(self):
        args = self.parser.parse_args(["device", "devices/TS001.json", "-i", "1"])

        self.assertEqual(args.device_index, 1)

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `venv/bin/python3 -m unittest tests.test_cli_parser -v`
Expected: FAIL with `SystemExit: 2` (argparse rejects the unknown `cameras` subcommand)

- [ ] **Step 3: Add the argument and subcommand**

In `src/parsers/cli_parser.py`, inside `addGlobalArgs`, change the `--device-index` help text and add `--ffmpeg-path`:

```python
    parser.add_argument(
        "-i"
        , "--device-index"
        , dest="device_index"
        , type=int
        , default=DEFAULT_VIDEO_DEVICE_INDEX
        , help=f"Index of the video capture device. On Windows and Linux this is the OpenCV device index; on macOS it is the AVFoundation device index, which is often not 0. Run the 'cameras' subcommand on macOS to see the indices. Default is {DEFAULT_VIDEO_DEVICE_INDEX}.")

    parser.add_argument(
        "--ffmpeg-path"
        , dest="ffmpeg_path"
        , type=str
        , default=None
        , help="Path to an ffmpeg binary to use for capture on macOS. If omitted, the binary bundled with imageio-ffmpeg is used, falling back to any ffmpeg on PATH.")
```

Then correct the `list` help and add the `cameras` subcommand before `return parser`:

```python
    parserList = parserSubcommands.add_parser(
        name="list"
        , help="Lists all supported camera models with pre-configured JSON files."
        , description="Lists all supported camera models found in the devices/ folder, along with their specifications.")
    addGlobalArgs(parserList)

    parserCameras = parserSubcommands.add_parser(
        name="cameras"
        , help="Lists the video capture devices connected to this computer and their indices."
        , description="Lists the video capture devices connected to this computer and their indices, for use with the --device-index argument. Currently supported on macOS only.")
    addGlobalArgs(parserCameras)

    return parser
```

- [ ] **Step 4: Handle the subcommand in main**

In `main.py`, add the import:

```python
from src.capture.devicelist import listMacosCameras
from src.capture.errors import CaptureError
from src.capture.ffmpegbinary import resolveFfmpegPath
from src.models.envinfo import EnvInfo
```

Add a `cameras` case to the `match subcommand:` block, immediately after the `list` case:

```python
        case "cameras":
            logger.info("Listing connected video capture devices.")
            env = EnvInfo()
            if not env.isMac:
                print("Listing capture devices is currently only supported on macOS.")
                print("On Windows and Linux, try device indices starting from 0 with --device-index.")
                return
            try:
                cameras = listMacosCameras(resolveFfmpegPath(getattr(args, "ffmpeg_path", None)))
            except CaptureError as error:
                logger.error(f"Failed to list capture devices: {error}")
                print(f"Error: {error}")
                return
            if not cameras:
                print("No video capture devices were found.")
                return
            print("Connected video capture devices:")
            for camera in cameras:
                print(f"  [{camera.index}] {camera.name}")
            print("\nPass the index of your thermal camera with --device-index.")
            return
```

Finally, pass the ffmpeg path into the controller. Replace the controller construction with:

```python
    c = ThermalCameraController(
        device=device_info
        , device_index=device_index
        , logger=logger.getChild("ThermalCameraController")
        , ffmpegPath=getattr(args, 'ffmpeg_path', None)
    )
```

- [ ] **Step 5: Run tests**

Run: `venv/bin/python3 -m unittest discover -s tests -t . -v`
Expected: PASS, 60 tests

- [ ] **Step 6: Verify the subcommand against the real camera**

Run: `venv/bin/python3 main.py cameras`
Expected: a list including `[1] USB Camera`

- [ ] **Step 7: Commit**

```bash
git add src/parsers/cli_parser.py main.py tests/test_cli_parser.py
git commit -m "feat: add cameras subcommand and --ffmpeg-path argument"
```

---

### Task 12: Dependencies

**Files:**
- Modify: `REQUIREMENTS.txt`

**Interfaces:**
- Consumes: nothing.
- Produces: `imageio-ffmpeg` available for `resolveFfmpegPath`.

- [ ] **Step 1: Add the dependency**

Replace `REQUIREMENTS.txt` with:

```
numpy<=2.4.2
opencv-python<=4.13.0.92
pyinstaller<=6.19.0
imageio-ffmpeg<=0.6.0
```

- [ ] **Step 2: Install and reconcile the environment**

The project venv currently has `opencv-python` 5.0.0.93 installed, which violates the existing pin of `<=4.13.0.92`. Reconcile it so tests run against the pinned version:

```bash
venv/bin/pip install -r REQUIREMENTS.txt
venv/bin/pip list | grep -i -E "opencv|imageio"
```

Expected: `opencv-python` at 4.13.0.92 or lower, and `imageio-ffmpeg` present.

- [ ] **Step 3: Run tests against the pinned versions**

Run: `venv/bin/python3 -m unittest discover -s tests -t . -v`
Expected: PASS, 60 tests

If anything fails here, it is a genuine incompatibility between the code and the pinned OpenCV version — fix it before continuing rather than loosening the pin.

- [ ] **Step 4: Commit**

```bash
git add REQUIREMENTS.txt
git commit -m "build: add imageio-ffmpeg dependency for macOS capture"
```

---

### Task 13: PyInstaller packaging for macOS

**Files:**
- Modify: `ptc.spec`

**Interfaces:**
- Consumes: `imageio-ffmpeg` (Task 12).
- Produces: a macOS build that bundles the ffmpeg binary.

- [ ] **Step 1: Bundle the ffmpeg binary and declare camera usage**

At the top of `ptc.spec`, after the existing imports, add:

```python
import sys

# On macOS, capture runs through ffmpeg, so the binary has to travel with the app.
extraBinaries = []
if sys.platform == 'darwin':
    import imageio_ffmpeg
    extraBinaries.append((imageio_ffmpeg.get_ffmpeg_exe(), 'imageio_ffmpeg/binaries'))
```

Change the `Analysis` call to use it:

```python
    binaries=extraBinaries,
```

And append a macOS bundle definition at the end of the file, after the existing file-move block:

```python
# macOS .app bundle. Running the plain executable from a terminal also works, in which
# case the camera permission is granted to the terminal application instead.
if sys.platform == 'darwin':
    app = BUNDLE(
        coll,
        name='PyThermalCamera.app',
        icon=None,
        bundle_identifier='com.pythermalcamera.viewer',
        info_plist={
            'NSCameraUsageDescription': 'PyThermalCamera reads video and thermal data from a connected USB thermal camera.',
            'CFBundleDisplayName': 'PyThermalCamera',
            'LSBackgroundOnly': False,
        },
    )
```

- [ ] **Step 2: Build**

Run: `venv/bin/python3 -m PyInstaller ptc.spec --noconfirm`
Expected: build completes, `dist/main/main` exists

- [ ] **Step 3: Verify the bundled binary is found**

Run: `dist/main/main cameras`
Expected: lists capture devices including `[1] USB Camera`, proving the bundled ffmpeg resolves inside the frozen app.

If it fails to find ffmpeg, `imageio_ffmpeg` could not locate its binary inside the frozen app. Add a frozen-app resolver to `src/capture/ffmpegbinary.py` — insert this function above `resolveFfmpegPath`:

```python
def _resolveFromFrozenBundle() -> str | None:
    """
    Locates the ffmpeg binary inside a PyInstaller bundle, where imageio-ffmpeg's own
    lookup fails because the package directory layout is flattened.
    """
    bundleRoot = getattr(sys, "_MEIPASS", None)
    if not bundleRoot:
        return None

    binariesDir = os.path.join(bundleRoot, "imageio_ffmpeg", "binaries")
    if not os.path.isdir(binariesDir):
        return None

    for entry in sorted(os.listdir(binariesDir)):
        candidate = os.path.join(binariesDir, entry)
        if entry.startswith("ffmpeg") and os.path.isfile(candidate):
            return candidate

    return None
```

Add `import sys` at the top of the module, and call it inside `resolveFfmpegPath` immediately after the override check and before the `imageioResolver()` attempt:

```python
    frozen = _resolveFromFrozenBundle()
    if frozen:
        return frozen
```

Then re-run this step.

- [ ] **Step 4: Commit**

```bash
git add ptc.spec src/capture/ffmpegbinary.py
git commit -m "build: bundle ffmpeg and declare camera usage for macOS builds"
```

---

### Task 14: Documentation

**Files:**
- Modify: `README.md`

**Interfaces:**
- Consumes: everything above.
- Produces: macOS setup instructions.

- [ ] **Step 1: Add macOS to the platform tables**

In the Tested Platforms section (`README.md:83-95`), change the Operating Systems list from:

```markdown
- Windows 11 Pro
- Raspbian (Trixie, Bookworm)
```

to:

```markdown
- Windows 11 Pro
- Raspbian (Trixie, Bookworm)
- macOS 26 (Tahoe)
```

and the Hardware/Arch list from:

```markdown
- x64
- Raspberry Pi 5
- Raspberry Pi 4b
```

to:

```markdown
- x64
- Apple Silicon (arm64)
- Raspberry Pi 5
- Raspberry Pi 4b
```

- [ ] **Step 2: Add a macOS environment setup snippet**

In the Pre-Flight Checks section, after the "Windows (Powershell)" snippet and before the "Then, to install all dependencies" line, add:

```markdown
macOS:

```bash
cd $REPO_ROOT
python3 -m venv .venv
source ./.venv/bin/activate
```
```

- [ ] **Step 3: Add a macOS section under Running the Program**

Add this immediately after the "Running the Program" bullet list, before the "There are also optional flags" paragraph:

```markdown
#### macOS

macOS needs no extra system packages — `pip install -r REQUIREMENTS.txt` installs
everything, including the ffmpeg binary used for capture.

Two things differ from Windows and Linux:

1. **Camera permission.** macOS requires explicit camera access. The first run
   prompts for it; the permission is granted to the *terminal application* you launch
   from, not to Python. If capture fails with a permission error, enable your terminal
   under System Settings > Privacy & Security > Camera and run it again.

2. **The device index is usually not 0.** macOS enumerates cameras through
   AVFoundation, which numbers them differently from OpenCV. List them with:

   ```bash
   python main.py cameras
   ```

   The thermal camera typically appears as `USB Camera`. Pass its index:

   ```bash
   python main.py device devices/TS001.json -i 1
   ```

If you have your own ffmpeg build you would rather use, pass `--ffmpeg-path`.
```

- [ ] **Step 4: Update the Running Tests section**

Replace the "Tests are coming soon. Currently, they are hit or miss." placeholder (`README.md:159-162`) with:

```markdown
Run the test suite from the project root:

```bash
python -m unittest discover -s tests -t . -v
```

All tests are hardware-free and do not need a camera connected.
```

- [ ] **Step 5: Also update the Building section**

The Building section says the app "can also be built into an executable on Windows". Change that sentence to "can also be built into an executable on Windows and macOS", since `ptc.spec` now handles both.

- [ ] **Step 6: Commit**

```bash
git add README.md
git commit -m "docs: document macOS setup, camera permissions and device indices"
```

---

### Task 15: End-to-end hardware verification

The only task requiring the physical camera. Everything before this is unit-tested; this confirms the whole path works against real hardware.

**Files:** none modified unless a defect is found.

**Interfaces:**
- Consumes: the complete implementation.
- Produces: confirmation, or defects to fix.

- [ ] **Step 1: Confirm the camera is connected and listed**

Run: `venv/bin/python3 main.py cameras`
Expected: `[1] USB Camera` appears in the list. Note its index for the following steps.

- [ ] **Step 2: Run the viewer**

Run: `venv/bin/python3 main.py device devices/TS001.json -i 1 --log-level INFO`

Expected:
- A window opens showing a live false-coloured thermal image.
- The centre crosshair reads a plausible room temperature, roughly 20-25 C.
- Pointing the camera at a hand or a warm drink moves the maximum temperature reading up accordingly.
- Temperatures are stable, not wildly negative and not in the hundreds. Nonsense values here mean the UYVY normalization is not being applied.

- [ ] **Step 3: Exercise the key bindings**

With the window focused, verify: `c`/`v` change contrast, `f` goes fullscreen, `u` toggles the temperature unit, and `p` takes a snapshot into `output/`.

- [ ] **Step 4: Verify recording**

Press `r` to start recording, wait a few seconds, press `t` to stop, then `q` to quit. Confirm an `output/<timestamp>-output.avi` file exists and plays back.

Run: `ls -la output/`
Expected: both a `.png` snapshot and a non-empty `.avi` recording.

- [ ] **Step 5: Verify the permission error path**

Temporarily revoke camera access for your terminal in System Settings > Privacy & Security > Camera, run the viewer again, and confirm the error message names the setting rather than failing obscurely. Re-enable the permission afterwards.

- [ ] **Step 6: Confirm clean shutdown**

After quitting, verify no orphaned ffmpeg process remains:

Run: `pgrep -fl ffmpeg`
Expected: no output.

- [ ] **Step 7: Commit any fixes**

If no defects were found, there is nothing to commit. If fixes were needed, commit them with a message describing the defect found during hardware verification.

---

## Verification Summary

After all tasks, the following must hold:

- `venv/bin/python3 -m unittest discover -s tests -t . -v` passes with 60 tests.
- `venv/bin/python3 main.py cameras` lists the connected camera on macOS.
- `venv/bin/python3 main.py device devices/TS001.json -i 1` shows live thermal video with plausible temperatures.
- `git diff main --stat` shows no changes to `devices/*.json`.
- No orphaned ffmpeg processes remain after quitting.
