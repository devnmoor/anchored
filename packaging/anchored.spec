# PyInstaller spec for the desktop app.
#   pip install . pyinstaller && pyinstaller packaging/anchored.spec --noconfirm
# macOS -> dist/Anchored.app   Windows -> dist/Anchored.exe   Linux -> dist/Anchored
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

block_cipher = None
hidden = collect_submodules("anchored")
datas = []
try:  # webcam presence is optional; bundle OpenCV's face model when it's installed
    import cv2  # noqa: F401

    datas += collect_data_files("cv2", subdir="data")
    hidden += ["cv2"]
except ImportError:
    pass

a = Analysis(
    ["entry.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=["matplotlib", "pytest"],
    cipher=block_cipher,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

if sys.platform == "darwin":
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="Anchored",
        console=False,
        argv_emulation=False,
    )
    coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, name="Anchored")
    app = BUNDLE(
        coll,
        name="Anchored.app",
        bundle_identifier="com.devnmoor.anchored",
        info_plist={
            "CFBundleShortVersionString": "1.0.0",
            "NSHighResolutionCapable": True,
            "NSAppleEventsUsageDescription": (
                "Anchored checks which app is in front so it can notice when you drift "
                "and bring your work back."
            ),
            "NSCameraUsageDescription": (
                "Optional: Anchored can notice when you step away from the screen. "
                "Frames are analysed on this Mac and never saved or sent."
            ),
        },
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.zipfiles,
        a.datas,
        [],
        name="Anchored",
        console=sys.platform != "win32",
        upx=False,
    )
