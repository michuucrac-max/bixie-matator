import asyncio
from contextlib import asynccontextmanager
import os
import tempfile
import unittest
from unittest.mock import patch

from matador import Bot

import bixie_matator.commands.community as community
from bixie_matator.commands.community import _change_server, _parse_aware_datetime, _read_state, register_community_commands


class FakeCache:
    def __init__(self):
        self.me = {"id": "bot-1"}
        self.servers = {
            "server-1": {
                "id": "server-1",
                "name": "Bixie's Community",
                "roles": [
                    {"id": "server-1", "name": "@everyone", "permissions": "0"},
                    {"id": "verified", "name": "Verified", "permissions": "0"},
                    {"id": "admin-role", "name": "Admin Role", "permissions": "1"},
                    {"id": "moderator-role", "name": "Moderator", "permissions": "4"},
                ],
                "channels": [
                    {"id": "welcome", "name": "welcome", "kind": "text"},
                    {"id": "farewell", "name": "farewell", "kind": "text"},
                    {"id": "rules", "name": "rules", "kind": "text"},
                    {"id": "suggestions", "name": "suggestions", "kind": "text"},
                    {"id": "introductions", "name": "introductions", "kind": "text"},
                    {"id": "announcements", "name": "announcements", "kind": "text"},
                ],
                "members": [],
            }
        }

    def server(self, server_id):
        return self.servers.get(server_id)

    def member(self, server_id, user_id):
        server = self.server(server_id)
        if not server:
            return None
        return next(
            (item for item in server.get("members", [])
             if str(item.get("id") or item.get("user_id")) == str(user_id)),
            None,
        )


class FakeMessages:
    def __init__(self):
        self.sent = []
        self.edited = []
        self.next_id = 0

    async def send(self, channel_id, content=None, **fields):
        self.next_id += 1
        message = {
            "id": f"message-{self.next_id}",
            "channel_id": channel_id,
            "content": content,
            **fields,
        }
        self.sent.append(message)
        return message

    async def edit(self, channel_id, message_id, content=None, **fields):
        self.edited.append({
            "channel_id": channel_id,
            "message_id": message_id,
            "content": content,
            **fields,
        })
        return self.edited[-1]

    async def list(self, channel_id, *, before=None, after=None, around=None):
        messages = [
            item for item in self.sent
            if item["channel_id"] == channel_id
        ]
        if around:
            messages = [item for item in messages if item["id"] == around]
        return messages

    async def delete(self, channel_id, message_id):
        self.sent = [
            item for item in self.sent
            if not (item["channel_id"] == channel_id and item["id"] == message_id)
        ]

    async def react(self, channel_id, message_id, emoji):
        self.reacted = getattr(self, "reacted", [])
        self.reacted.append((channel_id, message_id, emoji))

    async def unreact(self, channel_id, message_id, emoji):
        self.unreacted = getattr(self, "unreacted", [])
        self.unreacted.append((channel_id, message_id, emoji))


class FakeChannels:
    def __init__(self, cache):
        self.cache = cache
        self.edited = []

    async def edit(self, channel_id, *, name):
        self.edited.append((channel_id, name))
        for server in self.cache.servers.values():
            for channel in server.get("channels", []):
                if str(channel.get("id")) == str(channel_id):
                    channel["name"] = name
                    return channel
        raise RuntimeError("Channel not found")


class FakeMembers:
    def __init__(self):
        self.added = []

    async def add_role(self, server_id, user_id, role_id):
        self.added.append((server_id, user_id, role_id))


class FakeDms:
    def __init__(self):
        self.opened = []

    async def open(self, *, users):
        self.opened.append(list(users))
        return {"id": "dm-" + str(users[0])}


class FakeEvents:
    def __init__(self):
        self.created = []

    async def create(self, server_id, **fields):
        self.created.append((server_id, fields))


class FakeInteraction:
    def __init__(
        self,
        *,
        bot=None,
        options=None,
        argument="",
        values=None,
        user_id="member-1",
        user_name="Community Member",
        channel_id="welcome",
        server_id="server-1",
        permissions="2",
        message=None,
    ):
        self.bot = bot
        self.options = options or {}
        self.argument = argument
        self.values = values or []
        self.user = {"id": user_id, "name": user_name}
        self.channel_id = channel_id
        self.server_id = server_id
        self.data = {"server_id": server_id, "permissions": permissions}
        self.message = message or {}
        self.replies = []
        self.waits = []
        self.edits = []
        self.updates = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def wait(self, **fields):
        self.waits.append(fields)

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))

    async def update(self, content=None, **fields):
        self.updates.append((content, fields))


