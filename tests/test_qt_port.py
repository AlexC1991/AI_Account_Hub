"""General Qt UI tests for the shipped Statistics and Accounts surfaces."""

from _qt_common import *  # noqa: F401,F403


def test_single_instance_channel_focuses_existing_hub(monkeypatch, tmp_path) -> None:
    from PySide6.QtNetwork import QLocalServer
    from ai_account_hub.app import _claim_single_instance, _instance_name

    launcher_root = tmp_path / "instance-root"
    monkeypatch.setenv("AI_HUB_LAUNCHER_ROOT", str(launcher_root))
    app = QApplication.instance() or QApplication([])
    name = _instance_name()
    QLocalServer.removeServer(name)
    server = _claim_single_instance(app)
    try:
        assert server is not None
        assert _claim_single_instance(app) is None
    finally:
        if server is not None:
            server.close()
        QLocalServer.removeServer(name)
from _qt_common import _profiles, _window, _write_claude_code_state, _write_cookie_db  # noqa: F401
from PySide6.QtCore import Qt

from ai_account_hub import demo_data
from ai_account_hub.ui.screens import statistics_charts, statistics_screen
from ai_account_hub.ui.tokens import THEMES, contrast_ratio, light_variant


def test_first_run_starts_with_no_seeded_profiles(monkeypatch, tmp_path) -> None:
    launcher = tmp_path / "launcher"
    profiles_file = launcher / "profiles.json"
    monkeypatch.setattr(L.mod, "LAUNCHER_ROOT", launcher)
    monkeypatch.setattr(L.mod, "PROFILES_FILE", profiles_file)

    assert L.load_profiles() == []
    assert json.loads(profiles_file.read_text(encoding="utf-8")) == []
    assert data.load_profiles() == []


def test_window_restores_menus_icons_and_all_visible_mode() -> None:
    app, window = _window()
    try:
        assert [action.text() for action in window.menu_bar.actions()] == [
            "File",
            "Edit",
            "Window",
            "Theme",
            "Help",
        ]
        help_actions = window._menus[-1].actions()
        setup_action = next(action for action in help_actions if action.text() == "Account setup")
        assert [action.text() for action in setup_action.menu().actions()] == [
            "Claude Code",
            "Codex",
            "Grok Build",
            "Antigravity",
        ]
        # The public docs folder is lowercase ``docs/``. Windows' case-insensitive
        # filesystem hid the old "Docs" spelling; Linux/macOS checkouts do not.
        assert (Path(__file__).resolve().parents[1] / "docs" / "CLAUDE_ACCOUNT_SETUP.md").is_file()
        assert all(action.isVisible() for action in setup_action.menu().actions())
        assert window.accounts._selected is None
        assert window.accounts.action_host.isHidden()
        assert all(not card.avatar._pixmap.isNull() for card in window.accounts._cards.values())

        codex_id = data.profile_id(window.accounts._profiles[0])
        window.accounts.select(codex_id)
        assert not window.accounts.action_host.isHidden()
        assert "use_reset" in window.accounts.action_buttons
        assert not window.accounts.action_buttons["use_reset"].isEnabled()
        assert "logout" not in window.accounts.action_buttons

        window.accounts.select_all()
        assert window.accounts.action_host.isHidden()
        assert "200%" in window.accounts.kv_rows["Weekly left"].text()
    finally:
        window.close()
        app.processEvents()


def test_statistics_replaces_the_parked_coding_navigation() -> None:
    app, window = _window()
    try:
        assert window._active == "accounts"
        assert window.stack.currentWidget() is window.accounts
        assert [key for _label, key in window._seg._options] == ["accounts", "statistics"]
        window_actions = [action.text() for action in window._menus[2].actions()]
        assert "Statistics" in window_actions
        assert "Accounts" in window_actions
        assert all("Coding" not in text for text in window_actions)

        window._select_section("statistics")
        assert window.stack.currentWidget() is window.statistics
        window._select_section("accounts")
        window.accounts.select(data.profile_id(window.accounts._profiles[0]))
        assert "use_in_coding" not in window.accounts.action_buttons
    finally:
        window.close()
        app.processEvents()


