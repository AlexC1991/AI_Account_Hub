from __future__ import annotations

import json
import os
import time
import datetime as dt
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from _qt_common import _window
from ai_account_hub.core.community_api import (
    CloudflareCommunityApi,
    CommunityApiError,
    TestCommunityApi as LocalCommunityApi,
    build_submission_payload,
    validate_submission,
)
from ai_account_hub.core.community_identity import CommunityIdentityStore


def _groups() -> list[dict]:
    return [{
        "provider": "codex",
        "modelId": "gpt-5.5",
        "reasoningEffort": "xhigh",
        "totalTokens": 1200,
        "completedTasks": 4,
        "activeMs": 5000,
        "edits": 7,
        "filesChanged": 3,
        "tests": 2,
        "commands": 9,
        "shortBurn": 4.5,
        "weeklyBurn": 1.25,
        "profileName": "Private Account",
        "workspace": "C:/private/project",
    }]


def _snapshot() -> dict:
    day = dt.date.today().isoformat()
    return {
        "generatedAtUtc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "sourceStats": {},
        "limitSegments": [],
        "modelUsageRows": [{
            "profileId": "codex:test",
            "provider": "codex",
            "modelId": "gpt-5.5",
            "modelName": "GPT-5.5",
            "modelLabel": "GPT-5.5 - XHigh",
            "reasoningEffort": "xhigh",
            "reasoningEffortName": "XHigh",
            "filterKey": "codex|gpt-5.5|xhigh",
            "attributionState": "inferred",
            "days": {day: {"inputTokens": 1200, "totalTokens": 1200}},
        }],
        "tasks": [],
    }


def test_community_payload_is_strictly_allowlisted() -> None:
    payload = build_submission_payload(_groups())
    serialized = json.dumps(payload)
    assert "Private Account" not in serialized
    assert "C:/private" not in serialized
    assert set(payload) == {
        "schemaVersion", "periodStartUtc", "periodEndUtc", "source", "records",
    }
    assert set(payload["records"][0]) == {
        "provider", "modelId", "reasoningEffort", "totalTokens",
        "completedTasks", "activeMs", "edits", "filesChanged", "tests",
        "commands", "shortBurn", "weeklyBurn",
    }


def test_daily_payload_uses_only_latest_available_day() -> None:
    group = _groups()[0]
    group["days"] = {
        "2026-07-10": {"tokens": 100, "tasks": 1, "edits": 2},
        "2026-07-11": {"tokens": 250, "tasks": 3, "edits": 5},
    }
    payload = build_submission_payload([group], days=1)
    record = payload["records"][0]
    assert record["totalTokens"] == 250
    assert record["completedTasks"] == 3
    assert record["edits"] == 5
    assert payload["periodStartUtc"].startswith("2026-07-11")


def test_community_payload_preserves_provider_account_means() -> None:
    app, window = _window()
    try:
        day = dt.date.today().isoformat()
        key = "codex|gpt-5.5|xhigh"
        window.statistics._snapshot = {
            "modelUsageRows": [
                {
                    "profileId": "codex:one", "provider": "codex", "modelId": "gpt-5.5",
                    "modelName": "GPT-5.5", "modelLabel": "GPT-5.5 - XHigh",
                    "reasoningEffort": "xhigh", "reasoningEffortName": "XHigh",
                    "filterKey": key, "attributionState": "inferred",
                    "days": {day: {"inputTokens": 100, "totalTokens": 100}},
                },
                {
                    "profileId": "codex:two", "provider": "codex", "modelId": "gpt-5.5",
                    "modelName": "GPT-5.5", "modelLabel": "GPT-5.5 - XHigh",
                    "reasoningEffort": "xhigh", "reasoningEffortName": "XHigh",
                    "filterKey": key, "attributionState": "inferred",
                    "days": {day: {"inputTokens": 300, "totalTokens": 300}},
                },
            ],
            "tasks": [{
                "provider": "codex", "profileIds": ["__codex_shared__"],
                "accountAttribution": "shared", "day": day, "filterKey": key,
                "status": "completed", "totalTokens": 100, "filesChanged": 1,
            }],
            "limitSegments": [],
            "sourceStats": {},
        }
        record = window.statistics.community_payload()["records"][0]
        assert record["totalTokens"] == 200
        assert record["completedTasks"] == 0.5
        assert record["filesChanged"] == 0.5
    finally:
        window.close()
        app.processEvents()


def test_community_api_rejects_new_or_private_fields() -> None:
    payload = build_submission_payload(_groups())
    payload["records"][0]["email"] = "private@example.com"
    with pytest.raises(CommunityApiError, match="Unexpected record fields"):
        validate_submission(payload)


