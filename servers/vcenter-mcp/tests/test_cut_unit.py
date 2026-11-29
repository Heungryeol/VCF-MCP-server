"""The cut note counts what the table lists: port groups are 개, VMs are 대.

159, 2026-11-03: "분산 포트그룹 목록 보여줘" showed 15 of 33 port groups and the note said
"나머지 14대는 '나머지 보여줘' 로" -- "대" is for VMs and hosts. The unit was picked from a short
list of exceptions, so every sweep that is not a VM or a host inherited "대".

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_cut_unit
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from vcenter_mcp.config import Config                     # noqa: E402
from vcenter_mcp.spec_index import ApiIndex               # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result    # noqa: E402


def ask(question: str, limit: int):
    demo_dryrun.build(2800)
    index = ApiIndex()
    index.add_spec(demo_dryrun.SPEC, "vcenter")
    cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800,
                 enable_vim=True, lean_tools=True, turn_memory="off")
    svc = ToolService(cfg, index, demo_dryrun.Rest())
    svc.vim = demo_dryrun.Vim()
    return slim_result(asyncio.run(svc.query(request=question, limit=limit)))


class TestTheCutNoteUsesTheRightUnit(unittest.TestCase):
    def test_a_cut_port_group_list_says_gae(self):
        out = ask("분산 포트그룹 목록 보여줘", limit=2)
        note = str(out.get("note") or "")
        self.assertIn("나머지 1개는", note)
        self.assertNotIn("나머지 1대는", note)

    def test_a_cut_vm_list_still_says_dae(self):
        out = ask("Windows 포함 VM 보여줘", limit=3)
        note = str(out.get("note") or "")
        self.assertRegex(note, r"나머지 \d+대는")


if __name__ == "__main__":
    unittest.main()
