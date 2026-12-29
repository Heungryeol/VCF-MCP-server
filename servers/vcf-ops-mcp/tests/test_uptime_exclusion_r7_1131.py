"""#1131 QA 7회차의 문장들 -- 관리자 결정 4(12-20) 뒤로는 main 의 답.
7회차 결정(좁히기를 막는 것은 제외·숨김 말 하나)은 8회차 결정(허용 목록)이 뒤집었고, 결정 4 가 범위·대상 좁히기와 종류 다시 읽기를
통째로 껐다. 그래서 7회차가 고친 꼴(N-1 제외 말과 이름 사이의 부사어, N-2 증상 꼬리의 종류 뒤집힘, 상태 부정)은 모두 main 의 표다 --
뺄 것만 담긴 표도, main 과 다른 종류도 나올 수 없다. 남겨 둔 읽은 제외 구절(scope._EXCLUDE)의 적용도 12회차 결정(R12-1)으로 껐다 --
"esx08 호스트 빼고 업타임" 도 main 의 전체 표다. Codex P2(짧은 이름이 두 도메인)는 뺄 것이 없으니 더는 물을 일이 없다
(test_uptime_scope_1127.EXCLUSIONS 가 두 도메인 랩의 main 표를 고정한다).
7회차 코퍼스 고정(corpus.tsv 524-673, 이 파일의 CORPUS_R7)은 uptime_corpus_1131.tsv 의 전 줄 고정으로 옮겼다.

3~6회차는 부정이 이름에 걸리는지를 자리로 가렸고 회차마다 반대쪽 이웃이 깨졌다(5회차 F-2 → 6회차 N-1 → 7회차 N-2). 7회차:
- N-1: 제외 말과 이름 사이에 부사어가 끼면("esx08 호스트 목록에서 빼고 업타임") 뺄 것만 표에 나왔다(main 은 전체 표).
- N-2: 증상 꼬리("… VM 업타임 안 나와")를 VM 제외로 읽어 물은 종류가 호스트로 뒤집혔다.
그리고 Codex P2(scope.py L527): 짧은 이름이 두 도메인의 호스트에 맞으면 둘 다 뺐다.

The #1131 QA r7 sentences, main's answers since admin decision 4 turned the scope and target narrowing and the kind
re-read off, and since the r12 decision (R12-1) no exclusion is applied either -- a read exclusion phrase too is main's
whole table, so the Codex P2 on scope.py L527 (a short name on two domains) has nothing left to ask back. The r7 corpus
pin moved to uptime_corpus_1131.tsv, which pins every line.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_uptime_exclusion_r7_1131
"""
import asyncio
import unittest

import test_scope_trend as T
from product_mcp import paging
from test_uptime_scope_1127 import ALL_HOSTS, UptimeLab, names


class CorpusLab(UptimeLab):
    """The QA r7 corpus lab (r1131 tools/run.py, variant "U"): UptimeLab plus a VM named like a host (esx10), a VM
    with the uptime word in its name (app-uptime), web-01, and two datastores."""
    SECONDS = dict(UptimeLab.SECONDS, v10=33 * 86400.0, v11=5.0)

    def __init__(self):
        super().__init__()
        vm = self.kinds["VirtualMachine"]
        vm += [T.res("v8", "esx10", "VirtualMachine"), T.res("v10", "app-uptime", "VirtualMachine"),
               T.res("v11", "web-01", "VirtualMachine")]
        self.vms["h3"] = self.vms["h3"] + vm[-3:]
        self.children["h3"] = self.vms["h3"]
        self.kinds["Datastore"] = [T.res("d1", "ks-mgmt-cl01-ds-vsan01", "Datastore"),
                                   T.res("d2", "esx09-local", "Datastore")]
        self.children["d1"] = self.vms["h1"]


def ask(q, lab=None):
    paging.clear()
    return asyncio.run(T.service(lab or CorpusLab()).query(q, name=""))


EVERY_VM = ["app-uptime", "brcm-mcp-photon5-build", "bvx-mcp", "esx10", "ks-ops", "ks-vsp-d229f", "no-data", "old-off",
            "prod-db", "web-01"]


