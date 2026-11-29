"""Storage paths and device states per host (2026-11-21, GSS runbooks APD / PDL).

"스토리지 경로 상태 보여줘" was answered with the datastore list, "esx08 multipath 상태" with a VM list and "APD 상태인
장치 있어?" with no_match: nothing read the paths, so a lost path or an all-paths-down was known from the log patterns
alone. The sweep reads each host's HostStorageDeviceInfo: the paths by state, the device's own state, the datastore.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_storage_paths
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from vcenter_mcp import vim_client                        # noqa: E402
from vcenter_mcp.tools import slim_result                 # noqa: E402
from vcenter_mcp.vim_client import (asks_storage_paths, match_fleet_queries, storage_path_counts,   # noqa: E402
                                    storage_path_headline, storage_path_raw, _storage_path_rows)

KEY = "host_storage_paths"


def ask(svc, question, **kw):
    return slim_result(asyncio.run(svc.query(request=question, limit=kw.pop("limit", 20), **kw)))


def first_key(question):
    found = match_fleet_queries(question)
    return found[0].key if found else None


def device(states=("ok",), paths=("active", "active"), datastores=("ds-01",), host="esx08.lab", name="naa.1", **more):
    return dict({"host": host, "device": name, "display": "", "local": False, "states": list(states),
                 "paths": [{"name": f"vmhba1:C0:T{i}:L0", "state": s} for i, s in enumerate(paths)],
                 "datastores": list(datastores)}, **more)


class TestWhichSentences(unittest.TestCase):

    def test_the_state_of_paths_and_devices_reaches_the_sweep(self):
        for q in ("스토리지 경로 상태 보여줘", "esx08 스토리지 경로 상태 보여줘", "죽은 스토리지 경로 있어?", "LUN 경로 상태",
                  "멀티패스 상태 보여줘", "esx08 multipath 상태", "데이터스토어 경로 상태", "스토리지 경로 이중화 상태 확인",
                  "dead path 있는 호스트", "죽은 경로 있어?", "esx11 경로가 끊겼어?", "show storage path status",
                  "HBA 경로 현황", "iSCSI 경로 상태",
                  # "상태 어떻게 돼" asks the state, not a how-to.
                  "스토리지 경로 상태 어떻게 돼 있어?", "멀티패스 상태가 어떻게 돼?",
                  # A device asked by its state, with no path word (Q774-3).
                  "스토리지 장치 상태 보여줘", "스토리지 디바이스 상태 확인", "LUN 상태 보여줘", "vmhba 경로 상태",
                  "vmhba1 경로 상태", "storage device status", "naa.600a098038314b6d2f5d4e7a4c6a3102 경로 상태",
                  "데이터스토어 경로 끊김 있어?",
                  # A datastore or a host by its name alone, with no storage word (Q774r2-4).
                  "rainbow-sr02-ds-02 경로 상태", "esx11 rainbow-sr02-ds-02 경로 상태", "esx11.rainbow.lab 경로 상태",
                  # APD / PDL asked as a state.
                  "APD 상태인 장치 있어?", "PDL 발생한 디바이스 있어?", "all paths down 상태 확인", "esx08 PDL 상태"):
            with self.subTest(q):
                self.assertTrue(asks_storage_paths(q))
                self.assertEqual(first_key(q), KEY)

    def test_logs_documents_causes_and_other_paths_stay_where_they_were(self):
        for q in (
                # A how-to said with 어떻게 is still a how-to.
                "스토리지 경로 복구 어떻게 해?", "멀티패스 정책은 어떻게 바꿔?",
                # The log lines of one: the log search's, and the gateway sends them there.
                "esx08 APD 경로 다운 로그", "HBA 경로 실패 로그 보여줘", "PDL 로그 있어?",
                # What the words mean, how to fix it, why it happened: the documents and the cause analysis.
                "APD 가 뭐야", "APD 와 PDL 차이", "APD 해결 방법", "esx08 APD 원인", "PDL 발생 시 조치 방법",
                "스토리지 경로 정책 변경 방법", "멀티패스 정책 Round Robin 으로 바꾸는 방법", "PSP 설정 확인",
                "스토리지 경로 관련 KB", "multipathing claim rule 추가",
                # What losing a path would do (kb-line KA2): the documents'.
                "스토리지 경로 하나 죽으면 어떤 영향", "HBA 경로가 끊기면 VM 은 어떻게 돼?", "APD 발생 시 영향",
                # Paths that are not storage paths.
                "vMotion 통신 경로", "네트워크 경로가 끊겼어", "로그 파일 경로 어디야", "데이터스토어 백업 경로",
                "VM 파일 경로 보여줘", "두 VM 사이 통신 경로",
                # A storage word with no path, an APD word with nothing asked of it.
                "스토리지 디바이스 목록 보여줘", "데이터스토어 목록 보여줘", "LUN 목록 보여줘", "APD", "PDL 타임아웃 값",
                # A command to run, LUN masking (Q774r2-3).
                "LUN 상태 확인 명령", "스토리지 장치 상태 확인 커맨드", "LUN 마스킹 상태", "esxcli 로 경로 상태 확인",
                # A name beside another kind of path.
                "ks-edge-01 라우팅 경로 상태", "nsx-t0 경로 상태", "esx09-esx10 통신 경로 상태", "ks-mgmt-vds01 업링크 경로 상태",
                "bvx-testvm01 디스크 경로 문제", "bvx-testvm01 스냅샷 경로 상태", "esx11.rainbow.lab 관리 경로 상태",
                "ks-vcs7 인증서 경로 문제", "ad-dc01 DNS 경로 문제", "nfs-01 마운트 경로 상태",
                # A device list or size is not its state; vSAN's devices and other devices are not these.
                "스토리지 디바이스 상태 목록", "LUN 용량 상태", "vSAN 스토리지 장치 상태", "USB 장치 상태", "GPU 장치 상태 보여줘",
                "스토리지 어댑터 상태",
                # "데이터스토어 경로" with nothing asked of the path is the datastore's own path or URL (Q774-4).
                "데이터스토어 경로 알려줘", "데이터스토어 경로 보여줘", "datastore path"):
            with self.subTest(q):
                self.assertFalse(asks_storage_paths(q))
                self.assertNotIn(KEY, [f.key for f in match_fleet_queries(q)])


class TestReadingTheHost(unittest.TestCase):
    """The shapes pyVmomi returns, as plain objects."""

    def info(self):
        luns = [NS(key="key-vim.host.ScsiDisk-01", canonicalName="naa.600a01", displayName="FC Disk", lunType="disk",
                   operationalState=["ok"], localDisk=False),
                NS(key="key-vim.host.ScsiDisk-02", canonicalName="naa.600a02", displayName="FC Disk", lunType="disk",
                   operationalState=["lostCommunication"], localDisk=False),
                NS(key="key-vim.host.ScsiLun-cd", canonicalName="mpx.vmhba32:C0:T0:L0", displayName="CD-ROM",
                   lunType="cdrom", operationalState=["ok"])]
        multi = [NS(id="id-01", lun="key-vim.host.ScsiDisk-01",
                    path=[NS(name="vmhba1:C0:T0:L1", state="active"), NS(name="vmhba2:C0:T0:L1", state="standby")]),
                 # `state` empty on an old host: the older `pathState` is read.
                 NS(id="id-02", lun="key-vim.host.ScsiDisk-02",
                    path=[NS(name="vmhba1:C0:T0:L2", state="", pathState="dead"), NS(name="vmhba2:C0:T0:L2", state="dead")]),
                 NS(id="id-cd", lun="key-vim.host.ScsiLun-cd", path=[NS(name="vmhba32:C0:T0:L0", state="active")])]
        return NS(scsiLun=luns, multipathInfo=NS(lun=multi))

    def mounts(self):
        return [NS(volume=NS(name="ds-01", extent=[NS(diskName="naa.600a01", partition=1)])),
                NS(volume=NS(name="ds-02", extent=[NS(diskName="naa.600a02", partition=1)])),
                NS(volume=NS(name="vsanDatastore", extent=None)),          # no extents: vSAN, NFS
                NS(volume=None)]

    def test_one_row_per_disk_with_its_paths_states_and_datastore(self):
        rows = storage_path_raw("esx08.lab", self.info(), self.mounts())
        self.assertEqual([r["device"] for r in rows], ["naa.600a01", "naa.600a02"])          # the CD-ROM is no disk
        self.assertEqual(rows[0]["datastores"], ["ds-01"])
        self.assertEqual([p["state"] for p in rows[0]["paths"]], ["active", "standby"])
        self.assertEqual([p["state"] for p in rows[1]["paths"]], ["dead", "dead"])
        self.assertEqual(rows[1]["states"], ["lostCommunication"])
        self.assertIs(rows[0]["local"], False)

    def test_a_device_the_lun_list_does_not_hold_keeps_its_row(self):
        info = NS(scsiLun=[], multipathInfo=NS(lun=[NS(id="id-09", lun="gone", path=[NS(name="p", state="active")])]))
        rows = storage_path_raw("esx08.lab", info, [])
        self.assertEqual((rows[0]["device"], rows[0]["states"], rows[0]["local"]), ("id-09", [], None))

    def test_nothing_returned_is_no_rows_not_an_error(self):
        self.assertEqual(storage_path_raw("esx08.lab", NS(scsiLun=None, multipathInfo=None), None), [])

    def hosts(self):
        info = self.info()
        return [{"_moid": "host-1", "name": "esx08.lab", "runtime.connectionState": "connected",
                 "config.storageDevice.scsiLun": info.scsiLun, "config.storageDevice.multipathInfo": info.multipathInfo,
                 "config.fileSystemVolume.mountInfo": self.mounts()},
                # vCenter lost this host and still holds what it last sent.
                {"_moid": "host-2", "name": "esx09.lab", "runtime.connectionState": "notResponding",
                 "config.storageDevice.scsiLun": info.scsiLun[:1], "config.storageDevice.multipathInfo": NS(lun=info.multipathInfo.lun[:1])},
                # No configuration at all.
                {"_moid": "host-3", "name": "esx11.lab", "runtime.connectionState": "notResponding"}]

    def read(self):
        asked = []
        client = NS(_collect_blocking=lambda si, kind, props: (asked.append((kind, list(props))), self.hosts())[1])
        with mock.patch.object(vim_client, "vim", NS(HostSystem="HostSystem")):
            return vim_client.VimClient._storage_paths_blocking(client, "si"), asked

    def test_one_sweep_reads_the_paths_the_states_the_mounts_and_the_connection_state(self):
        rows, asked = self.read()
        # One PropertyCollector sweep for these paths alone -- not host.config walked twice per host (Q774-9).
        self.assertEqual(asked, [("HostSystem", ["name", "runtime.connectionState", "config.storageDevice.scsiLun",
                                                 "config.storageDevice.multipathInfo",
                                                 "config.fileSystemVolume.mountInfo"])])
        self.assertEqual([(r["host"], r.get("device", "")) for r in rows],
                         [("esx08.lab", "naa.600a01"), ("esx08.lab", "naa.600a02"), ("esx09.lab", "naa.600a01"),
                          ("esx11.lab", "")])
        self.assertEqual(rows[0]["datastores"], ["ds-01"])
        self.assertNotIn("stale", rows[0])

    def test_a_host_that_returns_no_storage_information_keeps_a_row(self):
        rows, _ = self.read()
        self.assertIn("notResponding", rows[3]["error"])

    def test_values_of_a_host_vcenter_lost_are_said_to_be_the_last_it_received(self):
        rows, _ = self.read()
        self.assertEqual(rows[2]["stale"], "notResponding")
        shaped = _storage_path_rows(rows)
        self.assertEqual(next(r for r in shaped if r["host"] == "esx09.lab")["status"],
                         "(마지막으로 받은 값 · 호스트 응답 없음) 정상")
        line = storage_path_headline(shaped)
        # The devices counted are the ones read now; the lost host's are named apart.
        self.assertTrue(line.startswith("esx08.lab: 스토리지 장치 2개의 경로 — "), line[:60])
        self.assertIn(" esx09 는 vCenter 와 연결이 끊겨 그 호스트의 장치 1개는 마지막으로 받은 값이라 위 수에서 뺌.", line)
        self.assertEqual(storage_path_counts(shaped)["stale"], ["esx09.lab"])


class TestTheTable(unittest.TestCase):

    def test_what_each_state_reads_as(self):
        rows = _storage_path_rows([
            device(name="a-ok"),
            device(name="b-standby", paths=("active", "active", "standby", "standby")),
            device(name="c-some", states=("degraded",), paths=("active", "dead", "active", "dead")),
            device(name="d-apd", states=("lostCommunication",), paths=("dead", "dead")),
            device(name="e-timeout", states=("timeout",), paths=("dead", "dead")),
            device(name="f-paths-only", states=("ok",), paths=("active", "dead")),
            device(name="g-off", states=("off",), paths=("active",)),
            device(name="h-unsaid", states=(), paths=("active",)),
            device(name="i-disabled", paths=("active", "disabled")),
            device(name="j-none", states=("ok",), paths=()),
            device(name="k-all-disabled", paths=("disabled", "unknown")),
            device(name="l-dead-and-unknown", paths=("dead", "unknown")),
            device(name="m-standby-only", paths=("standby", "standby")),
            device(name="n-ok-degraded", states=("ok", "degraded")),
            device(name="o-two-bad", states=("degraded", "error", "ok")),
            {"host": "esx11.lab", "error": "storage information not returned (connection state: notResponding)"}])
        by = {r["device"] or r["host"]: r for r in rows}
        self.assertEqual(by["a-ok"]["status"], "정상")
        self.assertEqual((by["b-standby"]["paths"], by["b-standby"]["active"], by["b-standby"]["standby"],
                          by["b-standby"]["dead"], by["b-standby"]["status"]), (4, 2, 2, 0, "정상"))
        self.assertEqual(by["c-some"]["status"], "❗ 저하(degraded) · 경로 2개 끊김")
        self.assertEqual(by["d-apd"]["status"], "❗ 연결 끊김(lostCommunication) · 모든 경로 끊김")
        self.assertEqual(by["e-timeout"]["status"], "❗ APD 시간 초과(timeout) · 모든 경로 끊김")
        self.assertEqual(by["f-paths-only"]["status"], "❗ 경로 1개 끊김")
        self.assertEqual(by["g-off"]["status"], "❗ 꺼짐(off)")
        # No word from the device is not "healthy".
        self.assertEqual(by["h-unsaid"]["status"], "경로 정상(장치 상태 미확인)")
        self.assertEqual(by["i-disabled"]["status"], "비활성·미상 경로 1개")
        # No path I/O can take: every path disabled or unknown, or none at all -- not "정상" (Q774-2).
        self.assertEqual(by["j-none"]["status"], "❗ 활성 경로 없음(경로 0개)")
        self.assertEqual(by["k-all-disabled"]["status"], "❗ 활성 경로 없음 · 비활성·미상 경로 2개")
        self.assertEqual(by["l-dead-and-unknown"]["status"], "❗ 경로 1개 끊김 · 활성 경로 없음 · 비활성·미상 경로 1개")
        self.assertEqual(by["m-standby-only"]["status"], "정상")
        # A state after the first that is not ok is said too (Q774-8).
        self.assertEqual(by["n-ok-degraded"]["status"], "❗ 정상(ok) · 추가 상태 저하(degraded)")
        self.assertEqual(by["o-two-bad"]["status"], "❗ 저하(degraded), 오류(error)")
        self.assertTrue(by["esx11.lab"]["status"].startswith("읽지 못함: storage information not returned"))
        # The marked rows and the unread host lead; the healthy ones follow by host and device.
        marked = [r for r in rows if str(r["status"]).startswith(("❗", "읽지 못함"))]
        self.assertEqual(rows[:len(marked)], marked)
        self.assertEqual(sorted(r["device"] or r["host"] for r in marked),
                         ["c-some", "d-apd", "e-timeout", "esx11.lab", "f-paths-only", "g-off", "j-none",
                          "k-all-disabled", "l-dead-and-unknown", "n-ok-degraded", "o-two-bad"])

    def test_the_counts_the_first_line_is_made_of(self):
        rows = _storage_path_rows([device(name="a"), device(name="b", states=("degraded",), paths=("active", "dead")),
                                   device(name="c", states=("lostCommunication",), paths=("dead", "dead"), host="esx09.lab"),
                                   device(name="d", states=(), paths=("active",)), {"host": "esx11.lab", "error": "x"}])
        self.assertEqual(storage_path_counts(rows),
                         {"devices": 4, "hosts": 2, "paths": 7, "active": 4, "standby": 0, "dead": 3,
                          "all_dead": 1, "some_dead": 1, "lost": 1, "flagged": 2,
                          "state_bad": 2, "unsure": 1, "no_live": 0, "stale": [], "unread": ["esx11.lab"]})
        # "esx11 스토리지 경로 몇 개야?": the summary carries the paths, not only the devices (Q774-6).
        every = storage_path_counts(_storage_path_rows([device(name="a", paths=("active", "active", "standby", "standby")),
                                                        device(name="b", paths=("active",))]))
        self.assertEqual((every["devices"], every["paths"], every["active"], every["standby"]), (2, 5, 3, 2))
        none = storage_path_counts(_storage_path_rows([device(name="a", paths=("disabled",)), device(name="b", paths=())]))
        self.assertEqual((none["no_live"], none["flagged"]), (2, 2))


class TestTheFirstLine(unittest.TestCase):

    def test_all_healthy(self):
        rows = _storage_path_rows([device(name="a"), device(name="b", host="esx09.lab")])
        self.assertEqual(storage_path_headline(rows), "스토리지 장치 2개(호스트 2대)의 경로 — 지금은 끊긴 경로 없음, 장치 상태 모두 정상(끊겼다 붙은 이력은 이 값에 없음).")

    def test_one_host(self):
        rows = _storage_path_rows([device(name="a"), device(name="b", states=("degraded",), paths=("active", "dead"))])
        self.assertEqual(storage_path_headline(rows, "esx08"),
                         "esx08.lab: 스토리지 장치 2개의 경로 — ❗ 주의 장치 1개(일부 경로 끊김 1, 장치 상태가 정상이 아님 1) — esx08 ds-01.")

    def test_a_device_with_no_path_left_says_what_these_values_do_not_tell(self):
        rows = _storage_path_rows([device(name="a"), device(name="b", states=("lostCommunication",), paths=("dead", "dead"))])
        line = storage_path_headline(rows)
        self.assertIn("❗ 주의 장치 1개(모든 경로 끊김 1, 장치 상태가 정상이 아님 1) — esx08 ds-01.", line)
        self.assertTrue(line.endswith("PDL(영구 손실) 여부는 이 값에 없음 — 호스트 로그의 SCSI sense 로 확인('esx08 PDL 로그')."))

    def test_apd_asked_is_answered_first(self):
        healthy = _storage_path_rows([device(name="a")])
        self.assertTrue(storage_path_headline(healthy, "", "APD 상태인 장치 있어?").startswith("지금 APD 상태(남은 경로 없음)인 장치 없음. "))
        lost = _storage_path_rows([device(name="a"), device(name="b", states=("timeout",), paths=("dead",)),
                                   device(name="c", states=("ok",), paths=("dead", "dead"))])
        self.assertTrue(storage_path_headline(lost, "", "APD 상태인 장치 있어?").startswith("지금 APD 상태(남은 경로 없음)인 장치 2개. "))
        # A lost path alone is not an APD.
        some = _storage_path_rows([device(name="b", states=("degraded",), paths=("active", "dead"))])
        self.assertTrue(storage_path_headline(some, "", "APD 상태 확인").startswith("지금 APD 상태(남은 경로 없음)인 장치 없음. "))

    def test_apd_none_is_said_of_the_hosts_that_were_read(self):
        # The host that does not answer may be the one in APD: "없음" alone was said over it (Q774-1).
        rows = _storage_path_rows([device(name="a"), device(name="b", host="esx10.lab"),
                                   {"host": "esx09.rainbow.lab", "error": "storage information not returned"}])
        self.assertTrue(storage_path_headline(rows, "", "APD 걸린 장치 있어?").startswith(
            "읽은 호스트 2대에서는 지금 APD 상태(남은 경로 없음)인 장치 없음 — esx09 는 지금 값을 읽지 못함. 스토리지 장치 2개"))
        # A host vCenter lost, shown with its last values, is not a host read now.
        stale = _storage_path_rows([device(name="a"), device(name="b", host="esx10.lab", stale="notResponding")])
        self.assertTrue(storage_path_headline(stale, "", "APD 상태인 장치 있어?").startswith(
            "읽은 호스트 1대에서는 지금 APD 상태(남은 경로 없음)인 장치 없음 — esx10 는 지금 값을 읽지 못함. "))
        # Found on the hosts that were read: the count, and still the host that was not.
        lost = _storage_path_rows([device(name="a", states=("timeout",), paths=("dead",)),
                                   {"host": "esx09.rainbow.lab", "error": "x"}])
        self.assertTrue(storage_path_headline(lost, "", "APD 상태인 장치 있어?").startswith(
            "읽은 호스트 1대에서 지금 APD 상태(남은 경로 없음)인 장치 1개 — esx09 는 지금 값을 읽지 못함. "))
        # The device's own state not read: "none" is by the paths alone.
        unsaid = _storage_path_rows([device(name="a", states=(), paths=("active",))])
        self.assertTrue(storage_path_headline(unsaid, "", "APD 상태인 장치 있어?").startswith(
            "지금 APD 상태(남은 경로 없음)인 장치 없음(경로 기준 — 장치 상태 미확인 1개). "))

    def test_a_host_vcenter_lost_asked_for_alone_is_not_called_healthy(self):
        # Q774r2-1: its last-received values read "읽은 호스트에서는 끊긴 경로 없음, 장치 상태 모두 정상" -- and it is the
        # host an APD most often leaves not responding.
        only = _storage_path_rows([device(name="a", host="esx09.rainbow.lab", stale="notResponding"),
                                   device(name="b", host="esx09.rainbow.lab", stale="notResponding")])
        line = storage_path_headline(only, "esx09", "esx09 스토리지 경로 상태")
        self.assertEqual(line, "esx09 는 vCenter 와 연결이 끊겨 지금 값을 읽지 못함 — 아래는 마지막으로 받은 값. "
                               "esx09.rainbow.lab: 스토리지 장치 2개의 경로 — 끊긴 경로 없음, 장치 상태 모두 정상.")
        apd = storage_path_headline(only, "esx09", "esx09 APD 걸린 장치 있어?")
        self.assertTrue(apd.startswith("esx09 는 vCenter 와 연결이 끊겨 지금 값을 읽지 못함 — 아래는 마지막으로 받은 값. "
                                       "지금 값을 읽은 호스트가 없어 APD 여부는 알 수 없음 — 마지막으로 받은 값 기준으로는 "
                                       "APD 상태(남은 경로 없음)인 장치 없음. "), apd)
        self.assertNotIn("읽은 호스트 0대", apd)
        # Beside hosts that were read: "모두 정상" counts the read ones, the lost host's are named apart and its row
        # comes before the healthy ones.
        mixed = _storage_path_rows([device(name="a"), device(name="b", host="esx10.lab"),
                                    device(name="c", host="esx09.rainbow.lab", stale="notResponding",
                                           states=("degraded",), paths=("active", "dead"))])
        line = storage_path_headline(mixed)
        self.assertEqual(line, "스토리지 장치 2개(호스트 2대)의 경로 — 읽은 호스트에서는 지금은 끊긴 경로 없음, 장치 상태 모두 정상(끊겼다 붙은 이력은 이 값에 없음). "
                               "esx09 는 vCenter 와 연결이 끊겨 그 호스트의 장치 1개는 마지막으로 받은 값이라 위 수에서 뺌 — "
                               "그 값으로는 주의 장치 1개.")
        self.assertEqual(mixed[0]["status"], "❗ (마지막으로 받은 값 · 호스트 응답 없음) 저하(degraded) · 경로 1개 끊김")
        calm = _storage_path_rows([device(name="a"), device(name="b", host="esx07.lab"),
                                   device(name="c", host="esx09.lab", stale="disconnected")])
        self.assertEqual([r["host"] for r in calm], ["esx09.lab", "esx07.lab", "esx08.lab"])

    def test_the_last_values_of_a_lost_host_that_are_an_apd_are_said_in_the_apd_sentence(self):
        # Q774r3-3: "읽은 호스트 … APD 없음" beside a lost host whose last values were an APD, with no PDL note.
        rows = _storage_path_rows([device(name="a"), device(name="b", host="esx07.lab"),
                                   device(name="c", host="esx09.rainbow.lab", stale="notResponding",
                                          states=("lostCommunication",), paths=("dead", "dead")),
                                   {"host": "esx10.rainbow.lab", "error": "x"}])
        line = storage_path_headline(rows, "", "APD 걸린 장치 있어?")
        self.assertTrue(line.startswith("읽은 호스트 2대에서는 지금 APD 상태(남은 경로 없음)인 장치 없음 — esx10, esx09 는 지금 값을 읽지 못함 "
                                        "— esx09 의 마지막으로 받은 값으로는 APD 1개. "), line)
        self.assertTrue(line.endswith("호스트 로그의 SCSI sense 로 확인('esx09 PDL 로그')."), line)

    def test_a_question_about_the_past_is_told_these_are_the_values_of_now(self):
        # Q774r2-2: "끊긴 경로 없음" under "어제 밤 dead path 있었어?" was read as "there was none". The past is in the
        # host's events and log, which vCenter does keep (Q774r4-6).
        rows = _storage_path_rows([device(name="a"), device(name="b", host="esx11.lab", states=("degraded",), paths=("active", "dead"))])
        said = "이 표는 지금 값입니다 — 지난 끊김은 호스트 이벤트·로그('esx11 APD 로그'). 스토리지 장치 2개"
        for q in ("어제 밤 dead path 있었어?", "지난주 스토리지 경로 상태", "지난주 LUN 상태", "스토리지 장치 상태 트렌드",
                  "새벽 2시에 스토리지 경로 끊겼어?", "스토리지 경로 언제 끊겼어?"):
            with self.subTest(q):
                self.assertTrue(storage_path_headline(rows, "", q).startswith(said), storage_path_headline(rows, "", q)[:90])
        # Q774r3-2: a stretch said in numbers, "최근", "~한 적", a date -- and "있었" alone (Q774r3-5).
        for q in ("최근 24시간 스토리지 경로 끊김", "2시간 전 스토리지 경로 상태", "스토리지 경로 끊긴 적 있어?",
                  "11월 20일 스토리지 경로 상태", "dead path 있었어?", "2026-11-20 스토리지 경로 상태"):
            with self.subTest(q):
                self.assertTrue(storage_path_headline(rows, "", q).startswith(said), q)
        for q in ("스토리지 경로 상태 보여줘", "esx11 경로가 끊겼어?", "지금 죽은 경로 있어?", "LUN 상태 보여줘",
                  "esx11 시스템 LUN 상태", "스토리지 경로 4개 상태",
                  # The digits of a name before "시…" are not an hour (the boundary in front, Q774r4 mutation).
                  "esx11 시동 후 스토리지 경로 상태", "esx2시스템 LUN 상태"):
            with self.subTest(q):
                self.assertTrue(storage_path_headline(rows, "", q).startswith("스토리지 장치 2개"), q)

    def test_a_device_that_lost_communication_with_paths_left_is_an_apd(self):
        # Q774-11: every APD device of the tests had all its paths dead, so the state alone was never what counted.
        rows = _storage_path_rows([device(name="a"), device(name="b", states=("lostCommunication",), paths=("active", "dead"))])
        self.assertTrue(storage_path_headline(rows, "", "APD 상태인 장치 있어?").startswith("지금 APD 상태(남은 경로 없음)인 장치 1개. "))
        late = _storage_path_rows([device(name="b", states=("timeout",), paths=("active",))])
        self.assertTrue(storage_path_headline(late, "", "APD 상태인 장치 있어?").startswith("지금 APD 상태(남은 경로 없음)인 장치 1개. "))

    def test_a_device_with_no_usable_path_is_counted_as_trouble(self):
        rows = _storage_path_rows([device(name="a"), device(name="b", paths=("disabled", "disabled"))])
        self.assertEqual(storage_path_headline(rows),
                         "esx08.lab: 스토리지 장치 2개의 경로 — ❗ 주의 장치 1개(활성 경로 없음 1) — esx08 ds-01.")

    def test_the_pdl_line_names_the_host_to_ask_the_log_of(self):
        rows = _storage_path_rows([device(name="a"), device(name="b", host="esx10.rainbow.lab", states=("lostCommunication",),
                                                           paths=("dead", "dead"))])
        self.assertTrue(storage_path_headline(rows).endswith("호스트 로그의 SCSI sense 로 확인('esx10 PDL 로그')."))

    def test_the_line_gives_up_names_before_counts_when_it_has_no_room(self):
        rows = _storage_path_rows(
            [device(name=f"naa.{i}", datastores=(f"ds-0{i}",), states=("lostCommunication",), paths=("dead", "dead"),
                    host=f"esx{10 + i}.rainbow.lab") for i in range(5)]
            + [device(name="naa.9", host="esx20.rainbow.lab", stale="notResponding"),
               {"host": "esx30.rainbow.lab", "error": "x"}])
        ask_ = "APD 걸린 장치 있어?"
        full = storage_path_headline(rows, "", ask_)
        self.assertIn("— esx10 ds-00, esx11 ds-01, esx12 ds-02 외 2개.", full)
        one = storage_path_headline(rows, "", ask_, room=len(full) - 1)
        self.assertIn("— esx10 ds-00 외 4개.", one)
        short = storage_path_headline(rows, "", ask_, room=200)
        self.assertEqual(short, "읽은 호스트 5대에서 지금 APD 상태(남은 경로 없음)인 장치 5개 — esx30, esx20 는 지금 값을 읽지 못함. "
                                "스토리지 장치 5개(호스트 5대)의 경로 — ❗ 주의 장치 5개(모든 경로 끊김 5, 장치 상태가 정상이 아님 5). "
                                "esx20 는 마지막으로 받은 값(장치 1개, 위 수에서 뺌). PDL 여부는 이 값에 없음('esx10 PDL 로그').")
        self.assertEqual([vim_client.storage_path_room(c) for c in (800, 1000, 1500, 2800)], [120, 280, 450, 840])

    def test_the_marked_devices_are_named_three_at_most(self):
        rows = _storage_path_rows([device(name=f"naa.{i}", datastores=() if i == 0 else (f"ds-0{i}",), states=("degraded",),
                                          paths=("active", "dead"), host=f"esx0{8 + i % 2}.lab") for i in range(5)])
        line = storage_path_headline(rows)
        self.assertIn("❗ 주의 장치 5개(일부 경로 끊김 5, 장치 상태가 정상이 아님 5) — ", line)
        # A device with no datastore is named by its id; the fourth and fifth are counted.
        self.assertTrue(line.endswith("esx08 naa.0, esx08 ds-02, esx08 ds-04 외 2개."), line)

    def test_pdl_asked_is_told_where_it_is_read(self):
        rows = _storage_path_rows([device(name="a")])
        self.assertIn("PDL(영구 손실) 여부는 이 값에 없음", storage_path_headline(rows, "", "PDL 발생한 디바이스 있어?"))
        self.assertNotIn("PDL", storage_path_headline(rows, "", "스토리지 경로 상태"))

    def test_hosts_not_read_are_named_and_devices_unsure_are_counted(self):
        rows = _storage_path_rows([device(name="a"), device(name="b", states=(), paths=("active",)),
                                   {"host": "esx11.rainbow.lab", "error": "x"}])
        # "None" over the hosts that were read is said as that (Q774-1).
        self.assertEqual(storage_path_headline(rows),
                         "esx08.lab: 스토리지 장치 2개의 경로 — 읽은 호스트에서는 지금은 끊긴 경로 없음, 장치 상태 정상 1개·미확인 1개(끊겼다 붙은 이력은 이 값에 없음)."
                         " 읽지 못한 호스트 1대(esx11).")
        only = _storage_path_rows([{"host": "esx11.rainbow.lab", "error": "x"}])
        self.assertEqual(storage_path_headline(only), "스토리지 경로를 읽지 못함 — 호스트 1대(esx11).")


class TestTheAnswer(unittest.TestCase):

    def test_the_fleet_table_leads_with_the_device_that_lost_paths(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "스토리지 경로 상태 보여줘")
        self.assertEqual(out["used"]["source"], "vsphere-sdk")
        self.assertEqual(out["headline"],
                         "스토리지 장치 12개(호스트 4대)의 경로 — ❗ 주의 장치 1개(일부 경로 끊김 1, 장치 상태가 정상이 아님 1)"
                         " — esx11 rainbow-sr02-ds-02.")
        lines = [ln for ln in out["data"]["table"].split("\n") if ln.startswith("| esx")]
        self.assertEqual(len(lines), 12)
        self.assertEqual(lines[0], "| esx11.rainbow.lab | rainbow-sr02-ds-02 | naa.600a098038314b6d2f5d4e7a4c6a3102 "
                                   "| 4 | 2 | 0 | 2 | ❗ 저하(degraded) · 경로 2개 끊김 |")
        self.assertEqual(out["data"]["table"].count("❗"), 1)

    def test_one_host_is_its_devices_only(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "esx08 스토리지 경로 상태 보여줘")
        self.assertEqual(out["headline"], "esx08.rainbow.lab: 스토리지 장치 3개의 경로 — 지금은 끊긴 경로 없음, 장치 상태 모두 정상(끊겼다 붙은 이력은 이 값에 없음).")
        lines = [ln for ln in out["data"]["table"].split("\n") if ln.startswith("| esx")]
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(ln.startswith("| esx08.rainbow.lab |") for ln in lines))

    def test_a_small_cap_keeps_which_host_and_what_is_wrong(self):
        # Under 1500 the generic fit gave up `host` and `device` first and kept the path counts: rows nobody could place.
        from vcenter_mcp.tools import wire_len
        for cap in (1500, 1000):
            with self.subTest(cap=cap):
                out = ask(demo_dryrun.build(cap=cap), "스토리지 경로 상태 보여줘")
                self.assertLessEqual(wire_len(out), cap)
                self.assertEqual(out["data"]["columns"][:2], ["host", "status"] if cap == 1000 else ["host", "datastore"])
                self.assertIn("status", out["data"]["columns"])
                first = [ln for ln in out["data"]["table"].split("\n") if ln.startswith("| esx")][0]
                self.assertTrue(first.startswith("| esx11.rainbow.lab |") and "❗ 저하(degraded) · 경로 2개 끊김" in first, first)
                # The device the table may have dropped is in the first line.
                self.assertIn("— esx11 rainbow-sr02-ds-02.", out["headline"])

    def test_the_sentences_that_were_answered_with_another_list(self):
        svc = demo_dryrun.build(cap=2800)
        # main: the datastore list, a VM list, no_match.
        for q in ("죽은 스토리지 경로 있어?", "esx08 multipath 상태", "APD 상태인 장치 있어?", "LUN 경로 상태"):
            with self.subTest(q):
                out = ask(svc, q)
                self.assertIn("스토리지 장치", out.get("headline") or "")
                self.assertIn("| paths |", out["data"]["table"].split("\n")[0].replace("경로 수", "paths"))

    def test_a_datastore_or_a_device_named_narrows_the_table(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "rainbow-sr02-ds-02 데이터스토어 경로 상태")
        self.assertIsNone(out.get("error"), out)
        self.assertEqual(out["headline"], "rainbow-sr02-ds-02 — 스토리지 장치 4개(호스트 4대)의 경로 — ❗ 주의 장치 1개"
                                          "(일부 경로 끊김 1, 장치 상태가 정상이 아님 1) — esx11 rainbow-sr02-ds-02.")
        lines = [ln for ln in out["data"]["table"].split("\n") if ln.startswith("| esx")]
        self.assertEqual(len(lines), 4)
        self.assertTrue(all("| rainbow-sr02-ds-02 |" in ln for ln in lines))
        # The model's `name` argument instead of the sentence.
        named = ask(svc, "데이터스토어 경로 상태", name="rainbow-sr01-ds-01")
        self.assertEqual(len([ln for ln in named["data"]["table"].split("\n") if ln.startswith("| esx")]), 4)
        self.assertIn("끊긴 경로 없음", named["headline"])
        # A device id, with no storage word beside it.
        dev = ask(svc, "naa.600a098038314b6d2f5d4e7a4c6a3102 경로 상태")
        self.assertTrue(dev["headline"].startswith("naa.600a098038314b6d2f5d4e7a4c6a3102 — 스토리지 장치 4개(호스트 4대)의 경로"))
        # A name that is none of the three: said so, not "no host".
        miss = ask(svc, "스토리지 경로 상태", name="no-such-ds-99")
        self.assertEqual(miss.get("error"), "not_found")
        self.assertIn("호스트·데이터스토어·장치가 스토리지 경로 표에 없습니다", miss.get("headline") or "")
        # By its name alone, and with the host beside it: both narrow (Q774r2-4).
        alone = ask(svc, "rainbow-sr02-ds-02 경로 상태")
        self.assertEqual(len([ln for ln in alone["data"]["table"].split("\n") if ln.startswith("| esx")]), 4)
        for q in ("esx11 의 rainbow-sr02-ds-02 데이터스토어 경로 상태", "esx11 rainbow-sr02-ds-02 경로 상태"):
            with self.subTest(q):
                one = [ln for ln in ask(svc, q)["data"]["table"].split("\n") if ln.startswith("| esx")]
                self.assertEqual(len(one), 1, one)
                self.assertTrue(one[0].startswith("| esx11.rainbow.lab | rainbow-sr02-ds-02 |"))
        # Q774r3-1: a name alone is taken only when it is a datastore or a host of this vCenter. A VM's disk and
        # snapshot questions stay the VM's -- they were answered "이름을 확인해 주세요".
        self.assertEqual(ask(svc, "bvx-testvm01 디스크 경로 문제")["headline"], "bvx-testvm01 디스크 1개입니다.")
        self.assertEqual(ask(svc, "bvx-testvm01 스냅샷 경로 상태")["headline"], "bvx-testvm01에는 스냅샷이 없습니다.")
        for q in ("bvx-testvm01 에서 bvx-testvm02 까지 경로 문제 있어?", "bvx-testvm01 경로 상태", "pg-vlan-100 경로 상태",
                  "esx11.rainbow.lab 관리 경로 상태", "esx11.rainbow.lab 업그레이드 경로 문제", "ks-vcs7 인증서 경로 문제"):
            with self.subTest(q):
                out = ask(svc, q)
                self.assertNotIn("스토리지 장치", str(out.get("headline") or ""))
                self.assertNotIn("스토리지 경로 표에 없습니다", str(out.get("headline") or ""))
        self.assertEqual(len([ln for ln in ask(svc, "rainbow-sr02-ds-02 경로 괜찮아?")["data"]["table"].split("\n")
                              if ln.startswith("| esx")]), 4)
        # The names are not read for a sentence taken by its own words.
        seen = []
        kept = svc.vim.collect_map

        async def counted(kind, properties):
            seen.append(kind)
            return await kept(kind, properties)
        svc.vim.collect_map = counted
        ask(svc, "스토리지 경로 상태 보여줘")
        ask(svc, "rainbow-sr02-ds-02 데이터스토어 경로 상태")
        self.assertNotIn("Datastore", seen)
        svc.vim.collect_map = kept
        # Two names: only the refine narrows these (Q774r2-5).
        two = ask(svc, "rainbow-sr01-ds-01, rainbow-sr02-ds-02 데이터스토어 경로 상태")
        self.assertEqual(len([ln for ln in two["data"]["table"].split("\n") if ln.startswith("| esx")]), 8)
        # Refining alone: the rows of what the sentence names, every row when it names none.
        shaped = _storage_path_rows([device(name="naa.1", datastores=("ds-01",)), device(name="naa.2", datastores=("ds-02",))])
        self.assertEqual([r["device"] for r in vim_client.storage_path_refine(shaped, "ds-02 경로 상태")], ["naa.2"])
        self.assertEqual(len(vim_client.storage_path_refine(shaped, "ds-020 경로 상태")), 2)
        self.assertEqual(len(vim_client.storage_path_refine(shaped, "스토리지 경로 상태")), 2)

    def test_a_device_state_sentence_reaches_the_table(self):
        svc = demo_dryrun.build(cap=2800)
        # main: the datastore list x2, no_match x2 (Q774-3).
        for q in ("스토리지 장치 상태 보여줘", "스토리지 디바이스 상태 확인", "LUN 상태 보여줘", "vmhba 경로 상태"):
            with self.subTest(q):
                self.assertTrue(str(ask(svc, q).get("headline") or "").startswith("스토리지 장치 12개(호스트 4대)의 경로 — "))
        self.assertEqual(ask(svc, "데이터스토어 경로 알려줘")["headline"], "데이터스토어 6개를 표시합니다.")

    def test_how_many_paths_is_in_the_summary(self):
        out = ask(demo_dryrun.build(cap=2800), "esx11 스토리지 경로 상태 보여줘")
        self.assertEqual(out["headline"].split(" — ")[0], "esx11.rainbow.lab: 스토리지 장치 3개의 경로")
        counts = storage_path_counts(_storage_path_rows([r for r in asyncio.run(demo_dryrun.Vim().collect_storage_paths())
                                                         if r["host"].startswith("esx11")]))
        self.assertEqual((counts["devices"], counts["paths"], counts["active"], counts["standby"], counts["dead"]),
                         (3, 9, 5, 2, 2))

    def test_thirty_hosts_fit_from_a_cap_of_1000_up(self):
        from vcenter_mcp.tools import wire_len
        raw = []
        for h in range(30):
            host = f"esx{h + 1:02d}.rainbow.lab"
            if h == 29:
                raw.append({"host": host, "error": "storage information not returned (connection state: notResponding)"})
                continue
            for d in range(4):
                lost, some = (h, d) in ((3, 1), (9, 2)), h % 7 == 2 and d == 3
                raw.append(device(name=f"naa.600a098038314b6d2f5d4e7a4c6a31{d:02d}", host=host,
                                  datastores=(f"rainbow-sr0{d}-ds-0{d}",),
                                  states=("lostCommunication",) if lost else ("degraded",) if some else ("ok",),
                                  paths=("dead",) * 4 if lost else ("active", "dead", "active", "dead") if some
                                  else ("active", "active", "standby", "standby"),
                                  **({"stale": "notResponding"} if h == 28 else {})))

        async def many(self=None):
            return raw
        kept = demo_dryrun.Vim.collect_storage_paths
        demo_dryrun.Vim.collect_storage_paths = many
        try:
            for q in ("스토리지 경로 상태 보여줘", "APD 걸린 장치 있어?"):
                for cap in (1000, 1200, 1500, 2800):
                    with self.subTest(q=q, cap=cap):
                        out = ask(demo_dryrun.build(cap=cap), q, limit=15)
                        self.assertLessEqual(wire_len(out), cap)
                        self.assertIn("❗ 주의 장치 6개(모든 경로 끊김 2, 일부 경로 끊김 4, 장치 상태가 정상이 아님 6)", out["headline"])
                        self.assertIn("esx30", out["headline"])
        finally:
            demo_dryrun.Vim.collect_storage_paths = kept

    def test_what_to_ask_next_is_about_the_marked_device(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "스토리지 경로 상태 보여줘")
        self.assertEqual(out["next"], ["esx11 스토리지 경로 상태 보여줘", "esx11 APD 로그 보여줘"])
        self.assertTrue(asks_storage_paths(out["next"][0]))
        self.assertFalse(asks_storage_paths(out["next"][1]))          # the log search's
        # Already that host's table: not offered again.
        one = ask(svc, "esx11 스토리지 경로 상태 보여줘")["next"]
        self.assertEqual(one[0], "esx11 APD 로그 보여줘")
        self.assertNotIn("esx11 스토리지 경로 상태 보여줘", one)
        # Nothing marked: the generic follow-ups stay.
        self.assertFalse([n for n in ask(svc, "esx08 스토리지 경로 상태 보여줘").get("next") or [] if "로그" in n])
        # The host of the device nothing reaches, before another marked one (Q774r2-6); a host not read when nothing
        # is marked.
        rows = _storage_path_rows([device(name="a", states=("ok", "degraded")),
                                   device(name="b", host="esx09.lab", states=("lostCommunication",), paths=("dead", "dead"))])
        self.assertEqual(vim_client.storage_path_chips(rows), ["esx09 스토리지 경로 상태 보여줘", "esx09 APD 로그 보여줘"])
        blind = _storage_path_rows([device(name="a"), {"host": "esx09.rainbow.lab", "error": "x"}])
        self.assertEqual(vim_client.storage_path_chips(blind), ["esx09 스토리지 경로 상태 보여줘", "esx09 상태 보여줘"])

    def test_the_neighbours_keep_their_answers(self):
        svc = demo_dryrun.build(cap=2800)
        self.assertEqual(ask(svc, "데이터스토어 목록 보여줘")["headline"], "데이터스토어 6개를 표시합니다.")
        self.assertNotIn("스토리지 장치", str(ask(svc, "APD 가 뭐야").get("headline") or ""))


class TestQaRound4(unittest.TestCase):
    """#774 QA round 4."""

    def healthy(self):
        return _storage_path_rows([device(name="a"), device(name="b", host="esx09.lab")])

    def test_none_and_normal_are_said_of_now_whatever_the_sentence(self):
        # Q774r4-1: a list of past words missed "자주", "었었", "주말에", "this morning" a third time. The claim says
        # its own time, so a sentence the list does not know still reads "now" and no more.
        rows = self.healthy()
        for q in ("스토리지 경로 자주 끊겨?", "스토리지 경로가 자주 끊기는 호스트 있어?", "간헐적으로 스토리지 경로 끊겨",
                  "스토리지 경로 계속 끊겨?", "한동안 스토리지 경로 끊겼었어", "dead paths intermittently",
                  "스토리지 경로 끊겼었어?", "스토리지 경로 장애 발생했었나", "재부팅 후에 스토리지 경로 끊겼었어?",
                  "스토리지 경로 끊김 발생한 적", "금주 스토리지 경로 상태", "월요일에 스토리지 경로 끊겼어?",
                  "주말에 스토리지 경로 끊겼어?", "밤사이 스토리지 경로 끊겼어?", "작년 스토리지 경로 상태",
                  "11/20 스토리지 경로 상태", "this morning dead path", "did storage paths ever go down",
                  "dead path in the last 24 hours", "스토리지 경로 상태 보여줘", "어제 밤 dead path 있었어?"):
            with self.subTest(q):
                line = storage_path_headline(rows, "", q)
                self.assertIn("지금은 끊긴 경로 없음, 장치 상태 모두 정상(끊겼다 붙은 이력은 이 값에 없음).", line)
                self.assertNotIn(" — 끊긴 경로 없음", line)
        for q in ("APD 자주 걸려?", "APD 걸렸었어?", "APD 상태인 장치 있어?"):
            with self.subTest(q):
                self.assertTrue(storage_path_headline(rows, "", q).startswith("지금 APD 상태(남은 경로 없음)인 장치 없음. "))
        # Short of room the note goes and "지금은" stays; under the smallest caps the note is not said at all.
        many = _storage_path_rows([device(name=f"naa.{i}", host=f"esx{i:02d}.lab") for i in range(1, 9)]
                                  + [{"host": f"esx{i}.rainbow.lab", "error": "x"} for i in range(20, 32)])
        tight = storage_path_headline(many, "", "스토리지 경로 자주 끊겨?", room=120)
        self.assertIn("읽은 호스트에서는 지금은 끊긴 경로 없음, 장치 상태 모두 정상.", tight)
        small = storage_path_headline(rows, "", "스토리지 경로 자주 끊겨?", room=vim_client.storage_path_room(1000))
        self.assertTrue(small.endswith("지금은 끊긴 경로 없음, 장치 상태 모두 정상."), small)
        # A lost host's last values are not "now".
        gone = _storage_path_rows([device(name="a", host="esx09.rainbow.lab", stale="notResponding")])
        self.assertNotIn("지금은", storage_path_headline(gone, "esx09", "esx09 스토리지 경로 자주 끊겨?"))
        # Through the service, on a host with nothing wrong.
        out = ask(demo_dryrun.build(cap=2800), "esx08 스토리지 경로 자주 끊겨?")
        self.assertIn("지금은 끊긴 경로 없음", out["headline"])

    def test_a_name_takes_the_sentence_only_when_nothing_else_is_said(self):
        # Q774r4-2: a list of refused words let "전원 경로", "network path", "폴더 경로", "코어덤프 경로" through. The
        # reading is now what is allowed: the names, the path word, a condition, the words that ask.
        rule = vim_client._storage_path_rule
        for q in ("rainbow-sr02-ds-02 경로 상태", "rainbow-sr02-ds-02 경로 문제", "'RAINBOW-SR02-DS-02' 의 path 상태",
                  "esx11.rainbow.lab 경로 down 있어?", "esx11.rainbow.lab 경로 정상이야?", "rainbow-sr02-ds-02 경로 괜찮아?",
                  "esx11.rainbow.lab 이중화 경로 상태", "esx11 rainbow-sr02-ds-02 경로 상태",
                  "esx11.rainbow.lab 호스트 경로 문제 있는지 확인해줘", "rainbow-sr02-ds-02 경로 어제 끊겼어?"):
            with self.subTest(q):
                self.assertEqual(rule(q), "name")
                self.assertEqual(rule(q + " vm"), "name")                 # the hint tools.py appends for a named sentence
        for q in ("esx11.rainbow.lab 전원 경로 상태", "esx11.rainbow.lab network path 상태", "rainbow-sr02-ds-02 폴더 경로 정상이야?",
                  "esx11.rainbow.lab ping 경로 문제", "esx11.rainbow.lab 코어덤프 경로 상태", "esx11.rainbow.lab scratch 경로 상태",
                  "esx11.rainbow.lab 패치 경로 문제", "esx11.rainbow.lab HA 하트비트 경로 상태", "rainbow-sr02-ds-02 ISO 경로 상태",
                  "rainbow-sr02-ds-02 URL 경로 상태", "rainbow-sr02-ds-02 업로드 경로 문제", "rainbow-sr02-ds-02 데이터 경로 상태",
                  "rainbow-sr02-ds-02 복제 경로 상태", "rainbow-sr02-ds-02 vmfs 경로 상태", "esx11.rainbow.lab 다운로드 경로 상태",
                  "bvx-testvm01 디스크 경로 문제", "ks-edge-01 라우팅 경로 상태", "esx11.rainbow.lab 에서 bvx-testvm02 까지 경로 문제 있어?"):
            with self.subTest(q):
                self.assertEqual(rule(q), "")
                self.assertFalse(asks_storage_paths(q))
        svc = demo_dryrun.build(cap=2800)
        # The two that main answered rightly are main's again.
        self.assertEqual(ask(svc, "esx11.rainbow.lab network path 상태")["headline"], "네트워크 5개를 표시합니다.")
        self.assertNotIn("스토리지 장치", str(ask(svc, "esx11.rainbow.lab 전원 경로 상태")))
        self.assertIn("스토리지 장치 3개의 경로", ask(svc, "esx11.rainbow.lab 경로 문제 있어?")["headline"])

    def test_a_datastore_no_scsi_device_backs_is_not_a_wrong_name(self):
        # Q774r4-3: the vSAN datastore -- the first name anyone gives on a VCF -- was answered "이름을 확인해 주세요".
        svc = demo_dryrun.build(cap=2800)
        for q, kw in (("rainbow-sr00-ds-00 경로 상태", {}), ("rainbow-sr00-ds-00 데이터스토어 경로 상태", {}),
                      ("스토리지 경로 상태", {"name": "rainbow-sr00-ds-00"})):
            with self.subTest(q):
                out = ask(svc, q, **kw)
                self.assertIsNone(out.get("error"), out)
                self.assertEqual(out["headline"], "'rainbow-sr00-ds-00' 은 이 vCenter 의 vSAN 데이터스토어입니다 — 스토리지 경로 표는 "
                                                  "SCSI 장치와 그 위의 VMFS 데이터스토어만 담아 이 데이터스토어의 줄이 없습니다"
                                                  "(이름이 틀린 것이 아님).")
                self.assertEqual(out["next"], ["데이터스토어 목록 보여줘", "스토리지 경로 상태 보여줘"])
        # A VMFS datastore with no row: said as that, not as another kind.
        vmfs = ask(svc, "rainbow-sr04-ds-04 경로 상태")
        self.assertIsNone(vmfs.get("error"))
        self.assertIn("VMFS 데이터스토어이지만 스토리지 경로 표에 줄이 없습니다 — 이 데이터스토어를 받치는 장치를 어느 호스트에서도 "
                      "찾지 못했습니다", vmfs["headline"])
        # A name that is no datastore, and a vCenter whose datastores cannot be read: the plain not_found.
        self.assertEqual(ask(svc, "스토리지 경로 상태", name="no-such-ds-99").get("error"), "not_found")
        kept = svc.vim.collect_map

        async def broken(kind, properties):
            raise RuntimeError("down")
        svc.vim.collect_map = broken
        try:
            with self.assertLogs("vcenter_mcp.tools", level="INFO") as seen:
                miss = ask(svc, "rainbow-sr00-ds-00 데이터스토어 경로 상태")
            self.assertEqual(miss.get("error"), "not_found")
            self.assertTrue(any("the datastores were not read (RuntimeError)" in ln for ln in seen.output))
        finally:
            svc.vim.collect_map = kept

    def test_which_names_of_the_inventory_a_sentence_says(self):
        # Q774r4-4: the matching had no test. Case, whole words, a host by its short name -- and not another FQDN
        # that starts the same way ("esx11.corp.lab" was taken and then answered "이름을 확인해 주세요").
        names = ["rainbow-sr02-ds-02", "esx11.rainbow.lab", "ks-esx01.corp.lab"]
        found = vim_client.storage_path_names_in
        for q, want in (("RAINBOW-SR02-DS-02 경로 상태", ["rainbow-sr02-ds-02"]), ("'rainbow-sr02-ds-02'의 경로", ["rainbow-sr02-ds-02"]),
                        ("ks-esx01 경로 상태", ["ks-esx01.corp.lab"]), ("ESX11.RAINBOW.LAB 경로 상태", ["esx11.rainbow.lab"]),
                        ("esx11 경로 상태.", ["esx11.rainbow.lab"]), ("esx11. 경로 상태", ["esx11.rainbow.lab"]),
                        ("rainbow-sr02-ds-022 경로 상태", []), ("xrainbow-sr02-ds-02 경로 상태", []), ("rainbow-sr02-ds 경로 상태", []),
                        ("esx1 경로 상태", []), ("esx11.corp.lab 경로 상태", []), ("esx11.rainbow 경로 상태", []),
                        ("ks-esx01.rainbow.lab 경로 상태", [])):
            with self.subTest(q):
                self.assertEqual(found(q, names), want)
        svc = demo_dryrun.build(cap=2800)
        for q in ("esx11.corp.lab 경로 상태", "esx11.rainbow 경로 상태"):
            with self.subTest(q):
                self.assertEqual(ask(svc, q).get("error"), "no_match")
        # Q774r4-5: the names could not be read -- not taken, and the log says why.
        kept = svc.vim.collect_map

        async def broken(kind, properties):
            raise RuntimeError("down")
        svc.vim.collect_map = broken
        try:
            with self.assertLogs("vcenter_mcp.tools", level="INFO") as seen:
                out = ask(svc, "rainbow-sr02-ds-02 경로 상태")
            self.assertEqual(out.get("error"), "no_match")
            self.assertTrue(any("names were not read (RuntimeError)" in ln for ln in seen.output), seen.output)
        finally:
            svc.vim.collect_map = kept


