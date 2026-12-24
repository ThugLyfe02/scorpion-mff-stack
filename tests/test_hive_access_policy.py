from dataclasses import replace
from unittest import TestCase

from scorpion.hive_access_policy import AccessObservation, bot_id, qualify_access

OBSERVATION = AccessObservation(123, True, True, True, True, False, False, True)


class TestAccessPolicy(TestCase):
    def test_exact_identity_and_scope(self) -> None:
        self.assertEqual(qualify_access(123, OBSERVATION), "SCOPE_OBSERVED")
        self.assertEqual(qualify_access(456, OBSERVATION), "BOT_IDENTITY_MISMATCH")
        self.assertEqual(
            qualify_access(123, replace(OBSERVATION, is_bot=False)), "BOT_IDENTITY_MISMATCH"
        )
        self.assertEqual(
            qualify_access(123, replace(OBSERVATION, channel_present=False)), "CHANNEL_NOT_GRANTED"
        )
        self.assertEqual(
            qualify_access(123, replace(OBSERVATION, can_view=False)), "VIEW_NOT_GRANTED"
        )

    def test_excess_privilege_and_content_intent(self) -> None:
        for observation in (
            replace(OBSERVATION, administrative=True),
            replace(OBSERVATION, can_mutate_channel=True),
        ):
            self.assertEqual(qualify_access(123, observation), "EXCESS_PRIVILEGE")
        self.assertEqual(
            qualify_access(123, replace(OBSERVATION, message_content_requested=False)),
            "CONTENT_INTENT_MISSING",
        )

    def test_bot_identifier_has_no_fallback(self) -> None:
        self.assertEqual(bot_id("123"), 123)
        for value in ("", "0", "-1", "1e3", "١", "99999999999999999999"):
            with self.assertRaises(ValueError):
                bot_id(value)