class TestTheR7SentencesAreMainsTable(unittest.TestCase):
    """N-1 (an exclusion word with other words between it and the name), N-2 (a symptom tail turning the kind) and the
    state negations: r7 and r8 each answered them their own way; since decision 4 each is main's (951a792) answer --
    the whole table of main's kind, nothing on the first line. Checked against main's code when written.
    결정 4 뒤로 7회차 문장은 모두 main 의 답(main 의 종류 전체 표, 첫 줄에 아무 말 없음)."""

    HOSTS = (
        # N-1: an exclusion word not on the name (scope._EXCLUDE does not read it) -- main's table, as main
        "esx08 호스트 화면에서 안 보이게 호스트 업타임", "esx08 호스트 대시보드에서 숨기고 호스트 업타임", "esx08 호스트 목록에서 빼고 업타임",
        "esx08 호스트 목록에서 빼고 호스트 업타임", "esx08 호스트 표에 안 나오게 호스트 업타임", "esx08 호스트 표에서 제외하고 호스트 업타임",
        "esx08 호스트 결과에서 빼고 호스트 업타임", "esx08 호스트 리스트에서 지우고 호스트 업타임", "esx08 호스트 이번엔 빼고 호스트 업타임",
        "esx08 호스트 일단 빼고 호스트 업타임", "esx08 호스트 잠깐 빼고 호스트 업타임", "esx08 호스트 정비중이라 빼고 호스트 업타임",
        "esx08 호스트 점검 중이니 빼고 호스트 업타임", "esx08 host from the list excluded, host uptime",
        "esx08 호스트 잠시 제외하고 업타임", "esx08 호스트 오늘은 빼고 호스트 업타임 보여줘", "esx08 호스트 유지보수라 제외 호스트 업타임",
        "esx08 호스트 이건 빼고 업타임", "remove esx08 host from the table, host uptime", "esx08 host, leave it out of the table, uptime",
        # state negations
        "esx08 호스트 재부팅 없이 가동시간 얼마나 됐어", "esx08 호스트가 안 꺼졌는데 업타임", "esx08 호스트가 안 꺼졌는데 업타임 얼마야",
        "esx08 호스트를 재시작 안 했는데 업타임 얼마", "esx08 호스트를 한 달째 재부팅 안 했는데 가동 시간",
        "esx08 호스트는 왜 재부팅이 안 되지? 업타임 보여줘", "esx08 호스트가 멈추지 않았는데 업타임 알려줘",
        "esx08 호스트가 안 보이는데 업타임 얼마", "I can't see esx08 host uptime", "never rebooted esx08 host uptime",
        "why is esx08 host not rebooting, show uptime", "esx08 호스트 업타임 안 나와?", "esx08 호스트 업타임 안 보이는게 맞아?",
        "esx08 호스트 업타임 안 보이게", "don't show esx08, host uptime", "do not include esx08 host uptime",
        "don't reboot esx08 host, just show its uptime", "not esx08 host, esx09 host uptime", "host uptime, not esx08 host",
        "not esx08 host uptime", "esx08 host is not shown, host uptime", "host uptime but not esx08",
        # N-2: the kind word after a scope phrase, a symptom tail, a kind taken out -- main reads the longer "호스트"
        "esx08 호스트의 VM 업타임 안 나와", "esx08 호스트의 VM 업타임", "esx08 호스트 VM 업타임 안 나와요", "esx08 호스트 VM 업타임",
        "esx08 호스트 위 VM 업타임 안 나와", "esx08 호스트 위 VM 업타임", "esx08 호스트의 VM 업타임이 안 보여",
        "ks-mgmt-cl01 호스트 VM 업타임 안 보임", "ks-mgmt-cl01 호스트 VM 업타임", "esx08 호스트의 VM 가동시간 안 보이는데",
        "esx08 호스트의 VM 가동시간", "esx08 호스트에서 VM 업타임 안 보여", "esx08 호스트에서 VM 업타임", "esx08 호스트 안 VM 업타임",
        "VM 업타임 안 나오는데 esx08 호스트 확인해줘", "VM 업타임 안 나와 esx08 호스트에서", "VM uptime not showing, esx08 host",
        "VM uptime isn't shown for esx08 host", "VMs uptime not showing on esx08 host", "VM 업타임 말고 esx08 호스트 업타임",
        "esx08 호스트 업타임, VM 말고", "호스트 말고 ks-ops VM 업타임", "VM 업타임 말고 호스트 업타임", "VM 아닌 호스트 업타임",
        "not the VMs, esx08 host uptime", "VM 은 안 보이게 호스트 업타임", "VMs excluded, host uptime", "skip VMs, host uptime",
        "VM 말고 호스트 업타임", "not the VMs, host uptime", "esx08 호스트 업타임, VM 은 상관없어", "ks-mgmt-cl01 호스트 업타임, VM 은 나중에",
        "esx08 호스트 업타임, ks-mgmt-cl01 의 VM 은 상관없어", "VM 업타임 esx08 호스트에서", "app-uptime VM 호스트 업타임",
        "esx08 호스트는 VM 업타임",
        # read exclusion phrases (r7-r12 took esx08 out) and a name left beside one (r12 said it was not read)
        "esx08 호스트 빼고 업타임", "esx08 호스트 제외하고 호스트 업타임", "esx08 말고 esx09 호스트 업타임")
    VMS = ("ks-ops VM 화면에서 숨기고 VM 업타임", "esx08 VM 목록에서 빼고 VM 업타임", "ks-ops VM 은 재부팅 안 했는데 업타임",
           "ks-mgmt-cl01 은 재부팅 안 했는데 VM 업타임", "가상 머신 업타임이 안 뜨는데 esx08 호스트", "가상 머신 업타임 esx08 호스트",
           "가상머신 업타임 안 나옴 esx08 호스트", "가상머신 업타임 esx08 호스트", "VM 업타임 안 나와", "esx08 위 VM 업타임",
           "esx08 에 있는 VM 업타임", "esx08 VM 업타임", "ks-mgmt-cl01 VM 업타임 ks-ops 빼고")
    # The cluster said with its kind word is main's first reading: the cluster catalog, no uptime table (no_match).
    CLUSTER = ("ks-mgmt-cl01 클러스터 목록에서 제외하고 호스트 업타임", "ks-mgmt-cl01 클러스터 이번엔 빼고 VM 업타임",
               "ks-mgmt-cl01 클러스터가 안 꺼졌는데 호스트 업타임", "ks-mgmt-cl01 cluster VM uptime not shown",
               "ks-mgmt-cl01 cluster VM uptime", "ks-mgmt-cl01 클러스터 VM 업타임")

    def test_the_whole_table_of_mains_kind(self):
        for q in self.HOSTS + self.VMS:
            with self.subTest(q=q):
                out = ask(q)
                want = ALL_HOSTS if q in self.HOSTS else EVERY_VM
                self.assertEqual(names(out), want)
                kind = "호스트" if q in self.HOSTS else "가상 머신"
                self.assertEqual(out["reply"].splitlines()[0], f"{kind} {len(want)}개의 System Uptime입니다.")
                self.assertFalse([k for k in out["used"] if k.startswith("uptime")], out["used"])
        for q in self.CLUSTER:
            with self.subTest(q=q):
                self.assertNotIn("reply", ask(q))


if __name__ == "__main__":
    unittest.main()
