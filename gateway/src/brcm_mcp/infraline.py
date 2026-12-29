"""Whose answer it is: one line in front of an environment answer naming the infrastructure it was read from.

With three infrastructures registered on 159 (VCF 9.x, vSphere 8.0, vSphere 7.0), "데이터스토어 목록 보여줘" answered
"데이터스토어 12개를 표시합니다." and a table -- nothing said which of the three it was, and nothing said how to see
another one's; segments, VDS and every other value that differs per infrastructure read the same (the admin,
2026-11-17). A product cannot say it: each knows one appliance and not that others are registered. The gateway
knows both, so the line is the gateway's (rule 1: nothing changes in servers/).

What is added, only when two or more infrastructures are registered (the notion infra.py lists by):
- the lead, in front of the product's own first line (the model pastes `headline` verbatim as line 1, and a small
  model copies the first sentence, so the product's count or verdict stays right behind it):
  "**<infrastructure>**(<kind>, vCenter <name>) 에서 조회한 결과입니다. ". The kind is said only when a version was
  already read (infra's cache): no call is made for this line. An NSX, Operations or Logs answer names the
  appliance that gave it, and the infrastructure only where the fleet's discovery tied the two together.
- the guide, under a list: the same question with another infrastructure's name, and chips that ask it. Only names
  that reach a copy of the same product are offered: a legacy vCenter has no NSX, Operations or Logs of its own
  (targets.py), so those answers are guided only towards domains that have a copy. The chips are written the way
  the router's own are (targets.chip_for), and a copy's answer gets none without a name: pressed, that one was the
  default vCenter's answer under another infrastructure's (R705-14; the admin, 2026-11-17).
- where the product already wrote its chips out as finished lines in `note` (vCenter's lean server, #236: the
  model copies those lines and does not turn the `next` array into a list), the guide and the added chips go INTO
  that block -- the sentence as a line before "이어서 물어볼 만한 것:", the chips as lines of the list (R717-1).

What the line never does is say less than what it replaces: the router's "[대상(target): …]" stays when the cap has
no room for the domain or the appliance (R717-3), and "[기본 vCenter(<host>) 의 VM]" always stays -- that line
says the VM asked for by another infrastructure's name is VCF's, which the general line does not (the admin).

Which answers are headed is decided here and nowhere else, by the kind of answer the product gave (CLASSES), never
by the words of the question. It runs on the answer the user gets (the hand-over's outermost call), so the
gateway's own questions to a product -- the fan-out, the infrastructure overview, a chart's base question, a
probe -- are never headed. BRCM_INFRA_LINE=off is main.
"""
from __future__ import annotations

import copy
import logging
import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import envswitch, infra, infrafleet, infratopo, language
from .incident import _chars
from .plain import finished_chips, with_chips
from .vmtopo import wire_len

log = logging.getLogger("brcm_mcp.infraline")

# Chips for other infrastructures at most: they come after the product's own, which are never pushed out.
CHIPS = 2
# Names in the guide sentence; the rest as a count (infra._some).
NAMED = 3

TITLES = {"nsx": "NSX Manager", "ops": "VCF Operations", "logs": "VCF Operations for Logs"}
_HOST_ENV = {"nsx": ("NSX_HOST",), "ops": ("OPS_HOST", "API_HOST"), "logs": ("LOGS_HOST",)}
_CAP_ENV = {"vcenter": ("VC_MAX_RESPONSE_CHARS",), "ops": ("OPS_MAX_RESPONSE_CHARS", "API_MAX_RESPONSE_CHARS"),
            "logs": ("LOGS_MAX_RESPONSE_CHARS",), "nsx": ("NSX_MAX_RESPONSE_CHARS",)}

# The head line the fleet router puts in front of a copy's answer (fleet.tag_answer): the lead takes its place
# -- one line names the source, not two -- as long as it still says which copy (_says_which).
_TARGET_TAG = "[대상(target): {key}] "
# A first line that is a block of markdown (a chart, a table, a heading, a list): text in front of it on the same
# line would break the block, so the lead stands on its own line there.
_BLOCK = re.compile(r"\s*(?:```|\||#{1,6} |[-*+] |> |\d+\. )")