def test_help_demo_starts_on_statistics_and_never_scans_real_history(monkeypatch) -> None:
    monkeypatch.setenv("AI_HUB_DEMO_START_SECTION", "statistics")
    app, window = _window()
    try:
        assert window._active == "statistics"
        assert window.stack.currentWidget() is window.statistics

        monkeypatch.setattr(demo_data, "DEMO", True)
        monkeypatch.setattr(
            statistics_screen,
            "build_benchmark_analytics",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                AssertionError("demo attempted to scan real provider history")
            ),
        )
        results = []
        worker = statistics_screen.AnalyticsWorker(demo_data.demo_profiles())
        worker.completed.connect(results.append)
        worker.run()
        assert results and results[0]["privacy"]["demo"] is True
    finally:
        window.close()
        app.processEvents()


def test_statistics_hover_details_use_human_units() -> None:
    assert "1h 01m" in statistics_screen.BenchmarkChart.point_text({
        "date": "2026-07-11", "model": "Model", "metricLabel": "Active time",
        "value": 3_660_000,
    })
    assert "2.5 pts" in statistics_screen.BenchmarkChart.point_text({
        "date": "2026-07-11", "model": "Model", "metricLabel": "5h limit burn",
        "value": 2.5,
    })
    assert "1.50B" in statistics_screen.BenchmarkChart.point_text({
        "date": "Token category", "model": "Model", "metricLabel": "Cached",
        "valueKind": "tokens", "value": 1_500_000_000,
    })


def test_statistics_distinguishes_unavailable_metrics_from_measured_zero() -> None:
    unavailable = {
        "totalTokens": 100,
        "workTokens": 0,
        "completedTasks": 0,
        "taskObservations": 0,
        "shortBurn": 0,
        "shortBurnObservations": 0,
        "normalized": {"tokensPerCompletedTask": None},
    }
    measured_zero = dict(unavailable, taskObservations=1)
    assert not statistics_charts._metric_available(unavailable, "workTokens")
    assert statistics_charts._metric_available(measured_zero, "workTokens")
    assert not statistics_charts._metric_available(unavailable, "tokensPerTask")
    assert not statistics_charts._day_available({}, "shortBurn")
    assert statistics_charts._day_available(
        {"shortBurn": 0, "shortBurnObservations": 1}, "shortBurn"
    )


def test_every_theme_mode_keeps_readable_text_and_accent_contrast() -> None:
    for name, dark in THEMES.items():
        for tokens in (dark, light_variant(name, dark)):
            assert contrast_ratio(tokens["text"], tokens["panel"]) >= 4.5
            assert contrast_ratio(tokens["text2"], tokens["panel"]) >= 4.5
            assert contrast_ratio(tokens["text3"], tokens["panel"]) >= 3.0
            assert contrast_ratio(tokens["accentText"], tokens["accent"]) >= 4.5
            assert contrast_ratio(tokens["accent"], tokens["bg"]) >= 3.0


def test_chart_tooltip_humanizes_raw_metric_identifiers() -> None:
    text = statistics_screen.BenchmarkChart.point_text({
        "date": "completedTasks",
        "model": "Example model",
        "metricLabel": "completedTasks",
        "value": 12,
    })
    assert "Completed tasks" in text
    assert "completedTasks" not in text


def test_statistics_uses_backend_profile_ids_for_codex_without_explicit_id() -> None:
    app, window = _window()
    try:
        profile = {
            "name": "Codex Path Identity",
            "provider": "codex",
            "codexHome": str(Path(TEST_ROOT.name) / "path-identity"),
        }
        window.statistics.set_profiles([profile])
        canonical = L.profile_id(profile)
        assert canonical == profile["codexHome"]
        account_index = window.statistics.account_filter.findData(canonical)
        assert account_index > 0
        window.statistics.account_filter.setCurrentIndex(account_index)
        assert window.statistics._selected_profiles() == [profile]
        assert window.statistics.account_filter.currentData() == L.profile_id(profile)
    finally:
        window.close()
        app.processEvents()