class TestWithTheDocumentsLoaded(unittest.TestCase):
    """159 has the KB loaded and the unit tests above do not: "스토리지 경로 자주 끊겨?" answered the table here and an
    article about CNS volumes there (#774, the 159 run of 11-22)."""

    @classmethod
    def setUpClass(cls):
        from test_chip_rest_section_552 import service
        cls.service = staticmethod(service)

    def source(self, question):
        out = ask(self.service(), question)
        return str(out.get("source") or (out.get("used") or {}).get("source") or out.get("error") or ""), out

    def test_a_question_or_a_state_asked_of_the_paths_is_the_table(self):
        for q in ("스토리지 경로 자주 끊겨?", "스토리지 경로 계속 끊겨?", "esx08 스토리지 경로 자주 끊겨?", "show storage path status",
                  "rainbow-sr02-ds-02 경로 괜찮아?", "스토리지 경로 상태 보여줘", "죽은 스토리지 경로 있어?", "어제 밤 dead path 있었어?",
                  "APD 상태인 장치 있어?", "LUN 상태 보여줘"):
            with self.subTest(q):
                source, out = self.source(q)
                self.assertEqual(source, "vsphere-sdk", out.get("headline"))
                self.assertIn("스토리지 장치", out["headline"])
        calm = ask(self.service(), "esx08 스토리지 경로 자주 끊겨?")
        self.assertIn("지금은 끊긴 경로 없음, 장치 상태 모두 정상(끊겼다 붙은 이력은 이 값에 없음).", calm["headline"])

    def test_a_symptom_told_and_a_how_to_keep_their_documents(self):
        # No question and no state word: told as it stands, it is the article's, as before this sweep existed.
        for q in ("스토리지 경로 끊김", "esx08 스토리지 경로 끊겨", "간헐적으로 스토리지 경로 끊겨", "최근 24시간 스토리지 경로 끊김",
                  # How to, what it means, what it would do: not this sweep's sentences at all.
                  "스토리지 경로 상태 확인 방법", "APD 가 뭐야?", "스토리지 경로 하나 죽으면 어떤 영향?", "APD 상태 트러블슈팅"):
            with self.subTest(q):
                source, out = self.source(q)
                self.assertNotEqual(source, "vsphere-sdk", out.get("headline"))
                self.assertNotIn("스토리지 장치", str(out.get("headline") or ""))

    def test_which_sentences_ask_the_state(self):
        own = vim_client.storage_paths_own
        for q in ("스토리지 경로 자주 끊겨?", "show storage path status", "경로 현황", "path health", "스토리지 경로 상태 어떻게 돼 있어?",
                  "어제 밤 dead path 있었어?", "최근 24시간 스토리지 경로 끊겼어?", "esx08 경로 자주 끊겨?"):
            with self.subTest(q):
                self.assertTrue(own(q))
        for q in ("스토리지 경로 끊김", "스토리지 경로 상태 확인 방법", "스토리지 경로 왜 끊겨?", "APD 상태 트러블슈팅", "statement of work"):
            with self.subTest(q):
                self.assertFalse(own(q))
        # Only a sweep that reads its own sentences: the others keep sweep_beats_kb alone.
        owning = [f.key for f in vim_client.FLEET_QUERIES if f.owns_sentence]
        self.assertIn(KEY, owning)
        self.assertFalse({"host_uplinks", "vm_snapshots", "host_info"} & set(owning))


