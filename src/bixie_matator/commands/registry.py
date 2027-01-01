"""Central registration point for Matator command modules."""

from __future__ import annotations

from matador import Bot

from .core import register_core_commands
from .dashboard import register_dashboard_commands
from .security import register_security_commands
from .auto_react import register_auto_react_commands
from .community import register_community_commands
from .birthday import register_birthday_commands
from .embeds import register_embed_commands
from .imports import register_import_commands
from .bridge import register_bridge_commands
from .roles import register_role_commands
from .role_setup import register_role_setup_commands
from .channel_permissions import register_channel_permission_commands
from .role_schedule import register_role_schedule_commands
from .templates import register_template_commands
from .utility import register_utility_commands
from .uploads import register_upload_commands
from .emoji import register_emoji_commands
from .invites import register_invite_commands
from .experience import register_experience_commands
from .profile import register_profile_commands
from .tickets import register_ticket_commands
from .economy import register_economy_commands
from .voice_rooms import register_voice_room_commands
from .voice import register_voice_commands
from .giveaways import register_giveaway_commands
from .automessages import register_automessage_commands
from .babel import register_babel_commands
from .prefix_commands import register_prefix_commands


_COMMAND_MODULES = (
    register_core_commands,
    register_experience_commands,
    register_profile_commands,
    register_dashboard_commands,
    register_security_commands,
    register_auto_react_commands,
    register_community_commands,
    register_birthday_commands,
    register_utility_commands,
    register_upload_commands,
    register_emoji_commands,
    register_invite_commands,
    register_embed_commands,
    register_role_commands,
    register_role_setup_commands,
    register_channel_permission_commands,
    register_role_schedule_commands,
    register_template_commands,
    register_import_commands,
    register_bridge_commands,
    register_ticket_commands,
    register_economy_commands,
    register_voice_room_commands,
    register_voice_commands,
    register_giveaway_commands,
    register_automessage_commands,
    register_babel_commands,
    register_prefix_commands,
)


def register_all_commands(bot: Bot) -> Bot:
    """Register each implemented command module exactly once."""

    for register_module in _COMMAND_MODULES:
        register_module(bot)
    return bot