def test_statistics_shares_codex_model_names_but_keeps_account_usage_separate() -> None:
    app, window = _window()
    try:
        profiles = [
            {"id": "codex:one", "name": "One", "provider": "codex", "codexHome": "one"},
            {"id": "codex:two", "name": "Two", "provider": "codex", "codexHome": "two"},
        ]
        screen = window.statistics
        screen._profiles = profiles
        screen.account_filter.blockSignals(True)
        screen.account_filter.clear()
        screen.account_filter.addItem("All visible accounts", "all")
        screen.account_filter.addItem("One", "codex:one")
        screen.account_filter.addItem("Two", "codex:two")
        screen.account_filter.blockSignals(False)
        screen._snapshot = {
            "coverage": [],
            "codexShared": {},
            "modelCatalog": [{
                "provider": "codex",
                "modelId": "gpt-5.5",
                "modelName": "GPT-5.5",
                "modelLabel": "GPT-5.5 · XHigh",
                "filterKey": "codex|gpt-5.5|xhigh",
                "profileIds": ["codex:one", "codex:two"],
            }],
            "tasks": [],
            "limitSegments": [],
            "sourceStats": {},
            "modelUsageRows": [
                {
                    "profileId": "codex:one", "profileName": "One", "provider": "codex",
                    "modelId": "gpt-5.5", "modelName": "GPT-5.5",
                    "modelLabel": "GPT-5.5 · XHigh", "reasoningEffort": "xhigh",
                    "filterKey": "codex|gpt-5.5|xhigh",
                    "days": {"2026-07-10": {"totalTokens": 100}},
                },
                {
                    "profileId": "codex:two", "profileName": "Two", "provider": "codex",
                    "modelId": "gpt-5.5", "modelName": "GPT-5.5",
                    "modelLabel": "GPT-5.5 · XHigh", "reasoningEffort": "xhigh",
                    "filterKey": "codex|gpt-5.5|xhigh",
                    "days": {"2026-07-10": {"totalTokens": 200}},
                },
            ],
        }

        for index, expected in ((1, 100), (2, 200)):
            screen.account_filter.setCurrentIndex(index)
            screen._filter_changed()
            assert [row["modelLabel"] for row in screen._view["groups"]] == ["GPT-5.5 · XHigh"]
            assert [row["totalTokens"] for row in screen._view["groups"]] == [expected]
    finally:
        window.close()
        app.processEvents()