class TestQaRound5(unittest.TestCase):
    """#774 QA round 5 (all P3)."""

    def test_a_name_with_a_word_of_the_past_or_of_how_often_is_taken(self):
        # Q774r5-1: the past words were cut out of the sentence and what was left of them ("어", "주") was no known word.
        rule = vim_client._storage_path_rule
        for q in ("esx11.rainbow.lab 경로 문제 있었어?", "esx11.rainbow.lab 경로 지난주 상태", "rainbow-sr02-ds-02 경로 문제 있었어?",
                  "esx11.rainbow.lab 경로 자주 문제 있어?", "rainbow-sr02-ds-02 경로 간헐적으로 문제 있어?", "rainbow-sr02-ds-02 경로 문제 있었던 적 있어?",
                  "rainbow-sr02-ds-02 경로 11월 20일 상태", "rainbow-sr02-ds-02 경로 최근 24시간 끊겼어?"):
            with self.subTest(q):
                self.assertEqual(rule(q), "name")
        for q in ("esx11.rainbow.lab 전원 경로 문제 있었어?", "rainbow-sr02-ds-02 폴더 경로 지난주 상태", "esx11.rainbow.lab 경로 자주 바뀌어?"):
            with self.subTest(q):
                self.assertEqual(rule(q), "")
        out = ask(demo_dryrun.build(cap=2800), "rainbow-sr02-ds-02 경로 문제 있었어?")
        self.assertTrue(out["headline"].startswith("이 표는 지금 값입니다 — 지난 끊김은 호스트 이벤트·로그('esx11 APD 로그'). "
                                                   "rainbow-sr02-ds-02 — 스토리지 장치 4개"), out["headline"][:120])

    def test_over_a_lost_hosts_last_values_the_past_notice_does_not_say_now(self):
        # Q774r5-2: "이 표는 지금 값입니다" and, right after it, "지금 값을 읽지 못함 — 아래는 마지막으로 받은 값".
        gone = _storage_path_rows([device(name="a", host="esx11.rainbow.lab", stale="notResponding")])
        line = storage_path_headline(gone, "esx11", "esx11 어제 스토리지 경로 끊겼어?")
        self.assertTrue(line.startswith("지난 끊김은 호스트 이벤트·로그('esx11 APD 로그'). esx11 는 vCenter 와 연결이 끊겨 지금 값을 "
                                        "읽지 못함 — 아래는 마지막으로 받은 값. "), line)
        self.assertNotIn("이 표는 지금 값입니다", line)
        self.assertNotIn("지금은", line)

    def test_a_vmfs_datastore_with_no_row_beside_a_host_not_read(self):
        # Q774r5-3: the reason given changes when a host was not read -- the device may be that host's.
        kept = demo_dryrun.Vim.collect_storage_paths

        async def with_one_unread(self=None):
            return list(await kept(demo_dryrun.Vim())) + [{"host": "esx09x.rainbow.lab", "error": "storage information not returned"}]
        demo_dryrun.Vim.collect_storage_paths = with_one_unread
        try:
            out = ask(demo_dryrun.build(cap=2800), "rainbow-sr04-ds-04 경로 상태")
        finally:
            demo_dryrun.Vim.collect_storage_paths = kept
        self.assertIsNone(out.get("error"), out)
        self.assertEqual(out["headline"], "'rainbow-sr04-ds-04' 은 이 vCenter 의 VMFS 데이터스토어이지만 스토리지 경로 표에 줄이 없습니다 — "
                                          "읽지 못한 호스트 1대(esx09x)의 장치일 수 있습니다(이름이 틀린 것이 아님).")


