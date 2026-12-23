import importlib.util
from unittest import TestCase, skipUnless
from unittest.mock import Mock

HAS_DISCORD = importlib.util.find_spec("discord") is not None


@skipUnless(HAS_DISCORD, "discord.py runtime not installed in local focused environment")
class TestDiscordAdapter(TestCase):
    def test_effective_permissions_and_identity(self) -> None:
        import discord

        from scorpion.hive_discord_access import observe

        client = Mock(spec=discord.Client)
        client.user = Mock(id=123, bot=True)
        client.intents = discord.Intents.none()
        client.intents.message_content = True
        guild = Mock(spec=discord.Guild)
        guild.me = Mock(guild_permissions=discord.Permissions.none())
        channel = Mock(spec=discord.TextChannel)
        permitted = discord.Permissions.none()
        permitted.view_channel = True
        channel.permissions_for.return_value = permitted
        guild.get_channel.return_value = channel
        client.get_guild.return_value = guild
        self.assertEqual(observe(client, 123), "SCOPE_OBSERVED")
        permitted.send_messages = True
        self.assertEqual(observe(client, 123), "EXCESS_PRIVILEGE")
        permitted.send_messages = False
        permitted.view_channel = False
        self.assertEqual(observe(client, 123), "VIEW_NOT_GRANTED")
        self.assertEqual(observe(client, 456), "BOT_IDENTITY_MISMATCH")
        client.get_guild.return_value = None
        self.assertEqual(observe(client, 123), "CHANNEL_NOT_GRANTED")