def test_statistics_modes_exports_and_dark_light_render_are_model_only() -> None:
    app, window = _window()
    try:
        window._select_section("statistics")
        screen = window.statistics
        screen.close_worker()
        day = _dt.date.today().isoformat()
        profiles = [
            {"id": "codex:private", "name": "Private Account Name", "provider": "codex"},
            {"id": "claude:private", "name": "Second Private Name", "provider": "claude"},
        ]
        screen._profiles = profiles
        screen.account_filter.blockSignals(True)
        screen.account_filter.clear()
        screen.account_filter.addItem("All visible accounts", "all")
        screen.account_filter.addItem("Private Account Name", "codex:private")
        screen.account_filter.addItem("Second Private Name", "claude:private")
        screen.account_filter.blockSignals(False)
        screen._snapshot = {
            "generatedAtUtc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            "sourceStats": {"files": 2, "tasks": 2}, "limitSegments": [],
            "modelUsageRows": [
                {"profileId": "codex:private", "provider": "codex", "modelId": "gpt-5.5",
                 "modelName": "GPT-5.5", "modelLabel": "GPT-5.5 - XHigh",
                 "reasoningEffort": "xhigh", "reasoningEffortName": "XHigh",
                 "filterKey": "codex|gpt-5.5|xhigh", "attributionState": "inferred",
                 "days": {day: {"inputTokens": 600, "cachedInputTokens": 300,
                     "cacheCreationTokens": 0, "reasoningTokens": 40, "outputTokens": 60,
                     "unclassifiedTokens": 0, "totalTokens": 1000}}},
                {"profileId": "codex:private", "provider": "codex", "modelId": "gpt-5.5",
                 "modelName": "GPT-5.5", "modelLabel": "GPT-5.5 - High",
                 "reasoningEffort": "high", "reasoningEffortName": "High",
                 "filterKey": "codex|gpt-5.5|high", "attributionState": "inferred",
                 "days": {day: {"inputTokens": 300, "cachedInputTokens": 100,
                     "cacheCreationTokens": 0, "reasoningTokens": 20, "outputTokens": 80,
                     "unclassifiedTokens": 0, "totalTokens": 500}}},
                {"profileId": "claude:private", "provider": "claude", "modelId": "claude-opus-4-8",
                 "modelName": "Claude Opus 4.8", "modelLabel": "Claude Opus 4.8",
                 "reasoningEffort": "", "reasoningEffortName": "",
                 "filterKey": "claude|claude-opus-4-8|", "attributionState": "observed",
                 "days": {day: {"inputTokens": 10, "cachedInputTokens": 30,
                     "cacheCreationTokens": 20, "reasoningTokens": 0, "outputTokens": 5,
                     "unclassifiedTokens": 0, "totalTokens": 65}}},
            ],
            "tasks": [
                {"taskId": "a", "provider": "codex", "profileIds": ["__codex_shared__"],
                 "accountAttribution": "shared", "day": day, "filterKey": "codex|gpt-5.5|xhigh",
                 "modelName": "GPT-5.5", "modelLabel": "GPT-5.5 - XHigh",
                 "reasoningEffort": "xhigh", "reasoningEffortName": "XHigh",
                 "status": "completed", "activityShape": "Change",
                 "totalTokens": 1000, "durationMs": 60000, "edits": 3, "filesChanged": 2,
                 "tests": 1, "testsPassed": 1, "commands": 2, "toolCalls": 3,
                 "toolErrors": 0, "linesAdded": 8, "linesDeleted": 2, "rollbacks": 0, "compactions": 0},
                {"taskId": "c", "provider": "codex", "profileIds": ["__codex_shared__"],
                 "accountAttribution": "shared", "day": day, "filterKey": "codex|gpt-5.5|high",
                 "modelName": "GPT-5.5", "modelLabel": "GPT-5.5 - High",
                 "reasoningEffort": "high", "reasoningEffortName": "High",
                 "status": "completed", "activityShape": "Change",
                 "totalTokens": 500, "durationMs": 30000, "edits": 2, "filesChanged": 1,
                 "tests": 1, "testsPassed": 1, "commands": 1, "toolCalls": 2,
                 "toolErrors": 0, "linesAdded": 4, "linesDeleted": 1, "rollbacks": 0, "compactions": 0},
                {"taskId": "b", "provider": "claude", "profileIds": ["claude:private"],
                 "accountAttribution": "exact", "day": day, "filterKey": "claude|claude-opus-4-8|",
                 "modelName": "Claude Opus 4.8", "modelLabel": "Claude Opus 4.8",
                 "reasoningEffort": "", "reasoningEffortName": "",
                 "status": "completed", "activityShape": "Verification",
                 "totalTokens": 65, "durationMs": 30000, "edits": 1, "filesChanged": 1,
                 "tests": 2, "testsPassed": 2, "commands": 2, "toolCalls": 3,
                 "toolErrors": 0, "linesAdded": 2, "linesDeleted": 1, "rollbacks": 0, "compactions": 0},
            ],
        }
        screen._filter_changed()
        assert len(screen._view["groups"]) == 3
        assert screen.tiles["models"].value.text() == "2"
        assert screen.base_model_filter.count() == 3
        assert [screen.base_model_filter.itemText(index) for index in range(screen.base_model_filter.count())].count("GPT-5.5") == 1
        assert set(screen.statistics_nav_buttons) == {
            "overview", "behaviour", "limits", "models", "productivity", "compare", "community",
        }
        hidden_key = screen._view["groups"][0]["filterKey"]
        screen.charts[0].set_hidden_keys({hidden_key})
        assert len(screen.charts[0]._active_groups()) == 2
        screen.charts[0].set_hidden_keys(set())
        window.resize(1180, 680)
        app.processEvents()
        tile_tops = {tile.geometry().top() for tile in screen.tiles.values()}
        assert len(tile_tops) == 1
        assert screen.charts[0].width() > screen.charts[1].width() * 1.15
        assert all(chart.height() >= 330 for chart in screen.charts)
        assert screen.summary_panel.geometry().bottom() < screen.charts_host.geometry().top()
        assert screen.comparison_panel.minimumHeight() >= 350
        assert not hasattr(screen, "model_scroll")
        assert screen.comparison.rowCount() == 2
        assert screen._content.width() <= screen.statistics_stack.width()
        assert [selector.count() for selector in screen.section_chart_selectors["overview"]] == [4, 4]
        assert [selector.count() for selector in screen.section_chart_selectors["models"]] == [3, 5]
        assert [selector.count() for selector in screen.section_chart_selectors["productivity"]] == [7, 5]
        assert [selector.count() for selector in screen.section_chart_selectors["compare"]] == [9, 11]

        screen.chart_selectors[0].setCurrentIndex(1)
        screen._select_statistics_section("models")
        app.processEvents()
        assert screen.model_content.width() <= screen.statistics_stack.width()
        gpt_index = screen.base_model_filter.findText("GPT-5.5")
        screen.base_model_filter.setCurrentIndex(gpt_index)
        app.processEvents()
        assert {group["modelLabel"] for group in screen.section_charts["models"][0].chart_state()[1]} == {"High", "XHigh"}
        assert {screen.reasoning_filter.itemText(index) for index in range(screen.reasoning_filter.count())} == {"All reasoning", "High", "XHigh"}
        xhigh_index = screen.reasoning_filter.findData("xhigh")
        screen.reasoning_filter.setCurrentIndex(xhigh_index)
        app.processEvents()
        assert [group["modelLabel"] for group in screen.section_charts["models"][0].chart_state()[1]] == ["XHigh"]
        screen.reasoning_filter.setCurrentIndex(0)
        screen.base_model_filter.setCurrentIndex(0)
        screen.model_sort.setCurrentIndex(screen.model_sort.findData("name"))
        app.processEvents()
        assert screen.comparison.item(0, 0).text() == "Claude Opus 4.8"
        screen.model_sort.setCurrentIndex(screen.model_sort.findData("usage"))
        app.processEvents()
        assert screen.comparison.item(0, 0).text() == "GPT-5.5"
        assert set(screen.comparison.item(0, 1).text().split(", ")) == {"High", "XHigh"}

        token_mix_index = screen.section_chart_selectors["models"][1].findText("Token category mix")
        screen.section_chart_selectors["models"][1].setCurrentIndex(token_mix_index)
        screen._render_chart("models", 1)
        assert [entry[1] for entry in screen.section_charts["models"][1].legend_entries()] == [
            "Input", "Cached", "Cache write", "Output", "Unclassified",
        ]
        codex_group = next(
            group for group in screen._view["groups"] if group["provider"] == "codex"
        )
        assert statistics_charts._token_segment_value(codex_group, "outputTokens") == (
            codex_group["outputTokens"] + codex_group["reasoningTokens"]
        )

        screen._select_statistics_section("productivity")
        app.processEvents()
        assert screen.productivity_content.width() <= screen.statistics_stack.width()
        assert screen.density._metric_columns == 4
        window.resize(1900, 900)
        app.processEvents()
        assert screen.density._metric_columns == 8
        assert screen.section_chart_hosts["productivity"]._side_by_side
        window.resize(1180, 680)
        app.processEvents()
        assert screen.density._metric_columns == 4
        assert not screen.section_chart_hosts["productivity"]._side_by_side
        assert screen.productivity_content.width() <= screen.statistics_stack.width()
        engineering_index = screen.section_chart_selectors["productivity"][1].findText("Engineering activity")
        screen.section_chart_selectors["productivity"][1].setCurrentIndex(engineering_index)
        screen._render_chart("productivity", 1)
        legend = screen.section_charts["productivity"][1].legend_entries()
        assert [entry[1] for entry in legend] == ["Edits", "File touches", "Tests", "Commands"]
        assert len({entry[2].name() for entry in legend}) == 4
        assert not any(entry[3] for entry in legend)

        screen._select_statistics_section("compare")
        app.processEvents()
        assert screen.compare_content.width() <= screen.statistics_stack.width()
        assert len(screen.compare_rows) == 2
        assert screen.compare_rows[0]["role"].text() == "Baseline"
        assert screen.compare_rows[1]["role"].text() == "Model 2"
        compare_groups = screen._groups_for_section("compare")
        assert [group["modelLabel"] for group in compare_groups] == [
            "GPT-5.5", "Claude Opus 4.8",
        ]
        assert screen.compare_reasoning_button.isEnabled()
        screen._compare_reasoning_variants()
        compare_groups = screen._groups_for_section("compare")
        assert [group["modelLabel"] for group in compare_groups] == [
            "GPT-5.5 - High", "GPT-5.5 - XHigh",
        ]
        assert {group["comparisonReasoning"] for group in compare_groups} == {
            "High", "XHigh",
        }
        assert screen.compare_table.rowCount() == 2
        assert screen.compare_table.item(0, 0).text().endswith("[Baseline]")
        assert "\n+" in screen.compare_table.item(1, 2).text()
        assert screen.compare_reasoning_button.text() == "Restore comparison"
        assert "2 observed settings" in screen.compare_roster_note.text()
        screen._compare_reasoning_variants()
        compare_groups = screen._groups_for_section("compare")
        assert [group["modelLabel"] for group in compare_groups] == [
            "GPT-5.5", "Claude Opus 4.8",
        ]
        assert screen.compare_reasoning_button.text() == "Compare reasoning"
        assert screen.section_charts["compare"][0].chart_state()[0] == "line"
        assert screen.section_charts["compare"][1].chart_state()[0] == "comparison_bar"
        delta_chart = screen.section_charts["compare"][1]
        delta_chart.resize(760, 360)
        delta_chart.grab()
        baseline_targets = [
            (rect, payload)
            for rect, payload in delta_chart._hit_targets
            if payload.get("comparisonRole") == "baseline"
        ]
        assert baseline_targets
        baseline_rect, _payload = baseline_targets[0]
        assert baseline_rect.height() > 10
        assert abs(baseline_rect.bottom() - (delta_chart._plot().bottom() + 5)) < 0.1
        delta_chart.mouseMoveEvent(SimpleNamespace(
            position=lambda: baseline_rect.center(),
            buttons=lambda: Qt.NoButton,
        ))
        app.processEvents()
        # The chart can sit below the scroll viewport in offscreen CI, but the
        # hover handler must still explicitly show its stable child card.
        assert not delta_chart._hover_card.isHidden()
        assert delta_chart._hover_card.title.text()
        first_reasoning = screen.compare_rows[0]["reasoning"]
        first_reasoning.setCurrentIndex(first_reasoning.findData("xhigh"))
        app.processEvents()
        assert screen._groups_for_section("compare")[0]["modelLabel"] == "GPT-5.5 - XHigh"
        screen._add_compare_row()
        app.processEvents()
        assert len(screen.compare_rows) == 3
        assert screen.compare_rows[0]["remove"].isEnabled()
        window.resize(1900, 900)
        app.processEvents()
        assert screen.section_chart_hosts["compare"]._side_by_side
        window.resize(1180, 680)
        app.processEvents()
        assert not screen.section_chart_hosts["compare"]._side_by_side

        screen._select_statistics_section("overview")
        app.processEvents()
        assert screen.chart_selectors[0].currentIndex() == 1
        screen.bottom_view.setCurrentIndex(1)
        screen._select_statistics_section("models")
        app.processEvents()
        assert screen.journal.isVisible()
        assert not screen.comparison.isVisible()
        screen.bottom_view.setCurrentIndex(0)

        output = Path(TEST_ROOT.name) / "density.csv"
        dark_png = Path(TEST_ROOT.name) / "statistics-dark.png"
        light_png = Path(TEST_ROOT.name) / "statistics-light.png"
        screen.export_csv_to(output)
        csv_text = output.read_text(encoding="utf-8")
        assert "Private Account Name" not in csv_text
        assert "Second Private Name" not in csv_text
        assert "GPT-5.5" in csv_text and "Claude Opus 4.8" in csv_text

        screen._select_statistics_section("overview")
        screen.chart_selectors[0].setCurrentIndex(0)
        screen.chart_selectors[1].setCurrentIndex(0)
        window.resize(1180, 680)
        app.processEvents()
        assert screen.export_png_to(dark_png)
        window.theme.set_mode("light")
        app.processEvents()
        assert screen.export_png_to(light_png)
        assert dark_png.stat().st_size > 1000
        assert light_png.stat().st_size > 1000
        chart_state = json.dumps([
            chart.chart_state()[1]
            for charts in screen.section_charts.values()
            for chart in charts
        ])
        assert "Private Account Name" not in chart_state
        assert "Second Private Name" not in chart_state
        table_text = " ".join(
            screen.comparison.item(row, column).text()
            for row in range(screen.comparison.rowCount())
            for column in range(screen.comparison.columnCount())
            if screen.comparison.item(row, column) is not None
        )
        assert "Private Account Name" not in table_text
        assert "Second Private Name" not in table_text
        compare_text = " ".join(
            screen.compare_table.item(row, column).text()
            for row in range(screen.compare_table.rowCount())
            for column in range(screen.compare_table.columnCount())
            if screen.compare_table.item(row, column) is not None
        )
        assert "Private Account Name" not in compare_text
        assert "Second Private Name" not in compare_text
    finally:
        window.close()
        app.processEvents()


