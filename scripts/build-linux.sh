#!/usr/bin/env bash
# Build the Linux standalone AI Account Hub:
#   1. PyInstaller one-folder bundle (packaging/AI-Account-Hub-linux.spec)
#   2. frozen --smoke-test (imports, version, bundled helper/assets/docs)
#   3. private-data audit of the bundle
#   4. release/linux/AI-Account-Hub-<version>-linux-x86_64.tar.gz
#   5. release/linux/AI-Account-Hub-<version>-x86_64.AppImage (appimagetool)
#
# Usage: scripts/build-linux.sh [--install-deps] [--no-appimage]
#
# Environment:
#   PYTHON              interpreter used to create the build venv (python3)
#   AI_HUB_BUILD_VENV   build virtualenv (default: .venv-build)
#   APPIMAGETOOL        existing appimagetool; otherwise the official release is
#                       downloaded once into ~/.cache/ai-account-hub-build
#   APPIMAGE_RUNTIME    existing type2 runtime file (same cache otherwise)
set -euo pipefail

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"

INSTALL_DEPS=0
BUILD_APPIMAGE=1
for argument in "$@"; do
  case "$argument" in
    --install-deps) INSTALL_DEPS=1 ;;
    --no-appimage) BUILD_APPIMAGE=0 ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    *) echo "Unknown option: $argument" >&2; exit 2 ;;
  esac
done

PYTHON=${PYTHON:-python3}
VENV=${AI_HUB_BUILD_VENV:-"$ROOT/.venv-build"}
ARCH=$(uname -m)
BUILD_ROOT="$ROOT/build/linux"
DIST_ROOT="$BUILD_ROOT/dist"
BUNDLE="$DIST_ROOT/AI-Account-Hub"
APPDIR="$BUILD_ROOT/AppDir"
RELEASE_ROOT="$ROOT/release/linux"
TOOL_CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/ai-account-hub-build"

log() { printf '==> %s\n' "$*"; }
fail() { printf 'error: %s\n' "$*" >&2; exit 1; }

# --- build environment ---------------------------------------------------
if [ ! -x "$VENV/bin/python" ]; then
  log "Creating build virtualenv $VENV"
  if command -v uv >/dev/null 2>&1; then
    uv venv --quiet --python "$PYTHON" "$VENV"
  else
    "$PYTHON" -m venv "$VENV"
  fi
  INSTALL_DEPS=1
fi
if [ "$INSTALL_DEPS" = 1 ]; then
  log "Installing runtime + build requirements"
  if command -v uv >/dev/null 2>&1; then
    uv pip install --quiet --python "$VENV/bin/python" -r requirements.txt -r requirements-build.txt
  else
    "$VENV/bin/python" -m pip install --upgrade pip
    "$VENV/bin/python" -m pip install -r requirements.txt -r requirements-build.txt
  fi
fi
PY="$VENV/bin/python"
"$PY" -c 'import PyInstaller, PySide6, cryptography, secretstorage' \
  || fail "build venv is missing dependencies; rerun with --install-deps"

VERSION=$("$PY" -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])")
[ -n "$VERSION" ] || fail "could not read the version from pyproject.toml"
log "AI Account Hub $VERSION ($ARCH)"

# --- PyInstaller bundle --------------------------------------------------
"$PY" -m compileall -q ai_account_hub main.py
rm -rf "$DIST_ROOT"
mkdir -p "$BUILD_ROOT" "$RELEASE_ROOT"
"$PY" -m PyInstaller --clean --noconfirm --log-level WARN \
  --distpath "$DIST_ROOT" \
  --workpath "$BUILD_ROOT/pyinstaller" \
  packaging/AI-Account-Hub-linux.spec
[ -x "$BUNDLE/AI-Account-Hub" ] || fail "PyInstaller did not create $BUNDLE/AI-Account-Hub"
# Human-readable release files beside the executable (also bundled in _internal).
cp README.md RELEASE_NOTES.md LICENSE "$BUNDLE/"

# --- smoke test ----------------------------------------------------------
SMOKE_ROOT=$(mktemp -d)
trap 'rm -rf "$SMOKE_ROOT"' EXIT
log "Frozen smoke test"
AI_HUB_EXPECTED_VERSION="$VERSION" AI_HUB_LAUNCHER_ROOT="$SMOKE_ROOT/root" \
  HOME="$SMOKE_ROOT/home" QT_QPA_PLATFORM=offscreen \
  "$BUNDLE/AI-Account-Hub" --smoke-test \
  || fail "frozen executable smoke test failed ($?)"

for required in \
  _internal/scripts/codex-account-limits-helper.mjs \
  _internal/scripts/codex-rate-limit-normalizer.mjs \
  _internal/ai_account_hub/assets/hub-icon.png \
  _internal/README.md \
  _internal/docs/CLAUDE_ACCOUNT_SETUP.md \
  _internal/PySide6/Qt/plugins/platforms/libqwayland.so \
  _internal/PySide6/Qt/plugins/platforms/libqxcb.so \
  _internal/PySide6/Qt/plugins/wayland-shell-integration/libxdg-shell.so; do
  [ -e "$BUNDLE/$required" ] || fail "bundle is missing $required"
done

if ! ls "$BUNDLE/_internal"/libxcb-cursor.so* >/dev/null 2>&1; then
  printf 'warning: %s\n%s\n%s\n' "libxcb-cursor is not bundled (not installed on this build host)." \
    "         The build runs on Wayland; X11/XWayland sessions need the target's" \
    "         libxcb-cursor0 package, or install it here before building to bundle it." >&2
