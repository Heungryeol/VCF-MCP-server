"""The packs added for issue #106 (2026-10-29): Supervisor/VKS, Avi, Live Site Recovery, Operations,
guest databases, and the vCenter / Windows additions. Each pattern is pinned by one line in the
product's own wording; a line that another pack already owns must stay with it (the ties below).

Kept apart from test_logs.py: that file is the service's, and it is being edited for the same issue.
"""
import os
import re
import tarfile
import unittest

from logs_mcp.patterns import PatternIndex

REPO_KB = os.path.join(os.path.dirname(__file__), "..", "..", "..", "kb")


def _classify(idx, text):
    return getattr(idx.classify(text), "id", None)


class TestNewPacksLoad(unittest.TestCase):
    def test_every_new_pack_loads_with_its_source(self):
        idx = PatternIndex.load([])
        self.assertEqual(idx.errors, [])
        for pack, at_least in (("vmware-vks", 10), ("vmware-avi", 6), ("vmware-srm", 4),
                               ("vmware-ops", 4), ("db", 8)):
            self.assertGreaterEqual(idx.packs.get(pack, 0), at_least, pack)
        # The regex ideas were taken from a colleague's rule table: the pack says so, every pattern.
        for p in idx.patterns:
            if p.pack in ("vmware-vks", "vmware-avi", "vmware-srm", "vmware-ops", "db"):
                self.assertIn("VCF AIops 2.1.0", p.source, p.id)
        for pid in ("vc.cert_expired", "vc.backup_failed", "vc.upgrade_failed", "win.4625", "win.4740",
                    "win.cluster", "win.mssql"):
            p = next(x for x in idx.patterns if x.id == pid)
            self.assertIn("VCF AIops 2.1.0", p.source, pid)

    def test_pinned_pages_are_in_the_repo_bundles(self):
        """A pinned page is shown only when the bundles carry it; a pin to a page that is not there
        is a silent nothing, so the packs pin only what kb/vcenter and kb/nsx hold."""
        if not os.path.isdir(REPO_KB):
            self.skipTest("repo kb/ not beside the server")
        ids = set()
        for sub in ("vcenter", "nsx"):
            d = os.path.join(REPO_KB, sub)
            for fn in os.listdir(d) if os.path.isdir(d) else []:
                if not fn.endswith((".tar", ".tar.gz", ".tgz")):
                    continue
                with tarfile.open(os.path.join(d, fn)) as tf:
                    for name in tf.getnames():
                        ids.add(os.path.basename(name).rsplit(".", 1)[0])
        idx = PatternIndex.load([])
        for p in idx.patterns:
            for k in p.kb:
                with self.subTest(p.id, kb=k):
                    self.assertIn(k, ids)

    def test_hints_are_distinctive_tokens(self):
        """A hint becomes a match_phrase in the store's pre-filter: a plain word ("backup", "node")
        would pull a product's whole log; so would a digit-only one (dropped by hints())."""
        idx = PatternIndex.load([])
        plain = {"backup", "node", "cluster", "upgrade", "update", "certificate", "license", "collection",
                 "adapter", "machine", "pod", "server", "service", "ora-", "casa"}
        for p in idx.patterns:
            if "VCF AIops 2.1.0" not in p.source:
                continue                      # the older packs' hints are filtered by _HINT_STOP
            for h in p.hint:
                self.assertNotIn(h.lower(), plain, p.id)


