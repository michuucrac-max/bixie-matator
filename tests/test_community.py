import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from matador import Bot

from bixie_matator.commands.community import (
    _parse_aware_datetime,
    _read_state,
    register_community_commands,
)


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


class FakeMembers:
    def __init__(self):
        self.added = []

    async def add_role(self, server_id, user_id, role_id):
        self.added.append((server_id, user_id, role_id))


class FakeEvents:
    def __init__(self):
        self.created = []

    async def create(self, server_id, **fields):
        self.created.append((server_id, fields))


class FakeInteraction:
    def __init__(
        self,
        *,
        options=None,
        argument="",
        user_id="member-1",
        user_name="Community Member",
        channel_id="welcome",
        server_id="server-1",
        permissions="2",
        message=None,
    ):
        self.options = options or {}
        self.argument = argument
        self.user = {"id": user_id, "name": user_name}
        self.channel_id = channel_id
        self.server_id = server_id
        self.data = {"server_id": server_id, "permissions": permissions}
        self.message = message or {}
        self.replies = []
        self.forms = []
        self.waits = []
        self.edits = []
        self.updates = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def show_form(self, form_id, title, fields):
        self.forms.append({"id": form_id, "title": title, "fields": fields})

    async def wait(self, **fields):
        self.waits.append(fields)

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))

    async def update(self, content=None, **fields):
        self.updates.append((content, fields))


class CommunityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env_patch = patch.dict(os.environ, {"MATATOR_HOME": self.temp.name})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.addCleanup(self.temp.cleanup)

        self.bot = Bot("test-token", app="test-app", test_server="test-server")
        self.bot.cache = FakeCache()
        self.bot.messages = FakeMessages()
        self.bot.members = FakeMembers()
        self.bot.events = FakeEvents()
        register_community_commands(self.bot)

    def test_registers_the_community_commands_and_gateway_events(self):
        names = [item["name"] for item in self.bot._definitions]
        self.assertEqual(
            names,
            [
                "welcome-setup", "welcome-disable",
                "farewell-setup", "farewell-disable",
                "verification-setup", "verification-disable",
                "suggestion-setup", "suggestion-disable", "suggest",
                "suggestion-review", "introduction-setup", "introduction-disable",
                "introduce", "community-poll", "community-event",
                "community-announce", "community-status",
            ],
        )
        self.assertIn("MEMBER_JOIN", self.bot._events)
        self.assertIn("MEMBER_LEAVE", self.bot._events)

    def test_community_configuration_requires_admin_or_manage_server(self):
        handler = self.bot._handlers[("command", "welcome-setup")]
        denied = FakeInteraction(permissions="4")
        asyncio.run(handler(denied, channel={"id": "welcome"}, message="Hello {user}"))
        self.assertIn("Manage server", denied.replies[0][0])
        self.assertEqual(_read_state()["servers"], {})

    def test_welcome_and_farewell_messages_use_server_scoped_templates(self):
        welcome = self.bot._handlers[("command", "welcome-setup")]
        farewell = self.bot._handlers[("command", "farewell-setup")]

        setup_welcome = FakeInteraction()
        asyncio.run(welcome(setup_welcome, channel={"id": "welcome"}, message="Welcome {user} to {server}!"))
        self.assertIn("enabled", setup_welcome.replies[0][0])

        setup_farewell = FakeInteraction()
        asyncio.run(farewell(setup_farewell, channel={"id": "farewell"}, message="{user_id} left {server}."))
        self.assertIn("enabled", setup_farewell.replies[0][0])

        join = self.bot._events["MEMBER_JOIN"][0]
        asyncio.run(join({
            "server_id": "server-1",
            "member": {"user": {"id": "new-member", "name": "New Member"}},
        }))
        leave = self.bot._events["MEMBER_LEAVE"][0]
        asyncio.run(leave({"server_id": "server-1", "user_id": "former-member"}))

        self.assertEqual(self.bot.messages.sent[0]["channel_id"], "welcome")
        self.assertEqual(
            self.bot.messages.sent[0]["content"],
            "Welcome New Member to Bixie's Community!",
        )
        self.assertEqual(self.bot.messages.sent[1]["channel_id"], "farewell")
        self.assertEqual(
            self.bot.messages.sent[1]["content"],
            "former-member left Bixie's Community.",
        )

    def test_verification_panel_assigns_only_the_selected_safe_role(self):
        handler = self.bot._handlers[("command", "verification-setup")]
        setup = FakeInteraction(channel_id="rules")
        asyncio.run(handler(
            setup,
            channel={"id": "rules"},
            role={"id": "verified"},
            title="Community rules",
        ))
        self.assertEqual(setup.forms[0]["fields"][0]["id"], "rules")
        token = setup.forms[0]["id"].partition(":")[2]
        publish = FakeInteraction(
            channel_id="rules",
            argument=token,
            options={"rules": "Be kind. Keep private information private."},
        )
        asyncio.run(self.bot._handlers[("form", "bixie_verification_rules")](publish))
        self.assertIn("published", publish.edits[-1][0].lower())
        panel = self.bot.messages.sent[-1]
        self.assertEqual(panel["channel_id"], "rules")
        self.assertEqual(panel["buttons"][0]["id"], "bixie_community_verify")

        verify = FakeInteraction(
            channel_id="rules",
            user_id="new-member",
            message={"id": panel["id"]},
        )
        asyncio.run(self.bot._handlers[("button", "bixie_community_verify")](verify))
        self.assertEqual(self.bot.members.added, [("server-1", "new-member", "verified")])
        self.assertIn("verified", verify.edits[-1][0].lower())

    def test_verification_setup_rejects_privileged_roles(self):
        handler = self.bot._handlers[("command", "verification-setup")]
        setup = FakeInteraction(channel_id="rules")
        asyncio.run(handler(
            setup,
            channel={"id": "rules"},
            role={"id": "admin-role"},
            title="Rules",
            rules="Read these rules.",
        ))
        self.assertIn("non-privileged role", setup.replies[0][0])
        self.assertEqual(self.bot.messages.sent, [])

    def test_suggestion_submission_vote_and_review(self):
        configure = self.bot._handlers[("command", "suggestion-setup")]
        setup = FakeInteraction()
        asyncio.run(configure(setup, channel={"id": "suggestions"}))
        self.assertIn("configured", setup.replies[0][0])

        start = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "suggest")](start))
        form_id = start.forms[0]["id"]
        token = form_id.partition(":")[2]
        submit = FakeInteraction(
            channel_id="welcome",
            argument=token,
            options={"suggestion": "Add a monthly community game night."},
        )
        asyncio.run(self.bot._handlers[("form", "bixie_suggestion_submit")](submit))
        suggestion = self.bot.messages.sent[-1]
        self.assertEqual(suggestion["channel_id"], "suggestions")
        self.assertIn("monthly community game night", suggestion["cards"][0]["text"])
        saved = _read_state()["servers"]["server-1"]["suggestions"]
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["message_id"], suggestion["id"])
        self.assertEqual(saved[0]["channel_id"], "suggestions")

        vote = FakeInteraction(
            channel_id="suggestions",
            argument="up",
            message={"id": suggestion["id"]},
            user_id="voter-1",
        )
        asyncio.run(self.bot._handlers[("button", "bixie_suggestion_vote")](vote))
        self.assertEqual(len(vote.updates), 1, f"Replies: {vote.replies}; message: {vote.message}; server: {vote.server_id}")
        self.assertEqual(vote.updates[0][1]["buttons"][0]["label"], "👍 1")

        review = FakeInteraction(channel_id="welcome")
        asyncio.run(self.bot._handlers[("command", "suggestion-review")](
            review,
            channel={"id": "suggestions"},
            message_id=suggestion["id"],
            status="accepted",
        ))
        self.assertIn("accepted", review.edits[-1][0].lower())
        self.assertEqual(self.bot.messages.edited[-1]["buttons"], [])

    def test_introductions_use_a_private_form_then_publish_a_card(self):
        setup = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "introduction-setup")](
            setup, channel={"id": "introductions"}
        ))
        start = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "introduce")](start))
        token = start.forms[0]["id"].partition(":")[2]
        submit = FakeInteraction(
            argument=token,
            channel_id="welcome",
            options={"introduction": "I enjoy community games and drawing."},
            user_name="Kai",
        )
        asyncio.run(self.bot._handlers[("form", "bixie_introduction_submit")](submit))
        card = self.bot.messages.sent[-1]
        self.assertEqual(card["channel_id"], "introductions")
        self.assertEqual(card["cards"][0]["title"], "Meet Kai")

    def test_poll_uses_the_native_matator_poll_payload(self):
        interaction = FakeInteraction(channel_id="announcements")
        asyncio.run(self.bot._handlers[("command", "community-poll")](
            interaction,
            question="Which game next?",
            choices="Chess | Trivia | Drawing",
            hours=48,
        ))
        self.assertEqual(
            self.bot.messages.sent[-1]["poll"],
            {
                "question": "Which game next?",
                "choices": ["Chess", "Trivia", "Drawing"],
                "hours": 48,
            },
        )
        self.assertIn("published", interaction.edits[-1][0].lower())

    def test_event_requires_timezone_and_uses_native_event_endpoint(self):
        handler = self.bot._handlers[("command", "community-event")]
        invalid = FakeInteraction()
        asyncio.run(handler(
            invalid,
            name="Game night",
            starts="2027-01-03T18:00:00",
            ends="2027-01-03T20:00:00",
            place="General",
        ))
        self.assertIn("UTC offset", invalid.replies[0][0])
        self.assertEqual(self.bot.events.created, [])

        valid = FakeInteraction()
        asyncio.run(handler(
            valid,
            name="Game night",
            starts="2030-01-03T18:00:00-05:00",
            ends="2030-01-03T20:00:00-05:00",
            place="General voice room",
        ))
        self.assertEqual(self.bot.events.created[0][0], "server-1")
        self.assertEqual(self.bot.events.created[0][1]["name"], "Game night")
        self.assertGreater(
            self.bot.events.created[0][1]["ends"],
            self.bot.events.created[0][1]["starts"],
        )

    def test_announcement_publishes_a_matator_card(self):
        interaction = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "community-announce")](
            interaction,
            channel={"id": "announcements"},
            title="Weekend event",
            message="Join us this Saturday.",
        ))
        card = self.bot.messages.sent[-1]
        self.assertEqual(card["channel_id"], "announcements")
        self.assertEqual(card["cards"][0]["title"], "Weekend event")

    def test_aware_datetime_parser(self):
        self.assertEqual(
            _parse_aware_datetime("2030-01-03T18:00:00Z"),
            _parse_aware_datetime("2030-01-03T13:00:00-05:00"),
        )
        with self.assertRaisesRegex(ValueError, "UTC offset"):
            _parse_aware_datetime("2030-01-03T18:00:00")


if __name__ == "__main__":
    unittest.main()
