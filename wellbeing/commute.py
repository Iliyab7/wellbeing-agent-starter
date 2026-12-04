"""Traffic-aware departure plans. The host owns calendar writes and delivery."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING
import hashlib
import json
import os
from pathlib import Path
import re
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


GOOGLE_ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
MODES = {"DRIVE", "WALK", "TRANSIT", "BICYCLE"}
PERSIAN = str.maketrans("يك\u200c", "یک ")


class RouteUnavailable(Exception):
    """Public-safe provider status. The provider response may contain locations."""


def alias_key(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).translate(PERSIAN).casefold().split())


def load_places(path: str | None = None) -> dict[str, dict[str, str]]:
    source = path or os.environ.get("WELLBEING_COMMUTE_PLACES")
    if not source:
        raise RouteUnavailable("places_not_configured")
    try:
        data = json.loads(Path(source).read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError
        places = {}
        for alias, waypoint in data.items():
            key = alias_key(alias)
            if not key or key in places or not isinstance(waypoint, dict) or len(waypoint) != 1:
                raise ValueError
            field, value = next(iter(waypoint.items()))
            if field not in {"placeId", "address"} or not isinstance(value, str) or not value.strip():
                raise ValueError
            places[key] = {field: value.strip()}
        return places
    except (OSError, ValueError):
        raise RouteUnavailable("places_invalid_or_unreadable") from None


def route_waypoint(alias: str, places: dict) -> dict:
    known = places.get(alias_key(alias))
    if not known:
        raise RouteUnavailable("place_alias_unknown")
    return known


def parse_instant(value: str) -> datetime:
    instant = datetime.fromisoformat(value)
    if instant.utcoffset() is None:
        raise ValueError("An ISO 8601 timestamp with an explicit UTC offset is required.")
    return instant


def reminder_key(source_calendar_id: str, source_event_id: str) -> str:
    if not source_calendar_id.strip() or not source_event_id.strip():
        raise ValueError("Stable calendar and event instance IDs are required.")
    identity = json.dumps([source_calendar_id, source_event_id], separators=(",", ":"))
    return "wbcommute" + hashlib.sha256(identity.encode()).hexdigest()[:24]


def choose_origin(*, checkins: list[dict], trip_at: str, now: datetime | None = None,
                  confirmed_origin: str | None = None, default_origin: str | None = None) -> dict:
    """Use only the last observed position as a time-limited origin candidate."""
    trip = parse_instant(trip_at)
    current = now or datetime.now(timezone.utc)
    if confirmed_origin and confirmed_origin.strip():
        return {"status": "confirmed_origin", "origin_alias": confirmed_origin.strip()}

    observations = []
    for item in checkins:
        if item.get("status") != "observed" or item.get("kind") not in {"arrival", "departure"}:
            continue
        when = parse_instant(item["occurred_at"])
        if when <= current:
            observations.append((when, item))
    latest = max((when for when, _ in observations), default=None)
    result = {}
    if latest is not None:
        matching = [item for when, item in observations if when == latest]
        identities = {(item["kind"], alias_key(item.get("place_alias") or "")) for item in matching}
        if len(identities) == 1:
            kind, normalized_alias = next(iter(identities))
            seen = matching[0]
            result["last_observation"] = {
                "kind": kind, "occurred_at": latest.isoformat(), "place_alias": seen.get("place_alias"),
                "evidence_id": seen.get("evidence_id"),
            }
            if (kind == "arrival" and normalized_alias
                    and max(trip, current) - latest <= timedelta(minutes=90)):
                return {"status": "recent_arrival_candidate", "origin_alias": seen["place_alias"], **result}
        else:
            result["reason"] = "conflicting_latest_checkins"

    if default_origin and default_origin.strip():
        return {"status": "assumed_origin", "origin_alias": default_origin.strip(), **result}
    return {"status": "origin_required", **result}


class GoogleRoutes:
    def __init__(self, api_key: str):
        self.api_key = api_key.strip()

    def __call__(self, origin: dict, destination: dict, mode: str, departure: datetime) -> int:
        if not self.api_key:
            raise RouteUnavailable("routes_key_not_configured")
        payload = {"origin": origin, "destination": destination, "travelMode": mode}
        if mode in {"DRIVE", "TRANSIT"}:
            payload["departureTime"] = departure.astimezone(timezone.utc).isoformat()
        if mode == "DRIVE":
            payload["routingPreference"] = "TRAFFIC_AWARE"
        request = Request(GOOGLE_ROUTES_URL, data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json", "X-Goog-Api-Key": self.api_key,
                                   "X-Goog-FieldMask": "routes.duration"}, method="POST")
        try:
            with urlopen(request, timeout=10) as response:
                routes = json.load(response).get("routes", [])
        except HTTPError as exc:
            exc.close()
            raise RouteUnavailable(f"routes_http_{exc.code}") from None
        except (URLError, TimeoutError, OSError):
            raise RouteUnavailable("routes_unreachable") from None
        except (AttributeError, ValueError):
            raise RouteUnavailable("routes_invalid_response") from None
        if not isinstance(routes, list):
            raise RouteUnavailable("routes_invalid_response")
        if not routes:
            raise RouteUnavailable("no_route")
        first = routes[0]
        duration = first.get("duration") if isinstance(first, dict) else None
        if not isinstance(duration, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?s", duration):
            raise RouteUnavailable("routes_invalid_duration")
        seconds = int(Decimal(duration[:-1]).to_integral_value(rounding=ROUND_CEILING))
        if not 0 < seconds <= 7 * 86400:
            raise RouteUnavailable("routes_invalid_duration")
        return seconds


def plan_departure(*, route, origin: dict, destination: dict, starts_at: str, key: str,
                   destination_label: str, mode: str = "DRIVE", buffer_minutes: int = 15,
                   reminder_minutes: int = 10, now: datetime | None = None,
                   estimate_source: str = "google_routes") -> dict:
    """Return a reviewable estimate and a private calendar reminder draft."""
    starts = parse_instant(starts_at)
    starts_utc = starts.astimezone(timezone.utc)
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    mode = mode.upper()
    if mode not in MODES or type(buffer_minutes) is not int or type(reminder_minutes) is not int:
        raise ValueError("Unsupported travel mode or minute values.")
    if not (0 <= buffer_minutes <= 120 and 0 <= reminder_minutes <= 120):
        raise ValueError("Buffer and reminder must be between 0 and 120 minutes.")
    if starts_utc <= current:
        return {"status": "event_started", "reminder_key": key}

    target = starts_utc - timedelta(minutes=buffer_minutes)
    sampled = max(current + timedelta(seconds=30), target - timedelta(minutes=30))
    minutes = 0
    # Refine the forecast at the proposed departure for time-dependent modes.
    # Keep the longest estimate to avoid an oscillating leave time.
    time_dependent = estimate_source == "google_routes" and mode in {"DRIVE", "TRANSIT"}
    for _ in range(3 if time_dependent else 1):
        seconds = route(origin, destination, mode, sampled)
        if type(seconds) is not int or not 0 < seconds <= 7 * 86400:
            raise RouteUnavailable("routes_invalid_duration")
        minutes = max(minutes, (seconds + 59) // 60)
        leave = target - timedelta(minutes=minutes)
        next_sample = max(current + timedelta(seconds=30), leave)
        if abs(next_sample - sampled) < timedelta(minutes=1):
            break
        sampled = next_sample

    local_leave = leave.astimezone(starts.tzinfo)
    alert_at = leave - timedelta(minutes=reminder_minutes)
    status = "leave_now" if leave <= current else "reminder_due" if alert_at <= current else "planned"
    result = {
        "status": status, "provider": estimate_source, "mode": mode,
        "traffic_aware": estimate_source == "google_routes" and mode == "DRIVE", "travel_minutes": minutes,
        "buffer_minutes": buffer_minutes, "starts_at": starts.isoformat(),
        "leave_at": local_leave.isoformat(), "remind_at": alert_at.astimezone(starts.tzinfo).isoformat(),
        "estimated_arrival_if_leaving_now": (
            (current + timedelta(minutes=minutes)).astimezone(starts.tzinfo).isoformat()
            if status == "leave_now" else None
        ),
        "reminder_key": key,
    }
    if status == "planned":
        result["calendar_draft"] = {
            "title": f"آمادهٔ خروج به مقصد {destination_label} شو",
            "description": f"خروج پیشنهادی {local_leave:%H:%M} | شناسه: {key}",
            "start_time": local_leave.isoformat(),
            "end_time": (leave + timedelta(minutes=1)).astimezone(starts.tzinfo).isoformat(),
            "reminders": {"use_default": False, "overrides": [{"method": "popup", "minutes": reminder_minutes}]},
            "visibility": "private", "transparency": "transparent",
            "attendees": [], "self_attendance": "omit", "add_google_meet": False, "notify": False,
        }
    return result


def plan_from_maps_observation(*, lower_minutes: int, upper_minutes: int, arrive_by: str, **plan) -> dict:
    """Use an explicitly observed Arrive by estimate as a fallback without an API key."""
    if not (type(lower_minutes) is int and type(upper_minutes) is int and 0 < lower_minutes <= upper_minutes <= 1440):
        raise ValueError("A valid observed duration range is required.")
    target = parse_instant(plan["starts_at"]) - timedelta(minutes=plan["buffer_minutes"])
    if parse_instant(arrive_by) != target:
        raise ValueError("Use the Maps estimate for the meeting time minus the arrival buffer.")
    result = plan_departure(route=lambda *_: upper_minutes * 60, origin={}, destination={},
                            estimate_source="google_maps_observed", **plan)
    return dict(result, observed_range_minutes=[lower_minutes, upper_minutes], observed_arrive_by=arrive_by)


def reconcile_calendar(*, key: str, source_state: str, plan: dict | None = None,
                       existing: dict | None = None, source_changed: bool = False,
                       alert_already_sent: bool = False) -> dict:
    """Choose one host calendar action from a verified reminder readback."""
    if source_state not in {"active", "cancelled", "excluded", "unreadable"}:
        raise ValueError("Unknown source state.")
    if existing is not None:
        marker = f"شناسه: {key}"
        description = existing.get("description")
        if not existing.get("id") or not isinstance(description, str) or not description.rstrip().endswith(marker):
            return {"action": "hold", "reason": "reminder_identity_unverified"}
    if source_state == "unreadable":
        return {"action": "hold", "reason": "source_unreadable"}
    if plan is not None and plan.get("reminder_key") != key:
        return {"action": "hold", "reason": "plan_identity_mismatch"}

    draft = plan.get("calendar_draft") if plan and plan.get("status") == "planned" else None
    no_future_alert = plan and plan.get("status") in {"leave_now", "event_started", "same_place"}
    if source_state in {"cancelled", "excluded"} or (draft is None and (source_changed or no_future_alert)):
        return {"action": "remove", "event_id": existing["id"]} if existing else {"action": "none"}
    if draft is None:
        return {"action": "hold", "reason": "no_new_future_draft"}
    if alert_already_sent:
        return {"action": "none", "reason": "alert_already_sent"}
    if existing is None:
        return {"action": "create", "calendar_draft": draft}
    if all(existing.get(field) == draft[field] for field in
           ("title", "description", "start_time", "end_time", "reminders", "visibility", "transparency")):
        return {"action": "none", "reason": "unchanged", "event_id": existing["id"]}
    return {"action": "update", "event_id": existing["id"], "calendar_draft": draft}