class TestVksLines(unittest.TestCase):
    def setUp(self):
        self.idx = PatternIndex.load([])

    def test_kubelet_and_control_plane_lines(self):
        cases = {
            'kubelet: E1029 09:00:01.123 1 pod_workers.go:1300] "Error syncing pod, skipping" err="failed to '
            '\\"StartContainer\\" for \\"app\\" with CrashLoopBackOff: \\"back-off 5m0s restarting failed container=app pod=web-1_default(uid)\\""': "vks.crashloop",
            "kubelet: Back-off restarting failed container app in pod web-1_default(0f3c)": "vks.crashloop",
            'kubelet: E1029 09:00:01 1 kuberuntime_manager.go:1256] "Failed to pull image" err="rpc error: code = NotFound desc = failed to pull and unpack image \\"harbor.local/x/app:v2\\": not found" image="harbor.local/x/app:v2"': "vks.image_pull",
            "kubelet: Back-off pulling image \"harbor.local/x/app:v2\"": "vks.image_pull",
            'kubelet: I1029 09:00:01 1 kubelet.go:2300] "SyncLoop (PLEG): event for pod" reason="OOMKilled"': "vks.oom",
            "kubelet: eviction_manager.go:395] eviction manager: must evict pod(s) to reclaim ephemeral-storage": "vks.evicted",
            'kubelet: event.go:298] Event(v1.ObjectReference{Kind:"Node"}): type: \'Warning\' reason: \'NodeHasDiskPressure\' Node x status is now: NodeHasDiskPressure': "vks.evicted",
            "kube-controller-manager: node_lifecycle_controller.go:1100] Node vks-worker-abc status is now: NodeNotReady": "vks.node_not_ready",
            "kubelet: E1029 09:00:01 1 kubelet.go:2460] Skipping pod synchronization - PLEG is not healthy: pleg was last seen active 3m0.1s ago": "vks.node_not_ready",
            'kube-apiserver: E1029 09:00:01 1 status.go:71] apiserver received an error that is not an metav1.Status: etcdserver: request timed out': "vks.etcd",
            'etcd: {"level":"warn","msg":"apply request took too long","took":"1.2s","prefix":"read-only range "}': "vks.etcd_slow",
            'etcd: {"level":"warn","msg":"slow fdatasync","took":"2.1s","expected-duration":"1s"}': "vks.etcd_slow",
            "etcd: etcdserver: mvcc: database space exceeded": "vks.etcd",
            "kubelet: E1029 09:00:01 1 reflector.go:150] Failed to watch *v1.Pod: Get \"https://10.0.0.1:6443/api/v1/pods\": dial tcp 10.0.0.1:6443: connect: connection refused": "vks.apiserver",
            "vmop: Error: the server is currently unable to handle the request (get virtualmachines.vmoperator.vmware.com)": "vks.apiserver",
            'kubelet: E1029 09:00:01 1 pod_workers.go:1300] "Error syncing pod" err="failed to \\"CreatePodSandbox\\": rpc error: failed to setup network for sandbox \\"abc\\": plugin type=\\"antrea\\" failed"': "vks.cni",
            "kubelet: E1029 09:00:01 1 kubelet.go:2855] Container runtime network not ready: NetworkReady=false reason:NetworkPluginNotReady message:Network plugin returns error: cni plugin not initialized": "vks.cni",
            'kubelet: E1029 09:00:01 1 nestedpendingoperations.go:348] Operation for "{volumeName:kubernetes.io/csi/csi.vsphere.vmware.com^abc}" failed. MountVolume.MountDevice failed for volume "pvc-1"': "vks.volume",
            'kube-controller-manager: W1029 09:00:01 1 attacher.go:200] AttachVolume.Attach failed for volume "pvc-1": rpc error: code = Internal desc = CnsFault error: CNS: Failed to attach': "vks.volume",
            "kube-scheduler: event reason: 'FailedScheduling' 0/3 nodes are available: 3 Insufficient cpu. preemption: not eligible": "vks.sched",
            'capi-controller-manager: E1029 09:00:01 1 controller.go:329] "Reconciler error" err="failed to create VSphereVM" controller="vspheremachine" controllerGroup="infrastructure.cluster.x-k8s.io" controllerKind="VSphereMachine"': "vks.capi",
            "capi-controller-manager: machinehealthcheck_controller.go:420] Remediating unhealthy machine default/vks-1-np-abc": "vks.capi",
            'vmop: E1029 09:00:01 1 controller.go:329] "Reconciler error" err="vm not found" controller="virtualmachine" controllerGroup="vmoperator.vmware.com"': "vks.reconcile",
            "kapp-controller: Reconcile failed: Deploying: Error (see .status.usefulErrorMessage for details)": "vks.reconcile",
            "wcp: Supervisor Service harbor install failed: timed out waiting for package": "vks.reconcile",
            "kubelet: E1029 09:00:01 1 kubelet_node_status.go:94] Unable to register node with API server: x509: certificate has expired or is not yet valid": "vks.cert",
            'spherelet: E1029 09:00:01 1 certificate_manager.go:488] kubelet certificate for spherelet expired, rotation failed': "vks.cert",
        }
        for text, pid in cases.items():
            with self.subTest(text[:70]):
                self.assertEqual(_classify(self.idx, text), pid)

    def test_ties_stay_with_the_pack_that_owned_them(self):
        # A cgroup OOM is a Linux OOM first (linux.oom is older and the advice is the same).
        self.assertEqual(_classify(self.idx, "kernel: Memory cgroup out of memory: Killed process 123 (java)"), "linux.oom")
        # An ESXi "certificate expired" line without x509 / appliance context stays ESXi's.
        self.assertEqual(_classify(self.idx, "hostd: Certificate 'CN=esx08' has expired"), "esxi.cert")
        # A kubelet reconcile line that a specific pattern names goes to it, not to the catch-all.
        self.assertEqual(_classify(self.idx, '"Reconciler error" err="CnsFault error: volume not found" controller="persistentvolume"'), "vks.volume")
        # The old sample from the 159 lab (QA 10-17): still loud, still etcd.
        self.assertEqual(_classify(self.idx, 'kubelet: E1016 16:40:00.1 1 status.go:1] "Failed to update status for pod" '
                                             'err="etcdserver: request timed out" LastProbeTime:2026-10-16'), "vks.etcd")


