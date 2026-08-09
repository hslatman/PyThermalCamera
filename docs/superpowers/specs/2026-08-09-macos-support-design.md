# macOS Support for TS001/TC001 Capture — Design

**Date:** 2026-08-09
**Status:** Approved, ready for implementation planning
**Scope:** macOS as a first-class platform, alongside Windows and Linux.

## Problem

The program reads a 256x384 UVC video stream from the camera. The top half is the
visible image; the bottom half is raw 16-bit thermal data smuggled through a packed
YUV422 stream. Recovering temperatures requires the *unconverted* bytes.

On Windows and Linux this works because OpenCV's DSHOW/MSMF/V4L2 backends honour
`CAP_PROP_CONVERT_RGB = 0` and a `YUY2` FOURCC. On macOS it does not work at all.

## Findings

Measured on macOS 26.3 (Darwin 25.3.0), Apple Silicon, with a TS001 connected
(enumerated as `USB Camera`, VID `0x0BDA` / PID `0x5830`).

Note on the measurement environment: the project `venv` has `opencv-python`
5.0.0.93 installed, while `REQUIREMENTS.txt` pins `opencv-python<=4.13.0.92`. All
findings below were measured on 5.0.0.93. The AVFoundation backend's missing
`CAP_PROP_CONVERT_RGB` and `CAP_PROP_FOURCC` support is long-standing and applies to
4.x as well, so the conclusion holds for the pinned version — but implementation
should confirm the pin and the installed version are reconciled, since a stale venv
is otherwise an easy source of confusing results.

### 1. OpenCV's AVFoundation backend cannot deliver raw frames

With `opencv-python` 5.0.0.93, on the TS001:

| Call | Result |
|---|---|
| `cap.set(CAP_PROP_CONVERT_RGB, 0)` | `False` (rejected) |
| `cap.set(CAP_PROP_FOURCC, 'YUY2')` | `False` (rejected) |
| `cap.get(CAP_PROP_CONVERT_RGB)` | `-1.0` (unsupported) |
| `cap.set(CAP_PROP_FRAME_WIDTH/HEIGHT, 256/384)` | accepted, then ignored |
| `cap.read()` | `(1552, 1552, 3)` uint8 BGR |

The thermal half is destroyed inside OpenCV before application code sees it.
`_splitFrameData` would take the "converted frame" bail-out at
`src/controllers/thermalcameracontroller.py:289` on every frame. No combination of
property ordering rescues this; the macOS backend does not implement these controls.

**Therefore macOS needs a capture path that is not `cv2.VideoCapture`.**

### 2. The raw stream is fully reachable via AVFoundation

AVFoundation exposes the device's native modes:

```
256x192@25fps
256x384@25fps
```

Capturing `256x384` yields exactly 196608 bytes per frame (256 x 384 x 2), with the
thermal half intact.

### 3. macOS delivers UYVY, not YUY2

Decoding the thermal half of a real captured frame with the TS001's configured
`thermal_byte_order` of `LSB_BYTE_0` (`byte0 + (byte1 << 8)`) gives nonsense:

```
center = -15.99 C, min = -271.99 C, max = 736.02 C
```

Swapping the byte pairs gives a plausible room:

```
center = 23.85 C, min = 21.23 C, max = 34.04 C
```

macOS presents the packed pixel pairs byte-swapped relative to Windows/Linux
(`UYVY` = `U Y0 V Y1` versus `YUYV` = `Y0 U Y1 V`). This is a lossless reordering of
the same four bytes, so no thermal information is lost; it only has to be normalized.

### 4. Recording already works

`cv2.VideoWriter` with FOURCC `YUY2` and a `.avi` container opens and writes
correctly on macOS (verified: 3 frames at 256x384 produced a 448126-byte file).
`_record` needs no changes.

### 5. An ffmpeg binary is pip-installable and supports AVFoundation