def enabled() -> bool:
    return envswitch.on("BRCM_INFRA_LINE")


def cap(product: str) -> int:
    """The cap the headed answer stays under: the answering product's own (the answer is its answer)."""
    return _chars("BRCM_INFRA_LINE_CHARS", *_CAP_ENV.get(product, ()))


# ------------------------------------------------------------------ which answers
ENV, LIST, LEFT = "environment", "environment list", ""


def _used(payload: Dict[str, Any]) -> Dict[str, Any]:
    return payload.get("used") if isinstance(payload.get("used"), dict) else {}


def _is_document(payload: Dict[str, Any]) -> bool:
    from .handover import no_environment_value
    used = _used(payload)
    return no_environment_value(payload) or payload.get("source") == "kb" \
        or str(used.get("source") or "") in ("knowledge-base", "kb") or "matched_by" in used


def _is_list(payload: Dict[str, Any]) -> bool:
    """A table of the infrastructure's objects that was not narrowed to one of them or by a condition: the same
    question asked of another infrastructure is that infrastructure's table."""
    data = payload.get("data")
    used = _used(payload)
    return isinstance(data, dict) and isinstance(data.get("table"), str) \
        and not any(payload.get(k) for k in ("page", "filter", "matched", "resolved_name")) \
        and not any(used.get(k) for k in ("resolved_name", "vm_in", "vm_check"))


# The one table: the first row whose test holds decides. Everything a product answered that is none of the rows
# above the last is a value of the environment that product reads (handover.no_environment_value says the same of
# Operations' and Logs' answers), and that differs per infrastructure.
CLASSES: List[Tuple[str, Callable[[Dict[str, Any]], bool], str]] = [
    ("an error, a refusal, a hand-off to another tool", lambda p: bool(p.get("error") or p.get("redirect")
                                                                     or p.get("ok") is False), LEFT),
    ("the gateway's own answer (infrastructure list or summary, fan-out, legacy reply, incident, issues, chart)",
     lambda p: str(_used(p).get("source") or "").startswith("gateway-"), LEFT),
    ("a document (KB, manual, lifecycle table) or a miss in the documents", _is_document, LEFT),
    ("a question back to the user (candidates to choose from)", lambda p: bool(p.get("candidates")), LEFT),
    ("a follow-up on the answer before (a solution, a KB of it)", lambda p: _used(p).get("source") == "follow-up", LEFT),
    # "[기본 vCenter(<host>) 의 VM] …": asked by another infrastructure's name, answered by the default vCenter. The
    # router's line says exactly that and the general line would not (159 run 43903967205; the admin, 2026-11-17).
    ("a VM of the default vCenter found under another target's name", lambda p: _used(p).get("vm_in") == "default", LEFT),
    ("a list of the environment's objects", _is_list, LIST),
    ("any other value of the environment (one object, a count, a state, a picture, a continued page)",
     lambda p: True, ENV),
]


def classify(payload: Any) -> str:
    if not isinstance(payload, dict):
        return LEFT
    return next(kind for _, test, kind in CLASSES if test(payload))


# ------------------------------------------------------------------ who answered
def _targets() -> List[Any]:
    from . import targets
    return targets.configured()


def _clean(host: str) -> str:
    return (host or "").strip().split("://")[-1].split("/")[0].strip()


def _mounted_host(product: str) -> str:
    return next((h for h in (_clean(os.getenv(e, "")) for e in _HOST_ENV.get(product, ())) if h), "")


def _site(host: str, estate: List[infra.Infra]):
    host = (host or "").strip().lower()
    return next(((one, s) for one in estate for s in one.sites if host and s.host.strip().lower() == host), (None, None))


def _mounted_site(estate: List[infra.Infra]):
    # infras(_no_call) marks the mounted vCenter with the call it was given.
    return next(((one, s) for one in estate for s in one.sites if s.call is infra._no_call), (None, None))


def _answering_target(payload: Dict[str, Any]):
    key = payload.get("target")
    return next((t for t in _targets() if t.domain.key == key), None) if isinstance(key, str) and key else None


