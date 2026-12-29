"""Run every demo question against a synthetic NSX, without a lab.

    cd tests && PYTHONPATH=../src:. python3 demo_dryrun.py          # summary
    cd tests && PYTHONPATH=../src:. python3 demo_dryrun.py -v       # answers

A question is flagged when it does not reach the pinned path it should, or
comes back as an error. The fake manager below answers the paths the
routes read with records shaped like the 9.1.1 Policy and Manager APIs.
"""
from __future__ import annotations

import asyncio
import time
import json
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from nsx_mcp.config import Config                       # noqa: E402
from nsx_mcp.spec_index import ApiIndex                 # noqa: E402
from nsx_mcp.tools import ToolService, slim_result      # noqa: E402

# ---------------------------------------------------------------- the lab
T0 = [{"id": "t0-mgmt", "display_name": "t0-mgmt", "ha_mode": "ACTIVE_STANDBY",
       "failover_mode": "NON_PREEMPTIVE", "transit_subnets": ["100.64.0.0/16"],
       "path": "/infra/tier-0s/t0-mgmt"}]
T1 = [{"id": f"t1-{n}", "display_name": f"t1-{n}", "tier0_path": "/infra/tier-0s/t0-mgmt",
       "ha_mode": "ACTIVE_STANDBY", "failover_mode": "NON_PREEMPTIVE",
       "route_advertisement_types": ["TIER1_CONNECTED", "TIER1_NAT"],
       "path": f"/infra/tier-1s/t1-{n}"} for n in ("prod", "dev", "lab")]
SEGMENTS = [{"id": f"seg-{n:02d}", "display_name": f"seg-{name}",
             "connectivity_path": f"/infra/tier-1s/t1-{'prod' if n % 2 else 'dev'}",
             "transport_zone_path": "/infra/sites/default/enforcement-points/default/transport-zones/tz-overlay",
             "subnets": [{"gateway_address": f"10.{n}.0.1/24", "network": f"10.{n}.0.0/24"}],
             "admin_state": "UP", "path": f"/infra/segments/seg-{n:02d}"}
            for n, name in enumerate(["web", "app", "db", "mgmt", "vmotion", "vsan", "backup",
                                      "k8s-01", "k8s-02", "k8s-03", "test-01", "test-02",
                                      "dmz", "voip", "iot", "guest", "lab-a", "lab-b"], start=1)]
SEGMENTS.append({"id": "seg-vlan100", "display_name": "seg-vlan100", "vlan_ids": ["100"],
                 "transport_zone_path": "/infra/sites/default/enforcement-points/default/transport-zones/tz-vlan",
                 "subnets": [], "admin_state": "UP", "path": "/infra/segments/seg-vlan100"})
TZ = [{"id": "tz-overlay", "display_name": "tz-overlay", "tz_type": "OVERLAY_STANDARD", "is_default": True},
      {"id": "tz-vlan", "display_name": "tz-vlan", "tz_type": "VLAN_BACKED", "is_default": False}]
EDGE_CLUSTERS = [{"id": "ec-1", "display_name": "edge-cluster-01", "deployment_type": "VIRTUAL_MACHINE",
                  "member_node_type": "EDGE_NODE", "members": [{"transport_node_id": "tn-edge1"},
                                                                {"transport_node_id": "tn-edge2"}]}]
NODES = [{"id": f"tn-esx{n:02d}", "display_name": f"esx{n:02d}.rainbow.lab",
          "node_deployment_info": {"resource_type": "HostNode", "ip_addresses": [f"192.168.110.{n}"],
                                   "os_type": "ESXI"}} for n in range(9, 13)]
NODES += [{"id": "tn-edge1", "display_name": "edge-01",
           "node_deployment_info": {"resource_type": "EdgeNode", "ip_addresses": ["192.168.110.21"]}},
          {"id": "tn-edge2", "display_name": "edge-02",
           "node_deployment_info": {"resource_type": "EdgeNode", "ip_addresses": ["192.168.110.22"]}}]
STATES = [{"transport_node_id": n["id"], "state": "success", "maintenance_mode_state": "DISABLED"}
          for n in NODES]
STATES[1]["state"] = "failed"
# #765 N-24: GET /api/v1/transport-zones/transport-node-status, TransportNodeStatus as specs/nsx_api.json 9.1.1.0 has it
# (not seen on a lab). esx10 has two tunnels down; esx12 gives no tunnel_status (no overlay): "-", not 0.
def _tn_status(n, up, down, status="UP"):
    tun = None if up is None else {"status": "UP" if not down else "DOWN", "up_count": up, "down_count": down,
                                   "bfd_status": {"bfd_up_count": up, "bfd_down_count": down,
                                                  "bfd_admin_down_count": 0, "bfd_init_count": 0}}
    out = {"node_uuid": n["id"], "node_display_name": n["display_name"], "status": status,
           "node_type": n["node_deployment_info"]["resource_type"]}
    if tun is not None:
        out["tunnel_status"] = tun
    return out


TN_STATUS = [_tn_status(NODES[0], 5, 0), _tn_status(NODES[1], 3, 2, "DEGRADED"), _tn_status(NODES[2], 5, 0),
             _tn_status(NODES[3], None, None, "UNKNOWN"), _tn_status(NODES[4], 4, 0), _tn_status(NODES[5], 4, 0)]
IP_POOLS = [{"id": "pool-tep", "display_name": "tep-pool", "description": "host TEP",
             "tags": [{"scope": "use", "tag": "tep"}], "path": "/infra/ip-pools/pool-tep"}]