def test_claude_account_detail_shows_desktop_state_and_actions() -> None:
    app, window = _window()
    try:
        claude = window.accounts._profiles[1]
        window.accounts.select(data.profile_id(claude))
        assert window.accounts.kv_rows["Desktop"].text() == "Not captured"
        assert "matching Claude account" in window.accounts.kv_rows["Desktop"].toolTip()
        assert "desktop_login" in window.accounts.action_buttons
        assert "desktop_capture" not in window.accounts.action_buttons
    finally:
        window.close()
        app.processEvents()


def test_add_dialog_does_not_offer_test_only_claude_desktop_profile() -> None:
    app = QApplication.instance() or QApplication([])
    dialog = AddProfileDialog(None, 0)
    offered = [
        dialog.provider.itemData(index)
        for index in range(dialog.provider.count())
    ]

    assert dialog.provider.findText("Claude Desktop (free)") == -1
    assert all(
        not (isinstance(item, (tuple, list)) and len(item) > 1 and item[1] == "desktop")
        for item in offered
    )
    dialog.close()
    app.processEvents()


def test_add_dialog_explains_paid_claude_two_login_flow() -> None:
    app = QApplication.instance() or QApplication([])
    dialog = AddProfileDialog(None, 0)
    index = dialog.provider.findText("Claude Code (paid)")
    assert index >= 0
    dialog.provider.setCurrentIndex(index)

    assert dialog.plan.isEnabled()
    assert "use Login for Claude Code" in dialog.provider_note.text()
    assert "Desktop Login for Claude Desktop" in dialog.provider_note.text()

    dialog.close()
    app.processEvents()


