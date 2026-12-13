"""Verify timer reconciliation with real Home Assistant state and timer types."""

from datetime import UTC, datetime, timedelta
from unittest import TestCase
from unittest.mock import patch

from homeassistant.components.timer_list import TimerListEventType, TimerStatus
from homeassistant.core import State

from custom_components.alexa_timer_list import timer_list

NOW = datetime(2026, 12, 13, 9, tzinfo=UTC)


def timer(timer_id, seconds, status="ON"):
    return {
        "id": timer_id,
        "timerLabel": "Tea",
        "remainingTime": seconds * 1000,
        "originalDurationInMillis": 120_000,
        "status": status,
    }


def snapshot(*records, elapsed=0, state="unknown"):
    attributes = {
        "process_timestamp": (NOW + timedelta(seconds=elapsed)).isoformat(),
        "total_all": len(records),
    }
    if records:
        attributes["sorted_all"] = records
    return State("sensor.echo_next_timer", state, attributes)


class TestAlexaTimerList(TestCase):
    def setUp(self):
        self.entity = timer_list.AlexaTimerList()
        self.entity.hass = object()
        self.events = self.enterContext(patch.object(self.entity, "_notify"))
        self.enterContext(patch.object(timer_list.dt_util, "utcnow", return_value=NOW))
        self.schedule = self.enterContext(
            patch.object(timer_list, "async_track_point_in_utc_time")
        )

    def test_same_name_and_id_across_echos(self):
        self.entity._sync_source("kitchen", snapshot(timer("a", 75), timer("b", 105)))
        self.entity._sync_source("bedroom", snapshot(timer("a", 55)))
        self.assertEqual(self.entity.state, 3)
        self.assertEqual(
            {item.timer_id for item in self.entity.timers},
            {"kitchen/a", "kitchen/b", "bedroom/a"},
        )
        self.entity._sync_source(
            "kitchen", snapshot(timer("a", 65), timer("b", 95), elapsed=10)
        )
        self.assertEqual(self.events.call_count, 3)
        self.assertEqual(self.schedule.call_count, 3)

    def test_cancel_pause_resume_and_finish_are_independent(self):
        self.entity._sync_source("kitchen", snapshot(timer("a", 75), timer("b", 105)))
        self.entity._sync_source(
            "kitchen", snapshot(timer("b", 72, "PAUSED"), elapsed=20)
        )
        first, second = self.entity.timers
        self.assertEqual(first.status, TimerStatus.CANCELLED)
        self.assertEqual(second.paused_remaining, timedelta(seconds=72))
        self.entity._sync_source("kitchen", snapshot(state="unavailable"))
        self.assertEqual(self.entity.timers[1].status, TimerStatus.PAUSED)
        self.entity._sync_source("kitchen", snapshot(timer("b", 72), elapsed=22))
        deadline = self.entity.timers[1].finishes_at
        self.entity._finish("kitchen/b", deadline, deadline)
        self.assertEqual(self.entity.timers[1].status, TimerStatus.FINISHED)
        self.assertEqual(self.events.call_args.args[0], TimerListEventType.FINISHED)

    def test_only_a_fresh_empty_snapshot_clears_the_source(self):
        self.entity._sync_source("kitchen", snapshot(timer("a", 75), elapsed=5))
        self.entity._sync_source("kitchen", snapshot())
        self.entity._sync_source(
            "kitchen", State("sensor.echo_next_timer", "unknown", {"total_all": 0})
        )
        self.assertEqual(self.entity.state, 1)
        self.entity._sync_source("kitchen", snapshot(elapsed=10))
        self.assertEqual(self.entity.state, 0)
        self.assertEqual(self.entity.timers[0].status, TimerStatus.CANCELLED)