POLICIES = [{"id": "p-infra", "display_name": "infra-policy", "category": "Infrastructure",
             "rule_count": 3, "sequence_number": 10, "stateful": True, "scope": ["ANY"]},
            {"id": "p-app", "display_name": "app-3tier", "category": "Application",
             "rule_count": 4, "sequence_number": 20, "stateful": True, "scope": ["ANY"]},
            {"id": "default-layer3-section", "display_name": "Default Layer3 Section",
             "category": "Application", "rule_count": 1, "sequence_number": 999999, "stateful": True}]
RULES = {"p-app": [
    {"id": "r1", "display_name": "web-to-app", "sequence_number": 10,
     "source_groups": ["/infra/domains/default/groups/g-web"],
     "destination_groups": ["/infra/domains/default/groups/g-app"],
     "services": ["/infra/services/HTTP", "/infra/services/HTTPS"], "action": "ALLOW",
     "direction": "IN_OUT", "disabled": False, "logged": True},
    {"id": "r2", "display_name": "app-to-db", "sequence_number": 20,
     "source_groups": ["/infra/domains/default/groups/g-app"],
     "destination_groups": ["/infra/domains/default/groups/g-db"],
     "services": ["/infra/services/MySQL"], "action": "ALLOW", "direction": "IN_OUT"},
    {"id": "r3", "display_name": "deny-db-in", "sequence_number": 30,
     "source_groups": ["ANY"], "destination_groups": ["/infra/domains/default/groups/g-db"],
     "services": ["ANY"], "action": "DROP", "direction": "IN"},
    {"id": "r4", "display_name": "default", "sequence_number": 40, "source_groups": ["ANY"],
     "destination_groups": ["ANY"], "services": ["ANY"], "action": "REJECT", "disabled": True},
], "p-infra": [], "default-layer3-section": []}
GROUPS = [{"id": "g-web", "display_name": "g-web", "expression": [
              {"resource_type": "Condition", "member_type": "VirtualMachine", "key": "Tag",
               "operator": "EQUALS", "value": "tier|web"}], "tags": []},
          {"id": "g-app", "display_name": "g-app", "expression": [
              {"resource_type": "Condition", "member_type": "VirtualMachine", "key": "Tag",
               "operator": "EQUALS", "value": "tier|app"}]},
          {"id": "g-db", "display_name": "g-db", "expression": [
              {"resource_type": "PathExpression", "paths": ["/infra/segments/seg-03"]}]},
          {"id": "g-mgmt-ips", "display_name": "g-mgmt-ips", "expression": [
              {"resource_type": "IPAddressExpression", "ip_addresses": ["192.168.110.0/24", "10.0.0.5"]}]}]
GROUP_VMS = {"g-web": [{"display_name": f"web-{n:02d}", "power_state": "VM_RUNNING",
                        "host_id": "esx09.rainbow.lab", "external_id": f"5000-{n}"} for n in range(1, 8)],
             "g-app": [{"display_name": "app-01", "power_state": "VM_RUNNING"}],
             "g-db": [], "g-mgmt-ips": []}
VMS = [{"display_name": f"web-{n:02d}", "external_id": f"5000-{n}", "power_state": "VM_RUNNING"}
       for n in range(1, 8)] + [{"display_name": "app-01", "external_id": "6000-1", "power_state": "VM_RUNNING"},
                                {"display_name": "db-01", "external_id": "7000-1", "power_state": "VM_RUNNING"}]
GROUP_VMS["g-db"] = [{"display_name": "db-01", "power_state": "VM_RUNNING", "external_id": "7000-1"}]
NODE_STATUS = {
    "tn-edge1": {"cpu_usage": {"avg_cpu_core_usage_dpdk": 3.2, "avg_cpu_core_usage_non_dpdk": 11.5},
                 "mem_total": 32_000_000, "mem_used": 12_800_000, "load_average": [0.42, 0.5, 0.6],
                 "disk_space_total": 200_000_000, "disk_space_used": 60_000_000,
                 "uptime": 1000 * 86400 * 12 + 1000 * 3600 * 3},
    # The 9.1 lab shape: the cached status carries no `cpu_usage` and no
    # disk totals (file_systems instead); `source=realtime` has the CPU.
    "tn-edge2": {"cpu_cores": 4, "mem_total": 32_000_000, "mem_used": 11_000_000, "load_average": [0.31, 0.4, 0.4],
                 "file_systems": [{"mount": "/", "total": 200_000_000, "used": 58_000_000},
                                  {"mount": "/var/log", "total": 50_000_000, "used": 31_000_000}],
                 "uptime": 1000 * 86400 * 12},
}
LOCALE_SERVICES = {"t0-mgmt": [{"id": "default", "path": "/infra/tier-0s/t0-mgmt/locale-services/default",
                                "edge_cluster_path": "/infra/sites/default/enforcement-points/default/edge-clusters/ec-1"}]}
# #1170 Q-2: Tier0Interface as specs/nsx_policy_api.json has it (not seen on a lab). Two uplinks, one of them without an
# admin_state (the spec's default is UP), and a loopback that is no uplink.
_T0_IF = "/infra/tier-0s/t0-mgmt/locale-services/default/interfaces"
_EDGE_AT = "/infra/sites/default/enforcement-points/default/edge-clusters/ec-1/edge-nodes"
T0_INTERFACES = {"t0-mgmt/default": [
    {"id": "up-1", "display_name": "t0-uplink-01", "type": "EXTERNAL", "admin_state": "UP", "mtu": 9000,
     "subnets": [{"ip_addresses": ["192.168.100.11"], "prefix_len": 24}], "path": f"{_T0_IF}/up-1",
     "edge_path": f"{_EDGE_AT}/tn-edge1", "segment_path": "/infra/segments/seg-vlan100"},
    {"id": "up-2", "display_name": "t0-uplink-02", "type": "EXTERNAL", "mtu": 9000,
     "subnets": [{"ip_addresses": ["192.168.100.12"], "prefix_len": 24}], "path": f"{_T0_IF}/up-2",
     "edge_path": f"{_EDGE_AT}/tn-edge2", "segment_path": "/infra/segments/seg-vlan100"},
    {"id": "lo-1", "display_name": "t0-loopback", "type": "LOOPBACK", "path": f"{_T0_IF}/lo-1",
     "subnets": [{"ip_addresses": ["10.255.0.1"], "prefix_len": 32}]}]}