def test_community_api_rejects_duplicate_model_settings() -> None:
    payload = build_submission_payload(_groups())
    payload["records"].append(dict(payload["records"][0]))
    with pytest.raises(CommunityApiError, match="duplicates a model"):
        validate_submission(payload)


def test_desktop_rejects_direct_r2_endpoint() -> None:
    with pytest.raises(CommunityApiError, match="never the direct R2"):
        CloudflareCommunityApi(
            "https://example.r2.cloudflarestorage.com/ai-hub-data"
        )


def test_cloudflare_results_recompute_ratios_for_selected_days(tmp_path: Path) -> None:
    api = CloudflareCommunityApi(
        "https://community.example.test",
        identity_path=tmp_path / "identity.json",
    )
    api._request_json = lambda *_args, **_kwargs: {
        "dataSource": "real-community",
        "contributors": 12,
        "observedTasks": 999,
        "groups": [{
            "provider": "codex",
            "modelId": "gpt-5.5",
            "modelLabel": "GPT-5.5 - XHigh",
            "tasksPerSession": 999,
            "tokensPerTask": 999,
            "weeklyBurnPerTask": 999,
            "days": {
                "2026-07-10": {
                    "tokens": 1000, "tasks": 10, "shortBurn": 200,
                    "weeklyBurn": 20, "tasksPerSession": 5,
                    "tokensPerTask": 100, "weeklyBurnPerTask": 2,
                    "observations": 10,
                },
                "2026-07-11": {
                    "tokens": 4000, "tasks": 20, "shortBurn": 200,
                    "weeklyBurn": 80, "tasksPerSession": 10,
                    "tokensPerTask": 200, "weeklyBurnPerTask": 4,
                    "observations": 20,
                },
            },
        }],
    }
    result = api.fetch_results(days=7)
    group = result["groups"][0]
    assert group["totalTokens"] == 5000
    assert group["completedTasks"] == 30
    assert group["observations"] == 30
    assert group["tasksPerSession"] == pytest.approx(7.5)
    assert group["tokensPerTask"] == pytest.approx(5000 / 30)
    assert group["weeklyBurnPerTask"] == pytest.approx(100 / 30)
    assert result["observedTasks"] == 30


def test_cloudflare_staging_sample_upgrades_static_daily_lines(tmp_path: Path) -> None:
    api = CloudflareCommunityApi(
        "https://community.example.test",
        identity_path=tmp_path / "identity.json",
    )
    days = {
        f"2026-07-{day:02d}": {
            "tokens": 1_000_000, "tasks": 1, "shortBurn": 10,
            "weeklyBurn": 2, "tasksPerSession": 10,
            "tokensPerTask": 1_000_000, "weeklyBurnPerTask": 2,
            "observations": 10,
        }
        for day in range(1, 8)
    }
    api._request_json = lambda *_args, **_kwargs: {
        "dataSource": "synthetic-staging",
        "groups": [{
            "provider": "codex", "modelId": "gpt-5.5",
            "modelLabel": "GPT-5.5 - High", "tasksPerSession": 10,
            "tokensPerTask": 1_000_000, "weeklyBurnPerTask": 2,
            "days": days,
        }],
    }
    result = api.fetch_results(days=7)
    group = result["groups"][0]
    assert result["syntheticDynamic"] is True
    assert max(group["days"]) == dt.date.today().isoformat()
    for metric in ("tokensPerTask", "tasksPerSession", "weeklyBurnPerTask"):
        assert len({round(float(bucket[metric]), 4) for bucket in group["days"].values()}) > 3


@pytest.mark.skipif(os.name != "nt", reason="DPAPI is Windows-only; see test_linux_secret_service_identity")
def test_dpapi_identity_round_trip_and_webcrypto_signature(tmp_path: Path) -> None:
    store = CommunityIdentityStore(tmp_path / "identity.json")
    identity = store.load_or_create()
    loaded = store.load_or_create()
    assert loaded.installation_id == identity.installation_id
    assert "PRIVATE KEY" not in store.path.read_text(encoding="utf-8")

    canonical = b"AIH1\nPOST\n/v1/submissions\ntest"
    raw = __import__("base64").b64decode(loaded.sign(canonical))
    assert len(raw) == 64
    r = int.from_bytes(raw[:32], "big")
    s = int.from_bytes(raw[32:], "big")
    public_key = serialization.load_der_public_key(
        __import__("base64").b64decode(loaded.public_key)
    )
    assert isinstance(public_key, ec.EllipticCurvePublicKey)
    public_key.verify(encode_dss_signature(r, s), canonical, ec.ECDSA(hashes.SHA256()))


