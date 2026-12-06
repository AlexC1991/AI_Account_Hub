"""Behaviour and plan insights shared by both Statistics windows."""
from ai_account_hub.providers import insights


def turn(**fields):
    return {"provider": "claude", "modelId": "claude-opus", "modelName": "Opus", "status": "completed",
            "edits": 0, "tests": 0, "toolCalls": 2, "toolErrors": 0, **fields}


def test_problem_rate_counts_failures_redone_and_interrupted_turns():
    rows = [turn(endedOnError=True), turn(redone=True, edits=1), turn(status="aborted"), turn(), turn(), turn()]
    assert round(insights.METRICS["problem"][3](rows)) == 50
    assert insights.METRICS["problem"][3](rows[:4]) is None  # too few turns to say


def test_antigravity_turns_do_not_count_against_tool_metrics():
    rows = [turn(provider="antigravity", toolCalls=0) for _ in range(6)]
    assert insights.METRICS["talkOnly"][3](rows) is None
    assert insights.format_metric("percent", None) == "—"


def test_plan_periods_prefer_manual_entries_and_merge_repeats():
    changes = [
        {"profileId": "a", "day": "2026-07-01", "plan": "Max 5x", "source": "manual"},
        {"profileId": "a", "day": "2026-08-01", "plan": "max 5x", "source": "detected"},
        {"profileId": "a", "day": "2026-11-16", "plan": "Pro", "source": "detected"},
        {"profileId": "a", "day": "2026-11-16", "plan": "Pro", "source": "manual"},
        {"profileId": "b", "day": "2026-01-01", "plan": "Plus", "source": "manual"},
    ]
    periods = insights.plan_periods(changes, "a", today="2026-12-06")
    assert [(row["plan"], row["from"], row["to"], row["source"]) for row in periods] == [
        ("Max 5x", "2026-07-01", "2026-11-15", "manual"), ("Pro", "2026-11-16", "2026-12-06", "manual"),
    ]


def test_plan_measure_reports_tokens_per_point_of_weekly_allowance():
    days = ["2026-12-01", "2026-12-02", "2026-12-03"]
    work = {day: {"tokens": 1_000_000.0, "turns": 4, "edits": 2} for day in days}
    quota = {day: {"day": day, "last": 40, "pairs": 2, "drawdown": 10, "atLimit": day == days[-1]} for day in days}
    row = insights.measure_plan({"plan": "Pro", "from": days[0], "to": days[-1]}, days, work, quota)
    assert row["active"] == 3 and row["tokensPerDay"] == 1_000_000
    assert row["perPoint"] == 100_000
    assert (row["atLimit"], row["readings"], row["averageEnd"]) == (1, 3, 40)