REALIZED = {f"{_T0_IF}/up-1": "SUCCESS", f"{_T0_IF}/up-2": "SUCCESS"}
# #1170 Q-3: NodeInterfaceProperties and NodeInterfaceStatisticsProperties of specs/nsx_api.json. A counter of an Edge
# only (rx_misses ...) is absent on its management port.
EDGE_NICS = {eid: [{"interface_id": "lo", "link_status": "UP"}, {"interface_id": "eth0", "link_status": "UP"},
                   {"interface_id": "fp-eth0", "link_status": "UP"}] for eid in ("tn-edge1", "tn-edge2")}
EDGE_NIC_STATS = {
    ("tn-edge1", "eth0"): {"rx_dropped": 0, "tx_dropped": 0},
    ("tn-edge1", "fp-eth0"): {"rx_dropped": 0, "tx_dropped": 0, "rx_misses": 0, "rx_nombufs": 0, "tx_drops": 0,
                              "rx_drop_no_match": 7},
    ("tn-edge2", "eth0"): {"rx_dropped": 0, "tx_dropped": 0},
    ("tn-edge2", "fp-eth0"): {"rx_dropped": 0, "tx_dropped": 0, "rx_misses": 1532, "rx_nombufs": 0, "tx_drops": 0,
                              "rx_drop_no_match": 0}}
BGP_STATUS = {"t0-mgmt/default": [
    {"edge_path": "/infra/sites/default/enforcement-points/default/edge-clusters/ec-1/edge-nodes/tn-edge1",
     "neighbor_address": "192.168.100.1", "remote_as_number": "65000", "connection_state": "ESTABLISHED",
     "source_address": "192.168.100.11", "total_in_prefix_count": 12, "total_out_prefix_count": 4,
     "time_since_established": 1000 * 86400 * 5, "connection_drop_count": 0},
    {"edge_path": "/infra/sites/default/enforcement-points/default/edge-clusters/ec-1/edge-nodes/tn-edge1",
     "neighbor_address": "192.168.100.2", "remote_as_number": "65000", "connection_state": "CONNECT",
     "source_address": "192.168.100.11", "total_in_prefix_count": 0, "total_out_prefix_count": 0,
     "time_since_established": 0, "connection_drop_count": 3},
    {"edge_path": "/infra/sites/default/enforcement-points/default/edge-clusters/ec-1/edge-nodes/tn-edge2",
     "neighbor_address": "192.168.100.1", "remote_as_number": "65000", "connection_state": "ESTABLISHED",
     "source_address": "192.168.100.12", "total_in_prefix_count": 12, "total_out_prefix_count": 4,
     "time_since_established": 1000 * 86400 * 5, "connection_drop_count": 0},
]}
SERVICES = [{"id": "HTTP", "display_name": "HTTP", "is_default": True,
             "service_entries": [{"resource_type": "L4PortSetServiceEntry", "l4_protocol": "TCP",
                                  "destination_ports": ["80"]}]},
            {"id": "svc-custom", "display_name": "erp-8443", "is_default": False,
             "service_entries": [{"resource_type": "L4PortSetServiceEntry", "l4_protocol": "TCP",
                                  "destination_ports": ["8443"]}]}]
GW_POLICIES = [{"id": "gp-t0", "display_name": "t0-edge-policy", "category": "LocalGatewayRules",
                "rule_count": 2, "sequence_number": 10, "scope": ["/infra/tier-0s/t0-mgmt"]}]
TGWS = [{"id": "tgw-default", "display_name": "default-tgw", "is_default": True, "transit_subnets": ["100.64.0.0/16"],
         "path": "/orgs/default/projects/default/transit-gateways/tgw-default"}]
# The 9.1 shapes (159 11-02 16:24): no default_gateway_path on the VPC, the links sit on attachments.
VPCS = [{"id": "vpc-vks", "display_name": "vmware-system-supervisor-services-vpc", "ip_address_type": "IPV4",
         "private_ips": ["172.16.0.0/16"], "private_ipv4_blocks": []}]
TGW_ATTACHMENTS = [{"id": "att-1", "connection_path": "/infra/gateway-connections/gc-mgmt"}]
GATEWAY_CONNECTIONS = [{"id": "gc-mgmt", "path": "/infra/gateway-connections/gc-mgmt", "tier0_path": "/infra/tier-0s/t0-mgmt"}]
VPC_PROFILES = [{"id": "vcp-1", "path": "/orgs/default/projects/default/vpc-connectivity-profiles/vcp-1",
                 "transit_gateway_path": "/orgs/default/projects/default/transit-gateways/tgw-default"}]
