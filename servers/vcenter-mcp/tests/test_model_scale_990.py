"""#990 (decision A, 12-09): character caps follow BRCM_MAX_MODEL_LEN / BRCM_BASE_MODEL_LEN where they are read."""
import os
import unittest
from unittest import mock

from vcenter_mcp import config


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
        self.assertEqual(self._cap(VC_MAX_RESPONSE_CHARS="1500"), 1500)
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="16384", VC_MAX_RESPONSE_CHARS="1500"), 1500)
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="junk", VC_MAX_RESPONSE_CHARS="1500"), 1500)
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="32k", VC_MAX_RESPONSE_CHARS="1500"), 1500)
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="0"), 2800)

    def test_a_longer_model_multiplies_the_cap_and_the_code_default(self):
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="32768"), 5600)
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="32768", VC_MAX_RESPONSE_CHARS="1500"), 3000)
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="65536", BRCM_BASE_MODEL_LEN="32768", VC_MAX_RESPONSE_CHARS="1000"), 2000)
        # The 4k profile's values with BASE=4096 and a 16K model: x4.
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="16384", BRCM_BASE_MODEL_LEN="4096", VC_MAX_RESPONSE_CHARS="1000"), 4000)

    def test_the_factor_is_clipped_to_eight_and_never_shrinks(self):
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="1048576", VC_MAX_RESPONSE_CHARS="1000"), 8000)   # x64 -> x8
        # R999 P2-1: shrinking (x0.25 put Ops at 375, over it for 10 of 16 answers; twice with the 4k profile) is not done.
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="4096", VC_MAX_RESPONSE_CHARS="2800"), 2800)
        self.assertEqual(self._cap(BRCM_MAX_MODEL_LEN="4096", VC_MAX_RESPONSE_CHARS="1000"), 1000)
        self.assertEqual(config._scaled(0), 0)

    def test_every_config_cap_and_kb_cap_doubles_at_twice_the_length(self):
        # R999 P2-2: each place that reads a cap, one row each, so a read that loses the scaling fails here.
        written = [('max_response_chars', 'VC_MAX_RESPONSE_CHARS', 2800), ('kb_excerpt_chars', 'VC_KB_EXCERPT_CHARS', 450), ('kb_response_chars', 'VC_KB_RESPONSE_CHARS', None), ('session_warn_chars', 'VC_SESSION_WARN_CHARS', 6000)]
        env = {name: "1000" for _f, name, _d in written}
        env.update({"VC_KB_TRANSLATE_CHARS": "650", "VC_KB_FULL_CHARS": "4000", "VC_KB_SUGGEST_CHARS": "100",
                    "VC_KB_FIRST_PAGE_CHARS": "1500"})
        with clean_env(**env):
            off = config.Config.from_env()
        with clean_env(BRCM_MAX_MODEL_LEN="32768", **env):
            on = config.Config.from_env()
        for field, _name, _default in written:
            with self.subTest(field=field):
                self.assertEqual(getattr(off, field), 1000)
                self.assertEqual(getattr(on, field), 2000)
        # Code defaults (env unset) double too where the default is a cap.
        with clean_env(BRCM_MAX_MODEL_LEN="32768"):
            on_default = config.Config.from_env()
        for field, _name, default in written:
            if default:
                with self.subTest(default=field):
                    self.assertEqual(getattr(on_default, field), default * 2)
        from vcenter_mcp import kb
        for attr, value in (("translate_cap", 650), ("full_chars", 4000), ("suggest_reserve", 100), ("first_page", 1500)):
            with self.subTest(kb=attr):
                with clean_env(**env):
                    self.assertEqual(getattr(kb.KnowledgeBase(), attr), value)
                with clean_env(BRCM_MAX_MODEL_LEN="32768", **env):
                    self.assertEqual(getattr(kb.KnowledgeBase(), attr), value * 2)
                # R999b P3-2: the kb copy never shrinks and stops at x8, like config._scaled.
                with clean_env(BRCM_MAX_MODEL_LEN="4096", **env):
                    self.assertEqual(getattr(kb.KnowledgeBase(), attr), value)
                with clean_env(BRCM_MAX_MODEL_LEN="1048576", **env):
                    self.assertEqual(getattr(kb.KnowledgeBase(), attr), value * 8)


if __name__ == "__main__":
    unittest.main()
