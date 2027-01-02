import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

from bixie_matator.config import Settings
from bixie_matator.web_dashboard import SESSION_COOKIE, create_dashboard_app


class FakeOAuth:
    def __init__(self):
        self.state = "oauth-state"
        self.verifier = "oauth-verifier"
        self.revoked = []
        self.closed = False

    def start(self, *scopes):
        self.scopes = scopes
        return SimpleNamespace(
            url="https://matador.chat/authorize?test=1",
            state=self.state,
            verifier=self.verifier,
        )

    async def finish(self, query, state, verifier):
        if state != self.state or verifier != self.verifier or query.get("code") != "test-code":
            raise ValueError("invalid oauth state")
        return {"access_token": "access-token", "refresh_token": "refresh-token", "expires_in": 3600}

    async def me(self, access_token):
        self.assert_token(access_token)
        return {"id": "member-1", "name": "Matator Member", "preferred_username": "member", "picture": ""}

    async def servers(self, access_token):
        self.assert_token(access_token)
        return [
            {"id": "server-1", "name": "Admin server", "permissions": str((1 << 0) | (1 << 1))},
            {"id": "server-2", "name": "Role-only server", "permissions": str(1 << 2)},
            {"id": "server-3", "name": "Owned server", "owner": True, "permissions": "0"},
        ]

    async def refresh(self, refresh_token):
        if refresh_token != "refresh-token":
            raise ValueError("invalid refresh token")
        return {"access_token": "new-access-token", "refresh_token": "new-refresh-token", "expires_in": 3600}

    async def revoke(self, token):
        self.revoked.append(token)

    async def close(self):
        self.closed = True

    @staticmethod
    def assert_token(token):
        if token not in {"access-token", "new-access-token"}:
            raise ValueError("bad access token")


class WebDashboardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.environment = patch.dict(os.environ, {"MATATOR_HOME": self.temp.name})
        self.environment.start()
        self.settings = Settings.from_env({
            "MATADOR_TOKEN": "bot-token",
            "MATADOR_APP_ID": "oauth-client",
            "MATADOR_TEST_SERVER_ID": "server-1",
            "MATATOR_DASHBOARD_URL": "http://127.0.0.1:10000/matator",
        })
        self.oauth = FakeOAuth()
        self.bot = SimpleNamespace(
            cache=SimpleNamespace(
                servers={
                    "server-1": {
                        "id": "server-1",
                        "name": "Admin server",
                        "roles": [
                            {"id": "server-1", "name": "@everyone", "permissions": "0"},
                            {"id": "support-role", "name": "Support", "permissions": "0"},
                        ],
                        "channels": [
                            {"id": "general", "name": "general", "kind": "text", "overwrites": []},
                            {"id": "staff-log", "name": "staff-log", "kind": "text", "overwrites": []},
                        ],
                    }
                }
            ),
            roles=SimpleNamespace(),
            channels=SimpleNamespace(),
        )
        app = create_dashboard_app(self.bot, self.settings, oauth=self.oauth)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.environment.stop()
        self.temp.cleanup()

    async def login(self):
        response = await self.client.get("/auth/login", allow_redirects=False)
        self.assertEqual(response.status, 302)
        callback = await self.client.get(
            "/auth/callback?code=test-code&state=" + self.oauth.state,
            allow_redirects=False,
        )
        self.assertEqual(callback.status, 302)
        self.assertEqual(callback.headers.get("Location"), "/matator/")
        return await self.client.get("/api/me")

    async def test_index_uses_relative_assets_for_the_mounted_route(self):
        response = await self.client.get("/")
        self.assertEqual(response.status, 200)
        html = await response.text()
        self.assertIn('<base href="./">', html)
        self.assertIn('href="static/dashboard.css"', html)
        self.assertIn('src="static/dashboard.js"', html)

    async def test_oauth_lists_only_servers_where_user_is_admin_or_owner(self):
        response = await self.login()
        self.assertEqual(response.status, 200)
        payload = await response.json()
        self.assertEqual([item["id"] for item in payload["servers"]], ["server-1", "server-3"])
        self.assertEqual(payload["user"]["id"], "member-1")
        self.assertTrue(payload["csrf_token"])
        self.assertEqual(self.oauth.scopes, ("identify", "servers"))

    async def test_server_snapshot_requires_authorised_server_membership(self):
        response = await self.login()
        self.assertEqual(response.status, 200)
        allowed = await self.client.get("/api/servers/server-1/dashboard")
        self.assertEqual(allowed.status, 200)
        snapshot = await allowed.json()
        self.assertEqual(snapshot["server"]["name"], "Admin server")
        self.assertEqual(snapshot["channels"][0]["id"], "general")

        denied = await self.client.get("/api/servers/server-2/dashboard")
        self.assertEqual(denied.status, 403)

    async def test_mutations_require_csrf_and_persist_to_native_server_state(self):
        response = await self.login()
        payload = await response.json()
        missing_csrf = await self.client.post(
            "/api/servers/server-1/economy",
            json={"enabled": True, "work_reward": 75},
        )
        self.assertEqual(missing_csrf.status, 403)

        saved = await self.client.post(
            "/api/servers/server-1/economy",
            json={
                "enabled": True,
                "currency_name": "Bixcoins",
                "work_reward": 75,
                "work_cooldown_minutes": 45,
                "daily_reward": 150,
            },
            headers={"X-CSRF-Token": payload["csrf_token"]},
        )
        self.assertEqual(saved.status, 200)
        self.assertTrue((await saved.json())["dashboard"]["economy"]["enabled"])

        from bixie_matator.commands.economy import _config
        config = _config("server-1")
        self.assertEqual(config["work_reward"], 75)
        self.assertEqual(config["work_cooldown_seconds"], 2700)
        self.assertEqual(config["daily_reward"], 150)

    async def test_module_save_rejects_channels_outside_the_selected_server(self):
        response = await self.login()
        payload = await response.json()
        denied = await self.client.post(
            "/api/servers/server-1/experience",
            json={"enabled": True, "announce_channel_id": "foreign-channel"},
            headers={"X-CSRF-Token": payload["csrf_token"]},
        )
        self.assertEqual(denied.status, 400)
        self.assertIn("canal", (await denied.text()).lower())

    async def test_encrypted_session_survives_dashboard_process_restart(self):
        response = await self.login()
        self.assertEqual(response.status, 200)
        cookie = self.client.session.cookie_jar.filter_cookies(
            self.client.make_url("/")
        )[SESSION_COOKIE].value

        session = self.client.server.app["dashboard_sessions"][cookie]
        session["access_expires_at"] = 0
        refreshed = await self.client.get("/api/me")
        self.assertEqual(refreshed.status, 200)
        self.assertEqual(
            self.client.server.app["dashboard_sessions"][cookie]["refresh_token"],
            "new-refresh-token",
        )

        state_dir = os.path.join(self.temp.name, ".state")
        encrypted_path = os.path.join(state_dir, "dashboard-sessions.enc")
        key_path = os.path.join(state_dir, "dashboard-session.key")
        with open(encrypted_path, "rb") as encrypted_file:
            encrypted = encrypted_file.read()
        self.assertNotIn(b"new-refresh-token", encrypted)
        self.assertEqual(os.stat(encrypted_path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(key_path).st_mode & 0o777, 0o600)

        await self.client.close()
        restarted_oauth = FakeOAuth()
        restarted_app = create_dashboard_app(self.bot, self.settings, oauth=restarted_oauth)
        self.client = TestClient(TestServer(restarted_app))
        await self.client.start_server()

        restored = await self.client.get(
            "/api/me",
            headers={"Cookie": f"{SESSION_COOKIE}={cookie}"},
        )
        self.assertEqual(restored.status, 200)
        restored_payload = await restored.json()
        self.assertEqual(restored_payload["user"]["id"], "member-1")
        self.assertTrue(restored_payload["csrf_token"])
        self.assertEqual(
            self.client.server.app["dashboard_sessions"][cookie]["refresh_token"],
            "new-refresh-token",
        )


    async def test_security_dashboard_saves_thresholds_and_exemptions(self):
        response = await self.login()
        payload = await response.json()
        saved = await self.client.post(
            "/api/servers/server-1/security",
            json={
                "enabled": True,
                "rules": {"spam": True, "links": True},
                "spam_limit": 9,
                "spam_window_seconds": 12,
                "max_mentions": 7,
                "caps_min_characters": 18,
                "caps_percent": 88,
                "exempt_channels": ["general"],
                "exempt_roles": ["support-role"],
                "blocked_words": ["mal ejemplo"],
                "allowed_domains": ["example.com"],
            },
            headers={"X-CSRF-Token": payload["csrf_token"]},
        )
        self.assertEqual(saved.status, 200)
        dashboard = (await saved.json())["dashboard"]
        self.assertEqual(dashboard["security"]["spam_limit"], 9)
        self.assertEqual(dashboard["security"]["max_mentions"], 7)
        self.assertEqual(dashboard["security"]["exempt_channels"], ["general"])
        self.assertEqual(dashboard["security"]["exempt_roles"], ["support-role"])

        from bixie_matator.commands import security
        config = security._server_config("server-1")
        self.assertEqual(config["spam_window_seconds"], 12)
        self.assertEqual(config["caps_min_characters"], 18)
        self.assertEqual(config["caps_percent"], 88)

    async def test_automessages_dashboard_saves_scoped_rules_and_neutralizes_mentions(self):
        response = await self.login()
        payload = await response.json()
        saved = await self.client.post(
            "/api/servers/server-1/automessages",
            json={
                "rules": [{
                    "channel_id": "general",
                    "trigger": "hola bixie",
                    "response": "Hola @everyone, consulta la guía.",
                    "role_id": "support-role",
                }],
            },
            headers={"X-CSRF-Token": payload["csrf_token"]},
        )
        self.assertEqual(saved.status, 200)
        dashboard = (await saved.json())["dashboard"]
        self.assertEqual(len(dashboard["automessages"]), 1)
        self.assertEqual(dashboard["automessages"][0]["trigger"], "hola bixie")

        from bixie_matator.commands import automessages
        rules = automessages._read_state()["servers"]["server-1"]
        self.assertEqual(len(rules), 1)
        self.assertNotIn("@everyone", rules[0]["response"])
        self.assertEqual(rules[0]["role_id"], "support-role")

    async def test_experience_dashboard_saves_safe_level_reward(self):
        response = await self.login()
        payload = await response.json()
        saved = await self.client.post(
            "/api/servers/server-1/experience",
            json={
                "enabled": True,
                "announce_channel_id": "general",
                "level_rewards": [{"level": 5, "role_id": "support-role"}],
            },
            headers={"X-CSRF-Token": payload["csrf_token"]},
        )
        self.assertEqual(saved.status, 200)
        dashboard = (await saved.json())["dashboard"]
        self.assertEqual(dashboard["experience"]["level_rewards"][0]["level"], 5)
        self.assertEqual(dashboard["experience"]["level_rewards"][0]["role_id"], "support-role")

    async def test_ticket_dashboard_saves_panel_and_custom_types(self):
        response = await self.login()
        payload = await response.json()
        saved = await self.client.post(
            "/api/servers/server-1/tickets",
            json={
                "enabled": False,
                "staff_roles": [],
                "log_channel_id": "staff-log",
                "panel_channel_id": "general",
                "ticket_types": {
                    "ayuda_tecnica": {
                        "label": "Ayuda técnica",
                        "description": "Consultas técnicas del servidor",
                        "emoji": "🛠️",
                    },
                },
            },
            headers={"X-CSRF-Token": payload["csrf_token"]},
        )
        self.assertEqual(saved.status, 200)
        dashboard = (await saved.json())["dashboard"]
        self.assertEqual(dashboard["tickets"]["panel_channel_id"], "general")
        self.assertEqual(
            dashboard["tickets"]["ticket_types"]["ayuda_tecnica"]["label"],
            "Ayuda técnica",
        )


    async def test_community_dashboard_saves_anonymous_and_confession_settings(self):
        response = await self.login()
        payload = await response.json()
        saved = await self.client.post(
            "/api/servers/server-1/community",
            json={
                "anonymous": {"enabled": True, "channel_id": "general", "cooldown_seconds": 45},
                "confessions": {"enabled": False, "channel_id": "staff-log", "cooldown_seconds": 180},
                "suggestion_channel_id": "general",
                "introduction_channel_id": "staff-log",
            },
            headers={"X-CSRF-Token": payload["csrf_token"]},
        )
        self.assertEqual(saved.status, 200)
        dashboard = (await saved.json())["dashboard"]
        self.assertTrue(dashboard["community"]["anonymous"]["enabled"])
        self.assertEqual(dashboard["community"]["anonymous"]["cooldown_seconds"], 45)
        self.assertFalse(dashboard["community"]["confessions"]["enabled"])
        self.assertEqual(dashboard["community"]["confessions"]["channel_id"], "staff-log")

    async def test_dashboard_snapshot_includes_all_server_management_sections(self):
        response = await self.login()
        payload = await response.json()
        dashboard = await self.client.get(
            "/api/servers/server-1/dashboard",
            headers={"X-CSRF-Token": payload["csrf_token"]},
        )
        self.assertEqual(dashboard.status, 200)
        data = await dashboard.json()
        self.assertIn("server", data)
        for section in (
            "community", "security", "experience", "tickets", "economy",
            "autoreact", "automessages", "birthday", "role_schedules",
            "templates", "invites", "voice_rooms", "bridge",
            "giveaways", "emojis", "role_setup",
        ):
            self.assertIn(section, data)
        self.assertIn("verification_list", data["community"])
        self.assertIn("counters", data["role_setup"])


    async def test_dashboard_can_publish_and_disable_reaction_role_panel(self):
        response = await self.login()
        payload = await response.json()
        self.bot.messages = SimpleNamespace(
            send=AsyncMock(return_value={"id": "reaction-message-1"}),
            react=AsyncMock(),
            edit=AsyncMock(),
        )
        created = await self.client.post(
            "/api/servers/server-1/role_setup",
            json={
                "action": "reaction_panel_create",
                "channel_id": "general",
                "title": "Roles de la comunidad",
                "roles": [{"role_id": "support-role", "emoji": "🎮"}],
            },
            headers={"X-CSRF-Token": payload["csrf_token"]},
        )
        self.assertEqual(created.status, 200)
        data = await created.json()
        self.assertEqual(data["result"]["seeded_reactions"], 1)
        self.assertEqual(data["dashboard"]["role_setup"]["reaction_panels"][0]["message_id"], "reaction-message-1")
        self.bot.messages.send.assert_awaited_once()
        self.bot.messages.react.assert_awaited_once_with("general", "reaction-message-1", "🎮")

        disabled = await self.client.post(
            "/api/servers/server-1/role_setup",
            json={"action": "reaction_panel_delete", "message_id": "reaction-message-1"},
            headers={"X-CSRF-Token": payload["csrf_token"]},
        )
        self.assertEqual(disabled.status, 200)
        self.assertEqual((await disabled.json())["dashboard"]["role_setup"]["reaction_panels"], [])
        self.bot.messages.edit.assert_awaited_once()

    async def test_logout_revokes_refresh_token_and_removes_session(self):
        response = await self.login()
        payload = await response.json()
        logout = await self.client.post(
            "/api/logout",
            headers={"X-CSRF-Token": payload["csrf_token"]},
        )
        self.assertEqual(logout.status, 200)
        self.assertEqual(self.oauth.revoked, ["refresh-token"])
        expired = await self.client.get("/api/me")
        self.assertEqual(expired.status, 401)


if __name__ == "__main__":
    unittest.main()
