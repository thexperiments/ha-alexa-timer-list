"""Read-only mirror of the timers reported by Alexa Media Player."""

from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from functools import partial

from homeassistant.components.timer_list import (
    TimerItem,
    TimerListEntity,
    TimerListEntityFeature,
    TimerListEventType,
    TimerStatus,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import (
    TrackStates,
    async_track_point_in_utc_time,
    async_track_state_change_filtered,
)
from homeassistant.util import dt as dt_util

ACTIVE_STATUSES = (TimerStatus.ACTIVE, TimerStatus.PAUSED)
DEADLINE_TOLERANCE = timedelta(seconds=2)
MAX_ARCHIVED_TIMERS = 10


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the household's Alexa timer list."""
    async_add_entities([AlexaTimerList()])


def _duration(value: object) -> timedelta:
    """Convert Alexa milliseconds, treating invalid values as zero."""
    # Bound corrupt values so timestamp arithmetic stays within datetime's range.
    if not isinstance(value, (int, float)) or not 0 < value <= 365 * 86_400_000:
        return timedelta()
    return timedelta(milliseconds=value)


class AlexaTimerList(TimerListEntity):
    """Keep independent timer items while Alexa remains the source of truth."""

    _attr_name = "Alexa Timer"
    _attr_unique_id = "alexa_media_player_timer_list"
    _attr_supported_features = TimerListEntityFeature(0)

    def __init__(self) -> None:
        super().__init__()
        self._timers: dict[str, TimerItem] = {}
        self._finish_callbacks: dict[str, Callable[[], None]] = {}
        self._source_timestamps: dict[str, datetime] = {}

    @property
    def timers(self) -> list[TimerItem]:
        return list(self._timers.values())

    async def async_added_to_hass(self) -> None:
        """Watch Alexa Media Player timer sensors, including attribute changes."""
        registry = er.async_get(self.hass)
        sources: dict[str, str] = {}

        @callback
        def update(event: Event[EventStateChangedData]) -> None:
            entity_id = event.data["entity_id"]
            if source_id := sources.get(entity_id):
                self._sync_source(source_id, event.data["new_state"])

        tracker = async_track_state_change_filtered(
            self.hass, TrackStates(False, set(), set()), update
        )
        self.async_on_remove(tracker.async_remove)

        @callback
        def refresh_sources(_event=None) -> None:
            updated = {
                entry.entity_id: entry.id
                for entry in registry.entities.values()
                if entry.domain == "sensor"
                and entry.platform == "alexa_media"
                and entry.translation_key == "next_timer"
                and not entry.disabled
            }
            if sources == updated:
                return
            removed = set(sources.values()) - set(updated.values())
            for source_id in removed:
                self._source_timestamps.pop(source_id, None)
            for item in self.timers:
                if item.timer_id.split("/", 1)[0] in removed:
                    self._unschedule(item.timer_id)
                    self._notify(
                        TimerListEventType.REMOVED, self._timers.pop(item.timer_id)
                    )
            sources.clear()
            sources.update(updated)
            tracker.async_update_listeners(TrackStates(False, set(sources), set()))
            for entity_id, source_id in sources.items():
                self._sync_source(source_id, self.hass.states.get(entity_id))

        self.async_on_remove(
            self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED, refresh_sources
            )
        )
        refresh_sources()

    async def async_will_remove_from_hass(self) -> None:
        """Cancel pending deadlines when this entity unloads."""
        for unsubscribe in self._finish_callbacks.values():
            unsubscribe()
        self._finish_callbacks.clear()

    @callback
    def _sync_source(self, source_id: str, state: State | None) -> None:
        """Apply a complete snapshot; missing or unavailable snapshots are ignored."""
        if state is None or state.state == STATE_UNAVAILABLE:
            return
        raw_timestamp = state.attributes.get("process_timestamp")
        if not isinstance(raw_timestamp, str):
            return
        try:
            timestamp = dt_util.parse_datetime(raw_timestamp)
        except ValueError:
            return
        records = state.attributes.get("sorted_all")
        # An empty, successfully fetched account snapshot omits sorted_all.
        if timestamp is None or (
            not isinstance(records, (list, tuple))
            and (records is not None or state.attributes.get("total_all") != 0)
        ):
            return

        timestamp = dt_util.as_utc(timestamp)
        previous = self._source_timestamps.get(source_id)
        if previous is not None and timestamp <= previous:
            return
        self._source_timestamps[source_id] = timestamp
        prefix = f"{source_id}/"
        now = dt_util.utcnow()
        seen = set()
        for record in records or ():
            if not isinstance(record, Mapping) or not record.get("id"):
                continue
            timer_id = f"{prefix}{record['id']}"
            status = record.get("status")
            if status not in ("ON", "PAUSED"):
                continue
            seen.add(timer_id)
            remaining = _duration(record.get("remainingTime"))
            if remaining:
                self._sync_timer(timer_id, record, status, remaining, timestamp, now)

        for timer in self.timers:
            if (
                timer.timer_id.startswith(prefix)
                and timer.timer_id not in seen
                and timer.status in ACTIVE_STATUSES
            ):
                if (
                    timer.finishes_at
                    and timestamp >= timer.finishes_at - DEADLINE_TOLERANCE
                ):
                    self._archive(timer, TimerStatus.FINISHED, timer.finishes_at)
                else:
                    self._archive(timer, TimerStatus.CANCELLED, now)

    @callback
    def _sync_timer(
        self,
        timer_id: str,
        record: Mapping[str, object],
        status: str,
        remaining: timedelta,
        timestamp: datetime,
        now: datetime,
    ) -> None:
        """Update only the matching Alexa timer and preserve its original duration."""
        paused = status == "PAUSED"
        deadline = None if paused else timestamp + remaining
        old = self._timers.get(timer_id)
        if deadline and deadline <= now:
            if old and old.finishes_at and old.finishes_at <= now:
                self._archive(old, TimerStatus.FINISHED, old.finishes_at)
            return
        if (
            old
            and old.finishes_at
            and deadline
            and abs(old.finishes_at - deadline) <= DEADLINE_TOLERANCE
        ):
            deadline = old.finishes_at

        original = _duration(record.get("originalDurationInMillis")) or remaining
        label = record.get("timerLabel")
        item = TimerItem(
            timer_id=timer_id,
            name=label if isinstance(label, str) and label.strip() else None,
            status=TimerStatus.PAUSED if paused else TimerStatus.ACTIVE,
            created_duration=old.created_duration if old else original,
            created_at=(
                old.created_at if old else min(now, timestamp + remaining - original)
            ),
            total_duration=max(remaining, old.total_duration if old else original),
            finishes_at=deadline,
            paused_remaining=remaining if paused else None,
        )
        if item == old:
            return
        self._timers[timer_id] = item
        self._unschedule(timer_id)
        if deadline:
            self._finish_callbacks[timer_id] = async_track_point_in_utc_time(
                self.hass, partial(self._finish, timer_id, deadline), deadline
            )

        if not old or old.status not in ACTIVE_STATUSES:
            self._notify(TimerListEventType.CREATED, item)
        elif old.status != item.status:
            event = TimerListEventType.PAUSED if paused else TimerListEventType.UNPAUSED
            self._notify(event, item)
        else:
            delta = item.remaining_at(now) - old.remaining_at(now)
            self._notify(TimerListEventType.TIME_CHANGED, item, delta)

    @callback
    def _unschedule(self, timer_id: str) -> None:
        if unsubscribe := self._finish_callbacks.pop(timer_id, None):
            unsubscribe()

    @callback
    def _finish(self, timer_id: str, deadline: datetime, _now: datetime) -> None:
        timer = self._timers[timer_id]
        if timer.finishes_at == deadline:
            self._finish_callbacks.pop(timer_id, None)
            self._archive(timer, TimerStatus.FINISHED, deadline)

    @callback
    def _archive(self, timer: TimerItem, status: TimerStatus, end: datetime) -> None:
        self._unschedule(timer.timer_id)
        item = replace(
            timer, status=status, finishes_at=None, paused_remaining=None, ended_at=end
        )
        self._timers[item.timer_id] = item
        event = (
            TimerListEventType.FINISHED
            if status == TimerStatus.FINISHED
            else TimerListEventType.CANCELLED
        )
        self._notify(event, item)
        archive = sorted(
            (item.ended_at, item.timer_id)
            for item in self.timers
            if item.ended_at is not None
        )
        for _, timer_id in archive[:-MAX_ARCHIVED_TIMERS]:
            self._notify(TimerListEventType.REMOVED, self._timers.pop(timer_id))
