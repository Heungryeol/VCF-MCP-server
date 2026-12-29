"""#990 (decision A, 12-09): character caps follow BRCM_MAX_MODEL_LEN / BRCM_BASE_MODEL_LEN where they are read."""
import os
import unittest
from unittest import mock

from logs_mcp import config


def clean_env(**env):
    base = {k: v for k, v in os.environ.items() if not k.startswith("BRCM_") and not k.endswith("_CHARS")}
    base.update(env)
    return mock.patch.dict(os.environ, base, clear=True)


class TestCapsFollowTheModelLength990(unittest.TestCase):
    def _cap(self, **env):
        with clean_env(**env):
            return config.Config.from_env().max_response_chars

    def test_unset_or_equal_to_the_base_is_the_value_as_written(self):
        self.assertEqual(self._cap(), 2800)
        self.assertEqual(self._cap(LOGS_MAX_RESPONSE_CHARS="1500"), 1500)
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="16384", LOGS_MAX_RESPONSE_CHARS="1500"), 1500)
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="junk", LOGS_MAX_RESPONSE_CHARS="1500"), 1500)
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="32k", LOGS_MAX_RESPONSE_CHARS="1500"), 1500)
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="0"), 2800)

    def test_a_longer_model_multiplies_the_cap_and_the_code_default(self):
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="32768"), 5600)
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="32768", LOGS_MAX_RESPONSE_CHARS="1500"), 3000)
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="65536", BRCM_BASE_MODEL_LEN="32768", LOGS_MAX_RESPONSE_CHARS="1000"), 2000)
        # The 4k profile's values with BASE=4096 and a 16K model: x4.
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="16384", BRCM_BASE_MODEL_LEN="4096", LOGS_MAX_RESPONSE_CHARS="1000"), 4000)

    def test_the_factor_is_clipped_to_eight_and_never_shrinks(self):
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="1048576", LOGS_MAX_RESPONSE_CHARS="1000"), 8000)   # x64 -> x8
        # R999 P2-1: shrinking (x0.25 put Ops at 375, over it for 10 of 16 answers; twice with the 4k profile) is not done.
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="4096", LOGS_MAX_RESPONSE_CHARS="2800"), 2800)
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="4096", LOGS_MAX_RESPONSE_CHARS="1000"), 1000)
        self.assertEqual(config._scaled(0), 0)


if __name__ == "__main__":
    unittest.main()