def _name_bits(product: str, payload: Dict[str, Any], estate: List[infra.Infra]) -> Tuple[str, List[str]]:
    """(the name in bold, what is known beside it) of whoever gave this answer; ("", []) when nothing is known."""
    from .fleet import _same_host
    from .targets import _host
    target = _answering_target(payload)
    if payload.get("target") and target is None:
        return "", []
    if product == "vcenter":
        one, site = _site(_host(target), estate) if target is not None else _mounted_site(estate)
        if one is None:
            return "", []
        kind = infra.kind_label(site.host)
        bits = [one.via] if one.via and not (one.via == "vCenter" and kind) else []
        bits += [kind] if kind else ["레거시 vCenter"] if one.platform == infra.LEGACY else []
        if one.platform == infra.VCF and not site.unnamed:
            several = len({s.domain for s in one.sites}) > 1 and site.domain
            bits.append(f"{site.domain} 도메인 vCenter {site.name}" if several else f"vCenter {site.name}")
        return one.name, bits
    title = TITLES.get(product, "")
    if not title:
        return "", []
    if product != "nsx":
        # Operations and Logs are appliances of their own: which infrastructures each collects is not read anywhere.
        host = _mounted_host(product)
        return (f"{title} {host}", []) if host else ("", [])
    # NSX belongs to the domain SDDC Manager listed it under; the mounted one to the fleet's primary domain when
    # that domain's NSX is the same appliance. Otherwise only the appliance is known.
    dom = target.domain if target is not None else next(
        (t.domain for t in _targets() if t.primary and t.domain.nsx and _same_host(t.domain.nsx.host, _mounted_host("nsx"))),
        None)
    host = dom.nsx.host if dom is not None and dom.nsx else _mounted_host("nsx")
    if not host:
        return "", []
    one, site = _site(dom.vcenter.host if dom is not None and dom.vcenter else "", estate)
    if one is None or one.platform != infra.VCF:
        return f"{title} {host}", []
    kind = infra.kind_label(site.host)
    return one.name, ([kind] if kind else []) + [f"{title} {infra._short(host)}"]


def lead(name: str, bits: List[str], level: str = "full") -> str:
    """"**ks-sddc9-mgr.rainbow.lab**(VCF 9.x, vCenter ks-vcs9-mgmt) 에서 조회한 결과입니다. " -- shorter as the cap
    asks: without the parenthesis, then the name alone."""
    if level == "name":
        return f"**{name}**: "
    said = f"({', '.join(bits)})" if bits and level == "full" else ""
    if language.current() == "en":
        # An English answer: the model kept this line in Korean on 159 (a bold name reads as a label), so it is ours
        # to write in English, the kinds in it too.
        bits = [b.replace("레거시 vCenter", "legacy vCenter").replace(" 도메인 vCenter ", " domain, vCenter ")
                .replace(infra.UNSURE_KIND, "(VCF not confirmed)").replace(infra.UNREAD_KIND, "(version not read)")
                for b in bits]
        return f"Read from **{name}**" + (f" ({', '.join(bits)})" if said else "") + ". "
    return f"**{name}**" + said + " 에서 조회한 결과입니다. "


# ------------------------------------------------------------------ the other infrastructures
def _others(product: str, payload: Dict[str, Any]) -> Tuple[List[Tuple[str, Any]], bool]:
    """((name, target) of every other copy of this product a name in front of a question reaches; whether the mounted
    one is another too). Each name is checked against the router's own reading of names, so a chip never asks what
    would be refused or sent elsewhere. The mounted appliance gets no name and is never offered by one: the router
    sends it a sentence that names no copy, as it was -- and the product read its own host name in "ks-vcs9-mgmt
    클러스터 목록 보여줘" as an object it does not have (not_found, R717-4)."""
    from .fleet import PER_DOMAIN, named_targets
    from .targets import chip_name
    if product not in PER_DOMAIN:
        return [], False
    targets = _targets()
    here = _answering_target(payload)
    found: List[Tuple[str, Any]] = []
    for t in targets:
        if t is here or t.primary or t.servers.get(product) is None:
            continue
        name = chip_name(t, targets)
        if named_targets(targets, name) == [t] and name not in [n for n, _ in found]:
            found.append((name, t))
    return found, here is not None and not here.primary