class TestAviSrmOpsLines(unittest.TestCase):
    def setUp(self):
        self.idx = PatternIndex.load([])

    def test_avi_events(self):
        cases = {
            'avi-controller: {"event_id": "SE_DOWN", "obj_name": "Avi-se-abcde", "reason": "Service Engine is down"}': "avi.se_down",
            "avi-controller: SE_HB_FAILED Service Engine Avi-se-abcde heartbeat failed": "avi.se_down",
            "avi-controller: SE_CREATE_FAIL Failed to create Service Engine Avi-se-x on vCenter: insufficient resources": "avi.se_create_failed",
            'avi-controller: {"event_id": "VS_DOWN", "obj_name": "vs-web", "reason": "All servers are down"}': "avi.vs_down",
            'avi-controller: {"event_id": "SERVER_DOWN", "pool": "pool-web", "server": "10.0.0.5:443", "reason": "Health monitor HTTPS failed"}': "avi.server_down",
            "avi-controller: CONTROLLER_NODE_LEFT node 10.0.0.12 left the cluster": "avi.controller_cluster",
            "avi-controller: SSL_CERT_EXPIRE_WARN certificate web-cert will expire in 7 days": "avi.cert",
            "avi-controller: LICENSE_EXPIRED Controller license has expired": "avi.license",
        }
        for text, pid in cases.items():
            with self.subTest(text[:60]):
                self.assertEqual(_classify(self.idx, text), pid)
        # SE_DOWN outranks the same line's VS wording: the engine is the cause.
        self.assertEqual(_classify(self.idx, "avi: SE_DOWN Avi-se-1 down, VS_DOWN vs-web down"), "avi.se_down")

    def test_replication_and_srm(self):
        cases = {
            "vcenter-server: Event [hbr.primary.RpoTooLowEvent] Virtual machine vSphere Replication RPO is violated by 42 minute(s)": "srm.rpo",
            "vcenter-server: Event [hbr.primary.NoConnectionToHbrServerEvent] No connection to VR Server for virtual machine db01": "srm.replication_error",
            "vmware-dr: Recovery plan 'RP-prod' test has completed with errors": "srm.recovery_plan",
            "vmware-dr: Protection group 'PG-db' is not configured: placeholder VM missing": "srm.recovery_plan",
            "vmware-dr: Paired site 'DR-site' is not connected: connection refused": "srm.site_pairing",
            "vmware-dr: SRA command 'discoverDevices' failed for array manager 'array-a'": "srm.sra",
        }
        for text, pid in cases.items():
            with self.subTest(text[:60]):
                self.assertEqual(_classify(self.idx, text), pid)
        # The recovery event ("ConnectionRestoredToHbrServerEvent") is not a fault.
        self.assertIsNone(self.idx.classify("vcenter-server: Event [hbr.primary.ConnectionRestoredToHbrServerEvent] Connection to VR Server restored"))

    def test_operations_node_and_adapters(self):
        cases = {
            "collector: Adapter instance 'vCenter ks-vcs9' Collection failed: Unable to connect to the remote server": "ops.adapter_collect",
            "analytics: Adapter instance NSX-T Adapter is not receiving data": "ops.adapter_collect",
            "casa: Cloud Proxy 'cp-01' is offline": "ops.collector_down",
            "casa: vmware-casa: Node ks-ops-data-1 state changed to OFFLINE": "ops.node_offline",
            "analytics: Data node ks-ops-data-2 is unreachable": "ops.node_offline",
            "analytics: com.gemstone.gemfire.ForcedDisconnectException: GemFire member ks-ops-1 was forced out of the distributed system": "ops.db_gemfire",
            "collector: Collection cycle for adapter instance vCenter took longer than the collection interval (300s)": "ops.collection_delayed",
        }
        for text, pid in cases.items():
            with self.subTest(text[:60]):
                self.assertEqual(_classify(self.idx, text), pid)
        # NSX's transport node and a Kubernetes node are not Operations' cluster.
        self.assertNotEqual(_classify(self.idx, "NSX: Transport node esx08 status changed to DEGRADED"), "ops.node_offline")