def test_desktop_only_profile_blocks_cli_actions() -> None:
    app, window = _window()
    try:
        desktop_only = L.normalize_profile(
            {
                "id": "claude:desktop-only-ui",
                "name": "Claude Gmail",
                "provider": "claude",
                "claudeProfileType": "desktop",
                "accountPlan": "Free",
                "claudeDesktopCaptured": False,
            },
            2,
        )
        profiles = [*window.accounts._profiles, desktop_only]
        window.accounts.set_profiles(profiles)
        window.accounts.select(data.profile_id(desktop_only))

        assert "use_in_coding" not in window.accounts.action_buttons
        assert "login" not in window.accounts.action_buttons
        assert "status" not in window.accounts.action_buttons
        assert "doctor" not in window.accounts.action_buttons
        assert "desktop_login" in window.accounts.action_buttons
        assert "desktop_capture" not in window.accounts.action_buttons
        assert "cli" in window.accounts.action_buttons
        assert not window.accounts.action_buttons["cli"].isEnabled()
    finally:
        window.close()
        app.processEvents()


def test_activity_log_renders_newest_first_without_splitting_multiline_entries() -> None:
    app, window = _window()
    try:
        window.accounts._append_log("old event")
        window.accounts._append_log("new event\ncontinued detail")
        text = window.accounts.log_view.text()
        assert text.index("new event") < text.index("old event")
        assert text.index("new event") < text.index("continued detail") < text.index("old event")
    finally:
        window.close()
        app.processEvents()