`imageio-ffmpeg` ships `ffmpeg-macos-aarch64-v7.1`, which reports
`D  avfoundation    AVFoundation input device`. Capturing through it produced valid
frames decoding to `center = 23.73 C, min = 21.29 C, max = 34.48 C`. macOS support
therefore needs no Homebrew prerequisite; a system ffmpeg is an optional fallback.

## Approach

Capture on macOS runs **ffmpeg as a subprocess**, reading raw `uyvy422` frames from
its stdout.

Two alternatives were considered:

- **PyObjC + AVFoundation directly.** Technically the better fit: pure pip, no binary
  to bundle, native device enumeration, and a real permission API
  (`requestAccessForMediaType`) instead of pattern-matching ffmpeg's stderr. Rejected
  for now on cost (~200-300 lines of Objective-C bridging plus delegate/queue
  threading). Retained as Future Work.
- **PyAV.** Fewer lines than a subprocess, but its wheels bundle an ffmpeg built for
  decoding and `libavdevice`'s avfoundation input may not be compiled in. Unverified
  risk, no permission API, awkward device listing.

## Architecture

Capture moves out of `ThermalCameraController` into a new `src/capture/` package.

| Module | Responsibility |
|---|---|
| `framesource.py` | `FrameSource` abstract base: `open()`, `read()`, `release()`, `backendName` |
| `opencvsource.py` | Windows/Linux: existing capture logic behind the interface |
| `ffmpegsource.py` | macOS: ffmpeg subprocess, frame reassembly, UYVY to YUYV normalization |
| `ffmpegbinary.py` | Resolve the ffmpeg binary and report clearly when it is missing |
| `devicelist.py` | Parse ffmpeg's AVFoundation device listing for the `cameras` subcommand |
| `factory.py` | `createFrameSource(...)`, dispatching on `sys.platform` |

### The frame contract

`FrameSource.read()` returns a `(2H, W, 2)` uint8 array in **YUYV byte order** on
every platform, or `None` when no frame is available. `H` and `W` come from the
device JSON (`ir_resolution_height_px`, `ir_resolution_width_px`).

The macOS source performs the UYVY to YUYV swap internally
(`np.ascontiguousarray(frame[:, :, ::-1])`; negligible cost at 196 KB x 25 fps).

This is deliberate. The alternative — setting `thermal_byte_order` to `LSB_BYTE_1`
in `devices/TS001.json` — would decode correctly on macOS and **break the same file
on Windows**. The device JSON describes the camera, which is identical on every
operating system; the byte swap is an artifact of the macOS capture stack and
belongs in the macOS source. Normalizing at the source also leaves `_splitFrameData`,
`_rawFromBytes`, the byte-order plausibility warning, and the
`COLOR_YUV2BGR_YUYV` conversion at `src/controllers/guiController.py:509` working
unchanged, and keeps the upstream diff free of changes to shared device configs.

### Windows and Linux stay as they are

`opencvsource.py` receives the existing `_openCapture`, `_configureCapture` and
backend-probing logic moved verbatim — the backend preference lists, the five-attempt
priming loop, the layout validation, and the `RuntimeError` on failure. No behavioural
change, so the existing platforms remain untested-but-unaffected by this work.

`ThermalCameraController` keeps `_splitFrameData` (the OpenCV path still needs its
stride and layout handling; on macOS the array arrives already well-formed and passes
straight through) and all temperature and GUI logic. Its loop changes from
`self._cap.read()` to `source.read()`, and `while self._cap.isOpened()` becomes a
condition on the source.

## macOS runtime behaviour

### ffmpeg invocation

Arguments are derived from `DeviceInfo`, never hardcoded:

```
-f avfoundation
-pixel_format uyvy422
-video_size {W}x{2H}
-framerate {fps}
-i {device_index}
-f rawvideo -pix_fmt uyvy422 -
```

### Process management

Two threads, both required for correctness:

- **stdout reader.** Reassembles exactly `W * 2H * 2` bytes per frame across partial
  reads, and keeps only the *latest* frame in a one-slot buffer. Without drop-oldest
  semantics, any GUI hitch below 25 fps accumulates latency in the pipe indefinitely
  and the display drifts progressively behind reality.
- **stderr drain.** ffmpeg writes continuously to stderr; if it is not drained the
  pipe fills and ffmpeg deadlocks mid-stream. Output is logged at DEBUG, and the last
  ~20 lines are retained for error reporting.

`release()` terminates the process, joins both threads, and closes the pipes.

### Startup validation and permissions

`open()` waits up to 5 seconds for the first well-formed frame. If ffmpeg exits early
or no frame arrives, the retained stderr tail is matched to produce a specific
diagnosis:

| stderr signal | Message |
|---|---|
| `Input/output error`, `Operation not permitted` | Camera access denied. Grant access in System Settings > Privacy & Security > Camera. The permission attaches to the terminal application, not to Python. |
| `not supported by the device` | Wrong device index or wrong device JSON; echo the supported-modes list back to the user. |
| binary not found | `pip install imageio-ffmpeg`, or `brew install ffmpeg`, or pass `--ffmpeg-path`. |

Pattern-matching stderr is the weakest part of this approach and is the main reason
to prefer PyObjC later.

### ffmpeg binary resolution

In order: `--ffmpeg-path` argument, then `imageio-ffmpeg`'s bundled binary, then
`ffmpeg` on `PATH`. If none resolve, fail with the message above.

## CLI and environment

- New `cameras` subcommand. On macOS it lists AVFoundation video devices with their
  names and indices. On other platforms it prints that listing is not supported there
  yet, rather than pretending to work.
- New `--ffmpeg-path` global argument.
- `-i/--device-index` help text currently reads "VideoDevice index from OpenCV". It
  is amended to explain that on macOS this is the AVFoundation index, which is
  commonly not `0`.
- `EnvInfo` gains `isMac`, `isWindows` and `isLinux` derived from `sys.platform`,
  keeping the existing `isPi`.

## Testing

All tests are hardware-free and use `unittest`, matching the conventions in
`tests/test_temperature_calculations.py` (including its `sys.path` insertion of
`src/`).

Synthetic UYVY buffers with known byte patterns cover:

- frame reassembly from a byte buffer into `(2H, W, 2)`
- the UYVY to YUYV swap
- decoding a crafted buffer to an expected temperature in Celsius
- short/partial reads reassembled correctly, and EOF yielding `None`
- ffmpeg argument construction from a `DeviceInfo`
- AVFoundation device-list parsing, including names containing spaces and
  non-ASCII characters
- `createFrameSource` dispatch, with `sys.platform` monkeypatched

Synthetic buffers are preferred over a committed ~192 KB binary fixture: the
assertions stay readable and the upstream diff stays clean.

## Packaging and documentation

- `ptc.spec` gains a macOS `BUNDLE` with `NSCameraUsageDescription` in the Info.plist
  and the `imageio-ffmpeg` binary collected into the app. A subprocess inherits the
  responsible application's TCC grant, so a bundled ffmpeg works; note that modifying
  a signed bundle resets that grant.
- `REQUIREMENTS.txt` gains `imageio-ffmpeg`.
- `README.md` gains macOS in the Operating Systems and Hardware/Arch tables, a macOS
  setup section, `cameras` usage, and the camera-permission note.

## Explicitly unchanged

Video recording. `YUY2` into `.avi` was verified working on macOS, so `_record` and
the `VideoWriter` configuration are untouched.

## Future work

Replace the ffmpeg subprocess with **PyObjC + AVFoundation** (`AVCaptureSession`,
native format selection, `kCVPixelFormatType_422YpCbCr8`). This removes the external
binary, removes a process and its ~1-2 frames of buffering latency, and replaces
stderr pattern-matching with `requestAccessForMediaType` for authoritative permission
handling. The `FrameSource` interface is designed so this lands as one new module plus
a factory line, with no changes to the controller.
