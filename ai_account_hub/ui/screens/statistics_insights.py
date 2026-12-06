"""Statistics pages shared with the Electron window: Behaviour (does the model do the work, long context,
over time, sessions) and Limits (allowances, their history and pace, and what each plan let an account do)."""
from __future__ import annotations

import datetime as dt
import hashlib

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QComboBox, QDateEdit, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QProgressBar,
    QPushButton, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ai_account_hub import demo_data
from ai_account_hub.core import history_db, hub_core
from ai_account_hub.providers import insights
from ai_account_hub.providers.quota import quota_history
from ai_account_hub.ui.screens.statistics_charts import StatTile, _inline_copy, _label
from ai_account_hub.ui.screens.statistics_simple_chart import SimpleChart
from ai_account_hub.ui.widgets import make_button

COLORS = ("#45a3ff", "#55c47d", "#e2b93f", "#d47be8", "#ef8354", "#42b8c5", "#8b9bea", "#df6c88")
COMMON_PLANS = ("Free", "Pro", "Plus", "Max 5x", "Max 20x", "Team", "Business", "Premium", "SuperGrok", "Ultra")
HOUR = 3600.0
DAY = 24 * HOUR


def _analytics_id(profile_id: str) -> str:
    return hashlib.sha256(str(profile_id or "").encode("utf-8", "replace")).hexdigest()


def _stamp(value) -> dt.datetime | None:
    try:
        parsed = dt.datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.astimezone()


def _number(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if 0 <= number <= 100 else None


def span(seconds: float) -> str:
    """"3d 4h", "2h 15m", "12m"."""
    if not seconds or seconds <= 0:
        return "now"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes}m"
    hours = minutes // 60
    if hours < 48:
        return f"{hours}h" + (f" {minutes % 60}m" if minutes % 60 else "")
    return f"{hours // 24}d" + (f" {hours % 24}h" if hours % 24 else "")


def _day_label(day: str) -> str:
    try:
        return dt.date.fromisoformat(day).strftime("%d %b").lstrip("0")
    except ValueError:
        return day