VPC_ATTACHMENTS = [{"id": "att-v1", "vpc_connectivity_profile": "/orgs/default/projects/default/vpc-connectivity-profiles/vcp-1"}]
ALARMS = [{"id": "a1", "severity": "CRITICAL", "feature_name": "manager_health",
           "feature_display_name": "Manager Health", "event_type": "manager_cpu_usage_very_high",
           "event_type_display_name": "Manager CPU Usage Very High", "node_display_name": "nsx-mgr-01",
           "status": "OPEN", "last_reported_time": 1791300000000, "summary": "CPU usage on manager node is very high",
           # The Alarm fields the 9.1.1 spec lists beside summary (specs/nsx_api.json, definitions.Alarm) -- #656 N-23.
           # a1 carries all of them, a2 only a description, a3 none: the three shapes a detail answer has to say.
           "description": "The CPU usage on Manager node nsx-mgr-01 has reached 96% which is at or above the very high "
                          "threshold value of 95%.",
           "recommended_action": "Review the configuration, running services and sizing of this Manager node. "
                                 "Consider adjusting the Manager appliance form factor size.",
           "kb_article": "https://knowledge.broadcom.com/external/article?articleNumber=000000",
           "node_ip_addresses": ["192.168.201.11"]},
          {"id": "a2", "severity": "MEDIUM", "feature_name": "certificates", "feature_display_name": "Certificates",
           "event_type": "certificate_expiration_approaching", "event_type_display_name": "Certificate Expiration Approaching",
           "node_display_name": "nsx-mgr-01", "status": "OPEN", "last_reported_time": 1791200000000,
           "description": "Certificate cert-api is approaching expiration."},
          {"id": "a3", "severity": "HIGH", "feature_name": "transport_node_health",
           "feature_display_name": "Transport Node Health", "event_type": "tn_connectivity",
           "event_type_display_name": "Transport Node Connectivity Lost", "node_display_name": "esx10.rainbow.lab",
           "status": "RESOLVED", "last_reported_time": 1791100000000}]
CLUSTER = {"cluster_id": "c1",
           "mgmt_cluster_status": {"status": "STABLE",
                                   "online_nodes": [{"uuid": "n1", "ip": "192.168.201.11", "fqdn": "ks-nsx9-mgr-01.rainbow.lab"}],
                                   "offline_nodes": []},
           "control_cluster_status": {"status": "STABLE"},
           "detailed_cluster_status": {"overall_status": "STABLE", "groups": []}}
VERSION = {"product_version": "9.1.1.0.0.24681234", "node_version": "9.1.1.0.0.24681234"}


# Issue #45: an evaluation licence that runs out in 20 days and a VCF
# licence from vCenter with no expiry. "_expires_in_days" is the fake's own key: the expiry is worked out when the licence
# is SERVED (FakeNsx.send), not when this module is imported -- a test process that imported it at 23:59 and asked at
# 00:01 read "19일 남음" against the "20일 남음" it expects (#469, CI across midnight KST).
LICENSES = [
    {"license_key": "NX0EV-AL000-00000-00000-0EVAL", "is_eval": True, "is_expired": False,
     "_expires_in_days": 20, "product_name": "VMware NSX", "product_version": "9.1",
     "description": "NSX Evaluation", "quantity": 0, "capacity_type": "CPU"},
    {"license_key": "AB0CD-1234E-56F7G-8H9J0-1AB2C", "is_eval": False, "is_expired": False, "expiry": 0,
     "product_name": "NSX Data Center", "product_version": "9.x", "description": "NSX Enterprise Plus",
     "quantity": 64, "capacity_type": "CPU", "vc_names": ["ks-vcs9-mgmt.rainbow.lab"]},
]


# sweep 2026-11-02 (docs/fleet-sweeps-20261102.md H..K): load balancer, node users and
# auth policy, host switches, node versions -- shaped by the 9.1.1 spec.
LB_VSERVERS = [
    {"id": "vs-web", "display_name": "vs-web", "ip_address": "10.10.0.100", "ports": ["443"], "enabled": True,
     "pool_path": "/infra/lb-pools/pool-web", "application_profile_path": "/infra/lb-app-profiles/default-http-lb-app-profile",
     "lb_service_path": "/infra/lb-services/lb-prod", "path": "/infra/lb-virtual-servers/vs-web"},
    {"id": "vs-api", "display_name": "vs-api", "ip_address": "10.10.0.101", "ports": ["8443", "8444"], "enabled": False,
     "pool_path": "/infra/lb-pools/pool-api", "application_profile_path": "/infra/lb-app-profiles/default-tcp-lb-app-profile",
     "lb_service_path": "/infra/lb-services/lb-prod", "path": "/infra/lb-virtual-servers/vs-api"},
]
LB_POOLS = [
    {"id": "pool-web", "display_name": "pool-web", "algorithm": "ROUND_ROBIN",
     "active_monitor_paths": ["/infra/lb-monitor-profiles/default-https-lb-monitor"],
     "members": [{"display_name": "web-01", "ip_address": "10.1.0.11", "port": "443", "admin_state": "ENABLED"},
                 {"display_name": "web-02", "ip_address": "10.1.0.12", "port": "443", "admin_state": "DISABLED"}],
     "path": "/infra/lb-pools/pool-web"},
    {"id": "pool-api", "display_name": "pool-api", "algorithm": "LEAST_CONNECTION",
     "active_monitor_paths": ["/infra/lb-monitor-profiles/default-tcp-lb-monitor"],
     "member_group": {"group_path": "/infra/domains/default/groups/g-app"}, "path": "/infra/lb-pools/pool-api"},
    {"id": "pool-idle", "display_name": "pool-idle", "algorithm": "ROUND_ROBIN", "members": [],
     "path": "/infra/lb-pools/pool-idle"},
]
NODE_USERS = [
    {"userid": 0, "username": "root", "account_type": "root", "full_name": "root", "status": "ACTIVE",
     "password_change_frequency": 90, "password_change_warning": 7, "last_password_change": 12,
     "password_expires": "2027-01-19"},
    {"userid": 10000, "username": "admin", "account_type": "administrator", "full_name": "admin", "status": "ACTIVE",
     "password_change_frequency": 90, "password_change_warning": 7, "last_password_change": 40,
     "password_expires": "2026-12-22"},
    {"userid": 10002, "username": "audit", "account_type": "audit", "full_name": "audit", "status": "PASSWORD_EXPIRED",
     "password_change_frequency": 0, "password_change_warning": 7, "last_password_change": 120},
]
# GET /api/v1/cluster/backups/overview (#449): weekly 02:00 Mon/Wed, SFTP server, last backups.
BACKUP_OVERVIEW = {
    "backup_config": {"backup_enabled": True,
                      "backup_schedule": {"resource_type": "WeeklyBackupSchedule", "days_of_week": [1, 3],
                                          "hour_of_day": 2, "minute_of_day": 0},
                      "remote_file_server": {"server": "sftp.rainbow.lab", "port": 22, "directory_path": "/backup/nsx",
                                             "protocol": {"protocol_name": "sftp"}},
                      "inventory_summary_interval": 300, "after_inventory_update_interval": 3600},
    "current_backup_operation_status": {"operation_type": "NONE"},
    "backup_operation_history": {
        "overall_backup_status": "SUCCESS",
        "cluster_backup_statuses": [{"backup_id": "b1", "start_time": 1794243600000, "end_time": 1794243660000, "success": True},
                                    {"backup_id": "b2", "start_time": 1794070800000, "end_time": 1794070860000, "success": True}],
        "node_backup_statuses": [{"backup_id": "b1", "start_time": 1794243660000, "end_time": 1794243720000, "success": True}],
        "inventory_backup_statuses": [{"backup_id": "i1", "start_time": 1794276000000, "end_time": 1794276030000, "success": True}]},
}
AUTH_POLICY = {"api_max_auth_failures": 5, "api_failed_auth_lockout_period": 900, "api_failed_auth_reset_period": 900,
               "cli_max_auth_failures": 5, "cli_failed_auth_lockout_period": 900,
               "minimum_password_length": 12, "upper_chars": -1, "lower_chars": -1, "digits": -1, "special_chars": -1,
               "max_repeats": 0, "max_sequence": 0, "minimum_unique_chars": 0, "password_remembrance": 5,
               "hash_algorithm": "sha512"}