class TestVcenterWindowsDbLines(unittest.TestCase):
    def setUp(self):
        self.idx = PatternIndex.load([])

    def test_vcenter_additions(self):
        cases = {
            "vpxd: java.security.cert.CertificateExpiredException: NotAfter: Mon Oct 12 09:00:00 KST 2026": "vc.cert_expired",
            "vmware-stsd: The STS signing certificate has expired on 2026-10-12": "vc.cert_expired",
            "vcenter-server: Certificate in store MACHINE_SSL_CERT expired": "vc.cert_expired",
            "vcenter-server: Alarm 'Certificate Status' on ks-vcs9-mgmt.rainbow.lab changed from Green to Yellow": "vc.cert_expiring",
            "vmcad: Certificate __MACHINE_CERT expires in 25 days": "vc.cert_expiring",
            "applmgmt: Event com.vmware.applmgmt.backup.job.failed.event: Backup job failed": "vc.backup_failed",
            "vcenter-server: Back up of Native Key Provider has failed.": "vc.backup_failed",
            "applmgmt: BackupManager: backup to sftp://backup01/vcsa failed: Connection timed out": "vc.backup_failed",
            "applmgmt: software-packages: Pre-check result error: VMDir Replication between partners is not working": "vc.upgrade_failed",
            "applmgmt: PatchRunner: Exception occurred in postInstallHook for wcp:Patch": "vc.upgrade_failed",
            "vpxd: vLCM remediation of host esx08.rainbow.lab failed: image compliance check failed": "vc.upgrade_failed",
        }
        for text, pid in cases.items():
            with self.subTest(text[:60]):
                self.assertEqual(_classify(self.idx, text), pid)
        # A guest's backup agent and a datastore full of snapshots are not the appliance's backup.
        self.assertNotEqual(_classify(self.idx, "veeam-agent: Backup job 'nightly' failed: snapshot creation error"), "vc.backup_failed")
        self.assertEqual(_classify(self.idx, "vcenter-server: Backup job failed"), "vc.backup_failed")

    def test_windows_additions(self):
        cases = {
            "EventID=4625 Microsoft-Windows-Security-Auditing: An account failed to log on. Account Name: svc-backup Source Network Address: 10.0.0.9": "win.4625",
            "Security EventCode: 4771 Kerberos pre-authentication failed": "win.4625",
            "EventID=4740 Microsoft-Windows-Security-Auditing: A user account was locked out. Caller Computer Name: WS01": "win.4740",
            "EventID=1135 Microsoft-Windows-FailoverClustering: Cluster node 'SQL02' was removed from the active failover cluster membership.": "win.cluster",
            "FailoverClustering: Cluster resource 'SQL Server' of type 'SQL Server' in clustered role 'SQL' failed.": "win.cluster",
            "EventID=17883 MSSQLSERVER: Process 0:0:0 (0x1234) Worker 0x5678 appears to be non-yielding on Scheduler 1.": "win.mssql",
            # The ERRORLOG text in a Windows event: both packs match, both say the same, db loads first.
            "EventID=9002 MSSQLSERVER: The transaction log for database 'app' is full due to 'LOG_BACKUP'.": "db.mssql",
        }
        for text, pid in cases.items():
            with self.subTest(text[:60]):
                self.assertEqual(_classify(self.idx, text), pid)
        # The Windows lockout is not vCenter's SSO lockout, and ESXi's root lockout stays out of both.
        self.assertNotEqual(_classify(self.idx, "EventID=4740 A user account was locked out."), "vc.sso_locked")

    def test_databases(self):
        cases = {
            "oracle: ORA-00600: internal error code, arguments: [kcbgtcr_12], [], []": "db.oracle_internal",
            "oracle: ORA-07445: exception encountered: core dump [kglic0()+1100]": "db.oracle_internal",
            "oracle: ORA-04031: unable to allocate 4096 bytes of shared memory (\"shared pool\")": "db.oracle_memory",
            "oracle: ORA-01578: ORACLE data block corrupted (file # 7, block # 1234)": "db.oracle_corruption",
            "oracle: ORA-00257: archiver error. Connect internal only, until freed.": "db.oracle_archiver",
            "oracle: ORA-00470: LGWR process terminated with error": "db.oracle_bgproc",
            "oracle: ORA-29740: evicted by instance number 2, group incarnation 10": "db.oracle_bgproc",
            "oracle: ORA-01555: snapshot too old: rollback segment number 9": "db.oracle_other",
            "postgres[123]: PANIC:  could not write to file \"pg_wal/xlogtemp.123\": No space left on device": "db.postgres_panic",
            "postgres[123]: FATAL:  the database system is in recovery mode": "db.postgres_panic",
            "postgres[123]: FATAL:  sorry, too many clients already": "db.postgres_fatal",
            "postgres[123]: ERROR:  deadlock detected": "db.postgres_fatal",
            "postgres[123]: FATAL:  password authentication failed for user \"app\"": "db.postgres_auth",
            "mysqld: 2026-10-29T00:00:00.000000Z 0 [ERROR] [MY-012592] [InnoDB] Operating system error number 28 in a file operation.": "db.mysql",
            "mysqld: [ERROR] InnoDB: Database page corruption on disk or a failed file read of page [page id: space=5, page number=12]": "db.mysql",
            "mysqld: mysqld got signal 11 ;": "db.mysql",
            "sqlservr: SQL Server has encountered 3 occurrence(s) of I/O requests taking longer than 15 seconds to complete on file [D:\\data\\app.mdf]": "db.mssql",
            "sqlservr: Error: 824, Severity: 24, State: 2. SQL Server detected a logical consistency-based I/O error: incorrect checksum": "db.mssql",
        }
        for text, pid in cases.items():
            with self.subTest(text[:60]):
                self.assertEqual(_classify(self.idx, text), pid)
        # A specific ORA code beats the catch-all whatever the order; the auth failure names who and from where.
        p = self.idx.classify("postgres[1]: FATAL:  no pg_hba.conf entry for host \"10.0.0.9\", user \"app\", database \"app\"")
        self.assertEqual(p.id, "db.postgres_auth")
        self.assertEqual(p.named("postgres[1]: FATAL:  no pg_hba.conf entry for host \"10.0.0.9\", user \"app\", database \"app\""),
                         {"source": "10.0.0.9", "user": "app"})
        # vCenter's own vPostgres keeps its pattern (the appliance advice), the guest's is the database's.
        self.assertEqual(_classify(self.idx, "vpostgres: FATAL:  password authentication failed for user \"vc\""), "vc.db")


