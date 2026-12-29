"""이름 하나로 객체를 고르는 네 경로(지표·느려짐·히트맵·패킷 드롭)의 되묻기 (#638, 2026-11-15 관리자 승인안).
Asking back on the four paths that pick one object by a name (metric, slowdown, heatmap, packet drops; #638).

안 A·B 뒤에도 남은 두 가지:
  - 물은 이름에 정확히 맞는(같거나 FQDN 의 호스트 부분이 같은) 후보가 둘이면(dup01.a.lab·dup01.b.lab, 같은 이름의 호스트와 VM)
    점수가 같아 Operations 가 먼저 돌려준 쪽을 조용히 골랐다 -- 순서에 따라 다른 객체의 값이 같은 문장의 답이 됐다(#638 3).
  - 이름 일부만 친 문장("esx08-holodeck")은 안 A 부터 not_found 다. 후보가 몇 개뿐인데도 이름을 다시 쳐 달라고만 했다.
그래서 이 경우들은 값을 내지 않고 후보를 보여 고르게 한다(호출 없음 -- 후보는 이미 읽은 이름 조회에서 나온다).
Two things were left after plans A and B: two candidates fitting the name exactly tied and the one Operations listed
first answered (the answer to one sentence depended on the order, #638 3), and a typed part of a name ended in
not_found even with only a few candidates. Those now show the candidates instead of a value; no extra call is
made, the candidates are the rows the name lookup already read.

표(관리자 승인안 그대로) / The table as approved:
  정확히 맞는 후보 하나 -> 그대로. 둘 이상 -> 되묻기(문장의 종류 낱말로 하나가 되면 그것).
  정확한 것이 없고 친 조각으로 시작하는 후보 하나 -> 첫 줄에 밝히고 그 객체의 답, 2~5개 -> 되묻기, 6개 이상 -> 더 적어 달라 + 가까운 5개.
  둘 다 없으면 그대로(not_found + closest). 후보 목록이 잘렸으면 "읽은 후보 안에서" 라고 밝힌다(#636 의 잘림 규칙, 수를 짓지 않는다).

1회차 수정(리뷰 650, 2026-11-15) / first fix round (review 650):
  - 잘린 목록에서는 하나로 답하지 않는다(650-1): 읽은 것 안에 정확한 후보·시작 후보가 하나뿐이어도 잘림 밖에 같은 이름·더 맞는 이름이
    있을 수 있다 -- 후보 하나를 보여 고르게 한다(친 이름이 그 객체의 온전한 이름이면 더 줄일 이름이 없어 그대로 답한다).
  - 시작 후보는 모든 성능 종류에서 센다(650-4): 답할 수 없는 종류(CPU 지표의 데이터스토어)를 먼저 빼고 세었더니 둘이 "하나" 가 되어
    VM 의 값이 나갔다. 그 종류는 이름 옆에 밝히고 칩만 싣지 않는다.
  - 친 조각이 숫자로 끝나고 후보가 그 뒤에 숫자를 더 붙인 이름이면 형제 객체일 수 있다(650-5, 2회차 650b-1): 되묻기 후보로는 세지만
    그것 하나뿐이어도 값을 내지 않고 "이 객체인가요" 로 묻는다 -- esx1 에 esx10 의 값을 내지 않는다(#430).
  - 성능 종류가 아닌 객체가 이름에 정확히 맞으면(VCF 도메인 ks-mgmt) 그렇다고 밝히고, 시작 후보가 있으면 칩으로 싣는다(650-7).
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import slowdown

# 성능 지표가 있는 종류, tools._perf_resource 의 PERF_KINDS 와 같은 순서(그 함수가 이것을 쓴다).
# The performance-bearing kinds in tools._perf_resource's order (that function uses this tuple).
PERF_KINDS = ("HostSystem", "VirtualMachine", "Datastore", "ClusterComputeResource", "ResourcePool", "Datacenter")
# 칩과 답 글의 종류 낱말 -- 칩의 낱말은 _detect_resource_kind·_stated_kind 가 경계 규칙(안 B)으로 정확히 읽는 꼴이어야 한다:
# 영문은 "VM" 하나, 나머지는 한글 낱말(한글은 경계 없이 읽힌다). 칩을 다시 물었을 때 같은 이름의 호스트·VM 이 이 낱말로 갈린다.
# The kind word in chips and text. It has to be a form _detect_resource_kind / _stated_kind read under plan B's edge
# rule: "VM" in English, Korean words otherwise (read without an edge). A chip asked again splits a same-named host and
# VM by this word.
KIND_WORD = {"VirtualMachine": "VM", "HostSystem": "호스트", "ClusterComputeResource": "클러스터",
             "Datastore": "데이터스토어", "ResourcePool": "리소스풀", "Datacenter": "데이터센터"}
# 되묻기 답의 error 코드 -- ok 인 답에 칩을 덧붙이는 곳(suggest.offer)은 이것을 건너뛴다(후보 칩이 지표 칩으로 덮였다).
# The ask-back error codes: places that add chips to an ok answer (suggest.offer) skip them.
ASK_CODES = ("name_ambiguous", "name_too_short")
ASK_MOST = 5        # 2..ASK_MOST 는 되묻기, 그 위는 "더 적어 주세요" / 2..5 ask back, more asks for a longer name
NEAREST = 5         # "더 적어 주세요" 에 싣는 가까운 이름 수 / names offered with "type more"
# 문장 속 이름의 경계: ASCII 이름 글자만 -- "esx08-holodeck의" 처럼 한글 조사가 바로 붙어도 이름은 거기서 끝난다
# (\w 는 한글도 받아 조사 붙은 이름을 놓쳤다).
# A name's edge in the sentence: ASCII name characters only -- \w takes Hangul, and a particle glued to the name
# ("esx08-holodeck의") would hide it.
_EDGE = r"A-Za-z0-9_.\-"

NOTE_ASK = ("Reply with `suggested_reply` only: ask the person which one. Do not pick one yourself and do not call "
            "again with a guessed name; the person's choice is a NEW tool call.")
NOTE_MORE = ("Reply with `suggested_reply` only: ask the person for the exact object name. Do not pick one yourself and do "
             "not call again with a guessed name; the person's answer is a NEW tool call.")
NOTE_SHORT = "Reply with `suggested_reply` only; do not pick one yourself."


# 받침으로 읽히는 끝 글자: 숫자 0·1·3·6·7·8(영·일·삼·육·칠·팔), 영문 l·m·n·r(엘·엠·엔·알). 그중 ㄹ 받침은 1·7·8·l·r -- "(으)로" 는
# ㄹ 받침 뒤에서 "로" 다. 저장소에 조사 도우미가 없어 여기 둔다.
# Final characters read with a final consonant: digits 0 1 3 6 7 8, letters l m n r; of those 1 7 8 l r end in ㄹ, after
# which "(으)로" is "로". No particle helper exists in the repo.
_BATCHIM_ASCII = set("013678lmnr")
_RIEUL_ASCII = set("178lr")


def _final(word: str) -> Tuple[bool, bool, bool]:
    """(읽을 글자가 있는가, 받침이 있는가, 그 받침이 ㄹ 인가) -- 끝의 문장부호·괄호·공백은 건너뛴다: "VM (1)" 은 "1",
    "vSAN Cluster(ks-mgmt-cl01)" 는 "1" 로 읽는다(리뷰 650b-3, 괄호를 끝 글자로 읽어 조사를 틀렸다).
    (anything to read, has a final consonant, that consonant is ㄹ) -- trailing punctuation, brackets and spaces are
    skipped: "VM (1)" and "vSAN Cluster(ks-mgmt-cl01)" read as "1" (review 650b-3)."""
    for ch in reversed((word or "").lower()):
        if "가" <= ch <= "힣":
            jong = (ord(ch) - 0xAC00) % 28
            return True, jong != 0, jong == 8
        if ch.isascii() and ch.isalnum():
            return True, ch in _BATCHIM_ASCII, ch in _RIEUL_ASCII
    return False, False, False


def eul(word: str) -> str:
    """목적격 조사 "을"/"를" -- 이름 끝 소리의 받침에 맞춘다. / The object particle fitted to the word's last sound."""
    ok, batchim, _ = _final(word)
    return ("을" if batchim else "를") if ok else "을(를)"


