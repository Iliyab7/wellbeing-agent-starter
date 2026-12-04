from datetime import datetime
from importlib.util import find_spec
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from wellbeing.commute import (
    GoogleRoutes, RouteUnavailable, choose_origin, load_places, plan_departure, plan_from_maps_observation, reconcile_calendar,
    reminder_key, route_waypoint,
)


class CommuteTest(unittest.TestCase):
    def plan(self, now="2026-12-04T20:00:00+03:30", starts="2026-12-05T09:30:00+03:30",
             durations=(2700, 2700), **kwargs):
        samples = []
        seconds = iter(durations)

        def traffic(origin, destination, mode, departure):
            samples.append(departure)
            return next(seconds)

        result = plan_departure(route=traffic, starts_at=starts, key=reminder_key("test-cal", "event-1"),
                                origin={"address": "Point A"}, destination={"address": "Point B"},
                                destination_label="دفتر نمونه", now=datetime.fromisoformat(now), **kwargs)
        return result, samples

    def test_calendar_reminder_is_ten_minutes_before_departure(self):
        result, samples = self.plan()
        self.assertEqual(len(samples), 2)
        self.assertEqual(result["leave_at"], "2026-12-05T08:30:00+03:30")
        self.assertEqual(result["remind_at"], "2026-12-05T08:20:00+03:30")
        draft = result["calendar_draft"]
        self.assertEqual(draft["start_time"], result["leave_at"])
        self.assertEqual(draft["reminders"], {"use_default": False, "overrides": [{"method": "popup", "minutes": 10}]})
        self.assertIn(result["reminder_key"], draft["description"])
        self.assertEqual(draft["visibility"], "private")
        self.assertEqual(draft["attendees"], [])

    def test_traffic_and_source_event_edit_preserve_marker(self):
        initial, _ = self.plan()
        refreshed, _ = self.plan(starts="2026-12-05T10:00:00+03:30", durations=(2400, 3300, 3000))
        self.assertEqual(refreshed["travel_minutes"], 55)
        self.assertEqual(refreshed["leave_at"], "2026-12-05T08:50:00+03:30")
        self.assertEqual(refreshed["reminder_key"], initial["reminder_key"])
        self.assertNotEqual(reminder_key("test-cal", "another-instance"), initial["reminder_key"])

    def test_due_past_and_cancel_do_not_produce_another_draft(self):
        for now, expected in (("08:25", "reminder_due"), ("08:35", "leave_now"), ("09:30", "event_started")):
            with self.subTest(expected=expected):
                result, samples = self.plan(now=f"2026-12-05T{now}:00+03:30")
                self.assertEqual(result["status"], expected)
                self.assertNotIn("calendar_draft", result)
                if expected == "event_started":
                    self.assertEqual(samples, [])
                elif expected == "leave_now":
                    self.assertGreater(samples[0], datetime.fromisoformat(f"2026-12-05T{now}:00+03:30"))
        self.assertTrue(reminder_key("test-cal", "event-1").startswith("wbcommute"))

    def test_missing_offset_and_invalid_settings(self):
        with self.assertRaises(ValueError):
            self.plan(starts="2026-12-05T09:30:00")
        with self.assertRaises(ValueError):
            self.plan(reminder_minutes=-1)

    def test_last_arrival_is_only_a_recent_candidate_and_departure_invalidates_it(self):
        now = datetime.fromisoformat("2026-12-05T08:30:00+03:30")
        observed = {"status": "observed", "kind": "arrival", "place_alias": "باشگاه نمونه",
                    "occurred_at": "2026-12-05T08:15:00+03:30", "evidence_id": "test-in"}
        scheduled = dict(observed, status="scheduled", place_alias="خانه", occurred_at=now.isoformat())
        same_day = choose_origin(checkins=[observed, scheduled], trip_at="2026-12-05T09:00:00+03:30", now=now)
        self.assertEqual(same_day["origin_alias"], "باشگاه نمونه")
        self.assertEqual(same_day["status"], "recent_arrival_candidate")
        future = choose_origin(checkins=[observed], trip_at="2026-12-06T09:00:00+03:30",
                               default_origin="خانه", now=now)
        self.assertEqual(future["status"], "assumed_origin")
        self.assertEqual(future["last_observation"]["place_alias"], "باشگاه نمونه")
        left = dict(observed, kind="departure", occurred_at="2026-12-05T08:25:00+03:30")
        check = choose_origin(checkins=[observed, left], trip_at="2026-12-05T09:00:00+03:30", now=now)
        self.assertEqual(check["status"], "origin_required")
        self.assertNotIn("origin_alias", check)

    def test_maps_observation_uses_route_at_arrival_target_and_upper_bound(self):
        settings = {"starts_at": "2026-12-05T09:30:00+03:30", "buffer_minutes": 15,
                    "destination_label": "دفتر نمونه", "key": "wbcommutetest",
                    "now": datetime.fromisoformat("2026-12-04T20:00:00+03:30")}
        result = plan_from_maps_observation(
            arrive_by="2026-12-05T09:15:00+03:30", lower_minutes=26, upper_minutes=55, **settings)
        self.assertEqual(result["provider"], "google_maps_observed")
        self.assertEqual(result["observed_range_minutes"], [26, 55])
        self.assertEqual(result["leave_at"], "2026-12-05T08:20:00+03:30")
        self.assertEqual(result["remind_at"], "2026-12-05T08:10:00+03:30")
        with self.assertRaises(ValueError):
            plan_from_maps_observation(
                arrive_by="2026-12-05T09:30:00+03:30", lower_minutes=26, upper_minutes=55, **settings)

    def test_calendar_reconciliation_persists_identity_and_ignores_outages(self):
        first, _ = self.plan()
        key = first["reminder_key"]
        create = reconcile_calendar(key=key, source_state="active", plan=first)
        self.assertEqual(create["action"], "create")
        existing = dict(create["calendar_draft"], id="private-calendar-reminder-9")
        self.assertEqual(reconcile_calendar(key=key, source_state="active", plan=first, existing=existing)["action"],
                         "none")
        later, _ = self.plan(starts="2026-12-05T10:00:00+03:30")
        update = reconcile_calendar(key=key, source_state="active", plan=later, existing=existing)
        self.assertEqual((update["action"], update["event_id"]), ("update", existing["id"]))
        for state, expected in (("cancelled", "remove"), ("excluded", "remove"), ("unreadable", "hold")):
            self.assertEqual(reconcile_calendar(key=key, source_state=state, existing=existing)["action"], expected)
        self.assertEqual(reconcile_calendar(key=key, source_state="cancelled",
                                            existing={"id": existing["id"], "description": "Unrelated"})["action"],
                         "hold")

    def test_persian_aliases_and_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "places.json"
            path.write_text(json.dumps({"باشگاه یک": {"placeId": "example"}}), encoding="utf-8")
            self.assertEqual(route_waypoint("باشگاه‌يك", load_places(str(path))), {"placeId": "example"})
            with self.assertRaisesRegex(RouteUnavailable, "place_alias_unknown"):
                route_waypoint("unconfirmed", load_places(str(path)))

    @patch("wellbeing.commute.urlopen")
    def test_google_wire_traffic_and_rounding(self, open_url):
        open_url.return_value = BytesIO(b'{"routes":[{"duration":"2700.4s"}]}')
        route = GoogleRoutes("test-placeholder")
        depart = datetime.fromisoformat("2026-12-05T08:30+03:30")
        self.assertEqual(route({"address": "Point A"}, {"placeId": "test-id"}, "DRIVE", depart), 2701)
        request = open_url.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(payload["routingPreference"], "TRAFFIC_AWARE")
        self.assertEqual(payload["departureTime"], "2026-12-05T05:00:00+00:00")
        self.assertEqual(request.headers["X-goog-fieldmask"], "routes.duration")
        self.assertEqual(request.headers["X-goog-api-key"], "test-placeholder")

    @patch("wellbeing.commute.urlopen")
    def test_google_failure_is_explicit_and_never_uses_an_invented_eta(self, open_url):
        depart = datetime.fromisoformat("2026-12-05T08:30+03:30")
        endpoints = ({"address": "Point A"}, {"address": "Point B"})
        with self.assertRaisesRegex(RouteUnavailable, "routes_key_not_configured"):
            GoogleRoutes("")(*endpoints, "DRIVE", depart)
        open_url.assert_not_called()
        open_url.side_effect = HTTPError("https://example.test", 403, "forbidden", {}, None)
        with self.assertRaisesRegex(RouteUnavailable, "routes_http_403"):
            GoogleRoutes("placeholder")(*endpoints, "DRIVE", depart)
        open_url.side_effect = None
        open_url.return_value = BytesIO(b'{}')
        with self.assertRaisesRegex(RouteUnavailable, "no_route"):
            GoogleRoutes("placeholder")(*endpoints, "WALK", depart)