class TestQaRound6(unittest.TestCase):
    """#774 QA round 6: with the documents loaded, a document question in words the how-to list did not have was the
    table (r6-1); the table's own "주의 장치" asked back was the datastore list (r6-2)."""

    @classmethod
    def setUpClass(cls):
        from test_chip_rest_section_552 import service
        cls.service = staticmethod(service)

    def table(self, question, loaded=True):
        out = ask(self.service() if loaded else demo_dryrun.build(cap=2800), question)
        return "스토리지 장치" in str(out.get("headline") or ""), out

    def test_a_document_question_in_other_words_keeps_its_document(self):
        # Q774r6-1: each of these was an article at the merge base and the path table at 854be45.
        for q in ("storage path health best practice?", "storage path status troubleshooting?", "스토리지 경로 상태 베스트 프랙티스?",
                  "storage path health best practices", "storage path status best practice", "storage path state recommendations?",
                  "storage path health recommended settings?", "storage path status documentation?", "multipath health best practice?",
                  "dead path best practice?", "스토리지 경로 상태 베스트프랙티스"):
            with self.subTest(q):
                table, out = self.table(q)
                self.assertFalse(table, out.get("headline"))
                self.assertEqual(str(out.get("source") or ""), "kb", out)
                self.assertFalse(vim_client.storage_paths_own(q))
                self.assertFalse(vim_client.asks_storage_paths(q))

    def test_a_word_the_sweep_does_not_know_leaves_the_sentence_to_the_documents(self):
        own = vim_client.storage_paths_own
        # The rule, not a list of how-to words: any word this sweep does not know.
        for q in ("스토리지 경로 상태 아무말?", "storage path status whatever?", "스토리지 경로 상태 best-practice?", "스토리지 경로 상태 점검 3가지?",
                  "스토리지 경로 상태 체크리스트?", "스토리지 경로 상태 알려진 문제?", "스토리지 경로 끊기면 어떻게 돼?", "스토리지 경로 상태 어떻게 확인해?",
                  "APD 상태란?", "스토리지 경로 상태 기본값은?", "우리 스토리지 경로 왜 자주 끊겨?", "스토리지 경로 상태 어디서 봐?",
                  "스토리지 경로 상태 뭐야?", "스토리지 경로 테스트?", "how do we check storage path status?", "스토리지 경로 상태 기준?"):
            with self.subTest(q):
                self.assertFalse(own(q))
        # Whose it is, since when and how much put no question of their own into the sentence: without these words
        # known, "우리 스토리지 경로 괜찮아?" went back to the article the 159 run failed on (KB 313416).
        for q in ("우리 스토리지 경로 괜찮아?", "스토리지 경로 요즘 자주 끊겨?", "운영 클러스터 스토리지 경로 자주 끊겨?", "스토리지 경로 아직도 끊겨?",
                  "do we have any dead paths?", "호스트들 스토리지 경로 괜찮아?"):
            with self.subTest(q):
                self.assertTrue(own(q))
                table, out = self.table(q)
                self.assertTrue(table, out.get("headline") or out)
        # A name is a word with a digit or a dot in it; a hyphen alone makes none.
        from vcenter_mcp.vim_client import says_only
        none = lambda word: False                                              # noqa: E731
        for q, said in (("esx08 rainbow-sr02-ds-02 esx.rainbow.lab naa.600a0b80 vmnic3 있어?", True), ("7일 24시간 2개가 있어?", True),
                        ("best-practice 있어?", False), ("trouble-shooting 있어?", False), ("3가지 있어?", False)):
            with self.subTest(q):
                self.assertEqual(says_only(q, none), said)

    def test_the_tables_own_words_asked_back_are_the_table(self):
        # Q774r6-2: 주의 · 권장 · 순서 · 단계 · 모범 are how-to words of the documents' list, and words of this table.
        for q in ("스토리지 경로 주의 장치 있어?", "스토리지 경로 주의 장치만 보여줘", "esx11 스토리지 경로 주의 장치", "주의 필요한 스토리지 경로 있어?",
                  "스토리지 장치 중 주의 상태인 것", "스토리지 경로 ❗ 주의 장치 목록", "권장 경로 2개 미만인 LUN 보여줘", "권장 경로 수보다 적은 장치 있어?",
                  "스토리지 경로 상태 단계별로 보여줘", "스토리지 경로 상태 순서대로 보여줘", "스토리지 경로 상태 모범 기준 맞는지 봐줘"):
            for loaded in (True, False):
                with self.subTest(q, loaded=loaded):
                    table, out = self.table(q, loaded)
                    self.assertTrue(table, out.get("headline") or out)
        # What is recommended or to be careful of stays out, with or without the documents.
        for q in ("스토리지 경로 주의사항", "스토리지 경로 구성 주의점 알려줘", "스토리지 경로 권장 구성 보여줘", "스토리지 경로 모범 사례 알려줘",
                  "APD 상태 트러블슈팅", "스토리지 경로 상태 워크어라운드 있어?"):
            with self.subTest(q):
                self.assertFalse(vim_client.asks_storage_paths(q))

    def test_a_host_by_its_short_name_and_a_path(self):
        # Q774r6-3: "esx08 경로 자주 끊겨?" went to "Extract Fleet VIP Address Configuration" with the documents loaded.
        for q in ("esx08 경로 자주 끊겨?", "esx11 경로 괜찮아?", "esx11 경로 상태?", "esx11 경로 계속 끊겨?"):
            for loaded in (True, False):
                with self.subTest(q, loaded=loaded):
                    table, out = self.table(q, loaded)
                    self.assertTrue(table, out.get("headline") or out)
                    self.assertTrue(out["headline"].startswith(q.split()[0] + ".rainbow.lab: 스토리지 장치 3개의 경로"), out["headline"][:60])
        # Not a host or a datastore of this vCenter: left where it went.
        for q in ("esx99 경로 괜찮아?", "t0 경로 상태", "vmnic0 경로 상태?", "bvx-testvm01 경로 괜찮아?"):
            with self.subTest(q):
                self.assertFalse(self.table(q)[0])
                self.assertFalse(self.table(q, False)[0])

    def test_what_a_state_is_or_where_it_is_looked_up_is_not_the_table(self):
        # Q774r6-4: "APD 상태란?" was answered "지금 APD 상태(남은 경로 없음)인 장치 없음".
        for q in ("APD 상태란?", "APD 상태 타임아웃 값은?", "PDL 상태 감지 조건은?", "스토리지 경로 상태 관련 known issue?",
                  "VCF 9.1 스토리지 경로 상태 알려진 문제?", "스토리지 경로 상태를 vSphere Client 에서 어디서 봐?", "multipath status explained?",
                  "storage path state explained", "스토리지 경로 상태 정의?", "스토리지 경로 상태 종류?", "스토리지 경로 상태 FAQ?",
                  "스토리지 경로 상태 참고 자료?", "storage path state timeout value?"):
            with self.subTest(q):
                self.assertFalse(vim_client.asks_storage_paths(q))
                self.assertFalse(self.table(q)[0])
        # Where it broke is asked of this environment.
        for q in ("스토리지 경로 어디서 끊겼어?", "APD 상태인 장치 있어?", "스토리지 경로 상태 보여줘"):
            with self.subTest(q):
                self.assertTrue(vim_client.asks_storage_paths(q))


