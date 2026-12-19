"""Grok Build accounts: sign-in detection, the shared Grok allowance and the CLI/Desktop launchers.

Grok Build profiles are stored with the historical provider key "cursor"; every window shows them as Grok Build.
"""
from __future__ import annotations

from pathlib import Path
import shutil
import sqlite3
import subprocess

from ai_account_hub import core
from . import grok_usage
from .grok_login import linked_login

LINKS = (
    ("dashboard", "Grok Build dashboard", "https://grok.com/dashboard"),
    ("usage", "Grok Build usage", "https://grok.com/dashboard/usage"),
    ("billing", "Grok Billing", "https://grok.com/dashboard/billing"),
    ("bot", "Grok Bot usage and resets", "https://docs.grok.com/grok-bot/settings-and-notifications#use-a-usage-limit-reset"),
    ("docs", "Grok Build docs", "https://docs.grok.com/build/overview"),
)


def is_grok(row: dict) -> bool:
    return core.provider_key(row) == "cursor"


def display_name(row: dict) -> str:
    name = str(row.get("name") or "Account")
    if is_grok(row) and name.strip().casefold() == "cursor account":
        return "Grok Build Account"
    return name


def grok_desktop() -> Path | None:
    for base in (core.LOCALAPPDATA_ROOT / "Programs", core.PROGRAMFILES_ROOT):
        root = base / "cursor"
        marked = root / "resources/app/out/vs/glass/browser/media/grok-build-wordmark.png"
        app = root / "Cursor.exe"
        if app.is_file() and marked.is_file():
            return app
        app = base / "Grok Build/Grok Build.exe"
        if app.is_file():
            return app
    return None


def grok_cli() -> str | None:
    preferred = Path.home() / ".grok/bin/grok.exe"
    return str(preferred) if preferred.is_file() else shutil.which("grok.exe") or shutil.which("grok")


def update_login(row: dict) -> tuple[bool, str]:
    home = Path(row["codexHome"]).expanduser()
    _, _, cli, desktop = linked_login(home)
    cli_saved, desktop_saved = bool(cli), bool(desktop)
    identity = cli.get("email") or desktop.get("email") or ""
    same_identity = not cli_saved or not desktop_saved or (
        bool(cli.get("email")) and cli["email"].casefold() == desktop.get("email", "").casefold()
    )
    row["grokLogin"] = {"cli": cli_saved, "desktop": desktop_saved,
                        "differentAccounts": bool(cli.get("email") and desktop.get("email") and not same_identity)}
    row["accountEmail"] = identity
    # Grok Desktop caches the membership and keeps it after a plan lapses, so the plan the
    # CLI last showed (a paid allowance or the free plan's upgrade prompt) wins over that cache.
    reading = row.get("grokUsage") if isinstance(row.get("grokUsage"), dict) else {}
    row["accountPlan"] = str(reading.get("plan") or "") or (desktop.get("plan", "") if same_identity else "")
    row["lastLimitsError"] = ("Grok Build was not found." if not (grok_cli() or grok_desktop()) else
                              "" if cli_saved or desktop_saved else "Grok Build login not detected for this profile.")
    if not row.get("grokUsage") and not row.get("lastUsageError"):
        row["lastUsageError"] = "Refresh to read the shared Grok allowance."
    surfaces = "CLI and Desktop" if cli_saved and desktop_saved else "CLI" if cli_saved else "Desktop"
    return not row["lastLimitsError"], row["lastLimitsError"] or f"Grok Build {surfaces} login saved."


def refresh(row: dict, report=None) -> tuple[bool, str]:
    """Check the sign-ins and read the shared allowance from the Grok CLI's /usage view."""
    result = update_login(row)
    if not result[0]:
        return result
    cli_home, _, cli, _ = linked_login(Path(row["codexHome"]).expanduser())
    binary = grok_cli()
    reading = grok_usage.probe_grok_usage(binary, cli_home) if binary and cli else None
    if reading and reading.get("freePlan"):
        # No paid plan: Grok shows no allowance, and the Desktop's cached membership is stale.
        row.update(accountPlan="Free", grokUsage={"period": "", "plan": "Free", "used": None, "reset": "", "at": reading["at"]},
                   lastLimitsRefreshUtc=reading["at"], weeklyLimitUsedPercent="", weeklyLimitResetUtc="",
                   weeklyResetEstimateUtc="", weeklyResetEstimateSource="", shortLimitUsedPercent="", shortLimitResetUtc="",
                   lastUsageError="Grok Build's free plan shows no allowance in the CLI. Open Grok Usage to check it.")
        return True, "Grok Build is on the free plan."
    if reading:
        row.update(grokUsage=reading, lastLimitsRefreshUtc=reading["at"], lastUsageError="",
                   weeklyLimitUsedPercent=reading["used"], weeklyLimitResetUtc=reading["reset"],
                   weeklyResetEstimateUtc="", weeklyResetEstimateSource="",
                   weeklyLimitLabel=reading["period"].title(), shortLimitUsedPercent="", shortLimitResetUtc="")
        if reading.get("plan"):
            row["accountPlan"] = reading["plan"]
        try:
            core.record_profile_history(row, "grok-cli-usage")
        except (OSError, sqlite3.Error):
            if report:
                report("Grok Build history could not be saved. The latest allowance is still available.")
        return True, "Grok Build allowance refreshed."
    row["lastUsageError"] = ("Grok Build CLI did not return an allowance. Open Grok Usage to check the latest reading."
                             if cli else "Sign in to the linked Grok Build CLI to read its allowance.")
    # A reading whose reset has passed no longer says anything about the current window.
    stale = row.get("grokUsage") if isinstance(row.get("grokUsage"), dict) else None
    passed = core.parse_iso_datetime((stale or {}).get("reset"))
    if stale and passed is not None and passed <= core.dt.datetime.now(core.dt.timezone.utc):
        row["grokUsage"] = {**stale, "used": None, "reset": ""}
        row.update(weeklyLimitUsedPercent="", weeklyLimitResetUtc="")
    return result


def launch(row: dict, action: str, engine) -> tuple[bool, str]:
    """Open Grok Build Desktop, Grok Bot or the CLI (cli, login, device, logout) for this profile."""
    cli_home, desktop_home, _, _ = linked_login(Path(row["codexHome"]).expanduser())
    workspace = engine._workspace(row)
    if action == "desktop":
        target = grok_desktop()
        if not target:
            return False, "Grok Build Desktop was not found."
        subprocess.Popen([str(target), "--glass", "--user-data-dir", str(desktop_home)], cwd=workspace)
        return True, "Opened Grok Build with this profile's desktop folder."
    if action == "bot":
        target = core.PROGRAMFILES_ROOT / "Grok Bot/Grok Bot.exe"
        if not target.is_file():
            return False, "Grok Bot was not found."
        subprocess.Popen([str(target)], cwd=target.parent)
        return True, "Opened Grok Bot. Select your account in Grok Bot."
    if action in {"cli", "login", "device", "logout"}:
        binary = grok_cli()
        if not binary:
            return False, "Grok Build CLI was not found."
        args = {"cli": [], "logout": ["logout"], "login": ["login"], "device": ["login", "--device-auth"]}[action]
        script = "$env:GROK_HOME = " + core.quote_ps(cli_home) + "\n& " + core.quote_ps(binary)
        if args:
            script += " " + " ".join(args)
        ok = engine._cli("Grok Build", [binary, *args], {"GROK_HOME": str(cli_home)}, workspace, script)
        return ok, "Opened Grok Build CLI." if ok else "Grok Build CLI could not be opened."
    return False, "This action is available in Grok Build or Grok Bot."