def test_capacity_sorts_default_to_most_left_and_keep_unknown_last() -> None:
    app, window = _window()
    try:
        root = Path(TEST_ROOT.name)
        profiles = [
            L.normalize_profile(
                {
                    "id": "codex:high",
                    "name": "High left",
                    "provider": "codex",
                    "codexHome": str(root / "sort-high"),
                    "weeklyLimitUsedPercent": "10",
                    "shortLimitUsedPercent": "20",
                },
                0,
            ),
            L.normalize_profile(
                {
                    "id": "codex:mid",
                    "name": "Middle left",
                    "provider": "codex",
                    "codexHome": str(root / "sort-mid"),
                    "weeklyLimitUsedPercent": "60",
                    "shortLimitUsedPercent": "70",
                },
                1,
            ),
            L.normalize_profile(
                {
                    "id": "codex:empty",
                    "name": "Exhausted",
                    "provider": "codex",
                    "codexHome": str(root / "sort-empty"),
                    "weeklyLimitUsedPercent": "100",
                    "shortLimitUsedPercent": "100",
                    "limitReachedType": "session",
                },
                2,
            ),
            L.normalize_profile(
                {
                    "id": "claude:unknown",
                    "name": "Unknown",
                    "provider": "claude",
                    "claudeProfileType": "desktop",
                },
                3,
            ),
        ]
        window.accounts.set_profiles(profiles)

        window.accounts.sort_by.setCurrentText("Session left")
        assert window.accounts._sort_desc is True
        assert window.accounts.sort_dir_btn.text() == "↓"
        assert [p["name"] for p in window.accounts._sorted_profiles()] == [
            "High left", "Middle left", "Exhausted", "Unknown",
        ]

        window.accounts._toggle_sort_dir()
        assert [p["name"] for p in window.accounts._sorted_profiles()] == [
            "Exhausted", "Middle left", "High left", "Unknown",
        ]

        window.accounts.sort_by.setCurrentText("Weekly left")
        assert window.accounts._sort_desc is True
        assert [p["name"] for p in window.accounts._sorted_profiles()] == [
            "High left", "Middle left", "Exhausted", "Unknown",
        ]
    finally:
        window.close()
        app.processEvents()


