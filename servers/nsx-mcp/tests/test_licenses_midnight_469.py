"""#469: the evaluation licence of the fake NSX is "20일 남음" on whatever day it is asked.

Its expiry was worked out once, when demo_dryrun was imported, while license_row counts days from the day it is called.
A CI run that imported the module at 23:59 KST and reached test_licenses at 00:01 read "19일 남음" (PR #467's
install-smoke, run 42836147554). The fake now works the expiry out when it serves the licence.

The test moves both clocks a day on after the import -- the fake's time.time() and the "today" of license_row -- which is
what midnight does to a running test process.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_licenses_midnight_469
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
import unittest
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from nsx_mcp import routes                                # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402

DAY = 86400


class _Tomorrow(datetime):
    """datetime whose now() is a day later than the real one."""

    @classmethod
    def now(cls, tz=None):
        return datetime.now(tz) + timedelta(days=1)


def _table():
    out = slim_result(asyncio.run(demo_dryrun.build(2800).query(request="NSX 라이선스 알려줘")))
    return str(out["data"]["table"])


class TestTheDayTurnsAfterTheImport(unittest.TestCase):

    def test_twenty_days_today(self):
        self.assertIn("20일 남음", _table())

    def test_twenty_days_when_the_day_has_turned_since_the_import(self):
        real = time.time
        with mock.patch.object(demo_dryrun.time, "time", lambda: real() + DAY), \
                mock.patch.object(routes, "datetime", _Tomorrow):
            table = _table()
        self.assertIn("20일 남음", table)
        self.assertNotIn("19일 남음", table)

    def test_the_served_licence_carries_no_fake_key(self):
        served = demo_dryrun._served_licenses()
        self.assertTrue(all("_expires_in_days" not in lic for lic in served))
        self.assertTrue(any(lic.get("is_eval") and lic.get("expiry") for lic in served))


if __name__ == "__main__":
    unittest.main()
