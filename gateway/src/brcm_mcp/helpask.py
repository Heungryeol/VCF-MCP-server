"""A greeting or a question about the assistant itself ("뭘 할 수 있어?", "도움말", "안녕하세요", "What can you do?").

No product has an answer to it, and none said so well (158 sweep, 12-29): vCenter answered "What can you do?" with its NTP server and
"Who are you?" with two OVF export options, Logs answered "안녕하세요" with an analysis of a hundred million lines, Avi with its virtual
services. Answered here instead, whichever tool the model picked: what the mounted products can be asked, that nothing is changed, and
questions to start with. No product is asked, and the last answer stays the last answer ("나머지 보여줘" still goes on with it).

The whole sentence is an allow-list (docs/KOREAN-PHRASING-CHECKLIST.md). A word that is not listed -- a product's name, an object, "명령어
사용법", "esx08 도움말" -- leaves the sentence as it came ("누구야?" alone may be about the last answer's account), and so does a call that names an object beside it.

BRCM_HELP=off: every such sentence goes to the product, as before.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Set

from . import envswitch

SOURCE = "gateway-help"
_LONGEST = 60

_YOU = r"(?:(?:너|넌|네|니|당신|챗봇|봇|(?:이|이런|여기)\s*(?:챗봇|봇|도우미)|여기|여기서|이걸로|이거로)(?:은|는|이|가|에서|에서는|로|로는)?\s*)?"
_WHAT = r"(?:뭘|뭐를?|무엇을?|(?:무슨|어떤)\s*(?:일|것|거|걸|질문)(?:을|를)?|어떤\s*걸|뭐뭐|뭐부터|무엇부터)\s*"
_CAN = (r"(?:(?:할|해\s*줄|도와\s*줄|도울|답할|답해\s*줄|알려\s*줄|물어\s*볼|질문할)\s*수\s*있(?:어|니|나|냐|지|는지|습니까|을까|는\s*거야|는데)요?|할\s*줄\s*(?:알아|아니|아나|아세요|압니까)요?"
        r"|(?:물어\s*보|물어|질문하)면\s*(?:돼|되나|되지|될까|됩니까)요?)")
_PLEASE = r"(?:\s*(?:좀\s*)?(?:알려|보여|말해|설명해)\s*(?:줘|주세요|줄래|주실래요?)요?)?"
_HELLO = r"(?:안녕(?:하세요|하십니까|하신가요|하세여)?|반가워요?|반갑습니다|하이|헬로우?|(?:hi|hello|hey)(?:\s+there)?|good\s+(?:morning|afternoon|evening))"
_ASKS = (rf"(?:{_YOU}{_WHAT}{_CAN}{_PLEASE}"
         rf"|{_YOU}(?:할|해\s*줄|도와\s*줄|물어\s*볼|질문할)\s*수\s*있는\s*(?:게|것이?|거|건|것은|일이?|질문이?)\s*(?:뭐|뭔|무엇)(?:야|지|가요|니|예요|에요|인가요|입니까)?{_PLEASE}"
         rf"|(?:(?:이\s*)?(?:챗봇|봇)\s*)?(?:도움말|사용\s*(?:법|방법)|사용\s*설명서?)(?:을|를|은|이)?{_PLEASE}|(?:(?:이|여기)\s*)?(?:챗봇|봇)(?:은|는)?\s*어떻게\s*(?:써|사용해|쓰는\s*거야|사용하나|사용하면\s*돼)요?"
         rf"|(?:너|넌|너는|당신은?|네가)\s*(?:누구|뭐)(?:야|니|냐|지|세요|예요|에요|인가요|입니까)|누구(?:세요|신가요|십니까)|뭐\s*하는\s*(?:봇|챗봇)(?:이야|이에요|인가요)|{_YOU}뭐\s*하는\s*(?:애|거|놈|녀석|서비스)(?:야|예요|이야|인가요)|(?:(?:네|너의|챗봇(?:의)?)\s*)?(?:주요\s*)?기능(?:을)?\s*(?:좀\s*)?(?:알려|설명해)\s*(?:줘|주세요)요?|(?:네\s*)?자기\s*소개(?:를)?(?:\s*(?:해\s*)?(?:줘|주세요|해봐)요?)?"
         r"|help(?:\s+me)?|how\s+(?:can|do)\s+you\s+help(?:\s+me)?|how\s+(?:do|can)\s+i\s+use\s+(?:this|you)|who\s+are\s+you|what\s+are\s+you"
         r"|what\s+(?:can|could|do)\s+(?:you|this)\s+do(?:\s+for\s+me)?|what\s+can\s+you\s+help\s+(?:me\s+)?with|what\s+(?:can|should)\s+i\s+ask(?:\s+(?:you|this|here))?)")
_END = r"[\s?.!~,…^]*"
_GREETS = re.compile(rf"\s*{_HELLO}(?:[\s,.!~]+{_HELLO})?{_END}", re.I)
_HELP = re.compile(rf"\s*(?:{_HELLO}[\s,.!~]+)?{_ASKS}{_END}", re.I)

# What each product is asked, in the order of the tool list, and questions its own answers offer as the next one.
_PRODUCTS = (
    ("vcenter", "vCenter", "VM·호스트·클러스터·데이터스토어·네트워크·스냅샷", "VMs, hosts, clusters, datastores, networks, snapshots",
     ("VM 목록 보여줘", "데이터스토어 목록 보여줘", "호스트 목록 보여줘")),
    ("ops", "VCF Operations", "알림, CPU·메모리 사용률과 추이, 남은 용량", "alerts, CPU and memory usage and trends, remaining capacity",
     ("알림 보여줘", "메모리를 가장 많이 쓰는 VM 5개 보여줘", "인프라 상태 괜찮아?")),
    ("nsx", "NSX", "세그먼트·게이트웨이·방화벽 정책·트랜스포트 노드·알람", "segments, gateways, firewall policies, transport nodes, alarms",
     ("세그먼트 목록 보여줘", "트랜스포트 노드 상태 보여줘")),
    ("logs", "VCF Operations for Logs", "로그 줄, 오류 로그와 원인 분석", "log lines, error logs and their analysis",
     ("지난 7일 오류 로그 보여줘",)),
    ("avi", "Avi", "가상 서비스·풀·서비스 엔진", "virtual services, pools, service engines", ("Avi 가상 서비스 목록 보여줘", "Avi 알림 보여줘")),
    ("ni", "VCF Operations for Networks", "VM 의 통신, 네트워크 문제", "VM traffic, network problems", ("NI 열린 문제 보여줘",)),
    ("vdefend", "vDefend", "방화벽 규칙의 사용 여부, IDS/IPS", "firewall rule use, IDS/IPS", ()),
)
# In English for an English question, the ones each product was seen to answer in English.
_IN_ENGLISH = {"vcenter": ("Show me the VM list", "Show the datastore list", "Show the host list"), "ops": ("Show active alerts", "Show the top 5 VMs by memory usage"),
               "nsx": ("Show the segment list", "Show transport node status"), "logs": ("Show error logs of the last 7 days",), "avi": ("Show Avi virtual services",)}
EXAMPLES = 6


def enabled() -> bool:
    return envswitch.on("BRCM_HELP")


def asked(request: str, args: Dict[str, Any]) -> str:
    """"hello" for a greeting alone, "help" for a question about the assistant, "" for any other sentence -- and for one with something
    beside it in the call: a name, a metric or a kind the model filled in says the sentence is about that."""
    text = request or ""
    if not enabled() or not text.strip() or len(text) > _LONGEST:
        return ""
    if any(isinstance(v, str) and v.strip() and v.strip() != text.strip() for k, v in args.items() if k != "request"):
        return ""
    return "hello" if _GREETS.fullmatch(text) else "help" if _HELP.fullmatch(text) else ""


def examples(mounted_tools: Set[str], english: bool = False) -> List[str]:
    """One question of every mounted product, then their second ones, up to EXAMPLES."""
    of = [_IN_ENGLISH.get(p[0], ()) if english else p[4] for p in _PRODUCTS if f"{p[0]}_query" in mounted_tools]
    return [qs[i] for i in range(3) for qs in of if i < len(qs)][:EXAMPLES]


def answer(kind: str, mounted_tools: Set[str], english: bool = False) -> Dict[str, Any]:
    here = [p for p in _PRODUCTS if f"{p[0]}_query" in mounted_tools]
    if english:
        said = ("Hello. " if kind == "hello" else "") + "I look up the VCF infrastructure and answer from it. Read-only: nothing is changed.\n\nWhat you can ask about:\n"
        said += "\n".join(f"- {title}: {en}" for _, title, _, en, _ in here)
    else:
        said = ("안녕하세요. " if kind == "hello" else "") + "VCF 인프라를 조회해 답합니다. 읽기 전용이라 설정이나 전원을 바꾸지 않습니다.\n\n물어볼 수 있는 것:\n"
        said += "\n".join(f"- {title}: {ko}" for _, title, ko, _, _ in here)
    return {"status": 200, "ok": True, "data": [], "reply": said, "next": examples(mounted_tools, english),
            "note": "Reply with `reply` exactly, then the `next` questions.", "used": {"source": SOURCE}}