def test_ready_countdown_does_not_render_ready_in_now() -> None:
    profile = _profiles()[0]
    profile["cooldownUntilUtc"] = L.iso_utc_now()
    assert L.ready_countdown(profile) == ""


def test_claude_all_models_week_is_not_overwritten_by_model_row() -> None:
    parsed = L.parse_claude_usage_text(
        "Current session: 44% used · resets Jul 3, 1am (Australia/Sydney)\n"
        "Current week (all models): 22% used · resets Jul 4, 1pm (Australia/Sydney)\n"
        "Current week (Fable): 0% used"
    )
    assert parsed["weeklyUsedPercent"] == 22.0
    assert parsed["weeklyModelUsedPercent"] == {"Fable": 0.0}




def test_codex_weekly_reset_prefers_api_reset_over_usage_estimate() -> None:
    # Codex reports an actual weekly-window reset; it must win over the
    # earliest-used-day + 7 usage estimate (which used to override it).
    api_reset = (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(days=5)).isoformat()
    today = _dt.datetime.now(_dt.timezone.utc).date()
    result = {
        "ok": True,
        "rateLimits": {"weeklyWindow": {"resetsAtIso": api_reset, "windowDurationMins": 10080}},
        "usage": {"dailyUsageBuckets": [{"date": (today - _dt.timedelta(days=4)).isoformat(), "totalTokens": 1000}]},
    }
    estimate, source = L.get_weekly_reset_estimate({}, result)
    assert source == "api"
    assert estimate == L.iso_from_value(api_reset)

    # And set_profile_limits_from_result stores that actual reset in both fields.
    profile: dict = {}
    L.set_profile_limits_from_result(profile, result)
    assert profile["weeklyResetEstimateUtc"] == L.iso_from_value(api_reset)
    assert profile["weeklyLimitResetUtc"] == L.iso_from_value(api_reset)


def test_codex_weekly_reset_estimates_only_when_provider_omits_reset() -> None:
    today = _dt.datetime.now(_dt.timezone.utc).date()
    result = {
        "ok": True,
        "rateLimits": {"weeklyWindow": {}},
        "usage": {"dailyUsageBuckets": [{"date": (today - _dt.timedelta(days=4)).isoformat(), "totalTokens": 1000}]},
    }
    estimate, source = L.get_weekly_reset_estimate({}, result)
    assert source == "usage"
    assert estimate.startswith((today + _dt.timedelta(days=3)).isoformat())