class TestTemplateMasks(unittest.TestCase):
    """#106 item 2: device ids, MoIDs and MACs fold to what they are, and the object the question
    is about folds to <OBJ> only in the grouping key (template() keeps the names for the row)."""

    def test_device_ids_fold_to_dev(self):
        from logs_mcp.patterns import template
        a = template('vmkernel: NMP: nmp_ThrottleLogForDevice: Cmd 0x2a to dev "naa.6000c29a1b2c3d4e5f60708090a0b0c0" failed')
        b = template('vmkernel: NMP: nmp_ThrottleLogForDevice: Cmd 0x2a to dev "naa.600508b1001c4d5e6f708192a3b4c5d6" failed')
        self.assertEqual(a, b)
        self.assertIn('dev "<DEV>" failed', a)
        for dev in ("eui.0025385a9b1c2d3e", "t10.ATA_____Dell_Express_Flash_PM1725b_3.2TB_SFF___________0123456789ABCDEF",
                    "mpx.vmhba0:C0:T0:L0"):
            with self.subTest(dev):
                self.assertEqual(template(f"vmkernel: ScsiDevice: device {dev} is offline"), "vmkernel: ScsiDevice: device <DEV> is offline")
        # Not a word that happens to end in those letters.
        self.assertNotIn("<DEV>", template("hostd: antenna.naa.local resolved"))

    def test_managed_object_ids_fold_to_moid(self):
        from logs_mcp.patterns import template
        self.assertEqual(template("vpxd: Task vim.VirtualMachine.powerOn on vm-123 failed"),
                         template("vpxd: Task vim.VirtualMachine.powerOn on vm-4567 failed"))
        self.assertEqual(template("vpxd: on vm-123 failed"), "vpxd: on <MOID> failed")
        for moid in ("host-45", "domain-c7", "domain-s12", "dvportgroup-9", "datastore-12", "resgroup-8", "resgroup-v3",
                     "network-10", "dvs-4", "datacenter-2", "group-d1", "group-v3", "group-n5"):
            with self.subTest(moid):
                self.assertEqual(template(f"vpxd: object {moid} not found"), "vpxd: object <MOID> not found")
        # Names that contain one are names: a VM called esx08-vm-1 (its digit folds as before, the
        # name stays), a vmnic, a "ha-host".
        t = template("hostd: VM esx08-vm-1 on ha-host: vmnic0 cpu45 done")
        self.assertIn("esx08-vm-#", t)
        self.assertIn("ha-host", t)
        self.assertNotIn("<MOID>", t)

    def test_mac_addresses_fold_to_mac(self):
        from logs_mcp.patterns import template
        a = template("vmkernel: vmnic0: link down, MAC 00:50:56:ab:cd:ef")
        self.assertEqual(a, template("vmkernel: vmnic0: link down, MAC 00:50:56:AB:CD:01"))
        self.assertIn("MAC <MAC>", a)
        # A clock is three groups, an IPv6 address is not pairs: neither is a MAC.
        self.assertNotIn("<MAC>", template("hostd: at 16:40:03 fe80::1 answered"))

    def test_names_fold_to_obj_only_in_the_grouping_key(self):
        from logs_mcp.patterns import template, template_for_grouping
        a = template_for_grouping("hostd: esx08.rainbow.lab lookup failed for esx08", ["esx08.rainbow.lab"])
        b = template_for_grouping("hostd: esx09.rainbow.lab lookup failed for esx09", ["esx09.rainbow.lab"])
        self.assertEqual(a, b)
        self.assertEqual(a, "hostd: <OBJ> lookup failed for <OBJ>")
        # template() keeps the names: the row says which host it was.
        self.assertIn("esx08", template("hostd: esx08.rainbow.lab lookup failed for esx08"))
        # Whole names only, in any case; a two-letter short form folds nothing.
        self.assertEqual(template_for_grouping("hostd: ESX08 and esx088 and esx08-vm-1", ["esx08"]), "hostd: <OBJ> and esx088 and esx08-vm-#")
        self.assertEqual(template_for_grouping("hostd: vm said hello", ["vm.rainbow.lab"]), "hostd: vm said hello")
        self.assertEqual(template_for_grouping("hostd: x", []), template("hostd: x"))
        # The key is cut like the row, after folding: a long name near the cut does not spill over.
        long = template_for_grouping("hostd: " + "x" * 120 + " ks-vcs9-mgmt.rainbow.lab failed", ["ks-vcs9-mgmt.rainbow.lab"])
        self.assertLessEqual(len(long), 140)
        self.assertIn("<OBJ>", long)


# ---- #106 item 3: the literal gate ------------------------------------------------------------

def _example(seq, rc):
    """A string built from a regex's parse tree that is meant to match it: literals as they are,
    the first character a class admits, a repeat its minimum times, the first alternative of a
    branch. Anchors, lookarounds and back-references give nothing, so the caller checks the regex
    really matches the result before using it."""
    out = []
    for op, av in seq:
        if op is rc.LITERAL:
            out.append(chr(av))
        elif op is rc.NOT_LITERAL:
            out.append("x" if av != ord("x") else "y")
        elif op is rc.ANY:
            out.append("a")
        elif op is rc.IN:
            out.append(_in_example(av, rc))
        elif op is rc.SUBPATTERN:
            out.append(_example(av[-1], rc))
        elif op is rc.BRANCH:
            out.append(_example(av[1][0], rc))
        elif op in (rc.MAX_REPEAT, rc.MIN_REPEAT, getattr(rc, "POSSESSIVE_REPEAT", None)):
            out.append(_example(av[2], rc) * min(av[0], 3))
        elif op is getattr(rc, "ATOMIC_GROUP", None):
            out.append(_example(av, rc))
    return "".join(out)


