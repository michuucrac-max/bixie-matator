import asyncio
import unittest
from types import SimpleNamespace

from bixie_matator.app import _cached_server_diagnostics, _event_server_summary, create_bot
from bixie_matator.config import Settings


class GatewayCacheDiagnosticTests(unittest.TestCase):
    def test_cache_diagnostics_report_server_ids_and_resource_counts(self):
        bot = SimpleNamespace(
            cache=SimpleNamespace(
                servers={
                    "destination-1": {
                        "id": "destination-1",
                        "roles": [{"id": "role-1"}, {"id": "role-2"}],
                        "channels": [{"id": "channel-1"}],
                    }
                }
            )
        )

        self.assertEqual(
            _cached_server_diagnostics(bot),
            ["destination-1 (roles=2, channels=1)"],
        )

    def test_cache_diagnostics_explain_an_empty_cache(self):
        bot = SimpleNamespace(cache=SimpleNamespace(servers={}))

        self.assertEqual(_cached_server_diagnostics(bot), ["none"])

    def test_ready_event_summary_reports_server_ids(self):
        event = {
            "servers": [
                {"id": "destination-1"},
                {"id": "destination-2"},
            ]
        }

        self.assertEqual(
            _event_server_summary(event),
            "destination-1, destination-2",
        )

    def test_server_update_summary_reports_missing_resource_lists(self):
        event = {"id": "destination-1", "roles": [], "channels": []}

        self.assertEqual(
            _event_server_summary(event),
            "destination-1 (roles=0, channels=0)",
        )



class InteractionRoutingDiagnosticTests(unittest.TestCase):
    def setUp(self):
        settings = Settings(
            token="test-token",
            app_id="test-app",
            test_server_id="test-server",
            allow_global_commands=False,
            log_level="INFO",
            rotating_statuses=(),
            status_rotation_interval=60,
        )
        self.bot = create_bot(settings)
        self.handler = self.bot._events["INTERACTION"][-1]

    def test_logs_registered_menu_route_without_logging_private_payload(self):
        event = {
            "kind": "menu",
            "name": "bixie_dashboard_section:opaque-session",
            "user": {"id": "private-user"},
            "options": {"answer": "private-answer"},
            "token": "private-interaction-token",
        }
        with self.assertLogs("bixie_matator", level="INFO") as captured:
            asyncio.run(self.handler(event))
        output = "\\n".join(captured.output)
        self.assertIn("kind=menu route=bixie_dashboard_section registered=True", output)
        self.assertNotIn("private-user", output)
        self.assertNotIn("private-answer", output)
        self.assertNotIn("private-interaction-token", output)

    def test_warns_when_matator_delivers_an_unregistered_component(self):
        with self.assertLogs("bixie_matator", level="WARNING") as captured:
            asyncio.run(self.handler({"kind": "button", "name": "missing_action:confirm"}))
        self.assertIn("kind=button route=missing_action registered=False", "\\n".join(captured.output))


if __name__ == "__main__":
    unittest.main()