def _plain_question(payload: Dict[str, Any], request: str) -> str:
    """The question without the name that picked its target: what another name is put in front of."""
    from .fleet import without_target_name
    target = _answering_target(payload) or next((t for t in _targets() if t.primary), None)
    text = " ".join((request or "").split())
    return (without_target_name(target, text) or text) if target is not None else text


def guide(names: List[str], question: str, mounted: str = "", listed: bool = True, example: str = "") -> str:
    """How to ask the others: a name in front for a copy (`example`, the first chip as it is written), no name for
    the mounted one (`mounted`, its name)."""
    parts = []
    en = language.current() == "en"
    if names:
        ask = example or f"{names[0]} {question}"
        parts.append(f"For another infrastructure, put its name in the question, e.g. \"{ask}\"" if en else
                     f"다른 인프라는 \"{ask}\" 처럼 인프라 이름을 붙여 물어보세요")
    if mounted:
        parts.append(f"Without a name, \"{question}\" answers for the default infrastructure ({mounted})" if en else
                     f"이름 없이 \"{question}\" 로 물으면 기본 인프라({mounted})의 답입니다")
    text = ". ".join(parts)
    if listed and names:
        more = f" and {len(names) - NAMED} more" if len(names) > NAMED else ""
        text += (f" -- other registered infrastructures (vCenter): {', '.join(names[:NAMED])}{more}" if en else
                 f" — 등록된 다른 인프라(vCenter): {infra._some(names, NAMED)}")
    return text + "."


# ------------------------------------------------------------------ the product's finished lines
def _into_note(note: Any, said: str, chips: List[str]) -> Any:
    """`note` with the guide sentence and the added chips where the model will write them.

    Inside the product's finished block when there is one: a sentence joined on after it stood on the last chip's
    line of a block that says "exactly as written … no other offers", and the added chips were in `next` alone, which
    the model does not print (R717-1, #236; 159 11-17: the sentence was written, the added chips never)."""
    block = finished_chips(note)
    if block is None:
        if not said:
            return note
        # No finished text to add to: `note` is what the products tell the model with.
        told = "After the table and its lines, after a blank line, write: " + said
        return f"{note} {told}" if isinstance(note, str) and note.strip() else told
    if not said and not chips:
        return note
    return with_chips(note, block[1] + [c for c in chips if c not in block[1]], said)


def _says_which(line: str, target: Any, product: str) -> bool:
    """Whether `line` still tells this copy from the others, as the router's "[대상(target): <instance>/<domain>]" did:
    by the domain's name or its appliance's. Shortened for the cap, "**sddc-a.rainbow.lab** 에서 …" read the same for
    the workload domain as for the management domain (R717-3)."""
    dom = target.domain
    account = getattr(dom, product, None)
    names = [dom.name, infra._short(account.host) if account is not None and account.host else ""]
    return any(n and n.lower() in line.lower() for n in names)


# ------------------------------------------------------------------ the answer
def _first_line_key(payload: Dict[str, Any]) -> str:
    # Where the fleet router's tag goes (fleet.tag_answer): the one line the model prints first.
    return next((k for k in ("reply", "suggested_reply", "headline") if isinstance(payload.get(k), str)), "")