def _in_example(items, rc):
    negate = any(op is rc.NEGATE for op, _ in items)
    for ch in "a1 -_.:/\"'\"=#x":
        if _in_admits(items, ch, rc) != negate:
            return ch
    return "a"


def _in_admits(items, ch, rc):
    code = ord(ch)
    for op, av in items:
        if op is rc.NEGATE:
            continue
        if op is rc.LITERAL and av == code:
            return True
        if op is rc.RANGE and av[0] <= code <= av[1]:
            return True
        if op is rc.CATEGORY:
            name = str(av)
            if "DIGIT" in name and ("NOT" in name) != ch.isdigit():
                return True
            if "SPACE" in name and ("NOT" in name) != ch.isspace():
                return True
            if "WORD" in name and ("NOT" in name) != (ch.isalnum() or ch == "_"):
                return True
    return False


class TestLiteralGate(unittest.TestCase):
    """A regex is searched only when the line holds the literals every match of it must hold;
    the gate may be weaker than the regex, never stronger, so classify() answers the same with
    it and without it."""

    def test_required_literals_are_what_every_match_must_contain(self):
        from logs_mcp.patterns import required_literals
        cases = {
            r"[Ll]ost access to volume": ("ost access to volume",),
            r"(crash|crashed)": ("crash",),              # common by containment, not equality
            r"(transceiver|optic)": (),                  # nothing all alternatives share
            r"a{0,3}bcd": ("bcd",),                      # an optional part is not required
            r"(?=.*vpxd)No space left": ("no space left", "vpxd"),   # a positive lookahead must hold
            r"(?!.*vmkernel)No space left": ("no space left",),       # a negative one must not
            r"foo\bbar": ("bar", "foo"),                 # an anchor breaks the run, both sides stay
            r"Xid \(.*?\): 79\b": ("): 79", "xid ("),
            r"\bFQX[A-Z]{2}[A-Z0-9]{4,8}\b": ("fqx",),
            r"(?P<op>abc|abd)def": ("def",),
            r"한글abc": ("abc",),                        # non-ASCII is left out
            r"(": (),                                    # unparsable: no gate
        }
        for pat, want in cases.items():
            with self.subTest(pat):
                self.assertEqual(required_literals(pat), want)

    def _lines(self, idx, rc, rp):
        """Hand lines from this file's cases plus one synthetic line per regex that the regex
        itself accepts. Returns (lines, verified, total)."""
        lines = []
        src = open(__file__, encoding="utf-8").read()
        for m in re.finditer(r"^\s+(['\"])(.+?)\1: \"[a-z]+\.[a-z_0-9]+\",\s*$", src, re.M):
            lines.append(m.group(2).encode().decode("unicode_escape"))
        total = verified = 0
        for p in idx.patterns:
            for rx in p.match:
                total += 1
                try:
                    cand = _example(rp.parse(rx.pattern), rc)
                except Exception:  # noqa: BLE001
                    continue
                if cand and rx.search(cand):
                    verified += 1
                    lines.append("syn: " + cand)
        return lines, verified, total

    def test_classify_answers_the_same_with_and_without_the_gate(self):
        from logs_mcp import patterns
        self.assertIsNotNone(patterns._rp, "this Python has no re._parser; the fallback test covers it")
        gated = PatternIndex.load([])
        plain = PatternIndex.load([])
        for p in plain.patterns:
            p.gate = ()
        self.assertTrue(all(any(g for g in p.gate) for p in gated.patterns if p.id in ("esxi.apd", "vks.etcd", "db.oracle_internal")))
        lines, verified, total = self._lines(gated, patterns._rc, patterns._rp)
        # Most regexes yield a line they accept; the rest (anchors, lookarounds) are covered by hand lines.
        self.assertGreater(verified, total * 0.7, (verified, total))
        self.assertGreater(len(lines), 150)
        for text in lines:
            with self.subTest(text[:60]):
                self.assertEqual(getattr(gated.classify(text), "id", None), getattr(plain.classify(text), "id", None))
                for p in gated.patterns:
                    self.assertEqual(p.hits(text), any(rx.search(patterns.clean(text)) for rx in p.match), p.id)

    def test_a_matching_line_always_holds_the_gate_literals(self):
        """The stronger check: for a line a regex accepts, every literal the gate asks for is in it."""
        from logs_mcp import patterns
        idx = PatternIndex.load([])
        lines, _v, _t = self._lines(idx, patterns._rc, patterns._rp)
        for p in idx.patterns:
            for rx, need in zip(p.match, p.gate):
                for text in lines:
                    if rx.search(text):
                        folded = text.casefold()
                        self.assertTrue(all(lit in folded for lit in need), (p.id, rx.pattern, need, text))

    def test_without_the_parser_every_regex_is_searched(self):
        from logs_mcp import patterns
        saved = patterns._rp
        try:
            patterns._rp = None
            self.assertEqual(patterns.required_literals(r"\bAPD\b.*(start|timeout|enter)"), ())
            idx = PatternIndex.load([])
            self.assertTrue(all(g == () for p in idx.patterns for g in p.gate))
            self.assertEqual(idx.classify("vmkernel: APD start for device naa.600").id, "esxi.apd")
            self.assertEqual(idx.classify("NVRM: Xid (PCI:0000:3b:00): 79, pid=1, GPU has fallen off the bus.").id, "nvidia.xid79")
        finally:
            patterns._rp = saved

    def test_the_gate_skips_the_search_and_folds_case(self):
        from logs_mcp.patterns import Pattern
        calls = []

        class Spy:
            pattern = "x"
            groupindex = {}

            def search(self, text):
                calls.append(text)
                return None

        p = Pattern(id="t", component="t", severity="warning", match=[Spy()], hint=[], title="t", gate=(("fdatasync",),))
        self.assertFalse(p.hits("etcd: apply request took too long"))
        self.assertEqual(calls, [])                          # not searched: the literal is absent
        self.assertFalse(p.hits("etcd: SLOW FDATASYNC 2s"))
        self.assertEqual(calls, ["etcd: SLOW FDATASYNC 2s"])  # searched: case folds, the regex decides


