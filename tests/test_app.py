import unittest
from types import SimpleNamespace

from bixie_matator.app import _cached_server_diagnostics, _event_server_summary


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


if __name__ == "__main__":
    unittest.main()