@unittest.skipUnless(find_spec("mcp"), "optional MCP dependencies are not installed")
class CommuteMCPTest(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_host_reads_aliases_and_builds_reminder_draft(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        places = str(Path(__file__).resolve().parents[1] / "examples" / "commute-places.synthetic.json")
        # A real stdio client and server, with a synthetic route provider.
        launch = ("from wellbeing.commute_mcp import create_mcp;"
                  "create_mcp(provider=lambda *args: 2700).run(transport='stdio')")
        params = StdioServerParameters(command=sys.executable, args=["-c", launch],
                                       env={"WELLBEING_COMMUTE_PLACES": places})
        async with stdio_client(params) as (receive, send):
            async with ClientSession(receive, send) as session:
                await session.initialize()
                tools = await session.list_tools()
                self.assertEqual({tool.name for tool in tools.tools}, {
                    "commute_saved_places", "commute_reminder_key", "commute_plan", "commute_reconcile",
                    "commute_choose_origin", "commute_plan_from_maps",
                })
                places_result = await session.call_tool("commute_saved_places")
                self.assertFalse(places_result.isError)
                aliases = places_result.structuredContent or json.loads(places_result.content[0].text)
                self.assertIn("خانه", aliases["aliases"])
                self.assertNotIn("Tehran", str(aliases))
                event = {"source_calendar_id": "test-cal", "source_event_id": "event-1",
                         "starts_at": "2090-06-01T09:30:00+03:30", "origin_alias": "خانه",
                         "destination_alias": "دفتر نمونه"}
                first = await session.call_tool("commute_plan", event)
                self.assertFalse(first.isError)
                first_plan = first.structuredContent or json.loads(first.content[0].text)
                self.assertEqual(first_plan["remind_at"], "2090-06-01T08:20:00+03:30")
                event["starts_at"] = "2090-06-01T10:30:00+03:30"
                later = await session.call_tool("commute_plan", event)
                self.assertFalse(later.isError)
                revised = later.structuredContent or json.loads(later.content[0].text)
                self.assertEqual(first_plan["reminder_key"], revised["reminder_key"])
                self.assertEqual(revised["remind_at"], "2090-06-01T09:20:00+03:30")
                action = await session.call_tool("commute_reconcile", {
                    "source_calendar_id": "test-cal", "source_event_id": "event-1",
                    "source_state": "active", "plan": revised,
                })
                self.assertFalse(action.isError)
                self.assertEqual((action.structuredContent or json.loads(action.content[0].text))["action"], "create")
