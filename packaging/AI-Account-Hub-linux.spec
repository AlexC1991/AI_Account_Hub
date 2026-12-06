"""PyInstaller one-folder definition for the Linux standalone build.

Mirrors the Windows spec's resource layout (helper scripts, README, docs and
screenshots next to the package) so ``platform_adapter.app_resource`` resolves
the same relative paths from ``sys._MEIPASS``. Windows-only metadata (icon
resource, version-info file) is omitted; Linux gets its icon and desktop entry
from ``packaging/linux`` via ``scripts/build-linux.sh``.
"""

from pathlib import Path


ROOT = Path(SPECPATH).resolve().parent
PUBLIC_DOCS = (
    "ANTIGRAVITY_ACCOUNT_SETUP.md",
    "ARCHITECTURE.md",
    "CLAUDE_ACCOUNT_SETUP.md",
    "CODEX_ACCOUNT_SETUP.md",
    "COMMUNITY_TELEMETRY_SECURITY_PLAN.md",
    "GROK_BUILD_ACCOUNT_SETUP.md",
    "PORTING_MACOS_LINUX.md",
    "PROVIDER_DISCOVERY.md",
    "REAL_WORLD_USAGE_ANALYTICS.md",
)
PUBLIC_SCREENSHOTS = (
    "README.md",
    "community-sharing.png",
    "dashboard.png",
    "day-detail.png",
    "signal-rail.png",
    "statistics-compare.png",
    "statistics-community.png",
    "statistics-models.png",
    "statistics-overview.png",
    "statistics-productivity.png",
    "tray-widget.png",
)

datas = [
    (str(ROOT / "ai_account_hub" / "assets"), "ai_account_hub/assets"),
    (str(ROOT / "scripts" / "codex-account-limits-helper.mjs"), "scripts"),
    (str(ROOT / "scripts" / "codex-rate-limit-normalizer.mjs"), "scripts"),
    (str(ROOT / "README.md"), "."),
    (str(ROOT / "RELEASE_NOTES.md"), "."),
    (str(ROOT / "LICENSE"), "."),
]
datas.extend((str(ROOT / "docs" / name), "docs") for name in PUBLIC_DOCS)
datas.extend((str(ROOT / "screenshots" / name), "screenshots") for name in PUBLIC_SCREENSHOTS)

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    # Imported lazily by the Linux secure-storage adapter.
    hiddenimports=["secretstorage", "jeepney", "jeepney.io.blocking"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pkg_resources", "pytest", "setuptools", "tkinter", "PIL"],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AI-Account-Hub",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="AI-Account-Hub",
)