class TestQaRound7(unittest.TestCase):
    """#774 QA round 7: the polite endings and the commonest adverbs were words the sweep did not know, and with the
    documents loaded "스토리지 경로 자주 끊겨요?" went back to the article about CNS volumes (r7-1)."""

    @classmethod
    def setUpClass(cls):
        from test_chip_rest_section_552 import service
        cls.service = staticmethod(service)

    def table(self, question, loaded=True):
        out = ask(self.service() if loaded else demo_dryrun.build(cap=2800), question)
        return "스토리지 장치" in str(out.get("headline") or ""), out

    def test_asked_politely_or_with_an_adverb_it_is_still_the_table(self):
        # Q774r7-1: each of these was the table at 854be45 and KB 313416 (or 318850) at a2f790e.
        for q in ("스토리지 경로 자주 끊겨요?", "스토리지 경로 괜찮나요?", "esx08 스토리지 경로 끊겨요?", "요즘 스토리지 경로 자주 끊겨요?",
                  "스토리지 경로 괜찮습니까?", "스토리지 경로 툭하면 끊겨?", "스토리지 경로 매일 끊겨?", "재부팅 후 스토리지 경로 끊겨?",
                  "패치 이후 스토리지 경로 끊김 있었어?", "스토리지 경로 끊겼어요?", "펌웨어 교체한 뒤로 스토리지 경로 괜찮아?",
                  "어제 오후에 스토리지 경로 끊겼어?", "스토리지 경로 제일 많이 끊긴 호스트 어디야?", "스토리지 경로 상태 확인 부탁드립니다"):
            with self.subTest(q):
                self.assertTrue(vim_client.storage_paths_own(q))
                table, out = self.table(q)
                self.assertTrue(table, out.get("headline") or out)

    def test_every_ending_a_state_is_asked_in(self):
        # The endings are written once (vim_client.said), not verb by verb: none can be missing for one verb alone.
        own = vim_client.storage_paths_own
        asked = {"끊기다": ("끊겨", "끊겨요", "끊겼어", "끊겼어요", "끊겼나요", "끊겼습니까", "끊겼었어", "끊기나요", "끊기는지", "끊기죠",
                           "끊깁니까", "끊길까요", "끊긴 거야", "끊긴 건가요", "끊어졌어요", "끊어졌나요", "끊어집니까"),
                 "괜찮다": ("괜찮아", "괜찮아요", "괜찮나요", "괜찮습니까", "괜찮은가요", "괜찮은지", "괜찮죠", "괜찮을까요", "괜찮았어요"),
                 "있다": ("문제 있어", "문제 있어요", "문제 있나요", "문제 있습니까", "문제 있었어요", "문제 있었나요", "문제 있는지", "문제 있죠",
                         "문제 없나요", "문제 없습니까", "문제없나요", "이상 없어요", "이상없습니까"),
                 "이다": ("정상이야", "정상이에요", "정상인가요", "정상입니까", "정상인지", "정상이죠", "문제야", "문제인가요", "장애예요"),
                 "되다·하다": ("다운됐어요", "다운됐나요", "다운됐습니까", "다운되나요", "다운됩니까", "죽었어요", "죽었나요", "문제 발생했나요",
                            "장애 발생했습니까", "장애 났어요", "장애 났나요")}
        for verb, forms in asked.items():
            for form in forms:
                with self.subTest(verb=verb, form=form):
                    self.assertTrue(own(f"스토리지 경로 {form}?"))
        # What is no such ending is another question: a condition, a purpose, a reason, a noun made of the word.
        for form in ("끊기면", "끊기려면", "끊겨서", "끊길 때", "끊기는 이유", "끊김 해결", "괜찮으면", "괜찮아지려면", "문제 있으면",
                     "다운되면", "다운타임", "상태란", "정상화", "정상 범위", "문제점", "문제 해결", "장애조치", "발생 원인", "죽으면"):
            with self.subTest(form=form):
                self.assertFalse(own(f"스토리지 경로 {form}?"))

    def test_what_happened_before_says_when_and_asks_nothing(self):
        own = vim_client.storage_paths_own
        for q in ("재부팅 후 스토리지 경로 끊겨?", "재부팅후 스토리지 경로 끊겨?", "패치 이후 스토리지 경로 괜찮아?", "펌웨어 교체한 뒤로 스토리지 경로 괜찮아?",
                  "HBA 드라이버 업데이트 후 스토리지 경로 괜찮아?", "any dead paths last night?", "storage path status yesterday afternoon"):
            with self.subTest(q):
                self.assertTrue(own(q))
        for q in ("재부팅 후 스토리지 경로 복구 방법?", "스토리지 경로 설정 후 확인 방법?", "패치 후 스토리지 경로 끊김 known issue 있나요?",
                  "스토리지 경로 끊긴 후 조치?", "업그레이드 전 스토리지 경로 점검 항목?", "이전 버전 스토리지 경로 상태?", "오후 스토리지 경로 정책?",
                  "스토리지 경로 상태 어디서 확인해?"):
            with self.subTest(q):
                self.assertFalse(own(q))

    def test_a_symptom_told_politely_keeps_its_document(self):
        # No question and no state word, in any ending.
        for q in ("스토리지 경로 끊겨요", "스토리지 경로 자주 끊깁니다", "스토리지 경로 끊겼어요", "스토리지 경로가 자꾸 끊어져요"):
            with self.subTest(q):
                self.assertFalse(vim_client.storage_paths_own(q))

    def test_how_it_is_set_up_and_a_case_are_not_the_table(self):
        # Q774r7-2.
        for q in ("경로 이중화 상태 구성하려면?", "스토리지 경로 상태 사례", "multipath 구성 단계 알려줘", "스토리지 경로 이중화 구성하는 순서?",
                  "스토리지 경로 끊김 사례 있어?", "스토리지 경로 모범 구성?"):
            with self.subTest(q):
                self.assertFalse(vim_client.asks_storage_paths(q))
                self.assertFalse(self.table(q)[0])
                self.assertFalse(self.table(q, False)[0])
        # An order or a step asked of the rows stays the table (round 6).
        for q in ("스토리지 경로 상태 단계별로 보여줘", "스토리지 경로 상태 순서대로 보여줘", "스토리지 경로 상태 모범 기준 맞는지 봐줘"):
            with self.subTest(q):
                self.assertTrue(vim_client.asks_storage_paths(q))


if __name__ == "__main__":
    unittest.main()
