from pathlib import Path
import unittest


class BridgeDocumentationTests(unittest.TestCase):
    def test_complete_bridge_guide_is_embedded_without_repository_links(self):
        guide_path = Path(__file__).resolve().parents[1] / "docs" / "BIXIE_BRIDGE.md"
        guide = guide_path.read_text(encoding="utf-8")

        self.assertIn("Current 0.4.0 capabilities", guide)
        self.assertIn("Command-line interface", guide)
        self.assertIn("JavaScript compatibility facade", guide)
        self.assertIn("Python discord.py / Pycord-shaped facade", guide)
        self.assertIn("Multi-server operation and command safety", guide)
        self.assertIn("Universal connectors and custom platforms", guide)
        self.assertIn("File and attachment transfer", guide)
        self.assertIn("Diagnostics, logs and queues", guide)
        self.assertIn("Security, credentials and data ownership", guide)
        self.assertIn("Recommended migration checklist", guide)
        self.assertIn("credits to nachikiu and ellie", guide)
        self.assertNotIn("github.com", guide.lower())


if __name__ == "__main__":
    unittest.main()