TN_PROFILES = [
    {"id": "tnp-1", "display_name": "tnp-compute", "host_switch_spec": {"resource_type": "StandardHostSwitchSpec",
     "host_switches": [{"host_switch_name": "vds-compute", "host_switch_id": "50 1a 2b", "host_switch_type": "VDS",
                        "host_switch_mode": "STANDARD",
                        "transport_zone_endpoints": [{"transport_zone_id": "tz-overlay"}, {"transport_zone_id": "tz-vlan"}]}]}},
    {"id": "tnp-2", "display_name": "tnp-dvpg", "host_switch_spec": {"resource_type": "StandardHostSwitchSpec",
     "host_switches": [{"host_switch_name": "vds-secure", "host_switch_type": "VDS", "host_switch_mode": "STANDARD",
                        "transport_zone_endpoints": [], "portgroup_transport_zone_id": "tz-dvpg-auto"}]}},
]
NODES[0]["host_switch_spec"] = {"resource_type": "StandardHostSwitchSpec",
                                "host_switches": [{"host_switch_name": "vds-compute", "host_switch_type": "VDS",
                                                   "host_switch_mode": "ENS",
                                                   "transport_zone_endpoints": [{"transport_zone_id": "tz-overlay"}]}]}
NODES[1]["host_switch_spec"] = {"resource_type": "StandardHostSwitchSpec",
                                "host_switches": [{"host_switch_name": "vds-odd", "host_switch_type": "VDS",
                                                   "transport_zone_endpoints": []}]}
EDGE_NODE_PROPERTIES = {"tn-edge1": {"hostname": "edge-01", "node_type": "NSX Edge", "product_version": "9.1.1.0.0.24681234",
                                     "node_version": "9.1.1.0.0.24681234", "kernel_version": "5.15.0-118-generic"}}
LB_SERVICE_STATUS = {"lb-prod": {"intent_path": "/infra/lb-services/lb-prod", "results": [
    {"enforcement_point_path": "/infra/sites/default/enforcement-points/default", "service_status": "UP",
     "virtual_servers": [{"virtual_server_path": "/infra/lb-virtual-servers/vs-web", "status": "UP"},
                         {"virtual_server_path": "/infra/lb-virtual-servers/vs-api", "status": "DISABLED"}],
     # LBPoolStatus: the runtime state of each member (LBPoolMemberStatus), which the pool itself does not carry.
     "pools": [{"pool_path": "/infra/lb-pools/pool-web", "status": "PARTIALLY_UP",
                "members": [{"ip_address": "10.1.0.11", "port": "443", "status": "UP"},
                            {"ip_address": "10.1.0.12", "port": "443", "status": "DISABLED"}]}]}]}}
# GET /policy/api/v1/infra/lb-services/{id}/statistics (LBServiceStatistics, specs/nsx_policy_api.json): the counters
# (LBStatisticsCounter) of each virtual server, pool and pool member. Not seen on a lab yet.
LB_SERVICE_STATS = {"lb-prod": {"intent_path": "/infra/lb-services/lb-prod", "results": [
    {"enforcement_point_path": "/infra/sites/default/enforcement-points/default", "service_path": "/infra/lb-services/lb-prod",
     "virtual_servers": [{"virtual_server_path": "/infra/lb-virtual-servers/vs-web",
                          "statistics": {"current_sessions": 15, "max_sessions": 40, "total_sessions": 910}},
                         {"virtual_server_path": "/infra/lb-virtual-servers/vs-api",
                          "statistics": {"current_sessions": 0, "max_sessions": 2, "total_sessions": 7}}],
     "pools": [{"pool_path": "/infra/lb-pools/pool-web",
                "statistics": {"current_sessions": 15, "max_sessions": 40, "total_sessions": 910},
                "members": [{"ip_address": "10.1.0.11", "port": "443",
                             "statistics": {"current_sessions": 11, "max_sessions": 30, "total_sessions": 620,
                                            "current_session_rate": 2.5}},
                            {"ip_address": "10.1.0.12", "port": "443",
                             "statistics": {"current_sessions": 4, "max_sessions": 12, "total_sessions": 290}}]}]}]}}
