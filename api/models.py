"""Pydantic response models for the Memphis Events stats API."""

from datetime import date
from typing import Optional

from pydantic import BaseModel


class Event(BaseModel):
    event_id: str
    event_name: str
    date: date
    event_type: str
    event_category: str
    group_name: Optional[str] = None  # null when the event has no group (always present)


class EventDetail(Event):
    """One event with its description. Only GET /events/{event_id} returns this."""

    description: Optional[str] = None  # email addresses removed; null when there is none


class EventPage(BaseModel):
    page: int
    page_size: int
    total: int
    items: list[Event]


class EventSearchPage(BaseModel):
    total: int  # all matches, not just the rows returned
    limit: int  # the row cap that was applied
    items: list[Event]


class MonthCount(BaseModel):
    month: str  # YYYY-MM
    event_count: int


class AiMonth(BaseModel):
    month: str  # YYYY-MM
    event_count: int  # all events that month
    ai_count: int  # AI category OR an AI keyword in the name (each event once)
    ai_share: Optional[float] = None  # ai_count / event_count, 0-1; null when event_count is 0 (always present)
    ai_keyword_only_count: int  # part of ai_count outside the AI category
    has_upcoming_events: bool  # month still has events on/after today, so counts are provisional


class GroupCount(BaseModel):
    group_name: str
    event_count: int


class SecurityMonth(BaseModel):
    month: str  # YYYY-MM
    memsec_count: int  # every MemSec event, whatever its name
    other_count: int  # other events with a security keyword in the name
    has_upcoming_events: bool  # month still has events on/after today, so counts are provisional


class TrendingGroups(BaseModel):
    window_days: int
    events_in_window: int
    events_with_group: int
    items: list[GroupCount]


class SecurityEvents(BaseModel):
    months: list[SecurityMonth]
    other_group_count: int  # groups other than MemSec with at least one security event
    top_other_group: Optional[GroupCount] = None  # the biggest of them; null when there are none


class CategoryCount(BaseModel):
    event_category: str
    event_count: int


class TrendingCategories(BaseModel):
    window_days: int
    events_in_window: int
    items: list[CategoryCount]


class Health(BaseModel):
    status: str
    database: str


class HourCount(BaseModel):
    hour: int  # 0-23, local Memphis start hour
    event_count: int


class EventsPerHour(BaseModel):
    events_total: int
    events_with_time: int
    excluded_no_time: int
    excluded_placeholder: int  # events at the 23:59 placeholder time
    items: list[HourCount]