def head(payload: Any, product: str = "vcenter", request: str = "", name: str = "") -> Optional[Dict[str, Any]]:
    """The answer with who gave it in front (and, under a list, how to ask the others), or None to leave it."""
    if not enabled():
        return None
    kind = classify(payload)
    key = _first_line_key(payload) if kind else ""
    if not key:
        return None
    estate = infra.infras(infra._no_call)
    if len(estate) < 2:
        return None                                 # one infrastructure: there is nothing to tell apart
    who, bits = _name_bits(product, payload, estate)
    if not who:
        return None
    from .targets import chip_for
    first = payload[key]
    here = _answering_target(payload)
    tag = _TARGET_TAG.format(key=payload.get("target"))
    tagged = here is not None and first.startswith(tag)
    if tagged:
        first = first[len(tag):]
    question = _plain_question(payload, request)
    others, bare = _others(product, payload) if kind == LIST and question and not name else ([], False)
    names = [n for n, _ in others]
    mounted = _name_bits(product, {}, estate)[0] if bare else ""
    # As the router writes a copy's chips ("<이름> 의 VM …" in front of a VM word): "ks-vcs7 VM 하드웨어 버전 현황" is
    # the VM called ks-vcs7 where the VCSA is in its own inventory, not that vCenter's list (R717-2, R705r2-1).
    chips = [chip_for(t, question) for _, t in others][:CHIPS]
    guided = bool(chips or mounted)
    limit = cap(product)

    def build(level: str) -> Optional[Dict[str, Any]]:
        out = copy.deepcopy(payload)
        line = lead(who, bits, "full" if level in ("names", "sentence", "chips", "lead") else level)
        if tagged and not _says_which(line, here, product):
            return None
        # In `headline` always on the line: it reaches the model inside JSON, where a line break is copied as "\n".
        out[key] = (line.rstrip() + "\n\n" + first) if key != "headline" and _BLOCK.match(first) else line + first
        said, more = "", []
        if guided and level in ("names", "sentence", "chips"):
            have = out.get("next") if isinstance(out.get("next"), list) else []
            more = [c for c in chips if c not in have]
            if more:
                out["next"] = have + more
            if level != "chips":
                said = guide(names, question, mounted, listed=level == "names", example=chips[0] if chips else "")
        if said and key == "reply":
            # A finished reply: plain.py writes `next` under it as the list, so the sentence ends the reply.
            out["reply"] = out["reply"].rstrip() + "\n\n" + said
            said = ""
        told = _into_note(out.get("note"), said, more)
        if told is not None:
            out["note"] = told
        return out

    # What is given up for the cap, in order: the names in the guide, the guide sentence, its chips, the lead's
    # parenthesis, its sentence -- never a row or the first line of the product's answer, which is not cut here.
    for level in (("names", "sentence", "chips") if guided else ()) + ("lead", "brief", "name"):
        out = build(level)
        if out is None:
            break                                   # shorter says less than the router's tag did: the tag stays
        if wire_len(out) <= limit:
            return out
    # The product's answer filled its cap: it goes as it was (a copy's keeps the router's tag, which names it).
    return None


def headed(result: Any, product: Optional[str], tool: str = "", args: Optional[Dict[str, Any]] = None) -> Any:
    """`result` (a ToolResult) with head() applied; the result as it was when there is nothing to add or it fails.
    `product` is the product whose answer this call ended with (None: the gateway's own, or none)."""
    if not product or not tool.endswith("_query"):
        return result
    from .handover import as_result, result_payload
    try:
        args = args or {}
        out = head(result_payload(result), product, str(args.get("request") or ""), str(args.get("name") or ""))
    except Exception:  # noqa: BLE001 - a line of courtesy must not cost the answer (rule 3)
        log.exception("infra line: not added")
        return result
    return result if out is None else as_result(out)


def lined(result: Any, tool: str = "") -> Any:
    """`result` with Operations' status paragraph one object a line (infrafleet.status_lines_in), or as it was."""
    # The three switches that give Operations' answer as it was -- and only they: infra.fleet_on() also reads VC_TOPOLOGY_CHART
    # (infratopo.enabled), so a site that told the vCenter product "no mermaid" lost these lines too, which draw no chart (#733 review 1).
    if not tool.endswith("_query") or not (infra.enabled() and infratopo.switched_on() and infrafleet.enabled()):
        return result
    from .handover import as_result, result_payload
    try:
        out = infrafleet.status_lines_in(result_payload(result), cap("ops"))
    except Exception:  # noqa: BLE001 - a layout must not cost the answer (rule 3)
        log.exception("status lines: not laid out")
        return result
    return result if out is None else as_result(out)