class TestQaFindings20261029(unittest.TestCase):
    """QA of the new packs (F1-F12, 2026-10-29): recovery events, other products' lines and
    INFO-level wordings that the first cut took, each with the line QA reproduced it with."""

    def setUp(self):
        self.idx = PatternIndex.load([])

    def test_f1_a_certificate_alarm_going_green_is_a_recovery(self):
        self.assertIsNone(self.idx.classify("vcenter-server: Alarm 'Certificate Status' on ks-vcs9 changed from Yellow to Green"))
        self.assertEqual(_classify(self.idx, "vcenter-server: Alarm 'Certificate Status' on ks-vcs9 changed from Green to Red"), "vc.cert_expiring")

    def test_f2_host_and_supervisor_certificates_are_not_the_appliances(self):
        self.assertEqual(_classify(self.idx, "vpxd: Host certificate for esx08.rainbow.lab has expired"), "esxi.cert")
        self.assertEqual(_classify(self.idx, "wcp: spherelet certificate on esx08 has expired, rotation pending"), "vks.cert")
        self.assertEqual(_classify(self.idx, "vmware-stsd: The STS signing certificate has expired on 2026-10-12"), "vc.cert_expired")

    def test_f3_installation_and_patch_failures_need_the_product(self):
        self.assertNotEqual(_classify(self.idx, "apt: Installation failed: package foo has unmet dependencies"), "vc.upgrade_failed")
        self.assertNotEqual(_classify(self.idx, "kubelet: patch failed for pod web-1: conflict"), "vc.upgrade_failed")
        self.assertEqual(_classify(self.idx, "applmgmt: software-packages: Installation failed - Install in progress"), "vc.upgrade_failed")
        self.assertEqual(_classify(self.idx, "vpxd: vLCM remediation of host esx08.rainbow.lab failed: image compliance check failed"), "vc.upgrade_failed")
        self.assertEqual(_classify(self.idx, "applmgmt: vCenter patch failed at stage 2"), "vc.upgrade_failed")

    def test_f4_4776_logs_successes_too(self):
        self.assertIsNone(self.idx.classify("EventID=4776 Microsoft-Windows-Security-Auditing: The computer attempted to validate the credentials for an account."))
        self.assertEqual(_classify(self.idx, "EventID=4771 Microsoft-Windows-Security-Auditing: Kerberos pre-authentication failed."), "win.4625")

    def test_f5_slow_etcd_is_a_warning_and_a_lost_leader_is_critical(self):
        self.assertEqual(_classify(self.idx, 'etcd: {"level":"warn","msg":"apply request took too long","took":"1.2s"}'), "vks.etcd_slow")
        self.assertEqual(_classify(self.idx, 'etcd: {"level":"warn","msg":"slow fdatasync","took":"2.1s"}'), "vks.etcd_slow")
        self.assertEqual(self.idx.classify('etcd: {"level":"warn","msg":"slow fdatasync","took":"2.1s"}').severity, "warning")
        for text in ("kube-apiserver: etcdserver: request timed out", "etcd: etcdserver: no leader", "etcd: lost leader 8e9e05c52164694d at term 12",
                     "etcd: etcdserver: mvcc: database space exceeded"):
            with self.subTest(text):
                self.assertEqual(_classify(self.idx, text), "vks.etcd")
                self.assertEqual(self.idx.classify(text).severity, "critical")

    def test_f6_a_delayed_collection_is_operations_only(self):
        self.assertIsNone(self.idx.classify("backup-agent: collection of VM metadata took longer than expected"))
        self.assertEqual(_classify(self.idx, "collector: Collection cycle for adapter instance vCenter took longer than the collection interval (300s)"), "ops.collection_delayed")

    def test_f7_nsx_built_in_lb_monitors_are_not_avis(self):
        self.assertNotEqual(_classify(self.idx, "NSX 1234 - - nsx-edge lb: health monitor for pool member 10.0.0.5 failed"), "avi.server_down")
        self.assertEqual(_classify(self.idx, 'avi-controller: {"event_id": "SERVER_DOWN", "pool": "pool-web", "reason": "Health monitor HTTPS failed"}'), "avi.server_down")
        self.assertEqual(_classify(self.idx, "avi: Service Engine se-1 pool pool-web: health monitor HTTP failed for 10.0.0.5"), "avi.server_down")

    def test_f9_the_appliances_expiring_certificate_outranks_the_esxi_catch_all(self):
        self.assertEqual(_classify(self.idx, "vmcad: Certificate __MACHINE_CERT will expire in 25 days"), "vc.cert_expiring")
        self.assertEqual(_classify(self.idx, "vcenter-server: certificate MACHINE_SSL_CERT will expire in 10 days"), "vc.cert_expiring")
        self.assertEqual(_classify(self.idx, "hostd: certificate for esx08 will expire in 10 days"), "esxi.cert")

    def test_f12_failed_over_sites_cni_ready_and_the_pins(self):
        self.assertIsNone(self.idx.classify("vmware-dr: Recovery site DR-site: VM db01 failed over successfully"))
        self.assertEqual(_classify(self.idx, "vmware-dr: Paired site 'DR-site' is not connected: connection refused"), "srm.site_pairing")
        self.assertNotEqual(_classify(self.idx, "antrea-agent: I1029 pod web-1 not ready yet, waiting"), "vks.cni")
        self.assertEqual(_classify(self.idx, "kubelet: antrea-agent container exited with code 2"), "vks.cni")
        by_id = {p.id: p for p in self.idx.patterns}
        self.assertIn("kb-326288", by_id["vc.cert_expiring"].kb)
        self.assertNotIn("kb-326288", by_id["vc.cert_expired"].kb)
        self.assertIn("기본 1년", by_id["vks.cert"].meaning)

    def test_f11_hints_are_not_words_an_info_line_says(self):
        idx = self.idx
        common = {"remediation", "precheck", "service engine", "health monitor", "evicted", "cloud proxy", "recovery plan",
                  "protection group", "adapter instance", "collection cycle", "installation failed"}
        for p in idx.patterns:
            for h in p.hint:
                self.assertNotIn(h.lower(), common, p.id)

    def test_item7_the_alternatives_are_ours(self):
        """Not the colleague's rule sets: etcd and the node patterns carry wordings of our own."""
        self.assertEqual(_classify(self.idx, "etcd: lost leader 8e9e05c52164694d at term 12"), "vks.etcd")
        self.assertEqual(_classify(self.idx, 'kubelet: E1029 kubelet_node_status.go:456] "Error getting node" err="node \"vks-worker-1\" not found"'), "vks.node_not_ready")
        self.assertEqual(_classify(self.idx, "kubelet: E1029 kubelet.go:2855] Container runtime is down, PLEG is not healthy"), "vks.node_not_ready")


