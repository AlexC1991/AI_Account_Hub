"""Backend engine for the Qt port.

The whole point: reuse the existing, working logic rather than reimplement it.
`hub_core` (imported via ``ai_account_hub.core``) holds a large library of pure, non-UI
functions (limit parsing, profile state, history, discovery, launch helpers,
provider probes). This engine re-ports only the handful of thin *methods* that
were entangled with the old Tk god-class (the subprocess probe + refresh
methods, which just call run_capture + hub_core helpers).

Everything here is Tk-free and runs on a worker thread so the Qt UI never
blocks.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import tempfile
import threading
from pathlib import Path

from ai_account_hub import core as L
from ai_account_hub.providers import grok
from ai_account_hub import platform_adapter

_logger = logging.getLogger(__name__)

# `claude -p /usage` reads the last week of local Claude sessions before it answers:
# about 30 seconds for 5 GB of them, and longer while the disk is busy.
CLAUDE_USAGE_TIMEOUT = 150


from ai_account_hub.engine_claude_desktop import _ClaudeDesktopMixin


class HubEngine(_ClaudeDesktopMixin):
    # Refresh/reset helpers and Desktop switching can be launched from separate
    # Qt workers.  They must never move an auth cache while another Hub-owned
    # process is reading or refreshing it.
    _codex_operation_lock = threading.RLock()

    def __init__(self) -> None:
        self.codex_cli_path = ""
        self.codex_desktop_path = ""
        self.node_path = ""
        self.claude_desktop_path = ""
        self.claude_code_path = ""
        self.cursor_desktop_path = ""
        self.cursor_cli_path = ""
        self.cursor_agent_path = ""
        self.antigravity_desktop_path = ""
        self.antigravity_cli_path = ""
        self.codex_cli_error = ""
        self.node_error = ""
        self.antigravity_cli_diagnostics: dict = {}
        self.discover_tools()

    # ---------- discovery (mirrors legacy._discover_tools path extraction) ----------
    def discover_tools(self) -> None:
        try:
            from ai_account_hub.core import provider_discovery

            report = provider_discovery.discover_provider_tools()
            providers = report.get("providers") if isinstance(report.get("providers"), dict) else {}
            support = report.get("support") if isinstance(report.get("support"), dict) else {}

            def path_for(provider: str, slot: str) -> str:
                pmap = providers.get(provider) if isinstance(providers.get(provider), dict) else {}
                target = pmap.get(slot) if isinstance(pmap.get(slot), dict) else {}
                return str(target.get("path") or "") if target.get("found") else ""

            self.codex_cli_path = path_for("codex", "cli")
            self.codex_desktop_path = path_for("codex", "desktop")
            self.claude_desktop_path = path_for("claude", "desktop")
            self.claude_code_path = path_for("claude", "cli")
            self.cursor_desktop_path = path_for("cursor", "desktop")
            self.cursor_cli_path = path_for("cursor", "cli")
            self.cursor_agent_path = path_for("cursor", "agent")
            self.antigravity_desktop_path = path_for("antigravity", "desktop")
            self.antigravity_cli_path = path_for("antigravity", "cli")
            node = support.get("node") if isinstance(support.get("node"), dict) else {}
            self.node_path = str(node.get("path") or "") if node.get("found") else ""
        except Exception:
            # fall back to legacy's targeted locators
            self.codex_cli_path = _safe(L.locate_codex_cli)
            self.codex_desktop_path = ""
            self.node_path = _safe(L.locate_node)
            self.claude_desktop_path = _safe(L.locate_claude_desktop_path)
            self.claude_code_path = _safe(L.locate_claude_code_path)
            self.cursor_desktop_path = _safe(L.locate_cursor_desktop_path)
            self.cursor_cli_path = _safe(L.locate_cursor_cli_path)
            self.cursor_agent_path = _safe(L.locate_cursor_agent)
            self.antigravity_desktop_path = _safe(L.locate_antigravity_desktop_path)
            self.antigravity_cli_path = _safe(L.locate_antigravity_cli_path)
        self.codex_cli_error = "" if self.codex_cli_path else "Codex CLI was not found."
        self.node_error = "" if self.node_path else "Node.js was not found."
        try:
            self.antigravity_cli_diagnostics = L.antigravity_cli_diagnostics(self.antigravity_cli_path)
        except Exception:
            self.antigravity_cli_diagnostics = {}

    # ---------- ported probe methods (thin, run_capture-based) ----------
    def _run_claude_capture(self, profile: dict, args: list[str], timeout: int = 90, redacted: bool = True) -> str:
        if not self.claude_code_path:
            return "Claude Code CLI not found."
        workspace = Path(str(profile.get("workspace") or L.DEFAULT_WORKSPACE))
        workspace.mkdir(parents=True, exist_ok=True)
        process = L.run_capture(
            self.claude_code_path, args, workspace,
            env={"CLAUDE_CONFIG_DIR": str(L.claude_profile_home(profile))}, timeout=timeout,
        )
        parts = [f"Exit code: {process.returncode}"]
        if process.stdout.strip():
            parts.append(process.stdout.strip())
        if process.stderr.strip():
            parts.append(process.stderr.strip())
        output = "\n\n".join(parts)
        return L.redact_auth_output(output) if redacted else output

    def _run_claude_auth_status(self, profile: dict | None = None) -> str:
        target = profile or {"workspace": str(L.DEFAULT_WORKSPACE)}
        return self._run_claude_capture(target, ["auth", "status"], timeout=45)

    def _run_claude_usage_probe(self, profile: dict) -> dict:
        if not self.claude_code_path:
            return {"ok": False, "error": "Claude Code CLI not found."}
        workspace = Path(str(profile.get("workspace") or L.DEFAULT_WORKSPACE))
        workspace.mkdir(parents=True, exist_ok=True)
        process = L.run_capture(
            self.claude_code_path, ["-p", "/usage", "--output-format", "json"], workspace,
            env={"CLAUDE_CONFIG_DIR": str(L.claude_profile_home(profile))}, timeout=CLAUDE_USAGE_TIMEOUT,
        )
        stdout, stderr = process.stdout.strip(), process.stderr.strip()
        if process.returncode != 0:
            return {"ok": False, "error": L.redact_auth_output(stderr or stdout or "Claude usage probe failed.")}
        try:
            payload = json.loads(stdout)
        except json.JSONDecodeError:
            return {"ok": False, "error": L.redact_auth_output(stdout or stderr or "non-JSON usage output.")}
        usage_text = str(payload.get("result") or "")
        return {"ok": True, "raw": L.redact_auth_output(usage_text), "parsed": L.parse_claude_usage_text(usage_text)}

    def _cursor_agent_json(self, args: list[str], timeout: int = 15) -> dict:
        if not self.cursor_agent_path:
            return {}
        L.DEFAULT_WORKSPACE.mkdir(parents=True, exist_ok=True)
        try:
            process = L.run_capture(self.cursor_agent_path, args, L.DEFAULT_WORKSPACE, timeout=timeout)
        except Exception as error:
            return {"error": str(error)}
        output = process.stdout.strip() or process.stderr.strip()
        if not output:
            return {"exitCode": process.returncode}
        try:
            payload = json.loads(output)
        except json.JSONDecodeError:
            return {"exitCode": process.returncode, "raw": L.redact_auth_output(output)}
        return payload if isinstance(payload, dict) else {"value": payload}

    def _cursor_cli_version(self) -> str:
        if not self.cursor_cli_path:
            return ""
        try:
            process = L.run_capture(self.cursor_cli_path, ["--version"], L.DEFAULT_WORKSPACE, timeout=15)
        except Exception:
            return ""
        return next((line.strip() for line in process.stdout.splitlines() if line.strip()), "")

    # ---------- refresh dispatch (ported from the god-class methods) ----------
    def refresh_profile(self, profile: dict) -> dict:
        provider = L.provider_key(profile)
        if provider == "claude":
            return self._refresh_claude(profile)
        if provider == "cursor":
            return self._refresh_cursor(profile)
        if provider == "antigravity":
            return self._refresh_antigravity(profile)
        if provider != "codex":
            profile["lastLimitsRefreshUtc"] = L.iso_utc_now()
            profile["lastLimitsError"] = f"{L.provider_label(profile)} refresh is not wired yet."
            return {"ok": False, "error": profile["lastLimitsError"]}
        return self._refresh_codex(profile)

    def _refresh_codex(self, profile: dict) -> dict:
        with self._codex_operation_lock:
            return self._refresh_codex_locked(profile)

    def _refresh_codex_locked(self, profile: dict) -> dict:
        if not self.node_path:
            raise RuntimeError(self.node_error or "Node.js was not found.")
        if not self.codex_cli_path:
            raise RuntimeError(self.codex_cli_error or "codex.exe was not found.")
        if not L.HELPER_PATH.exists():
            raise RuntimeError(f"Missing limits helper: {L.HELPER_PATH}")
        codex_home = self._codex_runtime_home(profile)
        L.ensure_file_credential_store({"codexHome": str(codex_home), "workspace": str(profile.get("workspace") or L.DEFAULT_WORKSPACE)})
        workspace = Path(str(profile.get("workspace") or L.DEFAULT_WORKSPACE))
        workspace.mkdir(parents=True, exist_ok=True)
        process = L.run_capture(
            self.node_path,
            [str(L.HELPER_PATH), self.codex_cli_path, str(codex_home), str(workspace), "read"],
            workspace, timeout=45,
        )
        stdout = process.stdout.strip()
        if not stdout:
            raise RuntimeError(process.stderr.strip() or "No output from limits helper.")
        result = json.loads(stdout)
        L.set_profile_limits_from_result(profile, result)
        return result

    def _refresh_claude(self, profile: dict) -> dict:
        if L.claude_desktop_only(profile):
            status = self.claude_desktop_state_status(profile)
            ready = status.get("state") == "ready"
            profile["lastLimitsRefreshUtc"] = L.iso_utc_now()
            profile["lastLimitsError"] = "" if ready else str(status.get("detail") or "Claude Desktop login not captured.")
            profile["lastUsageError"] = (
                "Claude Desktop-only account. Claude Code limits and usage are unavailable."
            )
            profile["accountType"] = "Claude Desktop"
            profile["shortLimitUsedPercent"] = ""
            profile["shortLimitResetUtc"] = ""
            profile["weeklyLimitUsedPercent"] = ""
            profile["weeklyLimitResetUtc"] = ""
            profile["weeklyResetEstimateUtc"] = ""
            profile["limitReachedType"] = ""
            profile["usageDailyBuckets"] = []
            profile["usageSummary"] = {
                "desktopOnly": True,
                "desktopReady": ready,
                "desktopSummary": status.get("detail") or status.get("label") or "",
                "claudeAuthStatus": {"loggedIn": False, "source": "desktop-only"},
            }
            return {
                "ok": ready,
                "provider": "claude",
                "desktopOnly": True,
                "error": "" if ready else profile["lastLimitsError"],
            }
        cli_status = self._run_claude_auth_status(profile)
        auth_info = L.parse_claude_auth_status_text(cli_status)
        usage_probe = self._run_claude_usage_probe(profile)
        usage_parsed = usage_probe.get("parsed") if usage_probe.get("ok") and isinstance(usage_probe.get("parsed"), dict) else {}
        desktop = {
            "ready": False,
            "summary": "Claude Desktop status is unavailable.",
            "sessionExpires": "",
        }
        try:
            desktop.update(L.claude_desktop_login_status())
        except Exception as error:
            # Claude Desktop is an optional companion for Claude Code profiles.
            # Its local state can be absent, locked, or mid-update while the CLI
            # remains fully authenticated and capable of reporting usage.
            _logger.warning("Claude Desktop status probe failed; continuing with Claude Code", exc_info=True)
            desktop["summary"] = f"Claude Desktop status unavailable: {error}"
        previous_summary = profile.get("usageSummary") if isinstance(profile.get("usageSummary"), dict) else {}
        daily_buckets = L.build_claude_usage_buckets(L.claude_profile_home(profile) / "projects")
        profile["lastLimitsRefreshUtc"] = L.iso_utc_now()
        profile["accountPlan"] = str(auth_info.get("subscriptionType") or "")
        profile["accountPlanStatus"] = ""
        profile["accountType"] = str(auth_info.get("authMethod") or auth_info.get("apiProvider") or "")
        profile["accountName"] = str(auth_info.get("orgName") or "")
        profile["accountEmail"] = str(auth_info.get("email") or "")
        session_used = usage_parsed.get("sessionUsedPercent") if isinstance(usage_parsed, dict) else None
        weekly_used = usage_parsed.get("weeklyUsedPercent") if isinstance(usage_parsed, dict) else None
        profile["shortLimitLabel"] = "5h"
        profile["weeklyLimitLabel"] = "Weekly"
        if session_used is not None:
            profile["shortLimitUsedPercent"] = str(session_used)
        if weekly_used is not None:
            profile["weeklyLimitUsedPercent"] = str(weekly_used)
        profile["resetCreditsAvailable"] = ""
        if session_used is not None or weekly_used is not None:
            reached = ""
            if session_used is not None and float(session_used) >= 100:
                reached = "Claude session limit"
            if weekly_used is not None and float(weekly_used) >= 100:
                reached = "Claude weekly limit"
            profile["limitReachedType"] = reached
        session_reset = str(usage_parsed.get("sessionResetUtc") or "")
        api_document = L.read_claude_usage_api(L.claude_profile_home(profile))
        api_usage = L.summarize_claude_usage_api(api_document) if api_document else None
        if api_usage:
            # The CLI text leaves the 5-hour reset out while the session is unused.
            session_reset = session_reset or api_usage["session"]["resetUtc"]
            if not usage_parsed.get("weeklyResetUtc") and api_usage["weekly"]["resetUtc"]:
                usage_parsed = {**usage_parsed, "weeklyResetUtc": api_usage["weekly"]["resetUtc"]}
            if api_usage["resetsAvailable"] is not None:
                profile["resetCreditsAvailable"] = str(api_usage["resetsAvailable"])
        if session_reset:
            profile["shortLimitResetUtc"] = session_reset
        # Always re-resolve the weekly reset on refresh so it never displays a
        # stale saved date: CLI-reported value → estimate from recent usage →
        # cleared if a stored estimate has already elapsed.
        weekly_reset, weekly_source = L.resolve_claude_weekly_reset(
            str(usage_parsed.get("weeklyResetUtc") or ""),
            daily_buckets,
            str(profile.get("weeklyResetEstimateUtc") or ""),
        )
        profile["weeklyLimitResetUtc"] = weekly_reset
        profile["weeklyResetEstimateUtc"] = weekly_reset
        profile["weeklyResetEstimateSource"] = weekly_source
        profile["usageDailyBuckets"] = daily_buckets
        recent_tokens = sum(int(bucket.get("tokens") or 0) for bucket in daily_buckets[-7:])
        recent_messages = sum(int(bucket.get("messageCount") or 0) for bucket in daily_buckets[-7:])
        profile["usageSummary"] = {
            "desktopReady": desktop.get("ready"),
            "desktopSummary": desktop.get("summary"),
            "cliStatus": cli_status.strip(),
            "claudeAuthStatus": auth_info,
            "subscriptionType": auth_info.get("subscriptionType") or "",
            "authMethod": auth_info.get("authMethod") or "",
            "apiProvider": auth_info.get("apiProvider") or "",
            "sessionExpires": desktop.get("sessionExpires"),
            "claudeUsageStatus": usage_probe.get("raw") or "",
            "claudeUsageError": usage_probe.get("error") or "",
            "claudeWeeklyModelUsage": usage_parsed.get("weeklyModelUsedPercent") or {},
            "lastRateLimitEvent": previous_summary.get("lastRateLimitEvent") or {},
            "last7dTokens": recent_tokens,
            "last7dMessages": recent_messages,
            "claudeUsageApi": api_usage or previous_summary.get("claudeUsageApi") or {},
        }
        profile["lastUsageError"] = str(usage_probe.get("error") or "")
        if bool(auth_info.get("loggedIn")):
            profile["lastLimitsError"] = ""
            return {"ok": True, "provider": "claude"}
        profile["lastLimitsError"] = "Claude Code CLI is not logged in."
        return {"ok": False, "provider": "claude", "error": profile["lastLimitsError"]}

    def _refresh_cursor(self, profile: dict) -> dict:
        """Grok Build (stored as "cursor"): sign-ins plus the allowance from the Grok CLI's /usage view."""
        before = profile.get("lastLimitsRefreshUtc")
        ok, message = grok.refresh(profile)
        if profile.get("lastLimitsRefreshUtc") == before:
            profile["lastLimitsRefreshUtc"] = L.iso_utc_now()
        return {"ok": ok, "provider": "cursor", **({} if ok else {"error": message})}

    def _refresh_antigravity(self, profile: dict) -> dict:
        # The agy CLI is the source of truth, like Codex and Claude Code: `agy usage --json`
        # gives the allowance and agy's log names the signed-in account. The desktop app's
        # state database is only read when agy is not installed.
        if self.antigravity_cli_path:
            return self._refresh_antigravity_cli(profile)
        status = L.antigravity_local_account_status()
        version = L.windows_file_version(self.antigravity_desktop_path)
        cli_probe = self.antigravity_cli_diagnostics or L.antigravity_cli_diagnostics(self.antigravity_cli_path)
        profile["antigravityPrintTimeout"] = L.normalize_antigravity_print_timeout(profile.get("antigravityPrintTimeout"))
        profile["lastLimitsRefreshUtc"] = L.iso_utc_now()
        profile["accountName"] = str(status.get("name") or "")
        profile["accountEmail"] = str(status.get("email") or "")
        profile["accountPlan"] = str(status.get("plan") or "")
        profile["accountPlanStatus"] = str(status.get("status") or "")
        profile["accountType"] = str(status.get("accountType") or "")
        profile["providerVersion"] = version
        profile["usageSummary"] = {
            "providerVersion": version,
            "desktopPath": self.antigravity_desktop_path,
            "cliPath": self.antigravity_cli_path,
            "cliState": str(cli_probe.get("state") or ""),
            "cliLabel": L.antigravity_cli_label(cli_probe),
            "cliDetail": str(cli_probe.get("detail") or ""),
            "cliVersion": str(cli_probe.get("version") or ""),
            "printTimeout": profile["antigravityPrintTimeout"],
            "accountSummary": status.get("summary") or "",
            "profileUrl": status.get("profileUrl") or "",
        }
        profile["lastUsageError"] = "Antigravity quota is not reliably exposed yet."
        if not self.antigravity_desktop_path and not self.antigravity_cli_path:
            profile["lastLimitsError"] = "Antigravity is not installed."
            return {"ok": False, "provider": "antigravity", "error": profile["lastLimitsError"]}
        if not status.get("ready"):
            profile["lastLimitsError"] = str(status.get("summary") or "Antigravity login not detected.")
            return {"ok": False, "provider": "antigravity", "error": profile["lastLimitsError"]}
        profile["lastLimitsError"] = ""
        return {"ok": True, "provider": "antigravity"}

    def _refresh_antigravity_cli(self, profile: dict) -> dict:
        cli_probe = self.antigravity_cli_diagnostics or L.antigravity_cli_diagnostics(self.antigravity_cli_path)
        usage = L.antigravity_cli_usage(self.antigravity_cli_path)
        profile["lastLimitsRefreshUtc"] = L.iso_utc_now()
        profile["providerVersion"] = str(cli_probe.get("version") or "")
        email = L.antigravity_cli_account()
        if email:
            profile["accountEmail"] = email
        profile["accountType"] = "Antigravity CLI"
        summary = {
            "source": "agy-cli",
            "cliPath": self.antigravity_cli_path,
            "cliState": str(cli_probe.get("state") or ""),
            "cliLabel": L.antigravity_cli_label(cli_probe),
            "cliVersion": str(cli_probe.get("version") or ""),
            "quotaGroups": usage.get("groups") or [],
        }
        profile["usageSummary"] = summary
        if not usage.get("ok"):
            profile["lastLimitsError"] = str(usage.get("error") or "agy usage returned no allowance.")
            profile["lastUsageError"] = profile["lastLimitsError"]
            return {"ok": False, "provider": "antigravity", "error": profile["lastLimitsError"]}
        buckets = [bucket for group in usage["groups"] for bucket in group["buckets"]]
        # Several model groups can each have their own allowance: show the one closest to its limit.
        weekly = [bucket for bucket in buckets if bucket["window"] == "weekly"]
        short = [bucket for bucket in buckets if bucket["window"] not in {"weekly", "monthly"}]
        if weekly:
            worst = max(weekly, key=lambda bucket: bucket["usedPercent"])
            profile["weeklyLimitUsedPercent"] = str(worst["usedPercent"])
            profile["weeklyLimitResetUtc"] = worst["resetUtc"]
            profile["weeklyLimitLabel"] = "Weekly"
        else:
            profile["weeklyLimitUsedPercent"] = ""
            profile["weeklyLimitResetUtc"] = ""
        if short:
            worst = max(short, key=lambda bucket: bucket["usedPercent"])
            profile["shortLimitUsedPercent"] = str(worst["usedPercent"])
            profile["shortLimitResetUtc"] = worst["resetUtc"]
            profile["shortLimitLabel"] = worst["window"] or "Short"
        else:
            profile["shortLimitUsedPercent"] = ""
            profile["shortLimitResetUtc"] = ""
        profile["weeklyResetEstimateUtc"] = ""
        profile["weeklyResetEstimateSource"] = ""
        used = [float(profile[key]) for key in ("shortLimitUsedPercent", "weeklyLimitUsedPercent") if profile.get(key) != ""]
        profile["limitReachedType"] = "Antigravity limit" if used and max(used) >= 100 else ""
        profile["lastLimitsError"] = ""
        profile["lastUsageError"] = ""
        return {"ok": True, "provider": "antigravity"}

    # ---------- account actions (ported from the Tk god-class methods) ----------
    # Each returns (ok: bool, message: str). The Qt UI logs the message and, on
    # failure, may show it in a dialog. All heavy lifting reuses legacy helpers.
    def _pwsh(self, title: str, script: str, workspace: Path) -> bool:
        import subprocess
        full = f"$Host.UI.RawUI.WindowTitle = {L.quote_ps(title)}\nSet-Location -LiteralPath {L.quote_ps(workspace)}\n{script}"
        try:
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-NoExit", "-Command", full],
                cwd=str(workspace), creationflags=getattr(L, "CREATE_NEW_CONSOLE", 0),
            )
            return True
        except OSError:
            return False

    def _cli(
        self,
        title: str,
        argv: list[str],
        env: dict[str, str] | None,
        workspace: Path,
        windows_script: str,
    ) -> bool:
        """Open an interactive provider command in a terminal window.

        Windows keeps its PowerShell console script. macOS/Linux pass the same
        command as list arguments to a terminal emulator; environment values
        and paths are never interpolated into shell text.
        """
        adapter = platform_adapter.current()
        if adapter.is_windows:
            return self._pwsh(title, windows_script, workspace)
        result = adapter.launch_terminal([str(part) for part in argv], env or {}, workspace, title)
        if not result.get("ok"):
            self.last_launch_error = str(result.get("error") or "Terminal launch failed.")
            _logger.warning("Terminal launch failed: %s", self.last_launch_error)
        return bool(result.get("ok"))

    def _launch_failed(self, ok: bool, message: str) -> tuple[bool, str]:
        if ok or platform_adapter.current().is_windows:
            return ok, message
        detail = getattr(self, "last_launch_error", "") or "The terminal could not be opened."
        return False, detail

    def _workspace(self, profile: dict) -> Path:
        ws = Path(str(profile.get("workspace") or L.DEFAULT_WORKSPACE))
        ws.mkdir(parents=True, exist_ok=True)
        return ws

    def action_login(self, profile: dict, device: bool = False) -> tuple[bool, str]:
        provider = L.provider_key(profile)
        name = profile.get("name", "Account")
        ws = self._workspace(profile)
        if provider == "claude":
            if L.claude_desktop_only(profile):
                return False, (
                    f"{name} is a Claude Desktop-only profile. "
                    "Use Desktop Login; Claude Code login requires a paid Claude Code account."
                )
            if device:
                return True, "Claude Code uses Login (not Device). Use Login."
            if not self.claude_code_path:
                return False, "Claude Code CLI was not found."
            script = ('Write-Host "Claude Code auth login"\n'
                      f"$env:CLAUDE_CONFIG_DIR = {L.quote_ps(L.claude_profile_home(profile))}\n"
                      f"& {L.quote_ps(self.claude_code_path)} auth login\n"
                      'Write-Host ""\nWrite-Host "Login finished. Use Refresh or Status to verify."\n')
            return self._launch_failed(self._cli(
                f"Claude Code login - {name}", [self.claude_code_path, "auth", "login"],
                {"CLAUDE_CONFIG_DIR": str(L.claude_profile_home(profile))}, ws, script,
            ), f"Opened Claude Code login for {name}.")
        if provider == "cursor":
            return grok.launch(profile, "device" if device else "login", self)
        if provider == "antigravity":
            if self.antigravity_cli_path:
                # agy has no separate login command: it asks the user to sign in when it starts.
                ok, _ = self.action_cli(profile)
                return ok, "Opened the Antigravity CLI. Sign in there, then Refresh." if ok else "agy could not be opened."
            self.action_desktop(profile)
            return True, "Sign in inside Antigravity, then Refresh."
        # codex
        if not self.codex_cli_path:
            return False, self.codex_cli_error or "codex.exe was not found."
        codex_home = self._codex_runtime_home(profile)
        L.ensure_file_credential_store({"codexHome": str(codex_home), "workspace": str(ws)})
        device_arg = " --device-auth" if device else ""
        script = (f"$env:CODEX_HOME = {L.quote_ps(codex_home)}\n"
                  'Write-Host "CODEX_HOME=$env:CODEX_HOME"\n'
                  f"& {L.quote_ps(self.codex_cli_path)} login{device_arg}\n"
                  'Write-Host ""\nWrite-Host "Login finished. Use Refresh or Status to verify."\n')
        argv = [self.codex_cli_path, "login", *(["--device-auth"] if device else [])]
        return self._launch_failed(self._cli(
            f"Codex login - {name}", argv, {"CODEX_HOME": str(codex_home)}, ws, script,
        ), f"Opened login window for {name}.")

    def action_logout(self, profile: dict) -> tuple[bool, str]:
        if L.provider_key(profile) != "cursor":
            return False, f"{L.provider_label(profile)} has no logout action wired up."
        return grok.launch(profile, "logout", self)

    def action_cli(self, profile: dict) -> tuple[bool, str]:
        provider = L.provider_key(profile)
        name = profile.get("name", "Account")
        ws = self._workspace(profile)
        if provider == "claude":
            if L.claude_desktop_only(profile):
                return False, (
                    f"{name} is a Claude Desktop-only profile. "
                    "Claude Code CLI is disabled for this account."
                )
            if not self.claude_code_path:
                return False, "Claude Code CLI was not found."
            script = ('Write-Host "Claude Code"\n'
                      f"$env:CLAUDE_CONFIG_DIR = {L.quote_ps(L.claude_profile_home(profile))}\n"
                      f"& {L.quote_ps(self.claude_code_path)}\n")
            return self._launch_failed(self._cli(
                f"Claude Code - {name}", [self.claude_code_path],
                {"CLAUDE_CONFIG_DIR": str(L.claude_profile_home(profile))}, ws, script,
            ), f"Opened Claude Code CLI for {name}.")
        if provider == "cursor":
            return grok.launch(profile, "cli", self)
        if provider == "antigravity":
            if self.antigravity_cli_path and Path(self.antigravity_cli_path).name.lower() != "agy-node.cmd":
                script = f'Write-Host "Antigravity CLI"\n& {L.quote_ps(self.antigravity_cli_path)}\n'
                return self._launch_failed(self._cli(
                    f"Antigravity CLI - {name}", [self.antigravity_cli_path], None, ws, script,
                ), f"Opened Antigravity CLI for {name}.")
            if self.antigravity_desktop_path:
                self.action_desktop(profile)
                return True, "Antigravity CLI shim unavailable; opened desktop."
            return False, "Antigravity desktop/CLI was not found."
        # codex
        if not self.codex_cli_path:
            return False, self.codex_cli_error or "codex.exe was not found."
        codex_home = self._codex_runtime_home(profile)
        L.ensure_file_credential_store({"codexHome": str(codex_home), "workspace": str(ws)})
        script = (f"$env:CODEX_HOME = {L.quote_ps(codex_home)}\n"
                  'Write-Host "CODEX_HOME=$env:CODEX_HOME"\n'
                  f"& {L.quote_ps(self.codex_cli_path)}\n")
        return self._launch_failed(self._cli(
            f"Codex CLI - {name}", [self.codex_cli_path], {"CODEX_HOME": str(codex_home)}, ws, script,
        ), f"Opened CLI for {name}.")

    def action_desktop(self, profile: dict) -> tuple[bool, str]:
        import subprocess
        provider = L.provider_key(profile)
        name = profile.get("name", "Account")
        try:
            if provider == "claude":
                return self.claude_switch_desktop(profile)
            elif provider == "cursor":
                return grok.launch(profile, "desktop", self)
            elif provider == "antigravity":
                adapter = platform_adapter.current()
                if not self.antigravity_desktop_path:
                    return False, "Antigravity.exe was not found." if adapter.is_windows else "Antigravity desktop was not found."
                if adapter.is_windows:
                    subprocess.Popen([self.antigravity_desktop_path], cwd=str(Path(self.antigravity_desktop_path).parent))
                else:
                    result = adapter.launch_desktop("antigravity", self.antigravity_desktop_path)
                    if not result.get("ok"):
                        return False, f"Could not open Antigravity: {result.get('error')}"
            else:
                return self.codex_switch_desktop(profile)
        except OSError as error:
            return False, f"Could not open desktop: {error}"
        return True, f"Opened {L.provider_label(profile)} for {name}."

    # ---------- Codex desktop switch (ported process/auth flow) ----------
    def _active_desktop_marker(self) -> dict:
        import json
        try:
            return json.loads(L.DESKTOP_ACTIVE_PROFILE_PATH.read_text(encoding="utf-8-sig"))
        except Exception:
            return {}

    @staticmethod
    def _auth_snapshot(path: Path) -> dict:
        """Read non-secret metadata used to choose the newest auth cache."""
        snapshot = {
            "path": path,
            "exists": path.exists(),
            "accountId": "",
            "lastRefresh": None,
            "modifiedNs": 0,
            "digest": "",
        }
        if not snapshot["exists"]:
            return snapshot
        try:
            raw = path.read_bytes()
            payload = json.loads(raw.decode("utf-8-sig"))
            tokens = payload.get("tokens") if isinstance(payload, dict) else {}
            if isinstance(tokens, dict):
                snapshot["accountId"] = str(tokens.get("account_id") or "").strip()
            snapshot["lastRefresh"] = L.parse_iso_datetime(payload.get("last_refresh")) if isinstance(payload, dict) else None
            snapshot["digest"] = hashlib.sha256(raw).hexdigest()
        except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
            pass
        try:
            snapshot["modifiedNs"] = path.stat().st_mtime_ns
        except OSError:
            pass
        return snapshot

    @staticmethod
    def _auth_freshness(snapshot: dict) -> tuple[float, float, int]:
        refreshed = snapshot.get("lastRefresh")
        modified_ns = int(snapshot.get("modifiedNs") or 0)
        refreshed_at = refreshed.timestamp() if refreshed is not None else 0.0
        # Some older Codex builds wrote locale-formatted ``last_refresh``
        # values.  File mtime is therefore an equal freshness signal, not only
        # a tie-breaker after a parseable timestamp. When two files were
        # written in the same clock tick, the later ``last_refresh`` decides.
        return max(refreshed_at, modified_ns / 1_000_000_000), refreshed_at, modified_ns

    @staticmethod
    def _transfer_auth(source: Path, target: Path) -> None:
        """Atomically transfer the one live auth cache, including cross-drive."""
        if L.same_path(source, target):
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
        os.close(fd)
        temporary = Path(temporary_name)
        try:
            shutil.copy2(source, temporary)
            os.replace(temporary, target)
            source.unlink()
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def _profile_owns_desktop(self, profile: dict) -> bool:
        marker_home = str(self._active_desktop_marker().get("codexHome") or "").strip()
        profile_home = str(profile.get("codexHome") or "").strip()
        return bool(marker_home and profile_home and L.same_path(marker_home, profile_home))

    def _codex_runtime_home(self, profile: dict) -> Path:
        """Select the only writable credential home for a Codex operation."""
        profile_home = Path(str(profile.get("codexHome") or "")).expanduser()
        if not self._profile_owns_desktop(profile):
            return profile_home

        default = self._auth_snapshot(L.default_auth_path())
        saved = self._auth_snapshot(L.profile_auth_path(profile))
        if default["exists"]:
            default_account = str(default.get("accountId") or "")
            saved_account = str(saved.get("accountId") or "")
            if not saved["exists"] or not default_account or not saved_account or default_account == saved_account:
                return Path(L.DEFAULT_CODEX_HOME)

        # A mismatched Desktop account means the marker is stale. Never route a
        # different account through that cache merely because the marker exists.
        return profile_home

    def _stop_codex_desktop(self) -> str:
        script = r"""
$packageRoots = @()
try {
    $packageRoots = @(
        Get-AppxPackage -Name OpenAI.Codex -ErrorAction SilentlyContinue |
            ForEach-Object { [string]$_.InstallLocation } |
            Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
    )
} catch {}

function Test-CodexDesktopPath([string]$ExecutablePath) {
    if ([string]::IsNullOrWhiteSpace($ExecutablePath)) { return $false }

    # The desktop host was originally Codex.exe and is ChatGPT.exe in newer
    # builds. Match the stable OpenAI.Codex package app directory so future
    # host renames do not break account switching again.
    foreach ($root in $packageRoots) {
        try {
            $appRoot = [IO.Path]::GetFullPath((Join-Path $root "app")).TrimEnd('\') + '\'
            $fullPath = [IO.Path]::GetFullPath($ExecutablePath)
            if ($fullPath.StartsWith($appRoot, [StringComparison]::OrdinalIgnoreCase)) {
                return $true
            }
        } catch {}
    }

    # Keep a fallback for systems where Get-AppxPackage cannot return the
    # install location to the current process.
    return $ExecutablePath -match '\\WindowsApps\\OpenAI\.Codex_[^\\]+\\app\\'
}

function Get-CodexDesktopProcess {
    $items = @()
    foreach ($process in @(Get-Process -ErrorAction SilentlyContinue)) {
        $path = ""
        try { $path = [string]$process.Path } catch { $path = "" }
        if (Test-CodexDesktopPath $path) { $items += $process }
    }
    return @($items)
}
$matches = @(Get-CodexDesktopProcess)
if ($matches.Count -eq 0) { Write-Output "No Codex Desktop background processes were running."; exit 0 }
$closed = 0
foreach ($p in $matches) {
    try {
        if ($p.MainWindowHandle -ne [IntPtr]::Zero -and $p.CloseMainWindow()) { $closed++ }
    } catch {}
}
$deadline = [DateTime]::Now.AddSeconds(12)
do { Start-Sleep -Milliseconds 250; $remaining = @(Get-CodexDesktopProcess) } while ($remaining.Count -gt 0 -and [DateTime]::Now -lt $deadline)
$killed = 0
foreach ($p in $remaining) { try { $p.Kill(); $killed++ } catch {} }
$killDeadline = [DateTime]::Now.AddSeconds(3)
do { Start-Sleep -Milliseconds 100; $stillRunning = @(Get-CodexDesktopProcess) } while ($stillRunning.Count -gt 0 -and [DateTime]::Now -lt $killDeadline)
Write-Output "Stopped $($matches.Count) Codex Desktop process(es). Graceful: $closed. Force: $killed. Remaining: $($stillRunning.Count)."
"""
        proc = L.run_capture("powershell.exe", ["-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], L.DEFAULT_WORKSPACE, timeout=25)
        return proc.stdout.strip() or proc.stderr.strip() or "Desktop process check completed."

    def _sync_active_back(self) -> str:
        if not L.DESKTOP_ACTIVE_PROFILE_PATH.exists():
            return ""
        default_auth = L.default_auth_path()
        if not default_auth.exists():
            return "No default desktop auth to save back."
        marker = self._active_desktop_marker()
        home = str(marker.get("codexHome") or "").strip()
        if not home:
            return "Previous marker had no CODEX_HOME; skipping save-back."
        target = Path(home)
        target.mkdir(parents=True, exist_ok=True)
        target_auth = target / "auth.json"
        if L.same_path(default_auth, target_auth):
            return "The active profile already uses the shared Codex Desktop home."
        desktop = self._auth_snapshot(default_auth)
        saved = self._auth_snapshot(target_auth)
        owner = marker.get("name") or "previous profile"

        if saved["exists"]:
            desktop_account = str(desktop.get("accountId") or "")
            saved_account = str(saved.get("accountId") or "")
            if desktop_account and saved_account and desktop_account != saved_account:
                return f"Kept {owner}'s newer login; Desktop held a different account and was not saved over it."
            if self._auth_freshness(saved) > self._auth_freshness(desktop):
                return f"Kept {owner}'s newer login; skipped the older Desktop credential."
            if saved.get("digest") == desktop.get("digest"):
                default_auth.unlink()
                return f"Returned {owner}'s unchanged Desktop login to its profile."

        self._transfer_auth(default_auth, target_auth)
        return f"Returned the current Desktop login to {owner}."

    def _clear_default_auth(self) -> str:
        import datetime as dt
        L.ensure_file_credential_store({"codexHome": str(L.DEFAULT_CODEX_HOME), "workspace": str(L.DEFAULT_WORKSPACE)})
        auth_path = L.default_auth_path()
        backed = ""
        if auth_path.exists():
            L.DESKTOP_BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            bp = L.DESKTOP_BACKUP_ROOT / f"auth-before-local-clear-{stamp}.json"
            shutil.copy2(auth_path, bp)
            backed = str(bp)
            auth_path.unlink()
        if L.DESKTOP_ACTIVE_PROFILE_PATH.exists():
            L.DESKTOP_ACTIVE_PROFILE_PATH.unlink()
        return f"Cleared default Codex desktop auth locally (no token revoked). Backup: {backed or 'none'}."

    def _sync_profile_to_default(self, profile: dict) -> str:
        L.ensure_file_credential_store(profile)
        L.ensure_file_credential_store({"codexHome": str(L.DEFAULT_CODEX_HOME), "workspace": str(profile.get("workspace") or L.DEFAULT_WORKSPACE)})
        profile_auth = L.profile_auth_path(profile)
        if not profile_auth.exists():
            raise RuntimeError(f"No auth.json for {profile.get('name','Account')}. Run Login first.")
        L.DEFAULT_CODEX_HOME.mkdir(parents=True, exist_ok=True)
        L.DESKTOP_BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
        backup_auth = L.DESKTOP_BACKUP_ROOT / "auth.json"
        current = L.default_auth_path()
        if current.exists() and not backup_auth.exists():
            shutil.copy2(current, backup_auth)
        self._transfer_auth(profile_auth, current)
        marker = {"name": str(profile.get("name", "Account")), "codexHome": str(profile.get("codexHome")), "syncedAtUtc": L.iso_utc_now()}
        L.DESKTOP_ACTIVE_PROFILE_PATH.write_text(json.dumps(marker, indent=2), encoding="utf-8")
        return f"Transferred {profile.get('name','Account')} login into Codex Desktop as its single live credential."

    def _codex_desktop_activation_info(self) -> dict[str, str]:
        """Resolve the installed Store app through its current manifest.

        Codex Desktop's host executable has changed from ``Codex.exe`` to
        ``ChatGPT.exe``. The package family + application ID is the stable
        Windows activation contract, so do not infer the launcher from a host
        filename or route through ``codex app`` (which can invoke installation).
        """

        script = r"""
$ErrorActionPreference = "Stop"
$pkg = Get-AppxPackage -Name OpenAI.Codex -ErrorAction Stop |
    Sort-Object Version -Descending |
    Select-Object -First 1
if ($null -eq $pkg) { throw "The installed OpenAI.Codex package was not found." }
$manifest = Get-AppxPackageManifest -Package $pkg
$app = @($manifest.Package.Applications.Application) |
    Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_.Id) } |
    Select-Object -First 1
if ($null -eq $app) { throw "OpenAI.Codex has no launchable application in its manifest." }
[pscustomobject]@{
    target = "shell:AppsFolder\$($pkg.PackageFamilyName)!$($app.Id)"
    installLocation = [string]$pkg.InstallLocation
    executable = [string]$app.Executable
    packageFullName = [string]$pkg.PackageFullName
} | ConvertTo-Json -Compress
"""
        process = L.run_capture(
            "powershell.exe",
            ["-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            L.DEFAULT_WORKSPACE,
            timeout=12,
        )
        output = process.stdout.strip()
        if process.returncode != 0 or not output:
            raise RuntimeError(
                process.stderr.strip()
                or output
                or "Could not resolve the installed Codex Desktop package."
            )
        try:
            payload = json.loads(output)
        except json.JSONDecodeError as error:
            raise RuntimeError("Codex Desktop package lookup returned invalid data.") from error
        info = {
            "target": str(payload.get("target") or "").strip(),
            "installLocation": str(payload.get("installLocation") or "").strip(),
            "executable": str(payload.get("executable") or "").strip(),
            "packageFullName": str(payload.get("packageFullName") or "").strip(),
        }
        if not info["target"].lower().startswith("shell:appsfolder\\"):
            raise RuntimeError("Codex Desktop package did not expose a valid activation ID.")
        if not info["installLocation"]:
            raise RuntimeError("Codex Desktop package did not expose its install location.")
        return info

    def _start_codex_desktop(self, activation: dict[str, str]) -> str:
        target = str(activation.get("target") or "").strip()
        install_location = str(activation.get("installLocation") or "").strip()
        package_name = str(activation.get("packageFullName") or "OpenAI.Codex").strip()
        script = f"""
$ErrorActionPreference = "Stop"
$target = {L.quote_ps(target)}
$installLocation = {L.quote_ps(install_location)}
$packageName = {L.quote_ps(package_name)}
$appRoot = [IO.Path]::GetFullPath((Join-Path $installLocation "app")).TrimEnd('\\') + '\\'
Start-Process -FilePath "explorer.exe" -ArgumentList $target | Out-Null

function Get-CodexDesktopProcess {{
    $items = @()
    foreach ($process in @(Get-Process -ErrorAction SilentlyContinue)) {{
        $path = ""
        try {{ $path = [string]$process.Path }} catch {{ $path = "" }}
        if ([string]::IsNullOrWhiteSpace($path)) {{ continue }}
        try {{
            $fullPath = [IO.Path]::GetFullPath($path)
            if ($fullPath.StartsWith($appRoot, [StringComparison]::OrdinalIgnoreCase)) {{
                $items += $process
            }}
        }} catch {{}}
    }}
    return @($items)
}}

$deadline = [DateTime]::Now.AddSeconds(12)
do {{
    Start-Sleep -Milliseconds 200
    $running = @(Get-CodexDesktopProcess)
}} while ($running.Count -eq 0 -and [DateTime]::Now -lt $deadline)
if ($running.Count -eq 0) {{
    throw "Windows accepted the Codex Desktop activation request, but no app process started."
}}
Write-Output "Opened installed Codex Desktop package $packageName."
"""
        process = L.run_capture(
            "powershell.exe",
            ["-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            L.DEFAULT_WORKSPACE,
            timeout=18,
        )
        output = process.stdout.strip()
        if process.returncode != 0:
            raise RuntimeError(
                process.stderr.strip()
                or output
                or "Codex Desktop did not reopen after the account switch."
            )
        return output or f"Opened installed Codex Desktop package {package_name}."

    def codex_switch_desktop(self, profile: dict) -> tuple[bool, str]:
        with self._codex_operation_lock:
            return self._codex_switch_desktop_locked(profile)

    def _codex_switch_desktop_locked(self, profile: dict) -> tuple[bool, str]:
        if L.provider_key(profile) != "codex":
            return self.action_desktop(profile)
        if not platform_adapter.desktop_switch_supported("codex"):
            # No official Codex Desktop exists outside Windows/macOS, and the
            # auth-transfer flow is only verified against the Windows package.
            return False, platform_adapter.current().desktop_switch_unavailable_message("codex")
        if not L.has_profile_auth(profile):
            return False, f"No auth.json for {profile.get('name','Account')}. Use Login first."
        try:
            activation = self._codex_desktop_activation_info()
        except Exception as error:
            return False, f"Could not prepare Codex Desktop: {error}"
        lines = []
        lines.append(self._stop_codex_desktop())
        back = self._sync_active_back()
        if back:
            lines.append(back)
        lines.append(self._clear_default_auth())
        lines.append(self._sync_profile_to_default(profile))
        try:
            lines.append(self._start_codex_desktop(activation))
        except Exception as error:
            lines.append(f"Codex Desktop relaunch failed: {error}")
            return False, "\n".join(lines)
        lines.append(f"Switched Codex Desktop to {profile.get('name','Account')}.")
        return True, "\n".join(lines)

    def codex_dry_run(self, profile: dict) -> tuple[bool, str]:
        if L.provider_key(profile) != "codex":
            return False, "Desktop switch dry-run is Codex-only."
        auth_path = L.profile_auth_path(profile)
        marker = self._active_desktop_marker()
        try:
            activation = self._codex_desktop_activation_info()
            desktop_target = activation.get("target") or "not found"
            desktop_executable = activation.get("executable") or "not exposed"
        except Exception as error:
            desktop_target = f"not available ({error})"
            desktop_executable = "-"
        lines = [
            f"Dry run for Codex Desktop switch to {profile.get('name','Account')}",
            f"Selected CODEX_HOME: {profile.get('codexHome')}",
            f"Profile auth exists: {auth_path.exists()} ({auth_path})",
            f"Default desktop auth exists: {L.default_auth_path().exists()}",
            f"Active marker: {marker.get('name') or 'none'}",
            f"Codex CLI: {self.codex_cli_path or 'not found'}",
            f"Codex Desktop activation: {desktop_target}",
            f"Codex Desktop executable: {desktop_executable}",
            "",
            "Planned: verify login, stop processes, return the active credential, transfer the selected login, relaunch.",
        ]
        return True, "\n".join(lines)

    def codex_restore_backup(self) -> tuple[bool, str]:
        import datetime as dt
        import shutil
        primary = L.DESKTOP_BACKUP_ROOT / "auth.json"
        backups = [primary] if primary.exists() else []
        backups.extend(sorted(L.DESKTOP_BACKUP_ROOT.glob("auth-before-local-clear-*.json"), key=lambda p: p.stat().st_mtime, reverse=True))
        backup = next((p for p in backups if p.exists()), None)
        if backup is None:
            return False, f"No default desktop auth backup found under {L.DESKTOP_BACKUP_ROOT}."
        L.ensure_file_credential_store({"codexHome": str(L.DEFAULT_CODEX_HOME), "workspace": str(L.DEFAULT_WORKSPACE)})
        L.DEFAULT_CODEX_HOME.mkdir(parents=True, exist_ok=True)
        current = L.default_auth_path()
        if current.exists():
            L.DESKTOP_BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            shutil.copy2(current, L.DESKTOP_BACKUP_ROOT / f"auth-before-restore-{stamp}.json")
        shutil.copy2(backup, current)
        if L.DESKTOP_ACTIVE_PROFILE_PATH.exists():
            L.DESKTOP_ACTIVE_PROFILE_PATH.unlink()
        return True, f"Restored default Codex desktop auth from {backup}. Active marker cleared."

    # ---------- persistence + history (pure module reuse) ----------
    def record_history(self, profile: dict, reason: str) -> None:
        try:
            L.record_profile_history(profile, refresh_reason=reason)
        except Exception:
            pass

    def save(self, profiles: list[dict]) -> None:
        L.save_profiles(profiles)


def _safe(fn) -> str:
    try:
        return fn() or ""
    except Exception:
        return ""