fi

# --- private-data audit --------------------------------------------------
log "Auditing bundle for private data"
FORBIDDEN=$(find "$BUNDLE" \( \
    -name profiles.json -o -name auth.json -o -name 'provider-discovery.json' \
    -o -name 'community-identity.json' -o -name 'Cookies' -o -name 'Local State' \
    -o -name 'Local Storage' -o -name 'IndexedDB' -o -name 'Session Storage' \
    -o -name '*.sqlite3' -o -name '*.log' -o -name '.claude' -o -name '.codex' \
    -o -name '.codex-accounts' -o -name '.codex-account-launcher' -o -name '.ai-account-hub' \
    -o -name 'claude_desktop_config.json' -o -name 'buddy-tokens.json' -o -name '.env' \
    -o -name '.dev.vars' -o -name 'conftest.py' -o -name 'tests' -o -name 'local-docs' \
    -o -name 'work' -o -name 'prototypes' -o -name 'Network' \
  \) -print)
[ -z "$FORBIDDEN" ] || fail "private or development data found in bundle:
$FORBIDDEN"
if grep -rIl --exclude-dir=PySide6 -e "$HOME" "$BUNDLE/_internal/ai_account_hub" \
    "$BUNDLE/_internal/docs" "$BUNDLE/_internal/scripts" 2>/dev/null; then
  fail "bundle resources reference the build user's home directory"
fi

# --- tarball -------------------------------------------------------------
TARBALL="$RELEASE_ROOT/AI-Account-Hub-$VERSION-linux-$ARCH.tar.gz"
log "Writing $TARBALL"
mkdir -p "$BUNDLE/share/applications" "$BUNDLE/share/icons/hicolor/256x256/apps"
cp packaging/linux/ai-account-hub.desktop "$BUNDLE/share/applications/"
cp ai_account_hub/assets/hub-icon.png "$BUNDLE/share/icons/hicolor/256x256/apps/ai-account-hub.png"
tar -C "$DIST_ROOT" -czf "$TARBALL" AI-Account-Hub

# --- AppImage ------------------------------------------------------------
fetch() {  # url destination
  mkdir -p "$(dirname "$2")"
  if [ ! -s "$2" ]; then
    log "Downloading $(basename "$2") from $1"
    curl -fL --retry 3 -o "$2.part" "$1"
    mv "$2.part" "$2"
  fi
  chmod +x "$2"
}

if [ "$BUILD_APPIMAGE" = 1 ]; then
  TOOL=${APPIMAGETOOL:-"$TOOL_CACHE/appimagetool-$ARCH.AppImage"}
  RUNTIME=${APPIMAGE_RUNTIME:-"$TOOL_CACHE/runtime-$ARCH"}
  [ -n "${APPIMAGETOOL:-}" ] || fetch \
    "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-$ARCH.AppImage" "$TOOL"
  [ -n "${APPIMAGE_RUNTIME:-}" ] || fetch \
    "https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-$ARCH" "$RUNTIME"

  log "Assembling AppDir"
  rm -rf "$APPDIR"
  mkdir -p "$APPDIR/usr/lib" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
  cp -a "$BUNDLE" "$APPDIR/usr/lib/ai-account-hub"
  rm -rf "$APPDIR/usr/lib/ai-account-hub/share"
  install -m 0755 packaging/linux/AppRun "$APPDIR/AppRun"
  install -m 0644 packaging/linux/ai-account-hub.desktop "$APPDIR/ai-account-hub.desktop"
  install -m 0644 packaging/linux/ai-account-hub.desktop "$APPDIR/usr/share/applications/ai-account-hub.desktop"
  install -m 0644 ai_account_hub/assets/hub-icon.png "$APPDIR/ai-account-hub.png"
  install -m 0644 ai_account_hub/assets/hub-icon.png "$APPDIR/usr/share/icons/hicolor/256x256/apps/ai-account-hub.png"
  ln -sf ai-account-hub.png "$APPDIR/.DirIcon"

  APPIMAGE="$RELEASE_ROOT/AI-Account-Hub-$VERSION-$ARCH.AppImage"
  rm -f "$APPIMAGE"
  log "Writing $APPIMAGE"
  # Extract-and-run works without FUSE (containers, CI, no libfuse2).
  ARCH="$ARCH" APPIMAGE_EXTRACT_AND_RUN=1 VERSION="$VERSION" \
    "$TOOL" --no-appstream --runtime-file "$RUNTIME" "$APPDIR" "$APPIMAGE"
  [ -x "$APPIMAGE" ] || fail "appimagetool did not create $APPIMAGE"

  log "AppImage smoke test"
  AI_HUB_EXPECTED_VERSION="$VERSION" AI_HUB_LAUNCHER_ROOT="$SMOKE_ROOT/root" \
    HOME="$SMOKE_ROOT/home" QT_QPA_PLATFORM=offscreen APPIMAGE_EXTRACT_AND_RUN=1 \
    "$APPIMAGE" --smoke-test || fail "AppImage smoke test failed ($?)"
fi

# --- checksums -----------------------------------------------------------
(
  cd "$RELEASE_ROOT"
  sha256sum -- *"$VERSION"* 2>/dev/null | grep -v '\.sha256' > "AI-Account-Hub-$VERSION-linux-$ARCH.sha256.txt"
  cat "AI-Account-Hub-$VERSION-linux-$ARCH.sha256.txt"
)
log "Done: $RELEASE_ROOT"