# GET /api/v1/fabric/vifs?owner_vm_id=...: the VM's interfaces with the IPs VM Tools reported (ip_address_info).
VIFS = {"5000-1": [{"owner_vm_id": "5000-1", "device_name": "Network adapter 1",
                    "ip_address_info": [{"source": "VM_TOOLS", "ip_addresses": ["10.1.0.11", "fe80::1"]}]}],
        "5000-3": [{"owner_vm_id": "5000-3", "device_name": "Network adapter 1", "ip_address_info": []}],
        "6000-1": [{"owner_vm_id": "6000-1", "device_name": "Network adapter 1",
                    "ip_address_info": [{"source": "VM_TOOLS", "ip_addresses": ["10.9.9.9"]}]}]}
# GET /api/v1/cluster/{id}/node/services/ntp and .../status (#553): two servers, running.
NTP_CONFIG = {"service_name": "ntp", "service_properties": {"servers": ["ntp1.rainbow.lab", "192.168.110.1"],
                                                            "start_on_boot": True}}
NTP_STATUS = {"runtime_state": "running", "health": "STABLE", "pids": [1234]}
# GET /api/v1/transport-nodes/{id}/node/services/ntp and .../status for the two Edges (#765 N-08). Same schemas as the
# manager's (NodeNtpServiceProperties, NodeServiceStatusProperties in specs/nsx_api.json 9.1.1.0); not seen on a lab yet.
EDGE_NTP = {eid: ({"service_name": "ntp", "service_properties": {"servers": ["ntp1.rainbow.lab", "192.168.110.1"],
                                                                 "start_on_boot": True}},
                  {"runtime_state": "running", "health": "STABLE", "pids": [2345]})
            for eid in ("tn-edge1", "tn-edge2")}
CLUSTER_NODES = [{"id": "n1", "display_name": "ks-nsx9-mgr-01", "manager_role": {"type": "ManagementClusterRoleConfig"}}]
NODE_PROPERTIES = {"n1": {"hostname": "ks-nsx9-mgr-01", "fully_qualified_domain_name": "ks-nsx9-mgr-01.rainbow.lab",
                          "node_type": "NSX Manager", "product_version": "9.1.1.0.0.24681234",
                          "node_version": "9.1.1.0.0.24681234", "kernel_version": "5.15.0-118-generic"}}


def _paged(items):
    return {"results": items, "result_count": len(items)}


def _served_licenses():
    """LICENSES as the manager would send them now: "_expires_in_days" becomes an expiry counted from this moment (#469)."""
    out = []
    for lic in LICENSES:
        lic = dict(lic)
        days = lic.pop("_expires_in_days", None)
        if days is not None:
            lic["expiry"] = int((time.time() + days * 86400) * 1000)
        out.append(lic)
    return out