class TestUnclassifiedRowsGroupByObject(unittest.TestCase):
    """F8: the unclassified table keys its rows on template_for_grouping with the line's host as
    the object, so one message about each of ten hosts is one row with ten hosts; the row text
    stays template() (the name an operator reads) when the joined lines read the same."""

    def _group(self, lines):
        from logs_mcp.service import LogsService

        class Stub:
            index = PatternIndex.load([])
        return LogsService._group(Stub(), lines)

    def test_the_same_message_on_two_hosts_is_one_row(self):
        lines = [(1, "esx08.rainbow.lab", "hostd: esx08.rainbow.lab lookup failed for esx08"),
                 (2, "esx09.rainbow.lab", "hostd: esx09.rainbow.lab lookup failed for esx09"),
                 (3, "esx08.rainbow.lab", "hostd: esx08.rainbow.lab lookup failed for esx08")]
        _ranked, unmatched = self._group(lines)
        self.assertEqual(len(unmatched), 1)
        t, e = unmatched[0]
        self.assertEqual(e["count"], 3)
        self.assertEqual(e["hosts"], {"esx08", "esx09"})
        self.assertEqual(t, "hostd: <OBJ> lookup failed for <OBJ>")     # two readings: the key says it

    def test_a_row_of_one_reading_keeps_its_name(self):
        lines = [(1, "esx08.rainbow.lab", "hostd: esx08 lookup failed"), (2, "esx08.rainbow.lab", "hostd: esx08 lookup failed")]
        _ranked, unmatched = self._group(lines)
        self.assertEqual(unmatched[0][0], "hostd: esx08 lookup failed")
        # Another host's name in the message is not this line's object: still two rows.
        lines = [(1, "esx08.rainbow.lab", "hostd: esx09 lookup failed"), (2, "esx09.rainbow.lab", "hostd: esx08 lookup failed")]
        self.assertEqual(len(self._group(lines)[1]), 2)


class TestPackRegexesAreSane(unittest.TestCase):
    def test_every_match_compiles_case_insensitively_and_has_no_korean(self):
        """The match words are the product's English; a Korean word in a regex would never be in a line."""
        idx = PatternIndex.load([])
        for p in idx.patterns:
            for rx in p.match:
                with self.subTest(p.id):
                    self.assertTrue(rx.flags & re.I)
                    self.assertFalse(re.search(r"[\uac00-\ud7a3]", rx.pattern), rx.pattern)


if __name__ == "__main__":
    unittest.main()