class FakeChatSession:
    def __init__(self, channel_id, user_id, answers):
        self.channel_id = channel_id
        self.user_id = user_id
        self.answers = list(answers)
        self.prompts = []

    async def ask(self, prompt, **kwargs):
        self.prompts.append(prompt)
        if not self.answers:
            raise AssertionError("No fake chat answer was configured for this test.")
        return self.answers.pop(0)

    async def say(self, content):
        self.prompts.append(str(content))


class CommunityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env_patch = patch.dict(os.environ, {"MATATOR_HOME": self.temp.name})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.addCleanup(self.temp.cleanup)

        community._DRAFTS.clear()
        community._SETUP_SESSIONS.clear()
        community._ACTIVE_CAPTCHAS.clear()
        community._ACTIVE_CAPTCHA_KEYS.clear()
        community._VERIFY_COOLDOWNS.clear()
        community._ANONYMOUS_COOLDOWNS.clear()

        self.bot = Bot("test-token", app="test-app", test_server="test-server")
        self.bot.cache = FakeCache()
        self.bot.messages = FakeMessages()
        self.bot.members = FakeMembers()
        self.bot.dms = FakeDms()
        self.bot.events = FakeEvents()
        self.bot.channels = FakeChannels(self.bot.cache)
        register_community_commands(self.bot)

    def interaction(self, **kwargs):
        return FakeInteraction(bot=self.bot, **kwargs)

    def test_registration_uses_shared_community_panels_and_discord_test_alias(self):
        names = [item["name"] for item in self.bot._definitions]
        self.assertEqual(names, ["community-setup", "verification", "community-test", "community", "anonymous", "confess", "suggest", "introduce"])
        self.assertNotIn("verification-setup", names)
        self.assertNotIn("welcome-setup", names)
        self.assertNotIn("community-status", names)
        self.assertIn("MEMBER_JOIN", self.bot._events)
        self.assertIn("MEMBER_LEAVE", self.bot._events)
        self.assertIn("MESSAGE_CREATE", self.bot._events)

    def test_verification_status_lists_active_panels_with_ids(self):
        _change_server("server-1", lambda config: config.update({"verification_panels": [{
            "id": "panel-1", "name": "Entry", "channel_id": "rules", "message_id": "message-1",
            "role_id": "verified", "role_name": "Verified", "method": "buttons", "expires_seconds": 300, "max_attempts": 5, "enabled": True,
        }]}))
        interaction = self.interaction()
        asyncio.run(self.bot._handlers[("command", "verification")](interaction, action="status"))
        self.assertTrue(interaction.replies[0][1]["private"])
        self.assertIn("panel-1", interaction.replies[0][0])
        self.assertIn("Entry", interaction.replies[0][0])

    def test_verification_setup_opens_existing_captcha_configuration_panel(self):
        interaction = self.interaction()
        asyncio.run(self.bot._handlers[("command", "verification")](interaction, action="setup"))
        self.assertTrue(interaction.replies[0][1]["private"])
        self.assertIn("Verificación CAPTCHA", interaction.replies[0][1]["cards"][0]["title"])
        menu_ids = [item["id"].split(":")[0] for item in interaction.replies[0][1]["menus"]]
        self.assertIn("bixie_community_navigation", menu_ids)

    def test_verification_disable_only_removes_the_selected_panel(self):
        _change_server("server-1", lambda config: config.update({"verification_panels": [
            {"id": "panel-1", "name": "Entry", "channel_id": "rules", "message_id": "m1", "enabled": True},
            {"id": "panel-2", "name": "Special", "channel_id": "rules", "message_id": "m2", "enabled": True},
        ]}))
        interaction = self.interaction()
        asyncio.run(self.bot._handlers[("command", "verification")](interaction, action="disable", panel_id="panel-1"))
        panels = _read_state()["servers"]["server-1"]["verification_panels"]
        self.assertEqual([item["id"] for item in panels], ["panel-2"])

    def test_anonymous_sections_are_present_in_community_setup(self):
        choices = {item["value"] for item in community._dashboard_choices()}
        self.assertIn("anonymous", choices)
        self.assertIn("confessions", choices)
        for section in ("anonymous", "confessions"):
            token, _ = self.begin_section(section)
            self.assertEqual(community._SETUP_SESSIONS[token]["section"], section)

    def test_anonymous_message_is_published_without_storing_sender_identity(self):
        self.bot.cache.servers["server-1"]["channels"].append(
            {"id": "anonymous", "name": "anonymous", "kind": "text"}
        )
        _change_server("server-1", lambda config: config.update({
            "anonymous": {"enabled": True, "channel_id": "anonymous", "cooldown_seconds": 30}
        }))
        interaction = self.interaction(user_id="member-1")
        asyncio.run(self.bot._handlers[("command", "anonymous")](interaction, message="Hola @everyone <@12345>"))
        self.assertTrue(self.bot.messages.sent, (interaction.replies, interaction.edits))
        public_message = self.bot.messages.sent[-1]
        self.assertEqual(public_message["channel_id"], "anonymous")
        self.assertNotIn("member-1", str(public_message))
        self.assertNotIn("<@12345>", public_message["cards"][0]["text"])
        self.assertNotIn("@everyone", public_message["cards"][0]["text"])
        saved = _read_state()["servers"]["server-1"]["anonymous"]
        self.assertNotIn("member_id", saved)
        self.assertNotIn("author_id", saved)
        self.assertNotIn("message", saved)

    def test_anonymous_message_obeys_cooldown_and_disabled_configuration(self):
        disabled = self.interaction(user_id="member-1")
        asyncio.run(self.bot._handlers[("command", "anonymous")](disabled, message="Hola"))
        self.assertIn("desactivadas", disabled.replies[-1][0])
        self.bot.cache.servers["server-1"]["channels"].append(
            {"id": "anonymous", "name": "anonymous", "kind": "text"}
        )
        _change_server("server-1", lambda config: config.update({
            "anonymous": {"enabled": True, "channel_id": "anonymous", "cooldown_seconds": 30}
        }))
        first = self.interaction(user_id="member-1")
        asyncio.run(self.bot._handlers[("command", "anonymous")](first, message="Primer mensaje"))
        second = self.interaction(user_id="member-1")
        asyncio.run(self.bot._handlers[("command", "anonymous")](second, message="Segundo mensaje"))
        self.assertIn("Espera", second.replies[-1][0])
        self.assertEqual(len([item for item in self.bot.messages.sent if item["channel_id"] == "anonymous"]), 1, (first.replies, first.edits, second.replies, second.edits))

    def test_confession_uses_its_own_configuration_and_cooldown(self):
        self.bot.cache.servers["server-1"]["channels"].append(
            {"id": "confessions", "name": "confessions", "kind": "text"}
        )
        _change_server("server-1", lambda config: config.update({
            "confessions": {"enabled": True, "channel_id": "confessions", "cooldown_seconds": 120}
        }))
        interaction = self.interaction(user_id="member-1")
        asyncio.run(self.bot._handlers[("command", "confess")](interaction, message="Quiero contar algo"))
        self.assertTrue(self.bot.messages.sent, (interaction.replies, interaction.edits))
        self.assertEqual(self.bot.messages.sent[-1]["channel_id"], "confessions")
        self.assertEqual(self.bot.messages.sent[-1]["cards"][0]["title"], "Confesión anónima")

    def test_community_setup_requires_admin_or_manage_server(self):
        handler = self.bot._handlers[("command", "community-setup")]
        denied = self.interaction(permissions="4")
        asyncio.run(handler(denied))
        self.assertIn("Gestionar servidor", denied.replies[0][0])
        self.assertEqual(_read_state()["servers"], {})

    def begin_section(self, section):
        start = self.interaction()
        asyncio.run(self.bot._handlers[("command", "community-setup")](start))
        self.assertTrue(start.replies[0][1]["private"])
        menu_id = start.replies[0][1]["menus"][0]["id"]
        session_token = menu_id.partition(":")[2]
        choose = self.interaction(argument=session_token, values=[section])
        asyncio.run(self.bot._handlers[("menu", "bixie_community_section")](choose))
        return session_token, choose

    def chat_input(self, answers):
        configured_answers = list(answers)

        @asynccontextmanager
        async def fake_chat_input_session(interaction, bot, intro, *, timeout=180, channel_id=None, announce=True):
            target_channel = str(channel_id or interaction.channel_id)
            session = FakeChatSession(target_channel, interaction.user["id"], configured_answers)
            if announce:
                await interaction.reply(intro)
            else:
                await bot.messages.send(target_channel, intro)
            yield session

        return patch.object(community, "chat_input_session", fake_chat_input_session)

    def configure_channel_section(self, section, channel_id, message=None):
        session_token, _ = self.begin_section(section)
        configure = self.interaction(argument=session_token, values=["configure"])
        asyncio.run(self.bot._handlers[("menu", "bixie_community_navigation")](configure))
        draft_token = configure.updates[-1][1]["menus"][0]["id"].partition(":")[2]
        pick_channel = self.interaction(argument=draft_token, values=[channel_id])
        if message is not None:
            with self.chat_input([message]):
                asyncio.run(self.bot._handlers[("menu", "bixie_community_channel")](pick_channel))
            return pick_channel
        asyncio.run(self.bot._handlers[("menu", "bixie_community_channel")](pick_channel))
        return pick_channel

    def configure_verification_panel(self, *, method="code", name="Main gate", attempts="3"):
        session_token, _ = self.begin_section("verification")
        create = self.interaction(argument=session_token, values=["verification_new"])
        asyncio.run(self.bot._handlers[("menu", "bixie_community_navigation")](create))
        draft_token = create.updates[-1][1]["menus"][0]["id"].partition(":")[2]

        channel_pick = self.interaction(argument=draft_token, values=["rules"])
        asyncio.run(self.bot._handlers[("menu", "bixie_community_channel")](channel_pick))
        role_token = channel_pick.updates[-1][1]["menus"][0]["id"].partition(":")[2]

        role_pick = self.interaction(argument=role_token, values=["verified"])
        asyncio.run(self.bot._handlers[("menu", "bixie_community_role")](role_pick))
        method_token = role_pick.updates[-1][1]["menus"][0]["id"].partition(":")[2]

        method_pick = self.interaction(argument=method_token, values=[method])
        answers = [
            name,
            f"{name} rules",
            "Be kind. Respect other members and keep private information private.",
            "300",
            attempts,
        ]
        with self.chat_input(answers):
            asyncio.run(self.bot._handlers[("menu", "bixie_community_method")](method_pick))
        published = next(
            item for item in reversed(self.bot.messages.sent)
            if item.get("channel_id") == "rules" and item.get("cards")
        )
        self.assertTrue(published.get("menus"))
        return published

    def start_captcha(self, panel, user_id="new-member"):
        verify = self.interaction(
            channel_id="rules",
            user_id=user_id,
            message={"id": panel["id"]},
            values=["start"],
        )
        asyncio.run(self.bot._handlers[("menu", "bixie_community_verify")](verify))
        return verify

    def test_welcome_and_farewell_are_configured_from_the_single_dashboard(self):
        self.configure_channel_section("welcome", "welcome", "Welcome {user} to {server}!")
        self.configure_channel_section("farewell", "farewell", "{user_id} left {server}.")
        saved = _read_state()["servers"]["server-1"]
        self.assertEqual(saved["welcome"]["channel_id"], "welcome")
        self.assertEqual(saved["welcome"]["message"], "Welcome {user} to {server}!")
        self.assertEqual(saved["farewell"]["channel_id"], "farewell")
        self.assertEqual(saved["farewell"]["message"], "{user_id} left {server}.")

        before = len(self.bot.messages.sent)
        join = self.bot._events["MEMBER_JOIN"][0]
        asyncio.run(join({
            "server_id": "server-1",
            "member": {"user": {"id": "new-member", "name": "New Member"}},
        }))
        leave = self.bot._events["MEMBER_LEAVE"][0]
        asyncio.run(leave({"server_id": "server-1", "user_id": "former-member"}))

        published = self.bot.messages.sent[before:]
        self.assertEqual(published[0]["content"], "Welcome New Member to Bixie's Community!")
        self.assertEqual(published[1]["content"], "former-member left Bixie's Community.")

    def test_captcha_code_is_sent_by_dm_and_only_success_assigns_the_role(self):
        panel = self.configure_verification_panel(method="code")
        verify = self.start_captcha(panel)
        self.assertTrue(verify.waits)
        self.assertEqual(self.bot.dms.opened, [["new-member"]])
        challenge = next(iter(community._ACTIVE_CAPTCHAS.values()))
        self.assertEqual(challenge["method"], "code")
        self.assertEqual(self.bot.messages.sent[-1]["channel_id"], challenge["dm_channel_id"])
        self.assertIn(challenge["answer"], self.bot.messages.sent[-1]["content"])
        self.assertEqual(self.bot.members.added, [])

        receive = self.bot._events["MESSAGE_CREATE"][0]
        asyncio.run(receive({
            "author": {"id": "new-member"},
            "channel_id": challenge["dm_channel_id"],
            "content": "incorrect",
        }))
        self.assertEqual(challenge["attempts_left"], 2)
        self.assertEqual(self.bot.members.added, [])

        asyncio.run(receive({
            "author": {"id": "new-member"},
            "channel_id": challenge["dm_channel_id"],
            "content": challenge["answer"],
        }))
        self.assertEqual(self.bot.members.added, [("server-1", "new-member", "verified")])
        self.assertFalse(community._ACTIVE_CAPTCHAS)

    def test_a_member_cannot_open_overlapping_dm_captchas_from_multiple_panels(self):
        first_panel = self.configure_verification_panel(method="code", name="Code gate")
        self.start_captcha(first_panel, user_id="same-member")
        second_panel = self.configure_verification_panel(method="math", name="Math gate")
        second = self.start_captcha(second_panel, user_id="same-member")

        self.assertEqual(self.bot.dms.opened, [["same-member"]])
        self.assertIn("CAPTCHA privado abierto", second.replies[-1][0])
        self.assertEqual(len(community._ACTIVE_CAPTCHAS), 1)

    def test_math_captcha_uses_a_private_dm_challenge(self):
        panel = self.configure_verification_panel(method="math", name="Math gate")
        self.start_captcha(panel, user_id="math-member")
        challenge = next(iter(community._ACTIVE_CAPTCHAS.values()))
        self.assertEqual(challenge["method"], "math")
        self.assertIn(" + ", self.bot.messages.sent[-1]["content"])
        asyncio.run(self.bot._events["MESSAGE_CREATE"][0]({
            "author": {"id": "math-member"},
            "channel_id": challenge["dm_channel_id"],
            "content": challenge["answer"],
        }))
        self.assertEqual(self.bot.members.added, [("server-1", "math-member", "verified")])

    def test_word_captcha_reconstructs_the_hidden_sequence_before_role_assignment(self):
        panel = self.configure_verification_panel(method="buttons", name="Word gate")
        with patch.object(community, "_BUTTON_WORD_DISPLAY_SECONDS", 0):
            self.start_captcha(panel, user_id="word-member")
        nonce, challenge = next(iter(community._ACTIVE_CAPTCHAS.items()))
        challenge["ready_at"] = 0
        self.assertGreaterEqual(len(challenge["choices"]), 10)
        self.assertEqual(self.bot.members.added, [])

        for letter in challenge["sequence"]:
            choice_index = challenge["choices"].index(letter)
            press = self.interaction(
                argument=nonce,
                values=[str(choice_index)],
                user_id="word-member",
                channel_id="rules",
            )
            asyncio.run(self.bot._handlers[("menu", "bixie_community_captcha_choice")](press))
        self.assertEqual(self.bot.members.added, [("server-1", "word-member", "verified")])
        self.assertFalse(community._ACTIVE_CAPTCHAS)

    def test_wrong_word_captcha_exhausts_attempts_without_assigning_a_role(self):
        panel = self.configure_verification_panel(method="buttons", name="Single attempt", attempts="1")
        with patch.object(community, "_BUTTON_WORD_DISPLAY_SECONDS", 0):
            self.start_captcha(panel, user_id="blocked-member")
        nonce, challenge = next(iter(community._ACTIVE_CAPTCHAS.items()))
        challenge["ready_at"] = 0
        wrong_index = next(i for i, letter in enumerate(challenge["choices"]) if letter != challenge["sequence"][0])
        press = self.interaction(
            argument=nonce,
            values=[str(wrong_index)],
            user_id="blocked-member",
            channel_id="rules",
        )
        asyncio.run(self.bot._handlers[("menu", "bixie_community_captcha_choice")](press))
        self.assertFalse(community._ACTIVE_CAPTCHAS)
        self.assertEqual(self.bot.members.added, [])
        self.assertTrue(community._VERIFY_COOLDOWNS)

    def test_disabled_panel_cannot_grant_a_role_from_an_existing_challenge(self):
        panel = self.configure_verification_panel(method="code")
        self.start_captcha(panel, user_id="pending-member")
        challenge = next(iter(community._ACTIVE_CAPTCHAS.values()))
        _change_server("server-1", lambda config: config.update({"verification_panels": []}))
        asyncio.run(self.bot._events["MESSAGE_CREATE"][0]({
            "author": {"id": "pending-member"},
            "channel_id": challenge["dm_channel_id"],
            "content": challenge["answer"],
        }))
        self.assertEqual(self.bot.members.added, [])
        self.assertIn("desactivó", self.bot.messages.sent[-1]["content"].lower())

    def test_privileged_roles_are_not_available_for_verification(self):
        session_token, _ = self.begin_section("verification")
        create = self.interaction(argument=session_token, values=["verification_new"])
        asyncio.run(self.bot._handlers[("menu", "bixie_community_navigation")](create))
        draft_token = create.updates[-1][1]["menus"][0]["id"].partition(":")[2]
        channel_pick = self.interaction(argument=draft_token, values=["rules"])
        asyncio.run(self.bot._handlers[("menu", "bixie_community_channel")](channel_pick))
        role_token = channel_pick.updates[-1][1]["menus"][0]["id"].partition(":")[2]
        role_pick = self.interaction(argument=role_token, values=["admin-role"])
        asyncio.run(self.bot._handlers[("menu", "bixie_community_role")](role_pick))
        self.assertIn("sin permisos privilegiados", role_pick.replies[-1][0])
        self.assertFalse(self.bot.messages.sent)

    def test_community_test_inspects_live_panels_and_module_registrations_without_writing(self):
        from bixie_matator.commands.embeds import register_embed_commands
        from bixie_matator.commands.role_setup import register_role_setup_commands, _change_state as change_role_state

        register_embed_commands(self.bot)
        register_role_setup_commands(self.bot)

        reaction_message = asyncio.run(self.bot.messages.send("rules", "Role panel"))
        change_role_state(lambda state: state["reaction_panels"].append({
            "server_id": "server-1",
            "channel_id": "rules",
            "message_id": reaction_message["id"],
            "roles": [{"emoji": "🎮", "role_id": "verified", "role_name": "Verified"}],
        }))

        _change_server("server-1", lambda config: config.update({
            "welcome": {"channel_id": "missing", "message": "Hello"},
            "verification_panels": [{
                "id": "invalid",
                "name": "Broken panel",
                "channel_id": "missing",
                "role_id": "admin-role",
                "role_name": "Admin Role",
                "method": "unknown",
                "expires_seconds": 5,
                "max_attempts": 99,
                "message_id": "gone",
            }],
        }))
        before_messages = list(self.bot.messages.sent)
        before_roles = list(self.bot.members.added)
        test = self.interaction()
        asyncio.run(self.bot._handlers[("command", "community-test")](test))
        card = test.edits[-1][1]["cards"][0]
        self.assertEqual(card["title"], "Bixie · Prueba comunitaria")
        self.assertIn("solo lectura", card["text"])
        self.assertIn("Errores:", card["text"])
        diagnostic_text = "\n".join(item["value"] for item in card["fields"])
        self.assertIn("Sistema de roles por reacción", diagnostic_text)
        self.assertIn("Sistema de contadores", diagnostic_text)
        self.assertIn("Creador de tarjetas enriquecidas", diagnostic_text)
        self.assertIn("Mensaje publicado", diagnostic_text)
        self.assertEqual(self.bot.messages.sent, before_messages)
        self.assertEqual(self.bot.members.added, before_roles)

    def test_community_test_welcome_sends_the_configured_message_by_dm_only(self):
        _change_server("server-1", lambda config: config.update({
            "welcome": {
                "channel_id": "welcome",
                "message": "Welcome {user} to {server}! Your ID is {user_id}.",
            },
        }))
        before = list(self.bot.messages.sent)
        test = self.interaction(user_name="Nachi")
        asyncio.run(self.bot._handlers[("command", "community-test")](test, feature="welcome"))

        self.assertEqual(self.bot.dms.opened, [["member-1"]])
        dm_message = self.bot.messages.sent[-1]
        self.assertEqual(dm_message["channel_id"], "dm-member-1")
        self.assertEqual(
            dm_message["content"],
            "Welcome Nachi to Bixie's Community! Your ID is member-1.",
        )
        self.assertEqual(self.bot.messages.sent[:-1], before)
        self.assertIn("No se publicó ningún mensaje de prueba", test.edits[-1][0])

    def test_community_test_farewell_uses_the_same_user_id_placeholder_as_member_leave(self):
        _change_server("server-1", lambda config: config.update({
            "farewell": {
                "channel_id": "farewell",
                "message": "{user} ({user_id}) left {server}.",
            },
        }))
        test = self.interaction(user_name="Nachi")
        asyncio.run(self.bot._handlers[("command", "community-test")](test, feature="farewell"))

        self.assertEqual(self.bot.messages.sent[-1]["channel_id"], "dm-member-1")
        self.assertEqual(
            self.bot.messages.sent[-1]["content"],
            "member-1 (member-1) left Bixie's Community.",
        )

    def test_community_test_verification_code_never_assigns_a_role(self):
        panel = self.configure_verification_panel(method="code")
        test = self.interaction()
        asyncio.run(self.bot._handlers[("command", "community-test")](test, feature="verification"))

        challenge = next(iter(community._ACTIVE_CAPTCHAS.values()))
        self.assertTrue(challenge["test_only"])
        self.assertEqual(challenge["panel"]["id"], community._verification_panels(_read_state()["servers"]["server-1"])[0]["id"])
        self.assertEqual(self.bot.messages.sent[-1]["channel_id"], challenge["dm_channel_id"])
        self.assertIn("no asignará ningún rol", self.bot.messages.sent[-1]["content"])

        asyncio.run(self.bot._events["MESSAGE_CREATE"][0]({
            "author": {"id": "member-1"},
            "channel_id": challenge["dm_channel_id"],
            "content": challenge["answer"],
        }))
        self.assertEqual(self.bot.members.added, [])
        self.assertFalse(community._ACTIVE_CAPTCHAS)
        self.assertIn("no se asignó ni modificó ningún rol", self.bot.messages.sent[-1]["content"].lower())

    def test_community_test_verification_word_sequence_never_assigns_a_role(self):
        self.configure_verification_panel(method="buttons", name="Word gate")
        test = self.interaction()
        with patch.object(community, "_BUTTON_WORD_DISPLAY_SECONDS", 0):
            asyncio.run(self.bot._handlers[("command", "community-test")](test, feature="verification"))
        nonce, challenge = next(iter(community._ACTIVE_CAPTCHAS.items()))
        self.assertTrue(challenge["test_only"])
        challenge["ready_at"] = 0
        for letter in challenge["sequence"]:
            choose = self.interaction(
                argument=nonce,
                values=[str(challenge["choices"].index(letter))],
            )
            asyncio.run(self.bot._handlers[("menu", "bixie_community_captcha_choice")](choose))
        self.assertEqual(self.bot.members.added, [])
        self.assertIn("no se asignó ni modificó ningún rol", choose.updates[-1][0].lower())

    def test_community_test_suggestion_card_is_published_then_removed(self):
        _change_server("server-1", lambda config: config.update({"suggestion_channel_id": "suggestions"}))
        before = list(self.bot.messages.sent)
        test = self.interaction(user_name="Nachi")
        asyncio.run(self.bot._handlers[("command", "community-test")](test, feature="suggestions"))

        self.assertEqual(self.bot.messages.sent, before)
        self.assertIn("la eliminó correctamente", test.edits[-1][0])
        self.assertFalse(_read_state()["servers"]["server-1"].get("suggestions"))

    def test_community_test_reaction_roles_checks_live_reaction_api_without_assigning_roles(self):
        from bixie_matator.commands.role_setup import _change_state as change_role_state, register_role_setup_commands

        register_role_setup_commands(self.bot)
        panel = asyncio.run(self.bot.messages.send("rules", "Role panel"))
        change_role_state(lambda state: state["reaction_panels"].append({
            "server_id": "server-1",
            "channel_id": "rules",
            "message_id": panel["id"],
            "roles": [{"emoji": "🎮", "role_id": "verified", "role_name": "Verified"}],
        }))
        test = self.interaction()
        asyncio.run(self.bot._handlers[("command", "community-test")](test, feature="reaction-roles"))

        self.assertEqual(self.bot.messages.reacted, [("rules", panel["id"], "🎮")])
        self.assertEqual(self.bot.messages.unreacted, [("rules", panel["id"], "🎮")])
        self.assertEqual(self.bot.members.added, [])
        self.assertEqual(self.bot.members.removed if hasattr(self.bot.members, "removed") else [], [])
        self.assertIn("no asigna ni retira roles de miembros", test.edits[-1][0])

    def test_community_test_counters_runs_the_live_counter_refresh(self):
        from bixie_matator.commands.role_setup import (
            _COUNTERS,
            _change_state as change_role_state,
            register_role_setup_commands,
        )

        register_role_setup_commands(self.bot)
        counter_channel = {"id": "counter-channel", "name": "old-counter", "kind": "text"}
        self.bot.cache.servers["server-1"]["channels"].append(counter_channel)
        change_role_state(lambda state: state["counters"].append({
            "server_id": "server-1",
            "channel_id": "counter-channel",
            "kind": "channels",
            "original_name": "old-counter",
        }))
        test = self.interaction()
        asyncio.run(self.bot._handlers[("command", "community-test")](test, feature="counters"))

        symbol, label = _COUNTERS["channels"]
        expected = f"{symbol} {label}: {len(self.bot.cache.servers['server-1']['channels'])}"
        self.assertEqual(counter_channel["name"], "old-counter")
        self.assertEqual(
            self.bot.channels.edited,
            [("counter-channel", expected), ("counter-channel", "old-counter")],
        )
        self.assertIn("nombres de **1** canales", test.edits[-1][0])
        self.assertIn("Nombres originales restaurados: **1**", test.edits[-1][0])

    def test_community_test_embed_sends_a_private_matator_card(self):
        from bixie_matator.commands.embeds import register_embed_commands

        register_embed_commands(self.bot)
        test = self.interaction()
        asyncio.run(self.bot._handlers[("command", "community-test")](test, feature="embed"))

        message = self.bot.messages.sent[-1]
        self.assertEqual(message["channel_id"], "dm-member-1")
        self.assertEqual(message["cards"][0]["title"], "Bixie · Prueba de tarjetas")
        self.assertIn("No se publicó nada", test.edits[-1][0])

    def test_suggestion_and_introduction_use_private_chat_then_dropdown_actions(self):
        _change_server("server-1", lambda config: config.update({
            "suggestion_channel_id": "suggestions",
            "introduction_channel_id": "introductions",
        }))
        start = self.interaction()
        with self.chat_input(["Add a monthly community game night."]):
            asyncio.run(self.bot._handlers[("command", "suggest")](start))
        suggestion = next(
            item for item in reversed(self.bot.messages.sent)
            if item["channel_id"] == "suggestions" and item.get("cards")
        )
        self.assertEqual(suggestion["channel_id"], "suggestions")
        self.assertIn("Emite o retira tu voto", suggestion["menus"][0]["hint"])
        dm_messages = [item for item in self.bot.messages.sent if item["channel_id"] == "dm-member-1"]
        self.assertTrue(any("monthly community game night" not in item.get("content", "") for item in dm_messages))
        self.assertTrue(any("se envió" in item.get("content", "").lower() for item in dm_messages))

        vote = self.interaction(
            channel_id="suggestions",
            values=["up"],
            message={"id": suggestion["id"]},
            user_id="voter-1",
        )
        asyncio.run(self.bot._handlers[("menu", "bixie_suggestion_vote")](vote))
        self.assertTrue(vote.waits[-1].get("update"))
        self.assertEqual(vote.edits[-1][1]["cards"][0]["fields"][1]["value"], "👍 1  ·  👎 0")

        review = self.interaction(
            channel_id="suggestions",
            values=["accepted"],
            message={"id": suggestion["id"]},
        )
        asyncio.run(self.bot._handlers[("menu", "bixie_suggestion_review")](review))
        self.assertTrue(review.waits[-1].get("update"))
        self.assertEqual(review.edits[-1][1]["menus"], [])
        self.assertIn("Aceptada", review.edits[-1][1]["cards"][0]["title"])

        intro_start = self.interaction(user_name="Kai")
        with self.chat_input(["I enjoy community games and drawing."]):
            asyncio.run(self.bot._handlers[("command", "introduce")](intro_start))
        intro_message = next(
            item for item in reversed(self.bot.messages.sent)
            if item["channel_id"] == "introductions" and item.get("cards")
        )
        self.assertEqual(intro_message["cards"][0]["title"], "Conoce a Kai")
        self.assertEqual(intro_message["cards"][0]["text"], "I enjoy community games and drawing.")
        intro_dm = [item for item in self.bot.messages.sent if item["channel_id"] == "dm-member-1"]
        self.assertTrue(any("publicó" in item.get("content", "").lower() for item in intro_dm))

    def test_activities_setup_publishes_a_native_poll_from_chat(self):
        session_token, _ = self.begin_section("activities")
        poll = self.interaction(argument=session_token, values=["activity_poll"])
        asyncio.run(self.bot._handlers[("menu", "bixie_community_navigation")](poll))
        draft_token = poll.updates[-1][1]["menus"][0]["id"].partition(":")[2]
        channel_pick = self.interaction(argument=draft_token, values=["announcements"])
        with self.chat_input(["Which game next?", "Chess | Trivia | Drawing", "48"]):
            asyncio.run(self.bot._handlers[("menu", "bixie_community_channel")](channel_pick))
        self.assertEqual(
            self.bot.messages.sent[-1]["poll"],
            {"question": "Which game next?", "choices": ["Chess", "Trivia", "Drawing"], "hours": 48},
        )

    def test_activities_setup_creates_a_scheduled_server_event_from_chat(self):
        session_token, _ = self.begin_section("activities")
        create = self.interaction(argument=session_token, values=["activity_event"])
        with self.chat_input([
            "Community game night",
            "2030-01-03T18:00:00-05:00",
            "2030-01-03T20:00:00-05:00",
            "General voice room",
        ]):
            asyncio.run(self.bot._handlers[("menu", "bixie_community_navigation")](create))
        self.assertEqual(self.bot.events.created[0][0], "server-1")
        self.assertEqual(self.bot.events.created[0][1]["name"], "Community game night")
        self.assertGreater(
            self.bot.events.created[0][1]["ends"],
            self.bot.events.created[0][1]["starts"],
        )

    def test_activities_setup_publishes_an_announcement_card_from_chat(self):
        session_token, _ = self.begin_section("activities")
        create = self.interaction(argument=session_token, values=["activity_announce"])
        asyncio.run(self.bot._handlers[("menu", "bixie_community_navigation")](create))
        draft_token = create.updates[-1][1]["menus"][0]["id"].partition(":")[2]

        channel_pick = self.interaction(argument=draft_token, values=["announcements"])
        with self.chat_input(["Weekend event", "Join us this Saturday."]):
            asyncio.run(self.bot._handlers[("menu", "bixie_community_channel")](channel_pick))
        message = next(
            item for item in reversed(self.bot.messages.sent)
            if item["channel_id"] == "announcements" and item.get("cards")
        )
        self.assertEqual(message["cards"][0]["title"], "Weekend event")
        self.assertEqual(message["cards"][0]["text"], "Join us this Saturday.")

    def test_aware_datetime_parser(self):
        self.assertEqual(
            _parse_aware_datetime("2030-01-03T18:00:00Z"),
            _parse_aware_datetime("2030-01-03T13:00:00-05:00"),
        )
        with self.assertRaisesRegex(ValueError, "diferencia respecto a UTC"):
            _parse_aware_datetime("2030-01-03T18:00:00")


if __name__ == "__main__":
    unittest.main()
