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
    """
    One video capture device as reported by AVFoundation.
    """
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