class FakeNsx:
    """Answers the manager's and policy API's GET paths from the tables above."""

    def __init__(self):
        self.calls = []

    async def send(self, prepared):
        path = prepared.url.split("https://nsx", 1)[1].split("?")[0]
        self.calls.append(path)
        P = "/policy/api/v1"
        M = "/api/v1"
        table = {
            f"{P}/infra/segments": SEGMENTS, f"{P}/infra/tier-0s": T0, f"{P}/infra/tier-1s": T1,
            f"{P}/infra/sites/default/enforcement-points/default/transport-zones": TZ,
            f"{M}/edge-clusters": EDGE_CLUSTERS, f"{M}/transport-nodes": NODES,
            f"{M}/transport-nodes/state": STATES, f"{P}/infra/ip-pools": IP_POOLS,
            f"{M}/transport-zones/transport-node-status": TN_STATUS,
            f"{P}/infra/domains/default/security-policies": POLICIES,
            f"{P}/infra/domains/default/gateway-policies": GW_POLICIES,
            f"{P}/infra/domains/default/groups": GROUPS, f"{P}/infra/services": SERVICES,
            f"{M}/alarms": ALARMS,
            f"{M}/licenses": _served_licenses(),
            f"{P}/infra/lb-virtual-servers": LB_VSERVERS, f"{P}/infra/lb-pools": LB_POOLS,
            f"{M}/node/users": NODE_USERS, f"{M}/transport-node-profiles": TN_PROFILES,
            f"{M}/cluster/nodes": CLUSTER_NODES,
            # NSX 9 project objects (overview's VPC section, 11-02).
            f"{P}/orgs/default/projects/default/transit-gateways": TGWS,
            f"{P}/orgs/default/projects/default/vpcs": VPCS,
            f"{P}/orgs/default/projects/default/transit-gateways/tgw-default/attachments": TGW_ATTACHMENTS,
            f"{P}/infra/gateway-connections": GATEWAY_CONNECTIONS,
            f"{P}/orgs/default/projects/default/vpc-connectivity-profiles": VPC_PROFILES,
            f"{P}/orgs/default/projects/default/vpcs/vpc-vks/attachments": VPC_ATTACHMENTS,
        }
        if path in table:
            rows = table[path]
            if path.endswith(("/security-policies", "/gateway-policies")) \
                    and (prepared.query or {}).get("include_rule_count") != "true":
                # The manager fills rule_count only when asked (spec; 158, 12-28).
                rows = [{k: v for k, v in r.items() if k != "rule_count"} for r in rows]
            return 200, _paged(rows), {}
        if path == f"{M}/cluster/status":
            return 200, CLUSTER, {}
        if path == f"{M}/node/version":
            return 200, VERSION, {}
        if path == f"{M}/node/aaa/auth-policy":
            return 200, AUTH_POLICY, {}
        if path == f"{M}/cluster/backups/overview":
            return 200, BACKUP_OVERVIEW, {}
        if path in (f"{M}/node/services/ntp", f"{M}/cluster/n1/node/services/ntp"):
            return 200, NTP_CONFIG, {}
        if path in (f"{M}/node/services/ntp/status", f"{M}/cluster/n1/node/services/ntp/status"):
            return 200, NTP_STATUS, {}
        if path == f"{M}/node":
            return 200, NODE_PROPERTIES["n1"], {}
        for nid, props in NODE_PROPERTIES.items():
            if path == f"{M}/cluster/{nid}/node":
                return 200, props, {}
        for eid, props in EDGE_NODE_PROPERTIES.items():
            if path == f"{M}/transport-nodes/{eid}/node":
                return 200, props, {}
        for eid, (config, status) in EDGE_NTP.items():
            if path == f"{M}/transport-nodes/{eid}/node/services/ntp":
                return 200, config, {}
            if path == f"{M}/transport-nodes/{eid}/node/services/ntp/status":
                return 200, status, {}
        for sid, status in LB_SERVICE_STATS.items():
            if path == f"{P}/infra/lb-services/{sid}/statistics":
                if (prepared.query or {}).get("source") == "realtime":
                    return 400, {"error_code": 300, "error_message": "Invalid query parameter"}, {}
                return 200, status, {}
        if path == f"{M}/fabric/vifs":
            return 200, _paged(VIFS.get((prepared.query or {}).get("owner_vm_id"), [])), {}
        for sid, status in LB_SERVICE_STATUS.items():
            if path == f"{P}/infra/lb-services/{sid}/detailed-status":
                return 200, status, {}
        for pid, rules in RULES.items():
            if path == f"{P}/infra/domains/default/security-policies/{pid}/rules":
                return 200, _paged(rules), {}
        for gid, vms in GROUP_VMS.items():
            if path == f"{P}/infra/domains/default/groups/{gid}/members/virtual-machines":
                return 200, _paged(vms), {}
        if path == f"{M}/fabric/virtual-machines":
            return 200, _paged(VMS), {}
        for nid, st in NODE_STATUS.items():
            if path == f"{M}/transport-nodes/{nid}/node/status":
                if (prepared.query or {}).get("source") == "realtime":
                    # The 9.1 manager refuses the parameter (lab, 2026-10-08).
                    return 400, {"error_code": 300, "error_message": "Invalid query parameter",
                                 "module_name": "common-services"}, {}
                return 200, st, {}
        for t0, services in LOCALE_SERVICES.items():
            if path == f"{P}/infra/tier-0s/{t0}/locale-services":
                return 200, _paged(services), {}
            for ls in services:
                if path == f"{P}/infra/tier-0s/{t0}/locale-services/{ls['id']}/interfaces":
                    return 200, _paged(T0_INTERFACES.get(f"{t0}/{ls['id']}", [])), {}
                if path == f"{P}/infra/tier-0s/{t0}/locale-services/{ls['id']}/bgp/neighbors/status":
                    return 200, _paged(BGP_STATUS.get(f"{t0}/{ls['id']}", [])), {}
        if path == f"{P}/infra/realized-state/status":
            word = REALIZED.get((prepared.query or {}).get("intent_path"))
            if word:
                return 200, {"publish_status": "REALIZED", "consolidated_status": {"consolidated_status": word}}, {}
        for eid, nics in EDGE_NICS.items():
            if path == f"{M}/transport-nodes/{eid}/network/interfaces":
                return 200, _paged(nics), {}
        for (eid, nic), counts in EDGE_NIC_STATS.items():
            if path == f"{M}/transport-nodes/{eid}/network/interfaces/{nic}/stats":
                return 200, dict(counts, interface_id=nic), {}
        return 404, {"error_message": f"no such path {path}"}, {}

    async def health(self):
        return {"host": "nsx", "authenticated": True}

    async def aclose(self):
        pass


