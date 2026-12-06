"""Build the packaged Windows bridge from the current shared provider backend."""
import json
from pathlib import Path
import subprocess
import sys

electron = Path(__file__).resolve().parents[1]
root = electron.parent
runtime = root / "scripts"
helper = "codex-account-limits-helper.mjs"
resources = [argument for script in sorted(runtime.glob("codex-*.mjs"))
             for argument in ("--add-data", f"{script};scripts")]
dependencies = electron / "build/grok-probe"
subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--upgrade",
                "--target", str(dependencies), "-r", str(electron / "requirements-grok.txt")],
               cwd=electron, check=True)
for binary in (dependencies / "winpty").iterdir():
    if binary.suffix in {".exe", ".dll"}:
        resources.extend(("--add-binary", f"{binary};winpty"))
subprocess.run([
    sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir",
    "--name", "hub-provider", "--paths", str(root), "--paths", str(dependencies),
    "--distpath", str(electron / "build/backend"), "--workpath", str(electron / "build/work"),
    "--specpath", str(electron / "build"), *resources,
    str(electron / "bridge/main.py"),
], cwd=electron, check=True)
installed_helper = electron / "build/backend/hub-provider/_internal/scripts" / helper
probe = subprocess.run(["node", str(installed_helper)], capture_output=True, text=True, check=True, timeout=15)
result = json.loads(probe.stdout)
if result.get("ok") is not False or not str(result.get("error")).startswith("Usage:"):
    raise RuntimeError("The bundled Codex limits helper failed its startup check.")