def test_local_test_api_has_no_network_side_effect() -> None:
    api = LocalCommunityApi()
    result = api.fetch_results(days=30)
    assert len(result["groups"]) == 5
    assert all(group["days"] for group in result["groups"])
    for group in result["groups"]:
        for metric in ("tokensPerTask", "tasksPerSession", "weeklyBurnPerTask"):
            values = {round(float(bucket[metric]), 4) for bucket in group["days"].values()}
            assert len(values) > 10
    receipt = api.submit(build_submission_payload(_groups()))
    assert receipt["accepted"] is True
    assert receipt["networkRequest"] is False
    assert receipt["endpoint"].startswith("test://")


def test_community_statistics_modes_rankings_and_header_control() -> None:
    app, window = _window()
    try:
        screen = window.statistics
        assert window._community_control.status.text() == "Nothing leaves this device"
        assert "community" in screen.statistics_nav_buttons
        screen._select_statistics_section("community")
        app.processEvents()
        assert screen.statistics_stack.currentWidget().widget() is screen.community_content
        assert not screen.account_filter.isEnabled()
        assert screen.community_table.rowCount() == 5
        assert screen.community_chart.chart_state()[0] == "line"
        assert screen._community_results["dataSource"] == "offline-test"
        assert screen.community_status_title.text() == "Offline sample results"

        screen.community_chart_mode.set_active("dots", emit=True, animate=False)
        assert screen.community_chart.chart_state()[0] == "community_scatter"
        screen.community_chart.resize(900, 380)
        screen.community_chart.grab()
        throughput_positions = {
            str(payload.get("model")): (round(point.x(), 2), round(point.y(), 2))
            for point, payload in screen.community_chart._points
        }
        assert len(throughput_positions) == 5
        assert len(set(throughput_positions.values())) == 5

        screen.community_ranking.setCurrentIndex(
            screen.community_ranking.findData("weeklyBurnPerTask")
        )
        app.processEvents()
        screen.community_chart.grab()
        weekly_positions = {
            str(payload.get("model")): (round(point.x(), 2), round(point.y(), 2))
            for point, payload in screen.community_chart._points
        }
        assert screen.community_chart.chart_state()[2] == "weeklyBurnPerTask"
        assert any(
            weekly_positions[model] != throughput_positions[model]
            for model in throughput_positions
        )

        screen.community_chart_mode.set_active("bars", emit=True, animate=False)
        assert screen.community_chart.chart_state()[0] == "bar"

        screen.community_ranking.setCurrentIndex(
            screen.community_ranking.findData("tokensPerTask")
        )
        app.processEvents()
        ranked = screen._community_ranked_groups()
        assert ranked[0]["tokensPerTask"] <= ranked[-1]["tokensPerTask"]
        assert screen.community_table.item(0, 0).text() == "#1"

        screen.community_provider.setCurrentIndex(
            screen.community_provider.findData("claude")
        )
        app.processEvents()
        assert screen.community_table.rowCount() == 2
        assert all(group["provider"] == "claude" for group in screen._community_ranked_groups())

        screen._select_statistics_section("overview")
        assert screen.account_filter.isEnabled()
        assert window._community_control.isVisible()
    finally:
        window.close()
        app.processEvents()


def test_header_sharing_control_opens_complete_anchored_popover() -> None:
    app, window = _window()
    try:
        window.statistics._snapshot = _snapshot()
        window._show_community_popover()
        app.processEvents()

        popover = window._community_popover
        assert popover.isVisible()
        assert popover.state.text() == "Off"
        assert popover.summary.text() == "Anonymous model statistics stay on this device."
        assert popover.last_upload.text() == "Never"
        assert popover.schedule.text() == "Offline test"
        assert popover.preview.isEnabled()
        assert popover.settings.isEnabled()
        assert not popover.withdraw.isEnabled()

        anchor_bottom = window._community_control.mapToGlobal(
            window._community_control.rect().bottomLeft()
        ).y()
        assert popover.pos().y() >= anchor_bottom
        popover.close()
    finally:
        window.close()
        app.processEvents()


def test_enabled_test_upload_returns_local_receipt_without_network() -> None:
    app, window = _window()
    try:
        window.statistics._snapshot = _snapshot()
        window._community_enabled = True
        window._upload_community("test")
        deadline = time.monotonic() + 3
        while window._community_worker is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert window._community_last_receipt["accepted"] is True
        assert window._community_last_receipt["networkRequest"] is False
        assert window._community_last_receipt["receiptId"].startswith("test_")
    finally:
        window.close()
        app.processEvents()