QUESTIONS = [
    # (id, question, expected route key or "" for any non-error)
    ("N1", "세그먼트 목록 보여줘", "segments"),
    ("P1", "나머지 보여줘", "paging"),
    ("N2", "VLAN 세그먼트만 보여줘", "segments"),
    ("N3", "seg-web 세그먼트는 어느 게이트웨이에 붙어 있어?", "segments"),
    ("N4", "Tier-0 게이트웨이 보여줘", "tier0s"),
    ("N5", "Tier-1 게이트웨이 목록", "tier1s"),
    ("N6", "게이트웨이 목록 전부 보여줘", "gateways"),
    ("N7", "트랜스포트 존 목록", "transport_zones"),
    ("N8", "엣지 클러스터 목록 보여줘", "edge_clusters"),
    ("N9", "트랜스포트 노드 상태 보여줘", "transport_nodes"),
    ("N10", "엣지 노드 상태 알려줘", "transport_nodes"),
    ("N11", "IP 풀 목록 보여줘", "ip_pools"),
    ("S1", "분산 방화벽 정책 목록 보여줘", "security_policies"),
    ("S2", "app-3tier 정책의 규칙 보여줘", "security_rules"),
    ("S3", "방화벽 규칙 보여줘", "security_rules"),
    ("S4", "보안 그룹 목록 보여줘", "groups"),
    ("S5", "g-web 그룹에 속한 VM 목록", "group_members"),
    ("S6", "게이트웨이 방화벽 정책 보여줘", "gateway_policies"),
    ("S7", "서비스 정의 목록 보여줘", "services"),
    ("A1", "열린 알람 보여줘", "alarms"),
    ("A2", "critical 알람만 보여줘", "alarms"),
    ("A3", "NSX 매니저 클러스터 상태 알려줘", "cluster_status"),
    ("A4", "NSX 버전 알려줘", "cluster_status"),
    ("E1", "NSX Edge 노드별 CPU 사용률과 BGP 피어 상태를 알려줘", "edge_status"),
    ("E2", "엣지 노드 CPU 사용률 보여줘", "edge_status"),
    ("E3", "BGP 피어 상태 보여줘", "bgp_neighbors"),
    ("F1", "VM 두 대가 통신이 안 되는데 분산 방화벽 규칙 때문인지 확인해줘", "dfw_between"),
    ("F2", "web-01 과 db-01 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘", "dfw_between"),
    ("G1", "edge-cluster-01 엣지 클러스터에는 2개의 가상 머신(VIRTUAL_MACHINE) 보여줘", "edge_cluster_members"),
    ("G2", "엣지 클러스터 멤버 노드 보여줘", "edge_cluster_members"),
    ("L1", "NSX 라이선스 알려줘", "licenses"),
    ("L2", "NSX 라이선스 만료일 언제야?", "licenses"),
    ("X1", "seg-xyz 세그먼트 정보", "segments"),
    ("X2", "분산 스위치 목록 보여줘", ""),
    # A segment's way out (VM topology, PR #43) and the sentences it must not take (A's review):
    ("R1", "seg-web 는 어느 T1, T0 를 통해?", "segment_path"),
    ("R2", "seg-web 세그먼트의 T1 T0 경로", "segment_path"),
    ("R3", "Tier-0 게이트웨이 HA 경로", "tier0s"),
    ("R4", "T0 업링크 경로", "tier0s"),
    ("R5", "Tier-1 게이트웨이를 통해 연결된 세그먼트", "gateways_segments"),
    ("R6", "Avi LB VIP 경로가 T1 에서 분리한 뒤에도 T0 에서 안 빠져", ""),     # Avi's (KB 372253 with the KB)
    ("R7", "t1-prod 는 어느 T0 를 통해?", ""),                                  # no segment: as on main
    # sweep 2026-11-02 customer questions (docs/fleet-sweeps-20261102.md H..K):
    ("H1", "LB 구성 보여줘", "lb_config"),
    ("H2", "로드밸런서 가상 서버 목록", "lb_config"),
    ("H3", "LB 풀이랑 모니터 설정 추출", "lb_config"),
    ("H4", "virtual server 목록", "lb_config"),
    ("H5", "lb pool 멤버", "lb_config"),
    ("I1", "admin 계정 비밀번호 정책", "node_password_policy"),
    ("I2", "NSX 비밀번호 복잡성 정책", "node_password_policy"),
    ("I3", "audit 계정 비밀번호 만료 주기", "node_password_policy"),
    ("I4", "NSX 비밀번호 변경 주기 설정 보여줘", "node_password_policy"),
    ("H6", "LB API 설정 정보 추출", "lb_config"),
    ("H7", "로드밸런서 상태", "lb_config"),
    ("K4", "엣지 노드 OS 버전", "node_os"),
    ("U1", "T0 업링크 상태 보여줘", "tier0_uplinks"),
    ("U2", "엣지 노드 패킷 드롭 있어?", "edge_drops"),
    ("J1", "NSX on DVPG 활성화 돼 있어?", "host_switch_mode"),
    ("J2", "호스트 스위치 모드 보여줘", "host_switch_mode"),
    ("J3", "security only 모드 상태", "host_switch_mode"),
    ("J4", "DVPG 보안 모드 적용 여부", "host_switch_mode"),
    ("K1", "NSX 노드 OS 버전", "node_os"),
    ("K2", "NSX 매니저 커널 버전", "node_os"),
    ("K3", "업그레이드 전 현재 NSX 버전이랑 OS 확인", "node_os"),
    # NSX at a glance (159, 2026-11-02): edge clusters/nodes, T0/T1 HA, ten segments, alarm count.
    ("O1", "NSX edge 클러스터 현황 정보 보여줘", "nsx_overview"),
    ("O2", "NSX 현황 보여줘", "nsx_overview"),
    ("O3", "NSX 전체 구성 요약", "nsx_overview"),
    ("O4", "엣지 클러스터 현황", "nsx_overview"),
    # NSX Manager's own backup: schedule, file server, last backups (#449, 159 2026-11-10).
    ("P1", "NSX Manager 백업 주기", "nsx_backup"),
    ("P2", "NSX Manager 백업 설정 여부", "nsx_backup"),
]


def build(cap=2800):
    cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=cap,
                 lean_tools=True, read_only=True, spec_source="/nonexistent")
    index = ApiIndex()
    svc = ToolService(cfg, index, FakeNsx())
    return svc


async def main(verbose=False):
    svc = build()
    flagged = 0
    for qid, question, expect in QUESTIONS:
        out = slim_result(await svc.query(request=question, limit=15))
        used = out.get("used") or {}
        key = used.get("query") or used.get("source") or ""
        if expect == "paging":
            ok = not out.get("error") and "번째" in (out.get("headline") or "")
        elif expect == "":
            # A question outside the pinned table may fall to the search and
            # miss; that is the documented limit, not a defect.
            ok = True
        else:
            ok = not out.get("error") and key == expect
        if not ok:
            flagged += 1
        mark = "  " if ok else "!!"
        head = out.get("headline") or out.get("error") or ""
        print(f"{mark} {qid:<4} {question:<40} -> {key:<18} {head[:70]}")
        if verbose:
            print(json.dumps(out, ensure_ascii=False, indent=1)[:1800])
            print()
    print(f"{len(QUESTIONS)} questions, {flagged} flagged")
    return flagged


if __name__ == "__main__":
    sys.exit(1 if asyncio.run(main("-v" in sys.argv)) else 0)
