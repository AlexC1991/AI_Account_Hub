"""Exercise Accounts through an app extracted from the actual Windows installer."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import tempfile
import time

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SEVEN_ZIP = ROOT / "node_modules/electron-winstaller/vendor/7z.exe"
COMPILER = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"

SERVER_SOURCE = r'''
using System;
using System.Globalization;
using System.IO;
using System.Text.RegularExpressions;

class Fixture {
    static long Seconds(DateTime value) {
        return (long)(value.ToUniversalTime() - new DateTime(1970, 1, 1)).TotalSeconds;
    }
    static void Main(string[] args) {
        if (args.Length > 0 && args[0] == "login") {
            var loginHome = Environment.GetEnvironmentVariable("CODEX_HOME") ?? "";
            File.WriteAllText(Path.Combine(loginHome, "fixture-login.txt"), loginHome);
            return;
        }
        if (args.Length == 0 || args[0] != "app-server") {
            Console.WriteLine("codex-cli 0.1.0");
            return;
        }
        var home = Environment.GetEnvironmentVariable("CODEX_HOME") ?? "";
        var now = DateTime.Now;
        var today = now.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
        var past = now.AddDays(-45).ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
        string line;
        while ((line = Console.ReadLine()) != null) {
            var match = Regex.Match(line, @"""id""\s*:\s*(\d+)");
            if (!match.Success) continue;
            var prefix = "{\"id\":" + match.Groups[1].Value;
            if (home.EndsWith("broken", StringComparison.OrdinalIgnoreCase) && line.Contains("account/rateLimits/read")) {
                System.Threading.Thread.Sleep(1300);
                Console.WriteLine(prefix + ",\"error\":{\"message\":\"Fixture quota is unavailable\"}}");
                continue;
            }
            string result = "{}";
            if (line.Contains("account/rateLimits/read")) {
                result = "{\"rateLimits\":{\"planType\":\"plus\",\"primary\":{\"usedPercent\":20,\"windowDurationMins\":300,\"resetsAt\":"
                  + Seconds(now.AddHours(4)) + "},\"secondary\":{\"usedPercent\":3,\"windowDurationMins\":10080,\"resetsAt\":"
                  + Seconds(now.AddDays(3)) + "}},\"rateLimitResetCredits\":{\"availableCount\":1}}";
            }
            if (line.Contains("account/usage/read")) {
                result = "{\"dailyUsageBuckets\":[{\"date\":\"" + today + "\",\"tokens\":2000000,\"activeMinutes\":35},"
                    + "{\"date\":\"" + past + "\",\"tokens\":6700000,\"activeMinutes\":10}]}";
            }
            Console.WriteLine(prefix + ",\"result\":" + result + "}");
        }
    }
}
'''


def run(args):
    subprocess.run([str(argument) for argument in args], check=True,
                   capture_output=True, timeout=90, creationflags=subprocess.CREATE_NO_WINDOW)


def extract_installer(installer: Path, target: Path) -> Path:
    wrapper = target / "wrapper"
    app = target / "app"
    run([SEVEN_ZIP, "x", "-y", "-o" + str(wrapper), installer])
    payload = next(wrapper.rglob("app-64.7z"))
    run([SEVEN_ZIP, "x", "-y", "-o" + str(app), payload])
    return app / "AI Account Hub Electron.exe"


def setup_fixture(target: Path) -> dict:
    source = target / "fixture.cs"
    source.write_text(SERVER_SOURCE, encoding="utf-8")
    binary = target / "fixture-codex.exe"
    run([COMPILER, "/nologo", "/out:" + str(binary), source])
    store = target / "launcher"
    store.mkdir()
    workspace = target / "workspace"
    workspace.mkdir()
    records = []
    for key, name in [("broken", "Unavailable Codex"), ("good", "Working Codex")]:
        home = target / key
        home.mkdir()
        (home / "auth.json").write_text('{"fixture":true}', encoding="utf-8")
        records.append({"id": key, "name": name, "provider": "codex", "codexHome": str(home), "workspace": str(workspace)})
    records.append({"id": "hidden", "name": "Hidden Codex", "provider": "codex", "hidden": True,
                    "codexHome": str(target / "broken"), "workspace": str(workspace)})
    (store / "profiles.json").write_text(json.dumps(records), encoding="utf-8")
    (store / "ai-hub-calendar-settings.json").write_text(
        json.dumps({"cardTemplate": "Plan Chips", "sortMode": "Session left", "sortDescending": True,
                    "theme": "Black & White", "appearanceMode": "light", "autoRefreshEnabled": False}),
        encoding="utf-8")
    isolated_user = target / "user"
    isolated_user.mkdir()
    sessions = target / "good/sessions"
    sessions.mkdir()
    usage = {"input_tokens": 45, "cached_input_tokens": 25, "output_tokens": 15,
             "reasoning_output_tokens": 5, "total_tokens": 60}
    stamp = datetime.now().astimezone().isoformat()
    write_jsonl(sessions / "codex.jsonl", [
        {"timestamp": stamp, "type": "session_meta", "payload": {"id": "fixture-codex"}},
        {"timestamp": stamp, "type": "turn_context", "payload": {"model": "gpt-5.5", "effort": "high"}},
        {"timestamp": stamp, "type": "event_msg", "payload": {"type": "token_count", "info": {"last_token_usage": usage}}},
    ])
    return {**os.environ, "USERPROFILE": str(isolated_user), "AI_HUB_LAUNCHER_ROOT": str(store),
            "AI_HUB_CODEX_CLI_PATH": str(binary), "AI_HUB_COMMUNITY_API_URL": "test"}


def write_jsonl(path: Path, rows: list[dict]):
    path.write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")


def seed_claude_session(folder: Path, output_tokens: int = 15):
    home = folder / "claude/projects"
    home.mkdir(parents=True, exist_ok=True)
    start = datetime.now().astimezone() - timedelta(seconds=30)
    stamp = (start + timedelta(seconds=4)).isoformat()
    response = {"type": "assistant", "timestamp": stamp, "sessionId": "fixture-claude",
                "message": {"id": "fixture-message", "model": "claude-sonnet-5", "content": [{"type": "text", "text": "Fixture"}],
                            "usage": {"input_tokens": 5, "cache_read_input_tokens": 90, "output_tokens": output_tokens}}}
    write_jsonl(home / "claude.jsonl", [
        {"type": "user", "timestamp": start.isoformat(), "sessionId": "fixture-claude", "uuid": "fixture-user",
         "message": {"role": "user", "content": "Fixture work"}},
        response, response,
    ])


def verify_statistics_changes(page, folder: Path, capture: Path | None):
    store = folder / "launcher/profiles.json"
    rows = json.loads(store.read_text(encoding="utf8"))
    now = datetime.now().astimezone()
    claude = next(row for row in rows if row["id"] == "claude")
    claude.update(lastLimitsRefreshUtc=now.isoformat(), weeklyLimitUsedPercent=9,
                  usageSummary={"claudeWeeklyModelUsage": {"Fable": 9},
                                "claudeUsageStatus": "Current week (Fable): 9% used"})
    store.write_text(json.dumps(rows), encoding="utf8")
    observation = (now - timedelta(days=1)).replace(hour=12,minute=0)
    reset_at = observation + timedelta(hours=5)
    with sqlite3.connect(folder / "launcher/ai-hub-history.sqlite3") as database:
        database.executemany(
            "insert into limit_history (profile_id,profile_name,provider,refreshed_at_utc,refresh_reason,state,"
            "weekly_used_percent,weekly_reset_utc,weekly_label) values ('good','Working Codex','codex',?,"
            "'fixture','ready',?,?,'43200m')",
            [((observation + timedelta(minutes=index*5)).isoformat(), used, reset_at.isoformat())
             for index,used in enumerate([45,70,100,100])]
        )
    page.locator("#reload").click()
    page.locator('[data-page="limits"]').click()
    limits = page.locator("#stats-body")
    limits.get_by_role("button", name="Weekly · Fable", exact=True).click()
    expect(limits.get_by_role("heading",name="Weekly · Fable history")).to_be_visible()
    expect(limits.get_by_role("button", name="Weekly · all models")).to_have_count(0)
    expect(limits.get_by_text("91%", exact=False).first).to_be_visible()
    page.locator("#scope").select_option("all")
    limits.get_by_role("button", name="30-day allowance", exact=True).click()
    expect(limits.get_by_text("55 pp", exact=True)).to_be_visible()
    expect(limits.get_by_text("1 observed transitions to the limit", exact=True)).to_be_visible()
    chart = limits.locator('canvas[aria-label^="Observed allowance used"]')
    chart.focus()
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("End")
    page.keyboard.press("ArrowLeft")
    expect(limits.locator('[role="tooltip"]').first).to_contain_text("55 pp")
    expect(limits.locator('[role="tooltip"]').first).to_contain_text("3 comparable reading pairs")
    page.keyboard.press("Escape")
    expect(limits.get_by_role("heading", name="Recorded usage · Working Codex")).to_be_visible()
    if capture:
        page.screenshot(path=str(capture / "electron-limits-verified.png"))

    transcript = folder / "claude/projects/claude.jsonl"
    with transcript.open("a", encoding="utf8") as handle:
        handle.write(json.dumps({"type": "assistant", "timestamp": now.isoformat(), "sessionId": "fixture-claude",
                                 "message": {"id": "fixture-second", "model": "claude-fable-5-2",
                                             "usage": {"input_tokens": 8, "cache_creation_input_tokens": 2,
                                                       "cache_read_input_tokens": 30, "output_tokens": 25}}}) + "\n")
    page.evaluate("""() => {
      window.sessionPhases = [];
      window.hub.onSessionProgress(message => window.sessionPhases.push(message.phase));
      document.querySelector('[data-page="sessions"]').click();
      const scope = document.querySelector('#scope');
      scope.value = 'all';
      scope.dispatchEvent(new Event('change'));
      document.querySelector('[data-page="context"]').click();
      scope.value = 'claude';
      scope.dispatchEvent(new Event('change'));
      document.querySelector('[data-page="sessions"]').click();
    }""")
    body = page.locator("#stats-body")
    expect(body.get_by_role("heading", name="Work by model")).to_be_visible(timeout=20_000)
    assert page.evaluate("['discover','cached','summarize'].every(phase => window.sessionPhases.includes(phase))")
    expect(body.get_by_text("Model switches", exact=True).locator("..").locator("strong")).to_have_text("1")
    expect(body.get_by_text("Generated tokens", exact=True).locator("..").locator("strong")).to_have_text("70")
    tooltip = body.locator("[role=tooltip]").first
    chart = body.locator("canvas").first
    width = chart.bounding_box()["width"]
    chart.hover(position={"x": width * .30, "y": 60})
    expect(tooltip).to_contain_text("45 tokens")
    first_left = tooltip.bounding_box()["x"]
    chart.hover(position={"x": width * .74, "y": 60})
    expect(tooltip).to_contain_text("25 tokens")
    assert tooltip.bounding_box()["x"] != first_left
    if capture:
        page.screenshot(path=str(capture / "electron-sessions-verified.png"))
    chart.focus()
    page.keyboard.press("Home")
    expect(tooltip).to_contain_text("45 tokens")
    page.keyboard.press("Escape")
    expect(tooltip).to_be_hidden()
    page.locator('[data-page="context"]').click()
    expect(body.get_by_role("heading", name="Prompt cache")).to_be_visible()

    page.locator('[data-page="community"]').click()
    expect(body.get_by_role("heading", name="Published cohorts")).to_be_visible()
    expect(body.get_by_role("columnheader", name="Observed tasks")).to_be_visible()
    expect(body.get_by_text("Daily sharing", exact=False)).to_have_count(0)
    expect(body.get_by_text("Preview submission", exact=True)).to_have_count(0)
    page.locator("#nav-accounts").click()
    page.locator("#add-account").click()
    link = page.locator("#profile-dialog")
    link.get_by_role("button", name="Grok Build", exact=False).click()
    expect(link.get_by_role("button", name="Link and sign in", exact=True)).to_be_visible()
    expect(link.locator('[name="name"]')).to_have_attribute("placeholder", "Grok Build")
    if capture:
        link.screenshot(path=str(capture / "electron-link-account.png"))
    link.get_by_role("button", name="Save for later").click()
    expect(page.locator("#profiles-list").get_by_text("Grok Build", exact=True)).to_be_visible()
    saved = folder / "user/.codex-accounts/Imported Codex"
    saved.mkdir(parents=True)
    proof = saved / "auth.json"
    proof.write_text('{"fixture":true}', encoding="utf-8")
    page.locator("#add-account").click()
    link.get_by_role("radio", name="Link an existing profile").check()
    link.get_by_label("Saved profile").select_option(label="Imported Codex")
    expect(link.locator('[name="codexHome"]')).to_have_value(str(saved))
    link.get_by_label("Account name").fill("Linked Codex")
    if capture:
        link.screenshot(path=str(capture / "electron-link-existing.png"))
    link.get_by_role("button", name="Link profile", exact=True).click()
    expect(page.locator("#profiles-list").get_by_text("Linked Codex", exact=True)).to_be_visible()
    rows = json.loads(store.read_text(encoding="utf-8"))
    assert next(row for row in rows if row["name"] == "Linked Codex")["codexHome"] == str(saved)
    assert proof.read_text(encoding="utf-8") == '{"fixture":true}'
    page.locator("#add-account").click()
    link.get_by_role("button", name="Antigravity", exact=False).click()
    expect(link.get_by_role("radio", name="Link an existing profile")).to_be_hidden()
    link.get_by_role("button", name="Claude Code", exact=False).click()
    link.get_by_label("Claude profile").select_option("desktop")
    expect(link.get_by_role("radio", name="Link an existing profile")).to_be_hidden()
    link.get_by_role("button", name="OpenAI Codex", exact=False).click()
    link.get_by_label("Account name").fill("Sign-in Fixture")
    link.get_by_role("button", name="Link and sign in", exact=True).click()
    expect(page.locator("#notice")).to_have_text("Finish signing in, then use Refresh on the linked account.", timeout=25_000)
    rows = json.loads(store.read_text(encoding="utf-8"))
    signin_home = Path(next(row for row in rows if row["name"] == "Sign-in Fixture")["codexHome"])
    assert signin_home.is_relative_to(folder / "user")
    marker = signin_home / "fixture-login.txt"
    for _ in range(50):
        if marker.is_file():
            break
        time.sleep(.2)
    assert marker.read_text(encoding="utf-8") == str(signin_home)


def verify_customization(page, capture: Path | None):
    root = page.locator("html")
    expect(root).to_have_attribute("data-theme", "light")
    inherited = root.evaluate('el => el.style.getPropertyValue("--base")')
    assert inherited == "#f1f1f1", inherited
    mark = page.locator('.hub-title .hub-mark')
    inherited_mark = mark.evaluate('el => getComputedStyle(el).backgroundColor')
    page.locator("#customize").click()
    settings = page.locator("#settings-dialog")
    palette = settings.get_by_label("Palette")
    expect(palette.locator("option")).to_have_count(10)
    settings.get_by_label("Appearance").select_option("dark")
    expect(root).to_have_attribute("data-theme", "dark")
    palette.select_option("Midnight Slate")
    expect(palette).to_have_value("Midnight Slate")
    assert root.evaluate('el => el.style.getPropertyValue("--base")') != inherited
    assert mark.evaluate('el => getComputedStyle(el).backgroundColor') != inherited_mark
    settings.get_by_label("Account cards").select_option("Compact")
    settings.get_by_label("Default calendar").select_option("week")
    if capture:
        settings.screenshot(path=str(capture / "electron-customize.png"))
    settings.get_by_role("button", name="Done", exact=True).click()
    page.reload()
    expect(page.locator("#notice")).to_have_text("Ready.")
    expect(page.locator("#account-view")).to_have_value("Compact")
    expect(page.locator("#calendar-days .day")).to_have_count(7)
    expect(root).to_have_attribute("data-theme", "dark")
    page.locator("#customize").click()
    expect(palette).to_have_value("Midnight Slate")
    settings.get_by_label("Appearance").select_option("contrast")
    expect(root).to_have_attribute("data-theme", "contrast")
    expect(palette).to_be_disabled()
    settings.get_by_role("button", name="Done", exact=True).click()


def assert_chart_axes(page):
    labels = page.locator("#stats-body canvas").first.evaluate("""canvas => {
      const context = canvas.getContext('2d');
      const original = context.fillText;
      const labels = [];
      context.fillText = function (label, x, y, maxWidth) {
        const width = Math.min(this.measureText(label).width, maxWidth ?? Infinity);
        const left = this.textAlign === 'right' ? x - width : this.textAlign === 'center' ? x - width / 2 : x;
        labels.push({ label, left, right:left + width, y });
        return original.call(this,label,x,y,maxWidth);
      };
      try {
        canvas.dispatchEvent(new KeyboardEvent('keydown', { key:'Home' }));
      } finally {
        context.fillText = original;
        canvas.dispatchEvent(new KeyboardEvent('keydown', { key:'Escape' }));
      }
      return { labels, width:canvas.getBoundingClientRect().width };
    }""")
    assert len(labels["labels"]) > 5, labels
    assert all(0 <= label["left"] <= label["right"] <= labels["width"] for label in labels["labels"]), labels
    bottom = max(label["y"] for label in labels["labels"])
    dates = [label for label in labels["labels"] if label["y"] == bottom]
    assert all(previous["right"] < following["left"] for previous, following in zip(dates, dates[1:])), dates


def assert_groups(page, expected):
    groups = page.locator("#account-detail .account-group")
    assert groups.count() == len(expected)
    for index, (labels, columns) in enumerate(expected):
        group = groups.nth(index)
        grid = group.locator(".account-actions")
        buttons = grid.locator("button[data-action]")
        assert buttons.all_text_contents() == labels, buttons.all_text_contents()
        assert len(grid.evaluate("grid => getComputedStyle(grid).gridTemplateColumns.split(' ')")) == columns
        sizes = [button.bounding_box() for button in buttons.all()]
        assert max(box["width"] for box in sizes) - min(box["width"] for box in sizes) < 1
        assert all(29 <= box["height"] <= 33 for box in sizes)
        clipped = buttons.evaluate_all("""buttons => buttons.filter(b => b.scrollWidth > b.clientWidth || b.scrollHeight > b.clientHeight)
            .map(b => [b.textContent, b.clientWidth, b.scrollWidth, b.clientHeight, b.scrollHeight])""")
        assert not clipped, clipped


def capture_groups(page, target):
    groups = page.locator("#account-detail .account-group")
    groups.last.scroll_into_view_if_needed()
    start = groups.first.bounding_box()
    end = groups.last.bounding_box()
    page.mouse.move(0, 0)
    page.screenshot(path=str(target), clip={
        "x": start["x"], "y": start["y"], "width": start["width"],
        "height": end["y"] + end["height"] - start["y"]
    })


def verify_action_groups(page, folder: Path, capture: Path | None):
    codex = [
        (["Open Desktop", "Open CLI"], 2),
        (["Login", "Device", "Status", "Doctor", "Refresh"], 3),
        (["Online", "Dry run", "Restore", "Use reset", "Set 5h", "Clear timer", "Open home", "Seed config"], 3),
    ]
    page.set_viewport_size({"width": 1600, "height": 950})
    page.locator('[data-account="good"]').click()
    assert_groups(page, codex)
    detail = page.locator("#account-detail")
    live_reset = detail.get_by_role("button", name="Use reset")
    online = detail.get_by_role("button", name="Online")
    color = "button => getComputedStyle(button).color"
    assert live_reset.is_enabled()
    assert live_reset.evaluate(color) == online.evaluate(color) == detail.get_by_role("button", name="Refresh").evaluate(color)
    assert detail.get_by_role("button", name="Clear timer").is_enabled()
    if capture:
        capture_groups(page, capture / "electron-codex-actions-with-reset.png")
    online.click()
    page.get_by_text("Workspace Billing", exact=True).wait_for()
    assert page.get_by_text("Codex Usage", exact=True).is_visible()
    menu = page.get_by_role("menu", name="Online")
    trigger_box, menu_box = online.bounding_box(), menu.bounding_box()
    assert abs(trigger_box["x"] - menu_box["x"]) <= 3
    assert min(abs(menu_box["y"] - trigger_box["y"] - trigger_box["height"]),
               abs(trigger_box["y"] - menu_box["y"] - menu_box["height"])) <= 8
    page.keyboard.press("Escape")
    assert not page.get_by_text("Workspace Billing", exact=True).is_visible()
    online.focus()
    page.keyboard.press("ArrowDown")
    assert page.evaluate("document.activeElement.textContent") == "ChatGPT"
    page.keyboard.press("ArrowDown")
    assert page.evaluate("document.activeElement.textContent") == "ChatGPT Billing"
    page.keyboard.press("Escape")
    hidden_refreshes = page.locator("#activity-log p").filter(has_text="Refreshing Hidden Codex")
    prior_refreshes = hidden_refreshes.count()
    page.locator("#refresh-detail").click()
    expect(hidden_refreshes).to_have_count(prior_refreshes + 1, timeout=25_000)
    page.locator("#notice").get_by_text("A provider reported a problem.", exact=False).wait_for()
    page.locator('[data-account="broken"]').click()
    assert_groups(page, codex)
    assert live_reset.is_disabled()
    assert live_reset.evaluate(color) != online.evaluate(color)
    if capture:
        capture_groups(page, capture / "electron-codex-actions.png")
    page.locator('[data-account="all"]').click()
    assert detail.locator(".account-group").count() == 0

    store = folder / "launcher/profiles.json"
    rows = json.loads(store.read_text(encoding="utf-8"))
    rows.extend(
        {"id": profile_id, "name": name, "provider": provider,
         "claudeProfileType": kind, "codexHome": str(folder / profile_id)}
        for profile_id, name, provider, kind in [
            ("claude","Claude Code fixture","claude","code"),
            ("app-only","Claude Desktop fixture","claude","desktop"),
            ("agy","Antigravity fixture","antigravity",""),
            ("grok","Grok Build fixture","cursor",""),
        ]
    )
    store.write_text(json.dumps(rows), encoding="utf-8")
    seed_claude_session(folder)
    page.locator("#reload").click()
    groups = {
        "claude": [(["Open Desktop","Open CLI"],2),(["Login","Desktop Login","Status","Doctor","Refresh"],3),(["Online","Open home"],2)],
        "app-only": [(["Open Desktop","Open CLI"],2),(["Desktop Login","Refresh"],2),(["Online"],1)],
        "agy": [(["Open Desktop","Open CLI"],2),(["Login","Status","Doctor","Refresh"],2),(["Online","Open home"],2)],
        "grok": [(["Open Desktop","Open CLI","Open Grok Bot"],3),(["Login","Logout","Status","Doctor","Refresh"],3),(["Online","Open home"],2)],
    }
    for key, expected in groups.items():
        page.locator(f'[data-account="{key}"]').click()
        assert_groups(page, expected)
        if key == "app-only":
            assert detail.get_by_role("button", name="Open CLI").is_disabled()
        elif key == "grok":
            detail.get_by_role("button", name="Online").click()
            page.get_by_text("Grok Bot usage and resets", exact=True).wait_for()
            page.keyboard.press("Escape")
        elif key == "claude" and capture:
            capture_groups(page, capture / "electron-claude-actions.png")


def verify(executable: Path, folder: Path, capture: Path | None):
    env = setup_fixture(folder)
    with socket.socket() as handle:
        handle.bind(("127.0.0.1", 0))
        port = handle.getsockname()[1]
    log_file = folder / "electron.log"
    with log_file.open("wb") as log:
        process = subprocess.Popen(
            [str(executable), "--headless", f"--remote-debugging-port={port}", f"--user-data-dir={folder / 'electron-data'}"],
            stdout=log, stderr=log, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            with sync_playwright() as playwright:
                for _ in range(40):
                    try:
                        browser = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}", timeout=1300)
                        break
                    except Exception:
                        if process.poll() is not None:
                            raise RuntimeError(f"Electron exited with {process.returncode}")
                        time.sleep(.25)
                else:
                    raise RuntimeError("Electron debug port unavailable")
                context = browser.contexts[0]
                page = context.pages[0] if context.pages else context.wait_for_event("page")
                page.set_viewport_size({"width": 1600, "height": 900})
                page.locator("#notice").get_by_text("Ready.", exact=True).wait_for()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                assert page.locator("#account-view").input_value() == "Plan Chips"
                page.locator("#nav-statistics").click()
                page.locator('[data-page="models"]').click()
                page.get_by_text("60 tokens", exact=True).wait_for()
                page.locator("#nav-accounts").click()
                page.locator("#refresh-all").click()
                activity = page.locator("#activity-log")
                activity.get_by_text("Refreshing Unavailable Codex…", exact=False).wait_for()
                assert "Refresh complete." not in activity.inner_text()
                assert page.locator("#refresh-all").is_disabled()
                page.locator("#activity-log").get_by_text("Refreshed Working Codex").wait_for(timeout=35_000)
                page.locator("#activity-log").get_by_text("Could not refresh Unavailable Codex", exact=False).wait_for()
                page.locator("#notice").get_by_text("A provider reported a problem.", exact=False).wait_for()
                assert "ERR_MODULE_NOT_FOUND" not in page.locator("body").inner_text()
                assert "—" in page.locator("#account-detail").inner_text()
                assert "97%" in page.locator('[data-account="good"]').inner_text()
                assert "80%" in page.locator('[data-account="good"]').inner_text()
                assert page.locator("#account-metrics").get_by_text("2M", exact=True).is_visible()
                assert page.locator("#account-metrics").get_by_text("8.7M", exact=True).is_visible()
                assert page.locator(".reset-chip").count() == 6
                top = page.locator("#account-metrics").inner_text()
                calendar = page.locator("#calendar-days").inner_text()
                if capture:
                    page.screenshot(path=str(capture / "electron-accounts-verified.png"))
                page.locator('[data-account="good"]').click()
                page.set_viewport_size({"width": 1440, "height": 760})
                expect(activity).to_be_in_viewport()
                assert page.locator(".details").bounding_box()["width"] == 308
                assert activity.bounding_box()["height"] >= 140
                assert page.locator("#account-detail").evaluate("node => node.scrollHeight > node.clientHeight")
                if capture:
                    page.locator(".details").screenshot(path=str(capture / "electron-activity-verified.png"))
                page.set_viewport_size({"width": 1600, "height": 900})
                assert page.locator("#calendar-days").inner_text() == calendar
                assert page.locator("#account-metrics").inner_text() == top
                assert page.locator("#account-detail").get_by_text("97%", exact=True).is_visible()
                assert page.locator("#account-detail").get_by_role("button", name="Use reset").is_enabled()
                assert page.locator("#account-detail").get_by_role("button", name="Open Desktop").is_visible()
                if capture:
                    page.screenshot(path=str(capture / "electron-account-detail-verified.png"))
                page.locator(f'[data-date="{date.today().isoformat()}"]').click()
                assert page.get_by_role("heading", name="Usage by account").is_visible()
                page.locator('#detail-dialog [data-close]').click()
                page.locator("#prev-date").click()
                assert page.locator("#account-metrics").inner_text() == top
                page.locator("#today-date").click()
                page.locator("#week-date").click()
                assert page.locator("#calendar-days .day").count() == 7
                page.locator("#month-date").click()
                page.locator("#search").fill("Unavailable")
                assert page.locator("#calendar-days .reset-chip").count() == 0
                assert page.locator("#account-metrics").get_by_text("8.7M", exact=True).count() == 0
                page.locator("#search").clear()
                page.locator("#account-view").select_option("Identity")
                assert page.locator('[data-account="good"]').get_by_text("Weekly usage left", exact=False).is_visible()
                assert page.locator('[data-account="good"]').get_by_text("5h session left", exact=False).count() == 0
                for width in [1872,1440,1100,800]:
                    page.set_viewport_size({"width": width, "height": 900})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
                verify_action_groups(page, folder, capture)
                page.locator("#nav-statistics").click()
                page.locator('[data-page="overview"]').click()
                expect(page.get_by_role("heading", name="Saved usage by provider")).to_be_visible()
                expect(page.get_by_role("heading", name="Account activity")).to_be_visible()
                expect(page.locator('#stats-body').get_by_role("article").get_by_text("2M tokens", exact=True)).to_be_visible()
                assert_chart_axes(page)
                page.locator('[data-page="models"]').click()
                page.get_by_text("110 tokens", exact=True).wait_for()
                expect(page.locator('#stats-body canvas[aria-label^="Daily tokens by model"]')).to_have_count(2)
                if capture:
                    page.screenshot(path=str(capture / "electron-statistics-verified.png"))
                page.get_by_role("checkbox", name="Include estimated attribution").uncheck()
                expect(page.get_by_text("60 tokens", exact=True)).to_be_visible()
                page.locator("#scope").select_option("claude")
                expect(page.locator('#stats-body canvas[aria-label^="Daily tokens by model"]')).to_have_count(1)
                expect(page.get_by_text("110 tokens", exact=True)).to_be_visible()
                expect(page.get_by_text("90 from cache reads and writes", exact=True)).to_be_visible()
                seed_claude_session(folder, output_tokens=45)
                page.locator("#refresh-stats").click()
                expect(page.locator("#stats-status")).to_contain_text("Updated")
                expect(page.get_by_text("140 tokens", exact=True)).to_be_visible()
                verify_statistics_changes(page, folder, capture)
                verify_customization(page, capture)
                assert not errors, errors
        except Exception:
            print(log_file.read_text(encoding="utf-8", errors="replace")[-3000:])
            raise
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=15)
            subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                            "Get-CimInstance Win32_Process -Filter \"Name = 'powershell.exe'\" | "
                            "Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -and $_.CommandLine.Contains($env:HUB_TEST_CLI) } | "
                            "ForEach-Object { Stop-Process -Id $_.ProcessId }"],
                           env={**os.environ, "HUB_TEST_CLI": env["AI_HUB_CODEX_CLI_PATH"]},
                           capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--installer", type=Path, default=ROOT / "dist/AI Account Hub Setup.exe")
    parser.add_argument("--screenshot-dir", type=Path)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="hub-accounts-package-", ignore_cleanup_errors=True) as temporary:
        folder = Path(temporary)
        executable = extract_installer(options.installer.resolve(), folder)
        verify(executable, folder, options.screenshot_dir)
    print("Packaged Accounts, guided setup, live activity, provider actions, model limits, session attribution and chart tooltips passed.")