def _clear(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()
        elif item.layout() is not None:
            _clear(item.layout())


def _table(headings: list[str], rows: list[list[str]], stretch: int = 0) -> QTableWidget:
    table = QTableWidget(len(rows), len(headings))
    table.setHorizontalHeaderLabels(headings)
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionMode(QTableWidget.NoSelection)
    table.setShowGrid(False)
    for row_index, row in enumerate(rows):
        for column, text in enumerate(row):
            item = QTableWidgetItem(str(text))
            if column and str(text)[:1] in set("0123456789—-"):
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            table.setItem(row_index, column, item)
    header = table.horizontalHeader()
    for column in range(len(headings)):
        header.setSectionResizeMode(column, QHeaderView.Stretch if column == stretch else QHeaderView.ResizeToContents)
    table.setMinimumHeight(min(420, 34 + 30 * max(1, len(rows))))
    table.setMaximumHeight(34 + 30 * max(1, len(rows)) + 8)
    return table


def _card(title: str, caption: str = "") -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(12, 10, 12, 12)
    layout.setSpacing(6)
    copy, _title, _caption = _inline_copy(title, caption)
    layout.addWidget(copy)
    return card, layout


def _section(layout: QVBoxLayout, title: str, caption: str) -> None:
    copy, _title, caption_label = _inline_copy(title, caption, title_size=14)
    caption_label.setToolTip(caption)
    layout.addSpacing(6)
    layout.addWidget(copy)


def _tiles(specs: list[tuple[str, str, str]]) -> QWidget:
    host = QWidget()
    row = QHBoxLayout(host)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    for title, value, note in specs:
        tile = StatTile(title)
        tile.set_data(value, note)
        tile.setToolTip(note)
        row.addWidget(tile, 1)
    return host


class StatisticsInsightsMixin:
    """Behaviour and Limits pages. Expects self._snapshot, self._profiles, self._tm and the filter combos."""

    def _render_insight_page(self, section: str) -> None:
        if section == "behaviour":
            self._render_behaviour()
        elif section == "limits":
            self._render_limits()

    # ---------- scope ----------
    def _insight_days(self) -> list[str]:
        days = int(self.range_filter.currentData() or 30)
        today = dt.date.today()
        return [(today - dt.timedelta(days=offset)).isoformat() for offset in range(days - 1, -1, -1)]

    def _insight_tasks(self) -> list[dict]:
        scope = str(self.account_filter.currentData() or "all")
        first = self._insight_days()[0]
        provider = scope.split(":", 1)[1] if scope.startswith("provider:") else ""
        wanted = _analytics_id(scope) if scope != "all" and not provider else ""
        rows = []
        for task in self._snapshot.get("tasks") or []:
            if str(task.get("day") or "") < first:
                continue
            if provider and task.get("provider") != provider:
                continue
            if wanted and task.get("profileId") != wanted and wanted not in (task.get("profileIds") or []):
                continue
            rows.append(task)
        return rows

    # ---------- Behaviour ----------
    def _build_behaviour_page(self) -> QWidget:
        scroll, self.behaviour_content, layout = self._new_statistics_page()
        self._add_page_heading(layout, "Behaviour",
                               "Whether models do the work they report, how they cope with long context, and how that changes")
        controls = QHBoxLayout()
        controls.addWidget(_label("Measure for the context and time charts", "sectionLabel"))
        self.behaviour_metric = QComboBox()
        for key in insights.CHART_METRICS:
            self.behaviour_metric.addItem(insights.METRICS[key][0], key)
        self.behaviour_metric.currentIndexChanged.connect(lambda _index: self._render_behaviour())
        controls.addWidget(self.behaviour_metric)
        controls.addStretch(1)
        layout.addLayout(controls)
        self.behaviour_body = QVBoxLayout()
        self.behaviour_body.setSpacing(10)
        layout.addLayout(self.behaviour_body)
        layout.addStretch(1)
        scroll.setWidget(self.behaviour_content)
        return scroll

    def _render_behaviour(self) -> None:
        body = self.behaviour_body
        _clear(body)
        tasks = self._insight_tasks()
        if not tasks:
            body.addWidget(_label("No recorded turns in this range. Choose another account or a longer range.", "faint"))
            return
        models = insights.top_models(tasks)
        for index, model in enumerate(models):
            model["color"] = COLORS[index % len(COLORS)]
        metric_key = str(self.behaviour_metric.currentData() or "problem")
        name, kind, hint, measure = insights.METRICS[metric_key]
        fmt = lambda value, k=kind: insights.format_metric(k, value)  # noqa: E731

        _section(body, "Did it do the work?",
                 "Signals that a model reported a turn as done without the work holding up. Lower is better.")
        body.addWidget(_tiles([
            (insights.METRICS[key][0], insights.format_metric("percent", insights.METRICS[key][3](tasks)), insights.METRICS[key][2])
            for key in insights.TILE_METRICS
        ]))
        bars, bars_layout = _card("Problem signals by model", "Share of each model's turns; dashes mean too few turns to say")
        chart = SimpleChart(self._tm)
        signal_keys = ("afterFailure", "untested", "redone", "interrupted")
        chart.set_chart([model["name"] for model in models],
                        [{"label": insights.METRICS[key][0], "color": COLORS[index],
                          "values": [insights.METRICS[key][3](model["rows"]) for model in models]}
                         for index, key in enumerate(signal_keys)],
                        kind="bar", value_format=lambda value: f"{round(value)}%")
        bars_layout.addWidget(chart)
        body.addWidget(bars)
        body.addWidget(_table(
            ["Model", "Turns", *(insights.METRICS[key][0] for key in insights.TABLE_METRICS)],
            [[f"{model['name']} ({hub_core.provider_label({'provider': 'cursor' if model['provider'] == 'grok' else model['provider']})})",
              str(len(model["rows"])),
              *(insights.format_metric(insights.METRICS[key][1], insights.METRICS[key][3](model["rows"]))
                for key in insights.TABLE_METRICS)] for model in models]))

        with_context = [model for model in models if any(task.get("contextFill") is not None for task in model["rows"])]
        estimated = sorted({str(task.get("modelName")) for task in tasks
                            if task.get("contextFill") is not None and task.get("windowEstimated")})
        _section(body, "Long context",
                 "A line that climbs means the model gets worse as its context fills. Context is measured when the turn starts"
                 + ("; window estimated for " + ", ".join(estimated) if estimated else "") + ".")
        card, card_layout = _card(name, hint + f". Bands with fewer than {insights.MIN_SAMPLE} turns are left out.")
        context_chart = SimpleChart(self._tm)
        context_chart.set_chart([band for band, _test in insights.BANDS],
                                [{"label": model["name"], "color": model["color"],
                                  "values": [measure(insights.band_rows(model["rows"], index)) for index in range(len(insights.BANDS))]}
                                 for model in with_context],
                                value_format=fmt, empty="No turn in this range recorded its context size",
                                details=lambda index, ms=with_context: ["Turns: " + ", ".join(
                                    f"{model['name']} {len(insights.band_rows(model['rows'], index))}" for model in ms)])
        card_layout.addWidget(context_chart)
        body.addWidget(card)

        days = self._insight_days()
        weekly = len(days) > 14
        buckets = sorted({insights.week_start(day) if weekly else day for day in days})
        bucket_of = (lambda task: insights.week_start(task["day"])) if weekly else (lambda task: task["day"])
        _section(body, "Over time", "Whether a model is getting better or worse" + (", week by week." if weekly else ", day by day."))
        card, card_layout = _card(name + (" by week" if weekly else " by day"), hint)
        trend = SimpleChart(self._tm)
        trend.set_chart([_day_label(bucket) for bucket in buckets],
                        [{"label": model["name"], "color": model["color"],
                          "values": [measure([task for task in model["rows"] if bucket_of(task) == bucket]) for bucket in buckets]}
                         for model in models], value_format=fmt)
        card_layout.addWidget(trend)
        first_seen = [(model["name"], min(task["day"] for task in model["rows"])) for model in models]
        arrivals = [f"{model} ({_day_label(day)})" for model, day in first_seen if day > days[min(len(days) - 1, 2)]]
        if arrivals:
            card_layout.addWidget(_label("First seen in this range: " + ", ".join(arrivals), "faint"))
        body.addWidget(card)

        sessions = insights.session_rows(tasks)
        _section(body, "Sessions", "Whether long sessions wear down: each session with six or more turns, first half against second half.")
        if not sessions:
            body.addWidget(_label("No session in this range had six or more turns.", "faint"))
            return
        worse = sum(1 for row in sessions if row["after"] - row["before"] >= 10)
        better = sum(1 for row in sessions if row["before"] - row["after"] >= 10)
        body.addWidget(_tiles([
            ("Long sessions", str(len(sessions)), "Sessions with six or more turns"),
            ("Got worse in the second half", str(worse), "Problem turns up by 10 points or more"),
            ("Got better in the second half", str(better), "Problem turns down by 10 points or more"),
        ]))

        def change(before, after):
            return "—" if before is None or after is None else f"{round(before)}% → {round(after)}%"

        body.addWidget(_table(
            ["Started", "Models", "Turns", "Peak context", "Compactions", "Problem turns, first → second half",
             "Tool failures, first → second half"],
            [[_day_label(row["start"][:10]), ", ".join(row["models"]) or str(row["provider"]), str(row["turns"]),
              (insights.format_metric("tokens", row["peak"]) + (f" · {round(row['fill'] * 100)}%" if row["fill"] is not None else ""))
              if row["peak"] else "—", str(row["compactions"]), change(row["before"], row["after"]),
              change(row["errorsBefore"], row["errorsAfter"])] for row in sessions[:30]], stretch=1))

    # ---------- Limits ----------
    def _build_limits_page(self) -> QWidget:
        scroll, self.limits_content, layout = self._new_statistics_page()
        self._add_page_heading(layout, "Limits", "Every allowance at a glance, its history and pace, and what each plan let you do")
        self.limits_body = QVBoxLayout()
        self.limits_body.setSpacing(10)
        layout.addLayout(self.limits_body)
        layout.addStretch(1)
        scroll.setWidget(self.limits_content)
        self._limit_id = ""
        self._plan_error = ""
        return scroll

    def _limit_meters(self, profiles: list[dict], history: list[dict]) -> list[tuple[dict, list[dict]]]:
        result = []
        for profile in profiles:
            pid = hub_core.profile_id(profile)
            meters: dict[str, dict] = {}
            for row in history:
                if row["profileId"] == pid and row["window"] in {"short", "weekly"}:
                    meters[row["window"]] = {**row, "id": f"{pid}|{row['window']}"}
            for window, used_key, reset_key, label_key in (
                ("short", "shortLimitUsedPercent", "shortLimitResetUtc", "shortLimitLabel"),
                ("weekly", "weeklyLimitUsedPercent", "weeklyLimitResetUtc", "weeklyLimitLabel"),
            ):
                used = _number(profile.get(used_key))
                if used is None:
                    continue
                reset = profile.get(reset_key) or (profile.get("weeklyResetEstimateUtc") if window == "weekly" else "")
                meters[window] = {**meters.get(window, {"days": [], "recent": [], "name": window}),
                                  "id": f"{pid}|{window}", "window": window, "current": True, "used": used,
                                  "reset": reset, "at": profile.get("lastLimitsRefreshUtc") or "",
                                  "label": profile.get(label_key) or ""}
            for meter in meters.values():
                label = str(meter.get("label") or meter.get("name") or "")
                if meter["window"] == "short":
                    meter["title"] = "5-hour session" if label.lower() in {"", "5h", "short"} else label
                else:
                    meter["title"] = ("Weekly · shared with Grok Bot" if hub_core.provider_key(profile) == "cursor"
                                      else label if label and label.lower() not in {"weekly", "week"} else "Weekly")
                meter["profile"] = profile
            result.append((profile, sorted(meters.values(), key=lambda meter: meter["window"] != "short")))
        return result

    @staticmethod
    def _pace(meter: dict) -> tuple[str, str]:
        used, reset = meter.get("used"), _stamp(meter.get("reset"))
        now = dt.datetime.now(dt.timezone.utc)
        if used is None or reset is None or reset <= now:
            return "—", "Needs a current reading and reset time"
        length = 5 * HOUR if meter["window"] == "short" else 7 * DAY
        at = _stamp(meter.get("at")) or now
        elapsed = (at - (reset - dt.timedelta(seconds=length))).total_seconds()
        if used >= 100:
            return "At the limit", "Available again in " + span((reset - now).total_seconds())
        if used <= 0:
            return "Unused", "Nothing used yet this cycle"
        if elapsed < length * .08:
            return "Too early to tell", "The cycle started " + span(max(0, elapsed)) + " ago"
        projected = used / elapsed * length
        if projected <= 100:
            return f"About {round(projected)}% by reset", "At the average rate so far this cycle"
        run_out = reset - dt.timedelta(seconds=length) + dt.timedelta(seconds=100 / (used / elapsed))
        return ("Runs out in " + span((run_out - now).total_seconds()),
                span((reset - run_out).total_seconds()) + " before the reset")

    def _render_limits(self) -> None:
        body = self.limits_body
        _clear(body)
        profiles = [profile for profile in self._selected_profiles() if not profile.get("hidden")]
        if not profiles:
            body.addWidget(_label("No linked accounts in this scope.", "faint"))
            return
        days = self._insight_days()
        try:
            history = quota_history(profiles, len(days))
        except Exception as error:  # a locked or unreadable history database still shows current readings
            history = []
            body.addWidget(_label(f"Saved readings could not be read: {error}", "faint"))
        groups = self._limit_meters(profiles, history)
        meters = [meter for _profile, items in groups for meter in items]
        selected = next((meter for meter in meters if meter["id"] == self._limit_id), None) or next(
            (meter for meter in meters if meter.get("current")), meters[0] if meters else None)
        self._limit_id = selected["id"] if selected else ""

        _section(body, "Allowances", "Select an allowance to see its history and where this cycle is heading.")
        grid_host = QWidget()
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        for index, (profile, items) in enumerate(groups):
            card, card_layout = _card(str(profile.get("name") or "Account"),
                                      hub_core.account_plan_label(profile).split(" (", 1)[0] or hub_core.provider_label(profile))
            error = str(profile.get("lastLimitsError") or "")
            at = _stamp(profile.get("lastLimitsRefreshUtc"))
            card_layout.addWidget(_label(
                ("Last refresh failed · " + error) if error else
                ("Read " + span((dt.datetime.now(dt.timezone.utc) - at).total_seconds()) + " ago") if at else "Not read yet",
                "faint"))
            if not items:
                card_layout.addWidget(_label("No allowance reading yet. Refresh this account in Accounts.", "faint"))
            for meter in items:
                card_layout.addWidget(self._meter_button(meter, meter is selected))
            grid.addWidget(card, index // 3, index % 3)
        body.addWidget(grid_host)
        if selected:
            self._render_selected_limit(body, selected, days)
            self._render_plans(body, selected["profile"], days, history)

    def _meter_button(self, meter: dict, selected: bool) -> QPushButton:
        used = meter.get("used")
        left = None if used is None or not meter.get("current") else 100 - used
        reset = _stamp(meter.get("reset"))
        now = dt.datetime.now(dt.timezone.utc)
        when = ("History only · no current reading" if not meter.get("current") else
                "Reset time not reported" if reset is None else
                "Reset time has passed · refresh to update" if reset <= now else
                "Resets in " + span((reset - now).total_seconds()) + " · " + reset.astimezone().strftime("%a %H:%M"))
        button = QPushButton()
        button.setObjectName("allowanceMeter")
        button.setCheckable(True)
        button.setChecked(selected)
        button.setCursor(Qt.PointingHandCursor)
        layout = QVBoxLayout(button)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(3)
        top = QHBoxLayout()
        top.addWidget(_label(meter["title"]))
        top.addStretch(1)
        top.addWidget(_label("—" if left is None else f"{round(left)}% left", bold=True))
        layout.addLayout(top)
        if left is not None:
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(round(left))
            bar.setTextVisible(False)
            bar.setFixedHeight(5)
            tone = "#e5534b" if left < 10 else "#e2b93f" if left < 40 else "#55c47d"
            bar.setStyleSheet(f"QProgressBar{{border:0;border-radius:2px;background:rgba(127,127,127,.25);}}"
                              f"QProgressBar::chunk{{background:{tone};border-radius:2px;}}")
            layout.addWidget(bar)
        layout.addWidget(_label(when, "faint"))
        for child in button.findChildren(QLabel):
            child.setAttribute(Qt.WA_TransparentForMouseEvents)
        tokens = self._tm.tokens
        button.setStyleSheet(
            f"QPushButton#allowanceMeter{{background:{tokens['panel2']};border:1px solid {tokens['border']};border-radius:6px;}}"
            f"QPushButton#allowanceMeter:checked{{border:1px solid {tokens['accent']};}}"
            "QLabel{background:transparent;}"
        )
        button.setMinimumHeight(70 if left is not None else 58)
        button.clicked.connect(lambda _checked=False, key=meter["id"]: self._select_limit(key))
        return button

    def _select_limit(self, key: str) -> None:
        self._limit_id = key
        self._render_limits()

    def _render_selected_limit(self, body: QVBoxLayout, meter: dict, days: list[str]) -> None:
        profile = meter["profile"]
        by_day = {row["day"]: row for row in meter.get("days") or [] if row["day"] in set(days)}
        at_limit = sum(int(bool(row.get("atLimit"))) for row in by_day.values())
        reset = _stamp(meter.get("reset"))
        now = dt.datetime.now(dt.timezone.utc)
        pace, pace_hint = self._pace(meter) if meter.get("current") else ("—", "No current reading")
        _section(body, f"{meter['title']} · {profile.get('name') or 'Account'}", hub_core.provider_label(profile))
        left = None if meter.get("used") is None or not meter.get("current") else 100 - meter["used"]
        body.addWidget(_tiles([
            ("Left now", "—" if left is None else f"{round(left)}%",
             (_stamp(meter.get("at")) or now).astimezone().strftime("%d %b %H:%M") if left is not None else "No current reading"),
            ("Resets in", span((reset - now).total_seconds()) if reset and reset > now else "—",
             reset.astimezone().strftime("%d %b %H:%M") if reset else "Not reported"),
            ("This cycle", pace, pace_hint),
            ("Days at the limit", f"{at_limit} of {len(by_day)}" if by_day else "—",
             f"Days with readings in the last {len(days)} days" if by_day else "No saved readings in this range"),
        ]))
        charts = QWidget()
        row = QHBoxLayout(charts)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        card, card_layout = _card("How full the allowance was", "Percent used at the last reading of each day")
        level = SimpleChart(self._tm)
        level.set_chart([_day_label(day) for day in days],
                        [{"label": "Used at end of day", "color": COLORS[0], "values": [by_day[day]["last"] if day in by_day else None for day in days]}],
                        value_format=lambda value: f"{round(value)}%", high=100,
                        empty="No saved readings. Readings are saved each time the account refreshes.",
                        details=lambda index: [f"Highest {round(by_day[days[index]].get('peak') or 0)}%"] if days[index] in by_day else ["No reading"])
        card_layout.addWidget(level)
        row.addWidget(card, 1)
        drawn = {day: rowd["drawdown"] for day, rowd in by_day.items() if rowd.get("pairs")}
        card, card_layout = _card("Used each day", (f"{sum(drawn.values()):.0f} pp across {len(drawn)} days with comparable readings"
                                                    if drawn else "Needs two readings of one cycle on the same day"))
        used = SimpleChart(self._tm)
        used.set_chart([_day_label(day) for day in days],
                       [{"label": "Used", "color": COLORS[3], "values": [drawn.get(day) for day in days]}],
                       kind="bar", value_format=lambda value: f"{value:.0f} pp",
                       empty="Turn on Auto Refresh to collect two readings a day.")
        card_layout.addWidget(used)
        row.addWidget(card, 1)
        body.addWidget(charts)

    # ---------- Plans ----------
    def _render_plans(self, body: QVBoxLayout, profile: dict, days: list[str], history: list[dict]) -> None:
        pid = hub_core.profile_id(profile)
        name = str(profile.get("name") or "Account")
        _section(body, "Plans", f"What each plan let {name} do: work per day and how far the weekly allowance stretched.")
        if demo_data.DEMO:
            today = dt.date.today()
            changes = [{"profileId": pid, "day": (today - dt.timedelta(days=ago)).isoformat(), "plan": plan, "source": "manual"}
                       for ago, plan in ((150, "Max 5x"), (20, "Pro"))] if hub_core.provider_key(profile) == "claude" else []
        else:
            try:
                changes = history_db.plan_change_entries([profile]) if hub_core.HISTORY_DB_FILE.is_file() else []
            except Exception:
                changes = []
        periods = insights.plan_periods(changes, pid)
        if periods and periods[0]["from"] > days[0]:
            periods.insert(0, {"plan": "Plan not recorded", "from": days[0],
                               "to": (dt.date.fromisoformat(periods[0]["from"]) - dt.timedelta(days=1)).isoformat(), "unknown": True})
        work = insights.daily_work(self._snapshot.get("tasks") or [], self._snapshot.get("modelUsageRows") or [], pid, _analytics_id(pid))
        weekly = max((row for row in history if row["profileId"] == pid and row["window"] == "weekly"),
                     key=lambda row: len(row["days"]), default=None)
        quota_days = {row["day"]: row for row in (weekly or {}).get("days", [])}
        shown = [row for row in (insights.measure_plan(period, days, work, quota_days) for period in periods)
                 if row["days"] and (row["active"] or row["readings"] or not row.get("unknown"))]
        if not periods:
            body.addWidget(_label(f"No plan change is recorded for {name} yet. Add the day each plan started to compare them.", "faint"))
        else:
            known = [row for row in shown if not row.get("unknown")]
            verdicts = [card for now, before in zip(known[1:], known) if (card := self._plan_verdict(now, before))]
            for card in verdicts:
                body.addWidget(card)
            if not verdicts:
                body.addWidget(_label("A comparison appears once two plans each have activity in this range.", "faint"))
            if any(period["from"] < days[0] for period in periods if not period.get("unknown")):
                body.addWidget(_label("Some plans started before this range. Choose a longer range to include them.", "faint"))
            per = lambda value, digits=0: "—" if value is None else (  # noqa: E731
                insights.format_metric("tokens", value) if digits == 0 else f"{value:.1f}")
            body.addWidget(_table(
                ["Plan", "Dates", "Active days", "Fresh tokens / active day", "Turns / day", "Edits / day",
                 "Weekly used at day end", "Days at the limit", "Tokens per 1% of weekly"],
                [[row["plan"], f"{_day_label(row['from'])} – " + ("now" if row["to"] == days[-1] else _day_label(row["to"])),
                  f"{row['active']} of {row['days']}", per(row["tokensPerDay"]), per(row["turnsPerDay"], 1), per(row["editsPerDay"], 1),
                  "—" if row["averageEnd"] is None else f"{round(row['averageEnd'])}%",
                  f"{row['atLimit']} of {row['readings']}" if row["readings"] else "—", per(row["perPoint"])] for row in shown]))
            body.addWidget(_label("Tokens per 1% of weekly: how many fresh tokens one percentage point of the weekly allowance "
                                  "covered, from days with two readings in the same cycle. Higher means the plan stretched further.",
                                  "faint"))
            card, card_layout = _card("Daily fresh tokens by plan", "Cache reads left out")
            chart = SimpleChart(self._tm)
            labels = [day for day in days if any(row["from"] <= day <= row["to"] for row in shown)]
            chart.set_chart([_day_label(day) for day in labels],
                            [{"label": row["plan"], "color": COLORS[index % len(COLORS)],
                              "values": [(work.get(day) or {}).get("tokens") or None if row["from"] <= day <= row["to"] else None
                                         for day in labels]} for index, row in enumerate(shown)],
                            kind="bar", value_format=lambda value: insights.format_metric("tokens", value))
            card_layout.addWidget(chart)
            body.addWidget(card)
        body.addWidget(self._plan_editor(profile, changes))

    @staticmethod
    def _plan_verdict(now: dict, before: dict) -> QFrame | None:
        def change(current, previous, fmt):
            if current is None or previous is None or previous <= 0:
                return ""
            ratio = current / previous
            shift = "about the same" if .95 <= ratio <= 1.05 else (f"{round(ratio)}×" if ratio >= 10 else f"{ratio:.2f}×" if ratio < 1 else f"{ratio:.1f}×")
            return f"<b>{fmt(current)}</b> against {fmt(previous)} ({shift})"

        tokens = lambda value: insights.format_metric("tokens", value)  # noqa: E731
        one = lambda value: f"{value:.1f}"  # noqa: E731
        lines = [
            ("Tokens per 1% of the weekly allowance", change(now["perPoint"], before["perPoint"], tokens)),
            ("Fresh tokens per active day", change(now["tokensPerDay"], before["tokensPerDay"], tokens)),
            ("Turns per active day", change(now["turnsPerDay"], before["turnsPerDay"], one)),
            ("Edits per active day", change(now["editsPerDay"], before["editsPerDay"], one)),
            ("Days at the limit", f"<b>{now['atLimit']} of {now['readings']}</b> against {before['atLimit']} of {before['readings']}"
             if now["readings"] and before["readings"] else ""),
        ]
        lines = [line for line in lines if line[1]]
        if not lines:
            return None
        card, layout = _card(f"{now['plan']} compared with {before['plan']}")
        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        for index, (label, text) in enumerate(lines):
            grid.addWidget(_label(label, "faint"), index, 0)
            value = QLabel(text)
            value.setTextFormat(Qt.RichText)
            grid.addWidget(value, index, 1)
        grid.setColumnStretch(2, 1)
        layout.addLayout(grid)
        return card

    def _plan_editor(self, profile: dict, changes: list[dict]) -> QFrame:
        pid = hub_core.profile_id(profile)
        card, layout = _card(f"Plan changes for {profile.get('name') or 'Account'}",
                             "Enter the day each plan started. Plans the provider reports are added on refresh.")
        for change in sorted(changes, key=lambda row: row["day"], reverse=True):
            row = QHBoxLayout()
            row.addWidget(_label(f"{_day_label(change['day'])} {change['day'][:4]} · {change['plan']}"))
            row.addWidget(_label("entered" if change.get("source") == "manual" else "detected on refresh", "faint"))
            row.addStretch(1)
            remove = make_button("Remove", "ghost")
            remove.setEnabled(not demo_data.DEMO)
            remove.setToolTip(f"Remove the {change['plan']} change on {change['day']}")
            remove.clicked.connect(lambda _checked=False, day=change["day"]: self._change_plan(pid, day, None))
            row.addWidget(remove)
            layout.addLayout(row)
        form = QHBoxLayout()
        form.addWidget(_label("Started", "sectionLabel"))
        day = QDateEdit(QDate.currentDate())
        day.setCalendarPopup(True)
        day.setMaximumDate(QDate.currentDate())
        day.setDisplayFormat("yyyy-MM-dd")
        form.addWidget(day)
        form.addWidget(_label("Plan", "sectionLabel"))
        plan = QComboBox()
        plan.setEditable(True)
        plan.addItems(COMMON_PLANS)
        plan.setCurrentText("")
        plan.lineEdit().setPlaceholderText("Max 5x")
        plan.setMinimumWidth(140)
        form.addWidget(plan)
        add = make_button("Add plan change", "primary")
        add.setEnabled(not demo_data.DEMO)
        if demo_data.DEMO:
            add.setToolTip("Plan changes are not saved in the sample workspace.")
        add.clicked.connect(lambda _checked=False: self._change_plan(pid, day.date().toString("yyyy-MM-dd"), plan.currentText()))
        form.addWidget(add)
        form.addStretch(1)
        layout.addLayout(form)
        if self._plan_error:
            error = _label(self._plan_error)
            error.setStyleSheet("color:#e5534b")
            layout.addWidget(error)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        return card

    def _change_plan(self, pid: str, day: str, plan: str | None) -> None:
        try:
            if plan is None:
                history_db.remove_plan_change(pid, day)
            else:
                history_db.save_plan_change(pid, day, plan)
            self._plan_error = ""
        except (ValueError, OSError) as error:
            self._plan_error = str(error) or "The plan change could not be saved."
        except Exception as error:  # sqlite errors
            self._plan_error = f"The plan change could not be saved: {error}"
        self._render_limits()
