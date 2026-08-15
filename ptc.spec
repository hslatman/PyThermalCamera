# -*- mode: python ; coding: utf-8 -*-
import shutil, os, sys

# On macOS, capture runs through ffmpeg, so the binary has to travel with the app.
extraBinaries = []
if sys.platform == 'darwin':
    import imageio_ffmpeg
    extraBinaries.append((imageio_ffmpeg.get_ffmpeg_exe(), 'imageio_ffmpeg/binaries'))

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=extraBinaries,
    datas=[
        ('devices/TS001.json',          'devices')
        , ('devices/TS001.json',        'devices')
        , ('devices/TC001.json',        'devices')
        , ('devices/TC001tariq.json',   'devices') 
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='main',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    contents_directory='bin',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='main',
)

# Move files
dist_dir = os.path.join(DISTPATH, 'main')
src = os.path.join(dist_dir, 'bin', 'devices')
dst = os.path.join(dist_dir, 'devices')
if os.path.exists(src):
    if os.path.exists(dst):
        shutil.rmtree(dst)
    shutil.move(src, dst)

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
