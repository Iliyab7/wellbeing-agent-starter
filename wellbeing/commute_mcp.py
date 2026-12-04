"""MCP tools for the dedicated Wellbeing Commute plugin."""
import os
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .commute import (
    GoogleRoutes, RouteUnavailable, choose_origin, load_places, plan_departure,
    plan_from_maps_observation, reconcile_calendar,
    reminder_key, route_waypoint,
)


def create_mcp(places_path=None, provider=None):
    server = FastMCP("Wellbeing Commute")

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def commute_saved_places() -> dict[str, Any]:
        """List configured aliases only. Never return addresses or Google place IDs."""
        try:
            return {"status": "ready", "aliases": sorted(load_places(places_path))}
        except RouteUnavailable as exc:
            return {"status": str(exc)}

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def commute_reminder_key(source_calendar_id: str, source_event_id: str) -> str:
        """Find the stable reminder marker, including for a cancelled source event."""
        return reminder_key(source_calendar_id, source_event_id)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def commute_choose_origin(
        trip_at: str, checkins: list[dict[str, Any]], confirmed_origin: str | None = None,
        default_origin: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate authorized observed check-ins without requesting location access.

        Include kind arrival/departure, status observed, occurred_at with UTC offset,
        place_alias and evidence_id. A recent arrival is a candidate, not GPS.
        Use only a confirmed or pre-approved default when the candidate is uncertain.
        """
        return choose_origin(checkins=checkins, trip_at=trip_at, confirmed_origin=confirmed_origin,
                             default_origin=default_origin)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def commute_reconcile(
        source_calendar_id: str, source_event_id: str,
        source_state: Literal["active", "cancelled", "excluded", "unreadable"],
        plan: dict[str, Any] | None = None, existing: dict[str, Any] | None = None,
        source_changed: bool = False, alert_already_sent: bool = False,
    ) -> dict[str, Any]:
        """Choose create, update, remove, hold or none. Performs no calendar write.

        For existing use actual private Calendar readback with id and description
        plus the matching draft fields. Search for the marker before passing null.
        """
        key = reminder_key(source_calendar_id, source_event_id)
        return reconcile_calendar(key=key, source_state=source_state, plan=plan, existing=existing,
                                  source_changed=source_changed, alert_already_sent=alert_already_sent)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    def commute_plan(
        source_calendar_id: str, source_event_id: str, starts_at: str,
        origin_alias: str, destination_alias: str,
        mode: Literal["DRIVE", "WALK", "TRANSIT", "BICYCLE"] = "DRIVE",
        buffer_minutes: int = 15, reminder_minutes: int = 10,
    ) -> dict[str, Any]:
        """Estimate travel for a confirmed timed event using two authorized aliases.

        Include an explicit UTC offset and the calendar event instance ID. This tool
        sends the two route endpoints to Google. It does not write or send reminders.
        """
        key = reminder_key(source_calendar_id, source_event_id)
        try:
            places = load_places(places_path)
            origin = route_waypoint(origin_alias, places)
            destination = route_waypoint(destination_alias, places)
            if origin == destination:
                return {"status": "same_place", "reminder_key": key}
            route = provider if provider is not None else GoogleRoutes(os.getenv("GOOGLE_ROUTES_API_KEY", ""))
            return plan_departure(route=route, origin=origin, destination=destination, starts_at=starts_at,
                                  key=key, destination_label=destination_alias, mode=mode,
                                  buffer_minutes=buffer_minutes, reminder_minutes=reminder_minutes)
        except RouteUnavailable as exc:
            return {"status": str(exc), "reminder_key": key}

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def commute_plan_from_maps(
        source_calendar_id: str, source_event_id: str, starts_at: str, destination_alias: str,
        arrive_by: str, lower_minutes: int, upper_minutes: int,
        mode: Literal["DRIVE", "WALK", "TRANSIT", "BICYCLE"] = "DRIVE",
        buffer_minutes: int = 15, reminder_minutes: int = 10,
    ) -> dict[str, Any]:
        """Use an actually observed Google Maps route range for the target arrival.

        The host must verify endpoints, route mode, date and timezone in Maps.
        Never supply a guessed range. This path makes no API call or calendar write.
        """
        return plan_from_maps_observation(
            arrive_by=arrive_by, lower_minutes=lower_minutes, upper_minutes=upper_minutes,
            starts_at=starts_at, key=reminder_key(source_calendar_id, source_event_id),
            destination_label=destination_alias, mode=mode, buffer_minutes=buffer_minutes,
            reminder_minutes=reminder_minutes,
        )

    return server


def main():
    create_mcp().run(transport="stdio")


if __name__ == "__main__":
    main()
