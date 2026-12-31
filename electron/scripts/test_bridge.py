"""Exercise the local bridge without changing provider logins."""
import importlib
import importlib.util
import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


ELECTRON = Path(__file__).resolve().parents[1]
BRIDGE = ELECTRON / "bridge/main.py"


def request(command, env=None, demo=False, **fields):
    argv = [sys.executable, str(BRIDGE)] + (["--demo"] if demo else [])
    completed = subprocess.run(argv, input=json.dumps({"command": command, **fields}) + "\n",
                               capture_output=True, check=True, text=True, encoding="utf-8",
                               env=env, timeout=30)
    return json.loads(completed.stdout)


sys.path.insert(0, str(BRIDGE.parents[2]))
from ai_account_hub.providers import quota as bridge_quota  # noqa: E402


class BridgeTests(unittest.TestCase):
    def test_behaviour_fields_mark_redone_turns_compaction_and_context_fill(self):
        from ai_account_hub.providers import behaviour as bridge
        at = lambda minutes: (dt.datetime(2026, 12, 1, 9, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=minutes)).isoformat()
        turn = lambda minutes, files, **extra: {"provider": "claude", "modelId": "claude-opus", "sessionId": "s1",
                                                "startedAtUtc": at(minutes), "completedAtUtc": at(minutes + 5),
                                                "fileHashes": files, "contextStart": 50_000, "contextPeak": 60_000, **extra}
        tasks = [turn(0, ["a"]), turn(10, ["a", "b"], compactions=1), turn(20, ["c"]), turn(30, [])]
        bridge.behaviour_fields(tasks)
        self.assertEqual([task["redone"] for task in tasks], [True, False, False, False])
        self.assertEqual([task["afterCompaction"] for task in tasks], [False, False, True, True])
        self.assertEqual([task["sessionTurn"] for task in tasks], [1, 2, 3, 4])
        # No window in the log and nothing above 200K seen: the smaller window is assumed.
        self.assertEqual((tasks[0]["contextWindow"], tasks[0]["contextFill"], tasks[0]["windowEstimated"]), (200_000, 0.25, True))
        reported = [{**turn(0, []), "sessionId": "s2", "provider": "codex", "modelId": "gpt", "contextWindow": 400_000}]
        bridge.behaviour_fields(reported)
        self.assertEqual((reported[0]["contextFill"], reported[0]["windowEstimated"]), (0.125, False))

    def test_grok_turns_become_statistics_tasks_with_tool_activity(self):
        sys.path[:0] = [str(ELECTRON / "bridge"), str(ELECTRON.parent)]
        from ai_account_hub.providers import provider_analytics
        with tempfile.TemporaryDirectory(prefix="hub-grok-stats-") as folder:
            root = Path(folder)
            now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
            home = root / "grok"
            session = home / "cli/sessions/A%3A%5Crepo/parent"
            child = home / "cli/sessions/A%3A%5Crepo/child"
            (session / "subagents/s1").mkdir(parents=True)
            child.mkdir(parents=True)
            (home / "cli/auth.json").write_text("{}", encoding="utf8")
            turn = {"turnNumber": 1, "endedAt": now.isoformat(), "primaryModelId": "grok-4.7-build",
                    "inputTokens": 3000, "cachedReadTokens": 2000, "cacheCreationTokens": 0, "outputTokens": 500,
                    "reasoningTokens": 200, "totalTokens": 3500, "modelCalls": 3, "costUsdTicks": 5 * 10**9}
            for path, name in ((session, "parent"), (child, "child")):
                (path / "usage.json").write_text(json.dumps({"sessionId": name, "updatedAt": now.isoformat(),
                                                             "turns": [{**turn, "turnId": name}]}), encoding="utf8")
            for path in (session, child):
                (path / "summary.json").write_text(json.dumps({"current_model_id": "grok-4.7-build", "reasoning_effort": "high"}),
                                                   encoding="utf8")
            (session / "subagents/s1/meta.json").write_text(json.dumps({"child_session_id": "child"}), encoding="utf8")
            stamp = lambda seconds: (now - dt.timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")
            events = [{"ts": stamp(60), "type": "turn_started", "turn_number": 0, "session_relationship": "primary"},
                      {"ts": stamp(58), "type": "first_token"},
                      {"ts": stamp(40), "type": "tool_completed", "tool_name": "edit_file", "outcome": "success", "tool_call_id": "e1"},
                      {"ts": stamp(30), "type": "tool_completed", "tool_name": "run_terminal_command", "outcome": "error", "tool_call_id": "c1"},
                      {"ts": stamp(0), "type": "turn_ended", "outcome": "completed"}]
            (session / "events.jsonl").write_text(chr(10).join(map(json.dumps, events)), encoding="utf8")
            calls = [{"id": "e1", "name": "edit_file", "arguments": json.dumps({"path": "src/app.js"})},
                     {"id": "c1", "name": "run_terminal_command", "arguments": json.dumps({"command": "npm test"})}]
            (session / "chat_history.jsonl").write_text(json.dumps({"type": "assistant", "tool_calls": calls}), encoding="utf8")
            profile = {"id": "grok", "name": "Grok", "provider": "cursor", "codexHome": str(home)}
            with patch.dict(os.environ, {"GROK_HOME": str(root / "none"), "AI_HUB_GEMINI_HOME": str(root / "none")}):
                snapshot = provider_analytics.provider_snapshot([profile], 7)
        rows = {row["filterKey"]: row for row in snapshot["modelUsageRows"]}
        row = rows["grok|grok-4.7-build|high"]
        # Parent and subagent tokens both count; cache reads stay out of uncached input.
        bucket = next(iter(row["days"].values()))
        self.assertEqual((bucket["totalTokens"], bucket["cachedInputTokens"], bucket["inputTokens"]), (7000, 4000, 2000))
        self.assertEqual((row["modelName"], row["reasoningEffortName"]), ("Grok 4.7 Build", "High"))
        # Only the main session's turn is a task; the subagent's work belongs to it.
        [task] = snapshot["tasks"]
        self.assertEqual((task["durationMs"], task["ttftMs"], task["edits"], task["commands"], task["tests"]),
                         (60000, 2000, 1, 1, 1))
        self.assertEqual((task["toolCalls"], task["toolErrors"], task["filesChanged"], task["status"]), (2, 1, 1, "completed"))
        self.assertAlmostEqual(task["costUsd"], 0.5)
        self.assertNotIn("npm test", json.dumps(snapshot))

    def test_session_models_use_requests_and_preserve_return_to_original_model(self):
        with tempfile.TemporaryDirectory(prefix="hub-session-fixture-") as folder:
            root = Path(folder)
            home = root / "claude"
            projects = home / "projects"
            projects.mkdir(parents=True)
            (root / "profiles.json").write_text(json.dumps([
                {"id": "fixture", "name": "Claude fixture", "provider": "claude", "codexHome": str(home)}
            ]), encoding="utf8")
            start = dt.datetime.now().astimezone()
            models = ["claude-fable-5-2", "claude-opus-4-8", "claude-fable-5-2"]
            events = []
            for turn, model in enumerate(models, 1):
                events.append({"uuid": f"fixture-{turn}", "type": "assistant", "sessionId": "fixture-thread",
                               "timestamp": (start + dt.timedelta(seconds=turn)).isoformat(),
                               "message": {"id": f"reply-{turn}", "model": model,
                                           "content": [{"type": "tool_use", "id": f"test-tool-{turn}"}],
                                           "usage": {"input_tokens": 5, "cache_read_input_tokens": 10,
                                                     "cache_creation_input_tokens": 3, "output_tokens": turn * 10}}})
            refined = {**events[0], "message": {**events[0]["message"], "content": [
                {"type": "tool_use", "id": "additional-tool"}
            ]}}
            events.append(refined)
            (projects / "fixture.jsonl").write_text("\n".join(map(json.dumps, events)), encoding="utf8")
            env = {**os.environ, "AI_HUB_LAUNCHER_ROOT": folder}
            response = request("sessions", env, days=7, scope="fixture", switched=True)
            self.assertTrue(response["ok"], response)
            row, = response["data"]["sessions"]
            self.assertEqual(row["switches"], 2)
            self.assertEqual([part["output"] for part in row["segments"]], [10, 20, 30])
            fable, opus = row["models"]
            self.assertEqual((fable["output"], fable["toolCalls"], fable["cacheWrite"]), (40, 3, 6))
            self.assertEqual((opus["output"], row["tokens"]), (20, 114))
            self.assertEqual(request("sessions", env, days=7, scope="fixture", switched=True)["data"]["sessions"], [row])
            next_event = {**events[1], "sessionId": "next-thread", "message": {**events[1]["message"], "id": "next-event"}}
            (projects / "next.jsonl").write_text(json.dumps(next_event) + "\n", encoding="utf8")
            scanned = subprocess.run([sys.executable,str(BRIDGE),"--stream-activity"],
                                     input=json.dumps({"command":"sessions","days":7})+"\n", capture_output=True,
                                     text=True,encoding="utf8",env=env,timeout=30,check=True)
            messages = [json.loads(line) for line in scanned.stdout.splitlines()]
            progress = [message["sessionProgress"] for message in messages[:-1]]
            cached = next(item for item in progress if "snapshot" in item)
            self.assertEqual([item["phase"] for item in progress][0],"discover")
            self.assertEqual(cached["checked"],1)
            self.assertEqual(cached["total"],2)
            self.assertEqual(cached["snapshot"]["count"],1)
            self.assertEqual(messages[-1]["data"]["count"],2)

    def test_plan_changes_are_saved_detected_and_removed_per_account(self):
        with tempfile.TemporaryDirectory(prefix="hub-plan-fixture-") as folder:
            root = Path(folder)
            (root / "profiles.json").write_text(json.dumps([
                {"id": "plan", "name": "Plan fixture", "provider": "claude", "codexHome": str(root / "home")}
            ]), encoding="utf8")
            env = {**os.environ, "AI_HUB_LAUNCHER_ROOT": folder}
            saved = request("plan-change", env, id="plan", day="2026-09-01", plan="Max 5x")
            self.assertTrue(saved["ok"], saved)
            request("plan-change", env, id="plan", day="2026-11-16", plan="Pro")
            changes = request("read", env)["data"]["planChanges"]
            self.assertEqual([(row["day"], row["plan"], row["source"]) for row in changes],
                             [("2026-09-01", "Max 5x", "manual"), ("2026-11-16", "Pro", "manual")])
            self.assertFalse(request("plan-change", env, id="plan", day="2026-11-16", plan=" ")["ok"])
            removed = request("plan-change", env, id="plan", day="2026-11-16", remove=True)
            self.assertEqual([row["plan"] for row in removed["data"]["planChanges"]], ["Max 5x"])

        history = importlib.import_module("ai_account_hub.core.history_db")
        self.assertEqual(history.detected_plan({"provider": "codex", "accountPlan": "plus"}), "Plus")
        self.assertEqual(history.detected_plan({"provider": "claude", "accountType": "oauth"}), "")

    def test_agents_rollup_reads_grok_usage_and_links_subagents_for_every_provider(self):
        with tempfile.TemporaryDirectory(prefix="hub-agent-fixture-") as folder:
            root = Path(folder)
            now = dt.datetime.now(dt.timezone.utc)
            grok_profile = root / "grok"
            sessions = grok_profile / "cli/sessions/A%3A%5Crepo"
            parent, child = sessions / "parent-session", sessions / "child-session"
            for path in (parent / "subagents/sub-1", child):
                path.mkdir(parents=True)
            (grok_profile / "cli/auth.json").write_text("{}", encoding="utf8")
            def usage(session, turns):
                return json.dumps({"sessionId": session, "updatedAt": now.isoformat(), "session": {}, "turns": turns})
            # Shaped like a real Grok Build 1.0.98 usage.json turn: no turnId, and inputTokens
            # already includes the cached reads (input + output == total).
            ended = {"t1": now, "t2": now - dt.timedelta(seconds=30), "t3": now - dt.timedelta(seconds=60)}
            turn = lambda tid, total, cost: {"turnNumber": 1, "endedAt": ended[tid].isoformat(),
                                             "primaryModelId": "grok-4.7", "inputTokens": total * 3 // 4,
                                             "cachedReadTokens": total // 2, "cacheCreationTokens": 0,
                                             "outputTokens": total // 4, "reasoningTokens": total // 8,
                                             "totalTokens": total,
                                             "modelCalls": 2, "costUsdTicks": cost}
            (parent / "usage.json").write_text(usage("parent-session", [turn("t1", 4000, 2 * 10**9)]), encoding="utf8")
            (parent / "summary.json").write_text(json.dumps({"current_model_id": "grok-4.7", "reasoning_effort": "High"}),
                                                 encoding="utf8")
            forked = sessions / "forked-session"
            forked.mkdir()
            # A fork repeats the inherited turn t1 and adds one of its own.
            (forked / "usage.json").write_text(usage("forked-session", [turn("t1", 4000, 2 * 10**9), turn("t3", 800, 10**8)]),
                                               encoding="utf8")
            (child / "usage.json").write_text(usage("child-session", [turn("t2", 1000, 10**9)]), encoding="utf8")
            (parent / "subagents/sub-1/meta.json").write_text(json.dumps(
                {"subagent_id": "sub-1", "child_session_id": "child-session", "subagent_type": "explore"}), encoding="utf8")
            claude = root / "claude/projects/repo/main-thread/subagents"
            claude.mkdir(parents=True)
            usage_row = lambda uid, session: {"uuid": uid, "type": "assistant", "sessionId": session, "timestamp": now.isoformat(),
                                            "message": {"id": uid, "model": "claude-opus-4-8",
                                                        "usage": {"input_tokens": 100, "output_tokens": 50}}}
            (root / "claude/projects/repo/main-thread.jsonl").write_text(json.dumps(usage_row("m1", "main-thread")), encoding="utf8")
            (claude / "agent-a1.jsonl").write_text(json.dumps(usage_row("s1", "main-thread")), encoding="utf8")
            (claude / "agent-a1.meta.json").write_text(json.dumps({"agentType": "Explore"}), encoding="utf8")
            (root / "profiles.json").write_text(json.dumps([
                {"id": "grok", "name": "Grok fixture", "provider": "cursor", "codexHome": str(grok_profile)},
                {"id": "claude", "name": "Claude fixture", "provider": "claude", "codexHome": str(root / "claude")},
            ]), encoding="utf8")
            env = {**os.environ, "AI_HUB_LAUNCHER_ROOT": folder, "GROK_HOME": str(root / "default-grok")}
            response = request("sessions", env, days=7)
            self.assertTrue(response["ok"], response)
            agents = response["data"]["agents"]
            grok = agents["providers"]["grok"]
            self.assertEqual((grok["main"]["work"], grok["sub"]["work"]), (2400, 500))
            self.assertEqual(grok["main"]["cost"] + grok["sub"]["cost"], 31 * 10**8)
            rollup = response["data"]["grok"]
            self.assertEqual((rollup["totals"]["turns"], rollup["totals"]["cost"], rollup["totals"]["subWork"]), (3, 31 * 10**8, 500))
            high = next(row for row in rollup["models"] if row["effort"] == "high")
            self.assertEqual((high["turns"], high["reasoning"], high["cacheRead"], high["input"]), (1, 500, 2000, 3000))
            self.assertEqual(sum(rollup["byProfile"]["grok"].values()), 2900)
            self.assertEqual(request("sessions", env, days=7, scope="claude")["data"]["grok"]["totals"]["turns"], 0)
            claude_row = agents["providers"]["claude"]
            self.assertEqual((claude_row["main"]["work"], claude_row["sub"]["work"]), (150, 150))
            types = {(row["provider"], row["type"]): row["runs"] for row in agents["types"]}
            self.assertEqual(types, {("grok", "explore"): 1, ("claude", "Explore"): 1})
            grok_session = next(row for row in response["data"]["sessions"] if row["provider"] == "grok" and row["parent"])
            self.assertEqual((grok_session["agent"], grok_session["profileIds"]), ("explore", ["grok"]))

    def test_antigravity_generations_decode_tokens_and_link_subagents(self):
        def key(number, kind):
            return varint(number << 3 | kind)
        def varint(value):
            out = bytearray()
            while True:
                byte = value & 0x7F
                value >>= 7
                out.append(byte | (0x80 if value else 0))
                if not value:
                    return bytes(out)
        def message(*parts):
            body = b""
            for number, value in parts:
                if isinstance(value, int):
                    body += key(number, 0) + varint(value)
                else:
                    value = value.encode() if isinstance(value, str) else value
                    body += key(number, 2) + varint(len(value)) + value
            return body
        def gen(step, uncached, output, cached, thinking):
            usage = message((1, 1525), (2, uncached), (3, output), (5, cached), (9, thinking))
            setting = message((1, "last_step_index"), (2, str(step)))
            return message((1, message((4, usage), (19, "gemini-4-hydrogen"), (20, setting))))
        with tempfile.TemporaryDirectory(prefix="hub-agy-fixture-") as folder:
            root = Path(folder)
            app = root / "gemini/antigravity-cli"
            (app / "conversations").mkdir(parents=True)
            moment = int(dt.datetime.now().timestamp())
            for conversation, rows in {"parent-conv": [gen(0, 1000, 200, 5000, 50), gen(2, 300, 100, 6000, 20)],
                                       "child-conv": [gen(0, 700, 80, 0, 10)]}.items():
                db = sqlite3.connect(app / "conversations" / (conversation + ".db"))
                db.execute("create table gen_metadata (idx integer primary key, data blob, size integer)")
                db.execute("create table steps (idx integer primary key, metadata blob)")
                db.executemany("insert into gen_metadata values (?,?,0)", list(enumerate(rows)))
                db.executemany("insert into steps values (?,?)",
                               [(step, message((1, message((1, moment + step))))) for step in range(3)])
                db.commit()
                db.close()
            db = sqlite3.connect(app / "conversation_summaries.db")
            db.execute("create table conversation_summaries (conversation_id text, parent_conversation_id text, "
                       "agent_name text, last_modified_time text)")
            db.executemany("insert into conversation_summaries values (?,?,?,?)",
                           [("parent-conv", "", "", ""), ("child-conv", "parent-conv", "research", "")])
            db.commit()
            db.close()
            (root / "profiles.json").write_text(json.dumps([
                {"id": "agy", "name": "Antigravity fixture", "provider": "antigravity"}]), encoding="utf8")
            env = {**os.environ, "AI_HUB_LAUNCHER_ROOT": folder, "AI_HUB_GEMINI_HOME": str(root / "gemini"),
                   "GROK_HOME": str(root / "no-grok")}
            response = request("sessions", env, days=7, scope="agy")
            self.assertTrue(response["ok"], response)
            agents = response["data"]["agents"]["providers"]["antigravity"]
            # Work = uncached input + output + thinking; cache reads are excluded.
            self.assertEqual((agents["main"]["work"], agents["sub"]["work"]), (1670, 790))
            parent = next(row for row in response["data"]["sessions"] if not row["parent"])
            self.assertEqual((parent["requests"], parent["cacheRead"], parent["output"]), (2, 11000, 370))
            self.assertEqual(parent["models"][0]["name"], "Gemini 4 Hydrogen")
            self.assertEqual(response["data"]["agents"]["types"][0]["type"], "research")

    def test_model_only_quota_does_not_supply_account_weekly_limit(self):
        spec = importlib.util.spec_from_file_location("hub_model_quota_bridge", BRIDGE)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        row = {"id": "claude", "name": "Claude", "provider": "claude", "weeklyLimitUsedPercent": 9,
               "usageSummary": {"claudeWeeklyModelUsage": {"Fable": 9},
                                "claudeUsageStatus": "Current week (Fable): 9% used"}}
        profile = bridge.public_profile(row, {})
        self.assertTrue(profile["weeklyModelOnly"])
        self.assertIsNone(profile["weeklyLimitUsedPercent"])
        self.assertEqual(profile["modelMeters"][0]["used"], 9)

    def test_online_link_is_resolved_from_the_selected_account(self):
        spec = importlib.util.spec_from_file_location("hub_online_test_bridge", BRIDGE)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        profile = {"id": "work", "provider": "claude", "browserProfileMode": "isolated",
                   "onlineLinks": [{"key": "custom-work", "label": "Work", "url": "https://example.com/work"}]}
        engine = Mock()
        engine.open_online_link.return_value = (True, "Opened Work")
        with patch.object(bridge, "profiles", return_value=[profile]), patch.object(bridge, "backend", return_value=engine):
            result = bridge.run({"command": "open-account-link", "id": "work", "key": "custom-work",
                                 "url": "https://example.com/ignored"})
            with self.assertRaisesRegex(ValueError, "unavailable"):
                bridge.run({"command": "open-account-link", "id": "work", "key": "unlisted"})
        self.assertTrue(result["ok"])
        engine.open_online_link.assert_called_once_with(profile, profile["onlineLinks"][0])
        grok_links = bridge.account_online_links({"provider": "cursor"})
        self.assertIn("Grok Bot usage and resets", [link["label"] for link in grok_links])
        self.assertTrue(all("cursor.com" not in link["url"] for link in grok_links))
        for provider, key in [("codex", "codex-settings"), ("cursor", "bot")]:
            custom = {"key": key, "label": "Custom", "url": "https://example.com/other"}
            links = bridge.account_online_links({"provider": provider, "onlineLinks": [custom]})
            self.assertEqual(len(links), len({link["key"] for link in links}))
            self.assertEqual(next(link for link in links if link["label"] == "Custom")["key"], "custom-" + key)

    def test_grok_logout_uses_the_selected_cli_profile(self):
        spec = importlib.util.spec_from_file_location("hub_grok_test_bridge", BRIDGE)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        with tempfile.TemporaryDirectory(prefix="hub-grok-logout-") as folder:
            root = Path(folder)
            executable = root / ".grok/bin/grok.exe"
            executable.parent.mkdir(parents=True)
            executable.touch()
            profile_home = root / "account"
            engine = Mock()
            engine._workspace.return_value = root
            engine._cli.return_value = True
            with patch.object(bridge, "backend", return_value=engine), patch.object(Path, "home", return_value=root), \
                    patch("shutil.which", return_value=None):
                ok, _ = bridge.grok_action({"codexHome": str(profile_home)}, "logout")
            self.assertTrue(ok)
            _, argv, env, _, script = engine._cli.call_args.args
            self.assertEqual(argv, [str(executable), "logout"])
            self.assertEqual(env, {"GROK_HOME": str(profile_home / "cli")})
            self.assertTrue(script.endswith(" logout"))

    def test_grok_refresh_detects_cli_and_legacy_desktop_sign_ins(self):
        spec = importlib.util.spec_from_file_location("hub_grok_login_test_bridge", BRIDGE)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        with tempfile.TemporaryDirectory(prefix="hub-grok-login-") as folder:
            home = Path(folder)
            (home / "cli").mkdir()
            (home / "cli/auth.json").write_text(json.dumps({
                "test-account": {"auth_mode":"oidc", "key":"fixture", "refresh_token":"fixture-refresh",
                                 "email":"cli@example.test"}
            }),encoding="utf-8")
            row = {"id":"grok","name":"Fixture","provider":"cursor","codexHome":str(home),
                   "lastLimitsError":"Grok Build desktop login not detected."}
            with patch.object(bridge.grok,"grok_cli",return_value="grok.exe"):
                profile = bridge.public_profile(row,{})
                self.assertEqual(profile["state"],"ready")
                self.assertEqual(profile["grokLogin"],{"cli":True,"desktop":False,"differentAccounts":False})
                self.assertEqual(bridge.grok_action(row,"refresh"),(True,"Grok Build CLI login saved."))
                self.assertEqual(row["accountEmail"],"cli@example.test")
                database = home / "User/globalStorage/state.vscdb"
                database.parent.mkdir(parents=True)
                db = sqlite3.connect(database)
                try:
                    db.execute("create table ItemTable (key text primary key,value text)")
                    db.executemany("insert into ItemTable values (?,?)",[
                        ("cursorAuth/refreshToken","fixture"),("cursorAuth/cachedEmail","desktop@example.test"),
                        ("cursorAuth/stripeMembershipType","premium")
                    ])
                    db.commit()
                finally:
                    db.close()
                self.assertEqual(bridge.grok_action(row,"refresh"),(True,"Grok Build CLI and Desktop login saved."))
                self.assertTrue(row["grokLogin"]["differentAccounts"])
                self.assertFalse(row["accountPlan"])
                self.assertEqual(bridge.grok.linked_login(home)[1],home)

    def test_every_failed_grok_check_has_its_own_time(self):
        spec = importlib.util.spec_from_file_location("hub_grok_failed_test_bridge", BRIDGE)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        row = {"id": "g", "provider": "cursor", "lastLimitsRefreshUtc": "2026-12-28T00:00:00+00:00"}
        times = ["2026-12-28T05:00:00+00:00", "2026-12-28T05:05:00+00:00"]
        seen = []
        with patch.object(bridge.grok, "refresh", return_value=(False, "Grok Build was not found.")), \
                patch.object(bridge.core, "iso_utc_now", side_effect=times):
            for _ in times:
                self.assertEqual(bridge.grok_action(row, "refresh"), (False, "Grok Build was not found."))
                seen.append(row["lastLimitsRefreshUtc"])
        self.assertEqual(seen, times)

    def test_grok_weekly_reading_preserves_profile_id_and_records_provider_reset(self):
        spec = importlib.util.spec_from_file_location("hub_grok_usage_test", BRIDGE)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        from ai_account_hub.providers.grok_usage import parse_grok_usage
        now = dt.datetime(2026,12,4,16,0).astimezone()
        reading = parse_grok_usage([
            "│ Weekly limit (SuperGrok) │", "│ █████░░░ 19% │", "│ Resets: December 10, 18:35 │",
            "│ Session usage: 5h at 0% token cache │",
        ],now)
        self.assertEqual(reading["used"],19)
        self.assertEqual(reading["period"],"weekly")
        self.assertEqual(reading["reset"][:16],"2026-12-10T18:35")
        self.assertIsNone(parse_grok_usage(["Session usage: 5h at 0% token cache"],now))
        row = {"id":"legacy-grok","name":"Cursor Account","provider":"cursor","codexHome":"fixture"}
        with patch.object(bridge.grok,"linked_login",return_value=(Path("cli"),Path("desktop"),{"saved":True},{})), \
                patch.object(bridge.grok,"grok_cli",return_value="grok.exe"), \
                patch.object(bridge.grok.grok_usage,"probe_grok_usage",return_value=reading), \
                patch.object(bridge.core,"record_profile_history") as record:
            self.assertTrue(bridge.grok_action(row,"refresh")[0])
            profile = bridge.public_profile(row,{})
        self.assertEqual(profile["id"],"legacy-grok")
        self.assertEqual(profile["name"],"Grok Build Account")
        self.assertEqual(profile["plan"],"SuperGrok")
        self.assertEqual(profile["weeklyLimitUsedPercent"],19)
        self.assertEqual(profile["weeklyLimitResetUtc"],reading["reset"])
        self.assertFalse(profile["shortLimitUsedPercent"])
        self.assertEqual(record.call_args.args[1],"grok-cli-usage")

    def test_profile_edits_use_existing_format_and_unlink_preserves_files(self):
        with tempfile.TemporaryDirectory(prefix="hub-electron-fixture-") as folder:
            home = Path(folder) / "grok-profile"
            home.mkdir()
            proof = home / "preserve.txt"
            proof.write_text("keep", encoding="utf-8")
            env = {**os.environ, "AI_HUB_LAUNCHER_ROOT": folder}
            data = request("save-profile", env, name="Grok test", provider="grok",
                           codexHome=str(home), hidden=False)
            self.assertTrue(data["ok"], data)
            profile_id = data["data"]["id"]
            stored = json.loads((Path(folder) / "profiles.json").read_text(encoding="utf-8"))
            self.assertEqual(stored[0]["provider"], "cursor")
            self.assertEqual(stored[0]["id"], profile_id)
            self.assertEqual(request("read", env)["data"]["profiles"][0]["provider"], "grok")
            self.assertTrue(request("remove-profile", env, id=profile_id)["ok"])
            self.assertEqual(request("read", env)["data"]["profiles"], [])
            self.assertEqual(proof.read_text(encoding="utf-8"), "keep")

    def test_demo_has_usage_and_disables_provider_actions(self):
        snapshot = request("stats", demo=True, days=14)
        self.assertTrue(snapshot["ok"], snapshot)
        self.assertTrue(snapshot["data"]["tasks"])
        self.assertTrue(snapshot["data"]["models"])
        quota = request("read", demo=True)["data"]["limits"]
        self.assertTrue(any(day["drawdown"] > 0 for meter in quota for day in meter["days"]))
        self.assertFalse(request("action", demo=True, id="test", action="desktop")["ok"])
        self.assertFalse(request("community-submit", demo=True, payload={})["ok"])

    def test_quota_movement_uses_intraday_increases_and_separates_resets(self):
        spec = importlib.util.spec_from_file_location("hub_quota_test_bridge", BRIDGE)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        start = dt.datetime.now().astimezone().replace(hour=7,minute=0,second=0,microsecond=0)
        reset = start + dt.timedelta(hours=5)
        next_reset = reset + dt.timedelta(hours=5)
        series = {
            start: (65,reset,False),
            start + dt.timedelta(minutes=10): (100,reset,False),
            start + dt.timedelta(minutes=20): (100,reset,False),
            start + dt.timedelta(minutes=30): (76,reset,False),
            start + dt.timedelta(minutes=40): (100,reset,False),
            reset + dt.timedelta(minutes=3): (4,next_reset,False),
            reset + dt.timedelta(minutes=10): (14,next_reset,False),
            reset + dt.timedelta(minutes=15): (1,next_reset,True),
            reset + dt.timedelta(minutes=20): (55,None,False),
        }
        quota = bridge_quota.summarize_quota("account","short","5h",series)
        self.assertEqual(quota["days"], [{"day":start.date().isoformat(), "samples":9, "pairs":4,
                                         "drawdown":45, "atLimit":True, "hitLimit":1, "resets":2,
                                         "peak":100, "last":55}])
        self.assertEqual(quota["recent"][7]["event"], "Allowance dropped after a reset request")
        self.assertIsNone(quota["recent"][-1]["change"])

    def test_claude_model_reset_uses_its_reading_date_and_does_not_exhaust_other_models(self):
        spec = importlib.util.spec_from_file_location("hub_model_quota_test_bridge", BRIDGE)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        at = (dt.datetime.now().astimezone() - dt.timedelta(days=6)).replace(hour=10)
        summary = {"claudeWeeklyModelUsage":{"Fable":100}, "claudeAuthStatus":{"loggedIn":True},
                   "claudeUsageStatus":"Current session: 20% used\nCurrent week (Fable): 100% used resets tomorrow at 8 am"}
        row = {"id":"claude","name":"Fixture","provider":"claude","usageSummary":summary,
               "lastLimitsRefreshUtc":at.isoformat(),"shortLimitUsedPercent":20,
               "weeklyLimitUsedPercent":100,"limitReachedType":"Claude weekly limit"}
        profile = bridge.public_profile(row,{})
        reset = dt.datetime.fromisoformat(profile["modelMeters"][0]["reset"]).astimezone()
        self.assertEqual(reset.date(), at.date() + dt.timedelta(days=1))
        self.assertEqual(profile["observedQuotaWindows"], ["short","model"])
        self.assertEqual(profile["state"], "ready")
        self.assertIsNone(profile["weeklyLimitUsedPercent"])

    def test_desktop_dispatch_preserves_credential_switch_for_codex_and_claude(self):
        spec = importlib.util.spec_from_file_location("hub_test_bridge", BRIDGE)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        engine = Mock()
        engine.codex_switch_desktop.return_value = (True, "Codex switched")
        engine.claude_switch_desktop.return_value = (True, "Claude switched")
        codex = {"provider": "codex", "name": "Personal"}
        claude = {"provider": "claude", "name": "Work"}
        rows = [codex, claude]
        with patch.object(bridge, "backend", return_value=engine):
            self.assertEqual(bridge.apply_action(codex, "desktop", rows), (True, "Codex switched"))
            self.assertEqual(bridge.apply_action(claude, "desktop", rows), (True, "Claude switched"))
        engine.codex_switch_desktop.assert_called_once_with(codex)
        engine.claude_switch_desktop.assert_called_once_with(claude, rows)
        engine.action_desktop.assert_not_called()

    def test_refresh_all_keeps_going_when_a_provider_raises(self):
        spec = importlib.util.spec_from_file_location("hub_refresh_test_bridge", BRIDGE)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        original = [{"id": "one", "name": "First"}, {"id": "two", "name": "Second"}]
        profiles = [dict(row) for row in original]

        def refresh(row, _action, _rows, _report):
            if row["id"] == "one":
                raise RuntimeError("node: error [ERR_MODULE_NOT_FOUND]\nlong stack")
            row["weeklyLimitUsedPercent"] = "15"
            return True, "Refreshed"

        with patch.object(bridge, "profiles", side_effect=[profiles, original]), \
                patch.object(bridge, "apply_action", side_effect=refresh), \
                patch.object(bridge.core, "save_profiles") as save:
            messages = []
            result = bridge.action_request({"action": "refresh"}, messages.append)

        self.assertEqual([row["ok"] for row in result["results"]], [False, True])
        self.assertNotIn("ERR_MODULE_NOT_FOUND", result["results"][0]["message"])
        self.assertIn("missing", save.call_args.args[0][0]["lastLimitsError"])
        self.assertEqual(save.call_args.args[0][1]["weeklyLimitUsedPercent"], "15")
        self.assertEqual(messages[::2], ["Refreshing First…", "Refreshing Second…"])
        self.assertEqual(messages[1::2], [row["message"] for row in result["results"]])

    def test_quota_history_keeps_plan_period_and_drops_unknown_short_windows(self):
        spec = importlib.util.spec_from_file_location("hub_limit_test_bridge", BRIDGE)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        now = dt.datetime.now().astimezone().replace(hour=10,minute=10)
        first = {"profileId": "codex", "provider": "codex", "refreshedAtUtc": now.isoformat(),
                 "weeklyUsedPercent": 20, "weeklyLabel": "43200m", "shortUsedPercent": 10}
        second = {"profileId": "codex", "provider": "codex", "refreshedAtUtc": (now + dt.timedelta(minutes=5)).isoformat(),
                  "weeklyUsedPercent": None, "shortUsedPercent": 11, "shortLabel": "5h"}
        with patch.object(bridge.core, "HISTORY_DB_FILE", BRIDGE), \
                patch.object(bridge.core, "history_limit_entries", return_value=[first, second]), \
                patch.object(bridge, "model_limit_history", return_value=[]):
            weekly, short = bridge.quota_history([{"id": "codex"}], 7)
        self.assertEqual((weekly["name"],weekly["recent"][0]["used"]), ("43200m",20))
        self.assertEqual((short["name"],short["recent"][0]["used"]), ("5h",11))
        self.assertEqual(short["days"][0]["samples"], 1)

    def test_manual_refresh_all_includes_hidden_profiles(self):
        spec = importlib.util.spec_from_file_location("hub_refresh_scope_test_bridge", BRIDGE)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        profiles = [{"id": "visible"}, {"id": "hidden", "hidden": True}]
        with patch.object(bridge, "profiles", return_value=profiles), \
                patch.object(bridge, "apply_action", return_value=(True, "Refreshed")):
            manual = bridge.action_request({"action": "refresh", "includeHidden": True})
            automatic = bridge.action_request({"action": "refresh", "includeHidden": False})
        self.assertEqual([row["id"] for row in manual["results"]], ["visible", "hidden"])
        self.assertEqual([row["id"] for row in automatic["results"]], ["visible"])


if __name__ == "__main__":
    unittest.main()