def euro(word: str) -> str:
    """"으로"/"로" -- 받침이 있고 ㄹ 이 아니면 "으로"(650b-3). / "으로" after a final consonant other than ㄹ, else "로"."""
    ok, batchim, rieul = _final(word)
    return ("으로" if batchim and not rieul else "로") if ok else "(으)로"


def gwa(word: str) -> str:
    """"과"/"와" -- 받침이 있으면 "과"(650b-3). / "과" after a final consonant, else "와"."""
    ok, batchim, _ = _final(word)
    return ("과" if batchim else "와") if ok else "과(와)"


def eun(word: str) -> str:
    """보조사 "은"/"는" -- vmotion 의 미래 기간 거절 문구("'다음 주' 은(는)", #898 QA P3)에 쓴다. / The topic particle "은"/"는"."""
    ok, batchim, _ = _final(word)
    return ("은" if batchim else "는") if ok else "은(는)"


def _key(row: Dict[str, Any]) -> Tuple[str, str]:
    return (str(row.get("name") or "").lower(), str(row.get("kind") or ""))


def distinct(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """(이름, 종류) 하나에 한 행 -- VMWARE 어댑터를 남긴다. 순서는 이름·종류 순(Operations 가 준 순서가 아니다: 순서에 따라
    답이 갈리던 것이 #638 3 이다). 같은 이름·같은 종류 둘(두 vCenter 의 같은 VM 이름)은 이름으로 가를 수 없어 하나로 본다 --
    칩이 그 둘을 가르지 못하므로 되묻기 대신 전처럼 점수 순으로 고른다.
    One row per (name, kind), the VMWARE adapter kept; ordered by name and kind, never by the order Operations gave
    (#638 3). Two rows of one name and one kind (the same VM name in two vCenters) cannot be told apart by a name, so
    they count as one: a chip could not split them, and the score picks as before."""
    best: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for row in rows:
        k = _key(row)
        vmware = (str(row.get("adapter") or "").upper() == "VMWARE")
        if k not in best or (vmware and str(best[k].get("adapter") or "").upper() != "VMWARE"):
            best[k] = row
    order = {kind: i for i, kind in enumerate(PERF_KINDS)}
    return sorted(best.values(), key=lambda r: (_key(r)[0], order.get(_key(r)[1], 99), str(r.get("name") or "")))


def _narrow(rows: List[Dict[str, Any]], said: Sequence[str]) -> List[Dict[str, Any]]:
    """문장이 말한 종류 가운데 후보가 있는 첫 종류로 좁힌다. 말한 종류의 후보가 없으면 그대로(그 종류가 아니라는 것은 답 글의
    종류 표시가 보인다) -- 좁혀서 0개를 만들면 있는 객체를 "없다" 고 하게 된다.
    Narrow to the first stated kind that has a candidate; none of a stated kind leaves the rows as they are (the kind
    shown beside each name says so). Narrowing to nothing would call existing objects missing."""
    for kind in said:
        sub = [r for r in rows if r.get("kind") == kind]
        if sub:
            return sub
    return rows


def _starts(t: str, name: str) -> bool:
    """이름이 친 조각으로 시작하는가(같은 이름은 아니다). / Does the name start with the typed piece (and is not the piece)."""
    n = name.lower()
    return n.startswith(t) and n != t


def _sibling_number(t: str, name: str) -> bool:
    """친 조각이 숫자로 끝나고 이름이 그 뒤에 숫자를 더 붙였는가(esx1 -> esx10, ds-shared0 -> ds-shared01). 그런 이름은 더 긴 철자가
    아니라 번호가 다른 형제 객체일 수 있다 -- 하나뿐이어도 그 값을 내지 않는다(#430: "esx1" 의 답으로 esx10 의 값). 되묻기에는 센다:
    "esx0" 으로 esx01·esx02 를, "web0" 으로 web01~03 을 찾는 사람이 있다(리뷰 650b-1 -- 1회차가 이것까지 막아 칩 없는 not_found 가 됐다).
    Does the piece end in a digit and the name add another (esx1 -> esx10)? Such a name may be a sibling with another
    number, not a longer spelling: never answered for even when it is the only one (#430). It is counted for an ask-back:
    people type "esx0" for esx01/esx02 (review 650b-1 -- the first round blocked that too)."""
    n = name.lower()
    return bool(t[-1:].isdigit()) and n.startswith(t) and n[len(t):len(t) + 1].isdigit()


def decide(name: str, candidates: Sequence[Dict[str, Any]], said: Sequence[str],
           answerable: Sequence[str], cut: Optional[Dict[str, str]] = None) -> Optional[Tuple[Any, ...]]:
    """고르기의 판정. None 이면 전과 같은 고르기(정확히 맞는 것 하나, 또는 맞는 것도 시작하는 것도 없음 -> not_found).
      ("exact", 행)                    정확히 맞는 것 여럿이 종류 낱말(또는 답할 수 있는 종류)로 하나가 됨
      ("start", 행)                    정확한 것이 없고 시작 후보가 하나(잘리지 않은 목록)
      ("ask", [행], "exact"|"start")   되묻기(잘린 목록이면 후보 하나여도)
      ("more", [행 5], 전체 수)         6개 이상
      ("other", 행, [시작 후보])        성능 종류가 아닌 객체가 이름에 정확히 맞음(650-7)
    said: 문장이 말한 종류(앞의 것이 먼저). answerable: 호출부가 답할 수 있는 종류 -- 그 밖의 후보는 세되 칩을 싣지 않는다.
    The pick's verdict; None means the pick goes on as before. `answerable`: the kinds the caller can answer -- others
    are counted and shown, never chipped (650-4)."""
    t = (name or "").strip().lower()
    if not t:
        return None
    exact = distinct(c for c in candidates if c.get("kind") in PERF_KINDS
                     and slowdown.name_fits(t, str(c.get("name") or "")))
    if len(exact) >= 2:
        able = [r for r in exact if r.get("kind") in answerable]
        if not able:
            return None              # every exact fit is of a kind the caller refuses: its own refusal says so
        if len(able) == 1:
            return ("exact", able[0])
        left = _narrow(able, said)
        return ("exact", left[0]) if len(left) == 1 else ("ask", left, "exact")
    if exact:
        # 잘린 목록에서 짧은 이름(dup01 -> dup01.a.lab)으로 맞은 하나는 하나라고 할 수 없다(dup01.b.lab 이 잘림 밖에 있었다, 650-1).
        # 온전한 이름을 친 것이면 그대로 답한다 -- 그보다 더 적을 이름이 없다.
        # One fit by a short name in a cut list is not known to be the only one (dup01.b.lab was past the cut, 650-1).
        # A full name typed answers as before: there is no longer name to type.
        row = exact[0]
        if cut and str(row.get("name") or "").lower() != t and row.get("kind") in answerable:
            return ("ask", [row], "exact")
        return None
    starts = distinct(c for c in candidates if c.get("kind") in PERF_KINDS and _starts(t, str(c.get("name") or "")))
    # 성능 종류가 아닌 객체가 그 이름을 정확히 가졌으면(VCF 도메인 ks-mgmt, NSX transport node edge07.rainbow.lab) 사람이 말한 것은
    # 그 객체다: 시작 후보로 답하지 않고, 그 객체가 무엇인지 밝힌 not_found 에 시작 후보를 칩으로 싣는다(650-7 -- 159 의
    # "ks-mgmt 지난 24시간 CPU 사용률 추이" 가 이유 없이 not_found 에 closest 로 데이터스토어를 냈다).
    # A non-performance object carrying the name exactly (VCF domain ks-mgmt, transport node edge07.rainbow.lab) is
    # what was named: no start answers; the not_found says what that object is and chips the starting candidates (650-7).
    # 잘린 목록에서는 하지 않는다(그 이름의 성능 객체가 잘림 밖에 있을 수 있다 -- 호스트 esx08 대신 그 NSX 노드를 "말한 것" 으로 삼게
    # 된다), vSAN 디스크도 보지 않는다(호스트 이름 + "_EUI.n" 이라 FQDN 꼴로 맞을 뿐 사람이 말한 객체가 아니다).
    # Not in a cut list (the performance object of that name may be past the cut), and never a vSAN disk (the host's
    # name plus "_EUI.n" fits the FQDN form without being what anyone named).
    other = [] if cut else [c for c in candidates if c.get("kind") not in PERF_KINDS and c.get("kind") != "Vsan2Disk"
                            and slowdown.name_fits(t, str(c.get("name") or ""))]
    if other:
        return ("other", sorted(other, key=_key)[0], starts)
    if not starts:
        return None
    left = _narrow(starts, said)
    if not any(r.get("kind") in answerable for r in left):
        return None                  # nothing the caller can answer starts so: not_found, closest among what it can
    if len(left) == 1:
        # 하나뿐이어도 잘린 목록이거나 숫자로 이어지는 형제 이름이면 값을 내지 않고 그 하나를 되묻는다(650-1, 650b-1).
        # One left, but in a cut list or a sibling number: asked back with that one, never answered for (650-1, 650b-1).
        if cut or _sibling_number(t, str(left[0].get("name") or "")):
            return ("ask", left, "start")
        return ("start", left[0])
    if len(left) <= ASK_MOST:
        return ("ask", left, "start")
    # 가까운 이름: 답할 수 있는 것 가운데 짧은 것부터(친 조각에 가장 적게 더한 이름), 같으면 이름순 -- 순서에 기대지 않는다.
    # Nearest: among the answerable, shortest first, then by name -- never the order of the rows.
    able = [r for r in left if r.get("kind") in answerable]
    near = sorted(able, key=lambda r: (len(str(r.get("name") or "")), _key(r)))[:NEAREST]
    return ("more", near, len(left))


# 성능 종류가 아닌 종류의 이름 -- 650-7 의 not_found 에 "무엇이라 읽지 않는지" 를 쓴다. 모르는 종류는 Operations 의 이름 그대로.
# Names of non-performance kinds for 650-7's not_found; an unknown kind is shown by its Operations key.
OTHER_KIND = {"VCFDomain": "VCF 도메인", "TransportNode": "NSX 전송 노드", "Vsan2Disk": "vSAN 디스크",
              "VirtualSANDCCluster": "vSAN 클러스터", "DistributedVirtualPortgroup": "포트그룹",
              "KubernetesNode": "Kubernetes 노드", "VMwareAdapter Instance": "vCenter 어댑터"}


def label(row: Dict[str, Any], answerable: Optional[Sequence[str]] = None) -> str:
    """"esx08-holodeck-911(VM)" -- 답할 수 없는 종류면 "ks-mgmt-cl01-ds-vsan01(데이터스토어, 이 질문의 지표 없음)"(650-4: 세되 칩은 없다).
    The name and kind; a kind the caller cannot answer says so (650-4: counted, never chipped)."""
    kind = str(row.get("kind") or "")
    word = KIND_WORD.get(kind, OTHER_KIND.get(kind, kind))
    if answerable is not None and kind not in answerable:
        return f"{row.get('name')}({word}, 이 질문의 지표 없음)"
    return f"{row.get('name')}({word})"


def _read_lead(cut: Optional[Dict[str, str]]) -> str:
    """잘린 후보 목록이면 "읽은 [VM ]후보 200개(전체 231개) 안에서 " -- 수는 Operations 의 `showing` 그대로, 못 읽으면 수 없이.
    "Among the 200 (of 231) candidates read": the counts are Operations' `showing` as it came, or none when unparsable."""
    if not cut:
        return ""
    of_kind = f"{KIND_WORD[cut['kind']]} " if cut.get("kind") in KIND_WORD else ""
    m = re.fullmatch(r"(\d+) of (\d+)", str(cut.get("showing") or ""))
    return (f"읽은 {of_kind}후보 {m.group(1)}개(전체 {m.group(2)}개) 안에서 " if m
            else f"읽은 {of_kind}후보 일부(목록이 잘림) 안에서 ")


def start_note(name: str, row: Dict[str, Any], cut: Optional[Dict[str, str]] = None) -> str:
    """"'esx08-holo' 과 정확히 같은 이름은 없어 esx08-holodeck-911(VM) 의 값입니다." -- 물은 이름이 아닌 객체의 값을 내는 유일한
    경우라 첫 줄에 밝힌다(안 A 는 이 답을 not_found 로 막았다). 목록이 잘렸으면 "읽은 후보 … 안에는".
    The one case that answers for an object whose name is not the one asked: line one says so (plan A refused it)."""
    lead = _read_lead(cut).replace(" 안에서 ", " 안에는 ")
    return f"{lead}'{name}' {gwa(name)} 정확히 같은 이름은 없어 {label(row)} 의 값입니다."


def chip(request: str, typed: str, row: Dict[str, Any], said_kinds: Iterable[str],
         pool: Sequence[Dict[str, Any]] = (), reroutes: Optional[Callable[[str, str, str], bool]] = None,
         strip: Optional[Callable[[str, str], str]] = None) -> Optional[str]:
    """사용자가 친 문장에서 이름만 온전한 이름 + 종류 낱말로 바꾼 문장. 문장이 이미 그 종류를 말했으면 낱말을 다시 넣지 않는다.
    이름이 문장에 없으면(이름이 `name` 인자로 왔으면) 앞에 붙인다. 이름만 싣던 칩은 같은 이름의 호스트로 갔다(#638 2).
    The person's sentence with the name replaced by the full name and a kind word, the word left out when the sentence
    already says that kind; a name that came as the `name` argument goes in front. A chip carrying the bare name went
    to the same-named host (#638 2).

    예외 둘 / two exceptions:
      - 낱말이 문장을 다른 경로로 보내면(`reroutes(낱말 넣은 칩, 뺀 칩, 종류)`: 지표 문장의 "호스트·클러스터 … CPU 사용률" 은 #347 의
        사용률 표, "데이터스토어 … 지연" 은 데이터스토어 순위, "web01-clone VM …" 은 "clone VM" 이 되어 VM 복제 주제 안내였다 -- 칩
        왕복에서 다른 객체 여럿을 읽거나 아무것도 읽지 않았다) 온전한 이름만으로 `pool` 안에서 하나가 될 때 낱말을 뺀다.
        A word that sends the sentence elsewhere (`reroutes(chip with the word, without it, kind)`: on a metric sentence
        "호스트·클러스터 … CPU 사용률" was the #347 usage table, "데이터스토어 … 지연" the datastore ranking, and "web01-clone
        VM …" read as "clone VM", the VM-clone topic notice) is left out when the full name alone is one object in `pool`.
      - 문장의 종류 낱말 가운데 칩 객체의 종류가 아닌 것은 뺀다(`strip(문장, 남길 종류)`): "esx40 VM …" 에 리소스풀 esx40 을 내놓을 때
        "esx40 리소스풀 VM …" 은 그 리소스풀 안의 VM 순위로, "app-0 클러스터 … 지연 추이" 의 VM 칩 "app-01 VM 클러스터 …" 는 클러스터
        표로 갔다(리뷰 650-8, 칩 왕복 18건). 이름은 자리표로 가린 뒤 지운다 -- 이름 안의 낱말("app-host")은 지우지 않는다.
        Kind words of a kind other than the chip object's are removed (`strip(sentence, kind to keep)`): "esx40 리소스풀 VM …"
        went to a VM ranking inside the pool and "app-01 VM 클러스터 …" to the cluster table (review 650-8, 18 round trips).
        The name is masked first so a word inside it ("app-host") stays."""
    kind = str(row.get("kind") or "")
    full = str(row.get("name") or "")
    word = "" if kind in set(said_kinds) else KIND_WORD.get(kind, "")
    text = (request or "").strip()
    pat = re.compile(rf"(?<![{_EDGE}]){re.escape(typed.strip())}(?![{_EDGE}])", re.I) if typed.strip() else None
    mark = "\u0000"
    found = pat is not None and pat.search(text) is not None
    if found:
        text = pat.sub(mark, text)
    if strip is not None:
        text = strip(text, kind)

    def build(put: str) -> str:
        if found:
            return re.sub(r"\s+", " ", text.replace(mark, put)).strip()
        return re.sub(r"\s+", " ", f"{put} {text}").strip()
    out = build(f"{full} {word}".strip())
    if word and reroutes is not None and reroutes(out, build(full), kind):
        alone = [r for r in distinct(pool or [row]) if slowdown.name_fits(full, str(r.get("name") or ""))]
        if len(alone) > 1:
            # 이름이 완전히 같은 호스트+VM(FQDN 없이 web02 둘)이면 낱말 없이는 다시 되묻기, 낱말을 넣으면 다른 경로(호스트 전체의
            # #347 사용률 표)로 간다 -- 그런 칩은 싣지 않는다(리뷰 650-6; 이름은 첫 줄에 남는다). 경로를 바꾸는 것은 #387 의 결정이라
            # 이 PR 밖이다.
            # A host and a VM of one bare name (two "web02"): without the word the chip asks again, with it the sentence
            # goes to another path (every host's #347 usage table). No chip then (review 650-6; the name stays on line
            # one). Changing that route is #387's decision, outside this PR.
            return None
        out = build(full)
    return out


def ask_back(name: str, request: str, decision: Tuple[Any, ...], cut: Optional[Dict[str, str]],
             said_kinds: Iterable[str], cap: int, sizer: Callable[[Any], int],
             pool: Sequence[Dict[str, Any]] = (), reroutes: Optional[Callable[[str, str, str], bool]] = None,
             strip: Optional[Callable[[str, str], str]] = None,
             answerable: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """되묻기 답 -- 느려짐의 onset_unknown·히트맵의 period_not_offered 와 같은 꼴(ok·status 200·error 코드·suggested_reply·note·
    next·used.source "follow-up", 호출 없음). 첫 줄에 모든 이름을 둔다: 상한에 칩이 잘려도 고를 이름은 남는다. 칩은 답할 수 있는
    종류에만 싣고(`used.candidates` 는 칩과 같은 순서의 그 이름들), 답할 수 없는 종류는 이름 옆에 그렇다고 적는다(650-4).
    The ask-back answer, shaped like slowdown's onset_unknown. Every name is on line one, so the names survive when the
    cap cuts the chips. Chips only for kinds the caller can answer (`used.candidates` lists those, in chip order);
    others carry a remark beside the name (650-4)."""
    said = list(said_kinds)
    kind_of, rows = decision[0], decision[1]
    able = [r for r in rows if answerable is None or r.get("kind") in answerable]
    lead = _read_lead(cut)
    names = ", ".join(label(r, answerable) for r in rows)
    if cut:
        # 잘린 목록(650-1, 관리자 문구 11-15): 읽은 것 안에서는 하나로 정할 수 없다 -- 몇 개를 읽었든 "하나뿐"·"N개입니다" 라고 하지 않고
        # 구체적인 이름을 묻는다. 읽은 후보는 뒤에 붙이고 칩으로도 싣는다.
        # A cut list (650-1, admin's wording 11-15): what was read cannot settle it, whatever its count -- never "the only
        # one" or "there are N"; the exact name is asked for, the candidates read follow and are chipped.
        total = decision[2] if kind_of == "more" else len(rows)
        what = "이름이 맞는" if kind_of != "more" and decision[2] == "exact" else f"{euro(name)} 시작하는"
        text = (f"{lead}'{name}' {eul(name)} 하나로 정하지 못했습니다. 구체적인 객체 이름을 알려 주세요. "
                f"읽은 것 가운데 '{name}' {what} 객체 {total}개" + (f"(가까운 이름 {len(rows)}개)" if kind_of == "more" else "")
                + f": {names}.")
        code, note = ("name_too_short", NOTE_MORE) if kind_of == "more" else ("name_ambiguous", NOTE_ASK)
    elif kind_of == "more":
        total = decision[2]
        text = (f"'{name}' {euro(name)} 시작하는 객체가 {total}개입니다. 구체적인 객체 이름을 알려 주세요. "
                f"가까운 이름 {len(rows)}개: {names}.")
        code, note = "name_too_short", NOTE_MORE
    elif len(rows) == 1:
        # 숫자로 이어지는 형제 이름 하나(650b-1): 값을 내지 않고 그 객체인지 묻는다. / One sibling number: asked, not answered.
        total = 1
        text = (f"'{name}' {gwa(name)} 정확히 같은 이름은 없습니다. 이 객체인가요: {names}? 맞으면 골라 주세요, "
                "아니면 구체적인 객체 이름을 알려 주세요.")
        code, note = "name_ambiguous", NOTE_ASK
    elif decision[2] == "exact":
        total = len(rows)
        text = f"{lead}'{name}' 이름의 객체가 {total}개입니다: {names}. 어느 것인지 골라 주세요."
        code, note = "name_ambiguous", NOTE_ASK
    else:
        total = len(rows)
        text = f"{lead}'{name}' {euro(name)} 시작하는 객체가 {total}개입니다. 어느 것인지 골라 주세요: {names}."
        code, note = "name_ambiguous", NOTE_ASK
    out: Dict[str, Any] = {
        "ok": True, "status": 200, "data": [], "error": code,
        "suggested_reply": text, "note": note,
        "next": [], "used": {"source": "follow-up", "resource": name, "candidates": [], "total": total}}
    for r in able:
        c = chip(request, name, r, said, pool, reroutes, strip)
        if c:
            out["next"].append(c)
            out["used"]["candidates"].append(label(r))
    if cut:
        out["used"]["showing"] = cut.get("showing")
    # 상한(규칙 5): 후보 수는 줄이지 않는다 -- used 의 후보 목록(글에 이미 있다)을 먼저, 그다음 칩을 뒤에서부터, 끝으로 안내를
    # 짧게. 첫 줄(모든 이름)은 그대로.
    # The cap (rule 5): never fewer candidates -- first used's copy of the list (the text has it), then chips from the
    # end, then a shorter note; line one with every name stays.
    if sizer(out) > cap:
        out["used"] = {"source": "follow-up", "resource": name, "total": total}
    while sizer(out) > cap and out["next"]:
        out["next"].pop()
    if not out["next"]:
        out.pop("next")
    if sizer(out) > cap:
        out["note"] = NOTE_SHORT
    return out


def _kinds_text(answerable: Sequence[str]) -> str:
    return "·".join(KIND_WORD[k] for k in ("VirtualMachine", "HostSystem", "Datastore", "ClusterComputeResource",
                                            "ResourcePool", "Datacenter") if k in answerable)


def other_not_found(name: str, request: str, decision: Tuple[Any, ...], said_kinds: Iterable[str], cap: int,
                    sizer: Callable[[Any], int], answerable: Sequence[str], pool: Sequence[Dict[str, Any]] = (),
                    reroutes: Optional[Callable[[str, str, str], bool]] = None,
                    strip: Optional[Callable[[str, str], str]] = None) -> Dict[str, Any]:
    """성능 종류가 아닌 객체가 이름에 정확히 맞을 때의 not_found(650-7): 그 객체가 무엇이라 이 지표를 읽지 않는지, 이름이 그것으로
    시작하는 답할 수 있는 객체가 있으면 그 이름들과 칩(되묻기와 같은 꼴). "ks-mgmt"(VCF 도메인)가 이유 없이 not_found 에 closest 로
    데이터스토어를 냈다(159).
    The not_found when a non-performance object carries the name exactly (650-7): what that object is, and the
    answerable objects starting with the name, chipped as in an ask-back. "ks-mgmt" (a VCF domain) was a bare not_found
    with a datastore as the closest (159)."""
    row, starts = decision[1], decision[2]
    kind = str(row.get("kind") or "")
    what = f"{OTHER_KIND[kind]}({kind})" if kind in OTHER_KIND else kind
    text = f"'{name}' 은(는) {what} 객체라 이 질문의 지표({_kinds_text(answerable)} 성능 지표)를 읽지 않습니다."
    out: Dict[str, Any] = {"error": "not_found", "used": {"resource": name, "named_kind": kind}}
    able = [r for r in starts if r.get("kind") in answerable]
    if starts:
        # 시작 후보는 모든 성능 종류를 보이고(답할 수 없는 것은 그렇다고 적어) 칩은 답할 수 있는 것에만(650-4 와 같은 규칙).
        # Every starting candidate is shown (the unanswerable marked), chips only for the answerable (as in 650-4).
        text += (f" 이름이 '{name}' {euro(name)} 시작하는 객체 {len(starts)}개: " + ", ".join(label(r, answerable) for r in starts)
                 + ("." if not able else ". 그중 하나라면 골라 주세요."))
    if able:
        pairs = [(c, label(r)) for r in able for c in [chip(request, name, r, said_kinds, pool, reroutes, strip)] if c]
        out["next"] = [c for c, _ in pairs]
        out["used"]["candidates"] = [lb for _, lb in pairs]
        out["note"] = NOTE_ASK
    else:
        out["next_step"] = "정확한 대상 이름으로 다시 물어봐 달라고 안내."
    out["detail"] = text
    out["suggested_reply"] = text
    while sizer(out) > cap and out.get("next"):
        out["next"].pop()
    return out


def none_answerable(name: str, candidates: Sequence[Dict[str, Any]], cut: Optional[Dict[str, str]],
                    answerable: Sequence[str]) -> Dict[str, Any]:
    """이름에 맞거나 이름으로 시작하는 후보가 있지만 모두 이 호출부가 답할 수 없는 종류일 때의 not_found -- closest 로 그 객체를 대면
    "가장 가까운 것이 이것" 으로 읽혔다(650-7: CPU 지표에 데이터스토어). 잘린 목록이면 읽은 것 안에서라고 밝힌다.
    The not_found when every candidate is of a kind this caller cannot answer: naming one as "closest" read as an offer
    (650-7: a datastore for a CPU metric). A cut list is said to be what was read."""
    lead = _read_lead(cut).replace(" 안에서 ", " 안에는 ")
    seen = distinct(c for c in candidates if c.get("kind") in PERF_KINDS)[:3] or sorted(candidates, key=_key)[:3]
    others = ", ".join(label(r, answerable) for r in seen)
    return {"error": "not_found",
            "detail": (f"{lead}'{name}' 이름의 {_kinds_text(answerable)} 없음 -- 이름이 겹친 객체는 이 지표가 없는 종류뿐"
                       f"(other matches): {others}."),
            "next_step": "정확한 대상 이름으로 다시 물어봐 달라고 안내."}
