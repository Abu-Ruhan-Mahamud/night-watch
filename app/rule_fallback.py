"""Pattern parser: English rule text -> condition tree, with no model.

It follows the desk's conventions (Rule Language 1.7): fixed boundary words, fixed
grouping words, fixed outcome words, numbers in digits, open values in quotes, and
every fact named by its meaning. It returns None (never a guess) when a piece is not
understood; the caller then leaves that rule out.
"""
from __future__ import annotations

import re

# --------------------------------------------------------------------- text prep

KIND = r"(?:an?\s+)?(?:transfers?|mfs\s+cash[\s-]*outs?|cash[\s-]*outs?|card\s+payments?|bill\s+payments?|log[\s-]*ins?)"
_KIND_LIST = re.compile(rf"{KIND}(?:\s*(?:,\s*or|,\s*and|,|\s+or|\s+and)\s+{KIND})+", re.I)

VAL = r'(?:(?i:the\s+number)\s+-?\d+|(?i:the\s+string)\s+"[^"]*"|"[^"]*"|-?\d+(?![\w])|(?i:true|false|null)\b|[A-Z][A-Z0-9_+\-]*\b)'
_VAL_LIST = re.compile(rf"{VAL}(?:\s*(?:,\s*or|,\s*and|,|\s+or|\s+and)\s+{VAL})+")
_VSEP = "¦"  # joins the elements of a protected value list


def _protect(s: str) -> str:
    """Keep "city or district" and noun lists ("transfers, MFS cash-outs, card payments or bill payments")
    and value lists ("A", "B" or "C") from being split as conditions."""
    s = re.sub(r"(?i)\bcity\s+or\s+district\b", "city/district", s)
    s = _KIND_LIST.sub(lambda m: re.sub(r"\s*(?:,\s*or|,\s*and|,|\s+or|\s+and)\s+", "/", m.group(0)), s)

    def vl(m):
        return re.sub(r"\s*(?:,\s*or|,\s*and|,|\s+or|\s+and)\s+", _VSEP, m.group(0))
    # only after list operators
    return re.sub(
        rf"((?i:is one of|is none of|any of these|any of the following|one of these|none of these)[^:\"\d]{{0,30}}:?\s*)({VAL}(?:\s*(?i:,\s*or|,\s*and|,|\s+or|\s+and)\s+{VAL})+)",
        lambda m: m.group(1) + vl(re.match(r"[\s\S]*", m.group(2))), s)


def parse_value(tok: str):
    tok = tok.strip().rstrip(".,;")
    m = re.fullmatch(r"(?i)the\s+number\s+(-?\d+)", tok)
    if m:
        return int(m.group(1))
    m = re.fullmatch(r'(?i)the\s+string\s+"([^"]*)"', tok)
    if m:
        return m.group(1)
    m = re.fullmatch(r'"([^"]*)"', tok)
    if m:
        return m.group(1)
    if re.fullmatch(r"-?\d+", tok):
        return int(tok)
    low = tok.lower()
    if low in ("true", "false"):
        return low == "true"
    if low == "null":
        return None
    if re.fullmatch(r"[A-Z0-9][A-Z0-9_+\-]*", tok):
        return tok
    raise ValueError(tok)


def parse_values(s: str):
    s = s.strip().rstrip(".,;")
    if re.match(r"(?i)^an?\s+empty\s+list", s):
        return []
    s = re.sub(r"(?i)^(?:these|the following)\s*:?\s*", "", s)
    return [parse_value(x) for x in s.split(_VSEP)]


# --------------------------------------------------------------------- span

_INTRO = r"(?:if|when|whenever|in\s+case|as\s+soon\s+as|should)"
_OUTCOME_FRAG = re.compile(
    r"[,;]?\s*(?:and\s+|then\s+|so\s+)*(?:approve\s+it|hold\s+it|decline\s+it|freeze\s+the\s+account|"
    r"(?:don't|do\s+not|never)\s+check\s+any|keep\s+checking)\b", re.I)


def condition_span(text: str) -> str | None:
    t = text.strip()
    d = re.search(r"(?i)\b(?:approve|hold|decline)\s+it\b", t)
    if not d:
        return None
    m = re.match(rf"(?i)^\s*{_INTRO}\b", t)
    if m and m.end() < d.start():
        cond = t[m.end():d.start()]
    else:
        after = t[d.end():]
        w = re.search(rf"(?i)\b{_INTRO}\b", after)
        if not w:
            return None
        cond = after[w.end():]
        cond = re.split(r'\.(?=\s|$)(?=(?:[^"]*"[^"]*")*[^"]*$)', cond)[0]
    cut = _OUTCOME_FRAG.search(cond)
    if cut:
        cond = cond[:cut.start()]
    cond = re.sub(r"(?i)[,\s]*(?:then)?\s*$", "", cond.strip())
    return cond.strip(" ,:;")


# --------------------------------------------------------------------- grouping

def split_top(s: str, seps: list[str]) -> list[str]:
    rx = re.compile("|".join(f"(?:{x})" for x in seps), re.I)
    parts, depth, inq, cur, i = [], 0, False, "", 0
    while i < len(s):
        ch = s[i]
        if ch == '"':
            inq = not inq
        elif not inq and ch == "(":
            depth += 1
        elif not inq and ch == ")":
            depth -= 1
        if depth == 0 and not inq:
            m = rx.match(s, i)
            if m and m.end() > i:
                parts.append(cur)
                cur, i = "", m.end()
                continue
        cur += ch
        i += 1
    parts.append(cur)
    return [p.strip(" ,;:") for p in parts if p.strip(" ,;:")]


OR = [r",?\s+or\s+(?!more\b|less\b|older\b|over\b|above\b)"]
AND = [r",?\s+and\s+"]
COMMA_AND = [r"[,;]\s+and\s+", r";\s+"]
_GROUP_HEAD = r"(?i)^(either|both|all of|any one of|any of|at least one of|it is not the case|\w+ things)"

_ALL_HEAD = re.compile(
    r"(?i)^(?:all\s+of\s+(?:these|the\s+following)|each\s+of\s+(?:these|the\s+following)|both\s+of\s+(?:these|the\s+following)|"
    r"(?:these|the\s+following)\s+(?:two|three|four|five|six|\d+)\s+(?:things|conditions)|"
    r"(?:all|both)\s+(?:two|three|four|five|six|\d+\s+)?(?:of\s+)?(?:these\s+)?conditions|"
    r"(?:two|three|four|five|six|\d+)\s+things)(?:\s+[\w']+){0,4}\s*:\s*")
_ANY_HEAD = re.compile(
    r"(?i)^(?:any\s+one\s+of\s+(?:these|the\s+following)|any\s+of\s+(?:these|the\s+following)|"
    r"at\s+least\s+one\s+of\s+(?:these|the\s+following)|one\s+or\s+more\s+of\s+(?:these|the\s+following)|"
    r"any\s+one\s+of\s+(?:two|three|four|five|six|\d+)\s+things|either\s+of\s+(?:these|the\s+following)|"
    r"any\s+(?:one\s+)?of\s+(?:these|the\s+following)\s+(?:two|three|four|five|six|\d+)\s+(?:things|conditions))(?:\s+[\w']+){0,4}\s*:\s*")


def _kids(parts):
    kids = [parse_group(p) for p in parts]
    return None if any(k is None for k in kids) else kids


def _list_items(body: str, conj: str):
    items = split_top(body, [rf"[;,]\s+{conj}\s+", r";\s*", r",\s+", rf"\s+{conj}\s+(?=(?:it is not|either|both)\b)"])
    return items


def parse_group(s: str):
    s = s.strip(" ,;:.")
    s = re.sub(r"(?i)^(?:and|also|that)\s+", "", s)
    s = re.sub(r"(?i)^on\s+top\s+of\s+(?:both|all|each)\s+of\s+(?:those|these)\s*,?\s*", "", s)
    s = re.sub(r"(?i)^(?:also\s+)?(?:at\s+the\s+same\s+time|in\s+addition|additionally)\s*,?\s*", "", s)
    if not s:
        return None
    low = s.lower()
    if re.match(r"all\s+of\s+an\s+empty\s+list", low):
        return {"all": []}
    if re.match(r"(?:any|at\s+least\s+one|any\s+one)\s+of\s+an\s+empty\s+list", low):
        return {"any": []}
    m = _ALL_HEAD.match(s)
    if m:
        kids = _kids(_list_items(s[m.end():], "and"))
        return None if kids is None else {"all": kids}
    m = _ANY_HEAD.match(s)
    if m:
        kids = _kids(_list_items(s[m.end():], "or"))
        return None if kids is None else {"any": kids}
    # strongest separator first: ", and" / "; and"
    parts = split_top(s, COMMA_AND)
    if len(parts) > 1:
        kids = []
        for p in parts:
            k = parse_group(p) if re.match(_GROUP_HEAD, p) else None
            if k is None:
                sub = split_top(p, [r",\s+"]) if not re.match(_GROUP_HEAD, p) else [p]
                ks = _kids(sub) if len(sub) > 1 else None
                if ks is not None:
                    kids.extend(ks)
                    continue
                k = parse_group(p)
            if k is None:
                return None
            kids.append(k)
        return {"all": kids}
    m = re.match(r"(?i)^it\s+is\s+not\s+the\s+case\s+that\s+(.*)$", s)
    if m:
        inner = parse_group(m.group(1))
        return None if inner is None else {"not": inner}
    m = re.match(r"(?i)^either\s+(.*)$", s)
    if m:
        kids = _kids(split_top(m.group(1), OR))
        return None if not kids or len(kids) < 2 else {"any": kids}
    m = re.match(r"(?i)^both\s+(.*)$", s)
    if m:
        kids = _kids(split_top(m.group(1), AND))
        return None if not kids or len(kids) < 2 else {"all": kids}
    parts = split_top(s, AND)
    if len(parts) > 1:
        kids = _kids(parts)
        if kids is not None:
            return {"all": kids}
        # maybe "A, B and C" with commas
    parts = split_top(s, [r",\s+(?!or\b)"])
    if len(parts) > 1:
        kids = _kids(parts)
        if kids is not None:
            return {"all": kids}
    atom = parse_atom(s)
    if atom is not None:
        return atom
    parts = split_top(s, OR)
    if len(parts) > 1:
        kids = _kids(parts)
        if kids is not None:
            return {"any": kids}
    return None


# --------------------------------------------------------------------- atoms

def L(f, op, v):
    return {"fact": f, "op": op, "value": v}


_NUM = r"(-?\d+)"
_BOUNDS = [
    (rf"\bat\s+least\s+{_NUM}", "gte"),
    (rf"\bno\s+more\s+than\s+{_NUM}", "lte"),
    (rf"\bno\s+fewer\s+than\s+{_NUM}", "gte"),
    (rf"\bmore\s+than\s+{_NUM}", "gt"),
    (rf"\b(?:less|fewer)\s+than\s+{_NUM}", "lt"),
    (rf"(?<![\w.]){_NUM}(?:\s+[\w'\-/]+){{0,5}}?\s+or\s+more\b", "gte"),
    (rf"(?<![\w.]){_NUM}(?:\s+[\w'\-/]+){{0,5}}?\s+or\s+less\b", "lte"),
    (rf"(?<![\w.]){_NUM}(?:\s+[\w'\-/]+){{0,5}}?\s+or\s+fewer\b", "lte"),
]
_EXPLICIT_VALUE = re.compile(
    r'(?i)\b(?:equals|is\s+equal\s+to|is\s+not\s+equal\s+to|something\s+other\s+than|anything\s+other\s+than|'
    r'the\s+number|the\s+string|is\s+one\s+of|is\s+none\s+of|any\s+of\s+these|missing\s+or\s+null|'
    r'is\s+(?:true|false|null)\b|is\s+exactly|\b(?:is|was)\s+")')

INC = (r"(?:includ\w*|count\w*|plus|together\s+with|as\s+well\s+as|along\s+with)\s+(?:this|the\s+current)"
       r"(?:\s+(?:one|event|payment|transfer|cash[\s-]*out|card\s+payment))?(?!\s+(?:is|are)\s+not)"
       r"|this\s+one\s+(?:included|counts|also\s+counts|too)|the\s+current\s+(?:one|event)\s+(?:also\s+)?counts")
NOT_INC = r"not\s+(?:counting|including)|excluding|without\s+(?:counting\s+)?(?:this|the\s+current)|apart\s+from\s+this|other\s+than\s+this"
OUT_KINDS = ("transfer", "cash", "card payment", "bill payment")


def _is_out(l: str) -> bool:
    return bool(re.search(r"outgoing\s+payments?|payments?\s+out\b|money[\s-]out", l)) or all(k in l for k in OUT_KINDS)


def _win(name_fmt: str, w, allowed):
    return name_fmt.format(w) if w in allowed else "unknown." + name_fmt.format(w).split(".", 1)[1]


def feature_of(l: str, w: int | None, flags: set):
    """Map a history phrase to a feature keyword (Rule Language 2, Features)."""
    inc = bool(re.search(INC, l)) and not re.search(NOT_INC, l)
    largest = bool(re.search(r"\b(?:largest|biggest|highest|maximum|max|largest\s+single)\b", l))
    total = bool(re.search(r"\b(?:sum|total|add(?:s|ed)?\s+up|altogether|combined|in\s+all|worth)\b", l))
    distinct = bool(re.search(r"\bdifferent\b|\bdistinct\b|\bseparate\b", l))
    since = bool(re.search(r"minutes?\s+ago|minutes?\b.{0,25}\b(?:passed|elapsed|since)\b|whole\s+minutes|full\s+minutes", l))

    if since and w is None:
        if re.search(r"\bsim\b", l):
            return "f.mins_since_sim_swap"
        if re.search(r"beneficiary|(?:added|saved)\s+(?:this|the)\s+payee|this\s+payee\s+(?:was\s+)?(?:added|saved)", l):
            return "counterparty.mins_since_beneficiary_add"
        if re.search(r"device", l) and re.search(r"chang|moved|switch|new\s+device", l):
            return "f.mins_since_device_change"
        if re.search(r"password|reset", l):
            return "f.mins_since_reset"
        if re.search(r"log[\s-]*in|logged\s+in", l):
            if re.search(r"fail|unsuccessful|didn't\s+work|did\s+not\s+work", l):
                return "f.mins_since_fail"
            return "f.mins_since_login"
        if _is_out(l):
            return "f.mins_since_out"
        return None
    if w is None:
        return None
    # windowed features
    if re.search(r"fail\w*\s+to\s+log\s*-?\s*in|failed\s+log[\s-]*ins?|unsuccessful\s+log[\s-]*ins?|log[\s-]*ins?\s+(?:that|which)\s+failed|log[\s-]*in\s+attempts?\s+(?:that|which)\s+failed|log[\s-]*ins?\s+(?:that\s+)?(?:didn't|did\s+not)\s+work", l):
        if re.search(r"\bdevice\b", l) and not re.search(r"customer", l):
            return _win("f.dev_fail_{}m", w, (30,))
        if w == 25:
            return "f.failed_25m"
        return _win("f.failed_logins_{}m", w, (20, 30, 45, 60))
    if distinct:
        if re.search(r"\bagents?\b", l):
            return _win("f.agents_{}m", w, (90,))
        if re.search(r"\bdevices?\b", l) and re.search(r"log", l) and not re.search(r"customers|people|persons|users", l):
            return _win("f.devices_{}m", w, (60,))
        if re.search(r"customers|people|persons|users", l):
            return _win("f.dev_people_{}m", w, (60,))
        if re.search(r"accounts?|senders?", l):
            if w == 15:
                return "f.senders_15m"
            if w == 30:
                return "f.cp_senders_30m"
            if w == 60:
                return "f.senders_to_cp_60m" if inc else "f.payers_60m"
            return "unknown.senders_%dm" % w
        return None
    if "big" in flags:
        return _win("f.dev_big_{}m", w, (60,))
    if "small" in flags:
        return _win("f.small_card_{}m", w, (10,))
    if _is_out(l):
        if total:
            if w == 30 and inc:
                return "f.out_sum_30m_inc"
            return _win("f.out_sum_{}m", w, (15, 30, 60, 90))
        if w == 60:
            return "f.out_cnt_60m"
        return _win("f.out_count_{}m", w, (10, 15, 20, 25, 30))
    if re.search(r"card\s+payments?", l):
        if largest:
            return {30: "f.card_max_30m", 120: "f.card_max_120m"}.get(w, "unknown.card_max_%dm" % w)
        return {5: "f.card_cnt_5m", 10: "f.card_count_10m", 15: "f.card_txn_15m", 30: "f.card_30m"}.get(
            w, "unknown.card_count_%dm" % w)
    if re.search(r"transfers?", l) and re.search(r"log[\s-]*ins?", l):
        return _win("f.cust_amt_{}m", w, (60,))
    if re.search(r"cash[\s-]*outs?", l):
        if largest:
            return _win("f.cash_max_{}m", w, (45,))
        if w == 60:  # GUESS when said per account: one customer has one account
            return "f.cash_count_60m"
        return _win("f.cashouts_{}m", w, (10,))
    if re.search(r"bill\s+payments?|bills\b", l):
        return _win("f.bills_{}m", w, (20,))
    if re.search(r"transfers?", l):
        if largest:
            return _win("f.tr_max_{}m", w, (60,))
        if re.search(r"never\s+paid|new\s+payees?|first[\s-]time\s+payees?|payees?\s+(?:it|they|the\s+customer)\s+had\s+never", l):
            return _win("f.out_new_sum_{}m", w, (90,))
        return None
    return None


# subject phrase -> keyword for explicit comparisons and plain facts
SUBJECTS = [
    (r"(?:latest|last|most\s+recent).{0,60}(?:transfers?/(?:mfs\s+)?cash[\s-]*outs?|transfers?\s+or\s+(?:mfs\s+)?cash[\s-]*outs?|outgoing).{0,40}memo|memo.{0,40}(?:latest|last|most\s+recent).{0,40}(?:transfers?/(?:mfs\s+)?cash[\s-]*outs?|transfers?\s+or\s+(?:mfs\s+)?cash[\s-]*outs?)", "f.last_out_memo"),
    (r"(?:latest|last|most\s+recent|previous).{0,60}memo|memo\s+(?:of|on|in|from)\s+.{0,40}(?:latest|last|most\s+recent|previous)", "f.last_memo"),
    (r"(?:latest|last|most\s+recent|previous).{0,50}(?:password\s+)?reset.{0,30}method|method.{0,40}(?:latest|last|most\s+recent|previous).{0,40}reset|(?:latest|last|most\s+recent).{0,20}reset\s+method", "f.last_reset_method"),
    (r"new\s+device.{0,80}(?:latest|last|most\s+recent|previous)\b.{0,20}device\s+change|(?:latest|last|most\s+recent)\s+device\s+change.{0,60}new\s+device|device\s+(?:it|they|the\s+customer)\s+(?:last\s+)?moved\s+to", "f.new_device"),
    (r"whether\s+.{0,30}payee\s+is\s+new|payee\s+is\s+new|new\s+payee|never\s+paid", "counterparty.is_new"),
    (r"confirmed.{0,30}fraud|fraudster", "counterparty.confirmed_fraud"),
    (r"(?:first\s+paid|first\s+sent).{0,60}days|days.{0,80}first\s+(?:paid|sent)", "counterparty.first_seen_days"),
    (r"(?:happened|made|took\s+place|occurred|is|was)\s+(?:in|from|at|inside)\s+(?:the\s+customer's|their|this\s+customer's|the\s+customer’s)\s+(?:own\s+)?(?:usual|home)", "txn.geo_is_home"),
    (r"(?:location|geo|place|city|where\s+.{0,20}made)\b.{0,40}\b(?:is|was|matches|equals)\s+(?:not\s+)?(?:exactly\s+)?(?:the\s+same\s+as\s+|equal\s+to\s+)?(?:the\s+customer's|their)\s+(?:own\s+)?(?:usual|home)|made\s+(?:in|from)\s+(?:the\s+customer's|their|its)\s+(?:usual|home)|(?:geo|place|location)\s+is\s+(?:the\s+customer's\s+)?home|at\s+home|home\s+(?:city|district)\s+matches", "txn.geo_is_home"),
    (r"percent|per\s*cent|%", "txn.amount_pct_of_monthly_avg"),
    (r"\bhour\b|o'clock", "txn.hour"),
    (r"\bbalance\b|could\s+still\s+spend|available\s+funds", "account.balance"),
    (r"average\s+monthly", "event.customer.avg_monthly_out"),
    (r"account\s+(?:was\s+|has\s+been\s+)?opened|account\s+age|account\s+is\s+\d+\s+days\s+old|days\s+old|age\s+of\s+the\s+account", "event.customer.account_age_days"),
    (r"last\s+active|inactive|been\s+active|active\s+before", "event.customer.last_active_days"),
    (r"event\s+type|type\s+of\s+(?:the\s+)?event|kind\s+of\s+event", "event.type"),
    (r"\bmemo\b", "event.memo"),
    (r"merchant'?s?\s+(?:category|sells)|category\s+of\s+the\s+merchant|what\s+the\s+merchant\s+sells", "event.merchant.category"),
    (r"merchant'?s?\s+country|country\s+of\s+the\s+merchant", "event.merchant.country"),
    (r"\bmerchant\b", "event.merchant.id"),
    (r"entry\s+mode|how\s+the\s+card\s+was\s+used", "event.entry_mode"),
    (r"bill'?s?\s+(?:category|kind|type)|kind\s+of\s+bill|type\s+of\s+bill|biller", "event.biller_category"),
    (r"\brail\b", "event.rail"),
    (r"\bsegment\b", "event.customer.segment"),
    (r"age\s+band|\bage\s+group\b", "event.customer.age_band"),
    (r"home\s+(?:city|district|geo|area)|usual\s+(?:city|district|place)", "event.customer.home_geo"),
    (r"old\s+device|device\s+before", "event.old_device_id"),
    (r"new\s+device|device\s+after", "event.new_device_id"),
    (r"saved\s+payee'?s?\s+bank|beneficiary'?s?\s+bank", "event.beneficiary.bank"),
    (r"saved\s+payee'?s?\s+name|beneficiary'?s?\s+name", "event.beneficiary.name"),
    (r"saved\s+payee'?s?\s+account|beneficiary'?s?\s+account|account\s+saved", "event.beneficiary.account_id"),
    (r"payee'?s?\s+bank|bank\s+of\s+the\s+payee", "event.counterparty.bank"),
    (r"payee'?s?\s+name|name\s+of\s+the\s+payee", "event.counterparty.name"),
    (r"payee'?s?\s+account|account\s+of\s+the\s+payee", "event.counterparty.account_id"),
    (r"remittance\s+came\s+from|source\s+country|country\s+the\s+remittance", "event.source_country"),
    (r"who\s+paid\s+the\s+salary|salary'?s?\s+source|payer\s+of\s+the\s+salary|\bsource\b", "event.source"),
    (r"reset\s+method|password\s+was\s+reset|\bmethod\b", "event.method"),
    (r"\bverdict\b", "event.verdict"),
    (r"ref(?:erenced)?\s+seq|seq\s+of\s+the\s+earlier", "event.ref_seq"),
    (r"login\s+(?:worked|succeeded|was\s+successful)|\bsuccess\b|whether\s+the\s+log[\s-]*in", "event.success"),
    (r"\bagent\b", "event.agent_id"),
    (r"\bcard\b(?!\s+payment)", "event.card_id"),
    (r"\bdevice\b", "event.device_id"),
    (r"\bcustomer\b.{0,10}\bid\b|which\s+customer", "event.customer.id"),
    (r"\bgeo\b|\bplace\b|\bcity\b|\blocation\b|where\s+(?:it|the\s+\w+)\s+was\s+made", "event.geo"),
    (r"\bamount\b", "event.amount"),
]

EVENT_TYPE_WORDS = [
    (r"log[\s-]*in", "LOGIN"), (r"device\s+change", "DEVICE_CHANGE"), (r"sim\s+swap", "SIM_SWAP"),
    (r"password\s+reset", "PASSWORD_RESET"), (r"beneficiary\s+add", "BENEFICIARY_ADD"),
    (r"mfs\s+cash[\s-]*out", "MFS_CASHOUT"), (r"card\s+payment", "CARD_TXN"),
    (r"bill\s+payment", "BILL_PAY"), (r"salary\s+credit", "SALARY_CREDIT"),
    (r"incoming\s+remittance", "REMITTANCE_IN"), (r"analyst\s+verdict", "ANALYST_VERDICT"),
    (r"transfer", "TRANSFER"),
]
SEGMENT_WORDS = [(r"students?", "STUDENT"), (r"salaried", "SALARIED"), (r"business", "BUSINESS"),
                 (r"elderly", "ELDERLY"), (r"expat\s+famil(?:y|ies)", "EXPAT_FAMILY"),
                 (r"general", "GENERAL")]
RAILS = ("NPSB", "BEFTN", "RTGS", "INTERNAL")


NON_NUMERIC = frozenset({
    "event.type", "event.account_id", "event.customer.id", "event.customer.segment",
    "event.customer.age_band", "event.customer.home_geo", "event.geo", "event.device_id",
    "event.rail", "event.memo", "event.counterparty.account_id", "event.counterparty.bank",
    "event.counterparty.name", "event.counterparty.first_seen", "event.agent_id", "event.card_id",
    "event.merchant.id", "event.merchant.category", "event.merchant.country", "event.entry_mode",
    "event.biller_category", "event.source", "event.source_country", "event.success",
    "event.old_device_id", "event.new_device_id", "event.method", "event.beneficiary.account_id",
    "event.beneficiary.bank", "event.beneficiary.name", "event.verdict", "txn.geo_is_home",
    "counterparty.is_new", "counterparty.confirmed_fraud", "f.last_memo", "f.last_out_memo",
    "f.last_reset_method", "f.new_device",
})


def _slug(s: str) -> str:
    s = re.sub(r"(?i)\b(?:the|a|an|this|that|its|their|is|was|has|have)\b", " ", s.lower())
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")[:60] or "undefined"


def subject_keyword(subj: str, window, flags):
    l = subj.lower()
    f = feature_of(l, window, flags)
    if f:
        return f
    if window is not None:
        return None
    for rx, kw in SUBJECTS:
        if re.search(rx, l):
            return kw
    return None


def _shortcut(s: str, l: str):
    """Plain-word facts with no explicit operator."""
    neg = bool(re.search(r"\b(?:not|never)\b", l))
    if re.search(r"payee.{0,40}\bnever\s+(?:paid|sent)|payee\s+(?:that\s+|whom\s+)?(?:they|this\s+customer|the\s+customer|he|she|it)\s+(?:has\s+|have\s+|had\s+)?never\s+paid|never\s+(?:paid|sent\s+money\s+to)\s+(?:this|that|the)\s+payee|\bnew\s+payee|first[\s-]time\s+payee|payee\s+is\s+new|payee\s+(?:that\s+|whom\s+)?(?:they|this\s+customer|the\s+customer)\s+(?:have|has|had)\s+not\s+paid", l):
        return L("counterparty.is_new", "eq", True)
    if re.search(r"payee.{0,40}\b(?:already\s+)?paid\s+(?:before|in\s+the\s+past)|payee\s+(?:that\s+|whom\s+)?(?:they|this\s+customer|the\s+customer)\s+(?:has|have|had)\s+(?:already\s+)?paid\s+before|payee\s+is\s+not\s+new|known\s+payee", l):
        return L("counterparty.is_new", "eq", False)
    if re.search(r"confirmed.{0,40}fraud|fraudster", l):
        return L("counterparty.confirmed_fraud", "eq", not neg)
    if re.search(r"(?:made|is|was|happened|done)\s+(?:in|from|at)\s+(?:the\s+customer's|their|the\s+customer's\s+own|its)\s+(?:usual|home)|(?:in|from)\s+(?:the\s+customer's|their)\s+home\s+(?:city|district|area)", l):
        return L("txn.geo_is_home", "eq", not neg)
    if re.search(r"(?:location|geo|place|city|where\s+(?:it|this\s+\w+|the\s+\w+)\s+(?:was|is)\s+made)\b.{0,40}\b(?:is|was|matches|equals)\s+(?:not\s+)?(?:exactly\s+)?(?:the\s+same\s+as\s+|equal\s+to\s+)?(?:the\s+customer's|their|the\s+customer’s)\s+(?:own\s+)?(?:usual|home)", l):
        return L("txn.geo_is_home", "eq", not neg)
    if re.search(r"\boutside\s+(?:of\s+)?(?:the\s+customer's|their|its)\s+(?:own\s+)?(?:usual|home)", l):
        return L("txn.geo_is_home", "eq", False)
    if re.search(r"(?:card\s+payment|payment|it|purchase)\s+(?:is|was)\s+(not\s+)?(?:made\s+)?(online|at\s+a\s+point\s+of\s+sale|in\s+person|pos)\b", l):
        m2 = re.search(r"(?:is|was)\s+(not\s+)?(?:made\s+)?(online|at\s+a\s+point\s+of\s+sale|in\s+person|pos)\b", l)
        return L("event.entry_mode", "neq" if m2.group(1) else "eq", "ONLINE" if m2.group(2) == "online" else "POS")
    if re.search(r"(?:login|log-in)\s+(?:worked|succeeded|was\s+successful)", l):
        return L("event.success", "eq", not neg)
    if re.search(r"(?:login|log-in)\s+(?:failed|did\s+not\s+work|didn't\s+work)", l):
        return L("event.success", "eq", False)
    m = re.search(r"aged\s+(\d+)\s*(?:-|to|through)\s*(\d+)", l)
    if m:
        return L("event.customer.age_band", "neq" if neg else "eq", f"{m.group(1)}-{m.group(2)}")
    if re.search(r"aged\s+60\s+(?:or\s+more|or\s+older|and\s+(?:over|older|above))|60\s+or\s+older|age\s+band\s+60\+", l):
        return L("event.customer.age_band", "neq" if neg else "eq", "60+")
    m = re.search(r"\b(?:sent|made|paid|going|goes|went)\s+(?:by|over|through|via|on)\s+(npsb|beftn|rtgs|internal)\b", l)
    if m:
        return L("event.rail", "neq" if neg else "eq", m.group(1).upper())
    m = re.search(r"\b(?:card\s+was\s+)?used\s+(online|at\s+a\s+point\s+of\s+sale|in\s+a\s+shop|at\s+a\s+shop|in\s+person|pos)\b|\b(online|point[\s-]of[\s-]sale|pos)\s+(?:card\s+)?payment", l)
    if m:
        word = (m.group(1) or m.group(2) or "")
        return L("event.entry_mode", "neq" if neg else "eq", "ONLINE" if "online" in word else "POS")
    for rx, val in SEGMENT_WORDS:
        if re.search(rf"\b(?:an?\s+)?{rx}\s+customers?\b|customer\s+is\s+(?:an?\s+)?{rx}\b|segment\s+is\s+{rx}\b|\bfrom\s+the\s+{rx}\s+segment", l):
            return L("event.customer.segment", "neq" if neg else "eq", val)
    m = re.fullmatch(r"(?:it(?:'s|\s+is)|this\s+is|the\s+event\s+is|the\s+payment\s+is)\s+(not\s+)?(?:an?\s+)?(.+?)", l.strip())
    if m:
        for rx, val in EVENT_TYPE_WORDS:
            if re.fullmatch(rx + r"s?", m.group(2).strip()):
                return L("event.type", "neq" if m.group(1) else "eq", val)
    return None


def parse_atom(s: str):
    s = s.strip(" ,;:.")
    s = re.sub(r"(?i)\s+(?:is\s+true|holds|is\s+the\s+case)$", "", s)
    if not s:
        return None
    l = s.lower()
    flags = set()
    # window of a feature: "in the N minutes before this one"
    window = None
    wm = re.search(r"(?i)\b(?:in|within|during|over|across)?\s*(?:the\s+)?(?:last\s+|past\s+)?(\d+)\s+minutes?\s+(?:before|leading\s+up\s+to|prior\s+to|up\s+to)\s+(?:this|the\s+current|it)\b(?:\s+(?:one|event|payment|transfer|cash[\s-]*out|card\s+payment|bill\s+payment|login))?", s)
    if not wm:
        wm = re.search(r"(?i)\b(?:in|within|during|over)\s+the\s+(?:last|past|previous|preceding)\s+(\d+)\s+minutes?\b", s)
    work = s
    if wm:
        window = int(wm.group(1))
        work = s[:wm.start()] + " " + s[wm.end():]
    # feature filters that carry their own numbers
    fb = re.search(r"(?i)\bof\s+(?:at\s+least\s+10000(?:\s+taka)?|10000(?:\s+taka)?\s+or\s+more)|(?:at\s+least\s+10000|10000\s+taka\s+or\s+more)\s+each|(?:amount|worth)\s+(?:is\s+)?(?:at\s+least\s+10000|10000(?:\s+taka)?\s+or\s+more)", work)
    if fb and window is not None:
        flags.add("big")
        work = work[:fb.start()] + " " + work[fb.end():]
    fs = re.search(r"(?i)\bof\s+(?:at\s+most\s+100|no\s+more\s+than\s+100|100)(?:\s+taka)?(?:\s+or\s+less)?\b|(?:amount|worth)\s+(?:is\s+)?(?:at\s+most\s+100|no\s+more\s+than\s+100|100(?:\s+taka)?\s+or\s+less)", work)
    if fs and window is not None and re.search(r"card", l):
        flags.add("small")
        work = work[:fs.start()] + " " + work[fs.end():]
    lw = work.lower()

    # explicit operator with a typed value
    if _EXPLICIT_VALUE.search(lw):
        r = _explicit(work, window, flags)
        if r is not None:
            return r
    sc = _shortcut(work, lw) if window is None else None
    if sc is not None:
        return sc
    # numeric comparison
    m = re.search(r"(?i)(-?\d+)\s+minutes?\s+ago\s+or\s+less", work)
    cmp_ = ("lte", int(m.group(1)), m) if m else None
    if cmp_ is None:
        m = re.search(r"(?i)(-?\d+)\s+minutes?\s+ago\s+or\s+more", work)
        cmp_ = ("gte", int(m.group(1)), m) if m else None
    if cmp_ is None:
        for rx, op in _BOUNDS:
            m = re.search(rx, work, re.I)
            if m:
                cmp_ = (op, int(m.group(1)), m)
                break
    if cmp_ is None:
        m = re.search(r"(?i)\b(?:is|was|equals|are|were)\s+(?:exactly\s+)?(-?\d+)\b(?!\s+or\b)", work)
        if m:
            cmp_ = ("eq", int(m.group(1)), m)
    if cmp_ is None:
        return None
    op, val, m = cmp_
    kw = subject_keyword(lw, window, flags)
    if kw in NON_NUMERIC and op in ("gt", "gte", "lt", "lte"):
        return None  # a number compared with a text/boolean fact: not understood
    if kw is None:
        subj = work[:m.start()]
        if window is not None:
            return None
        kw = "unknown." + _slug(subj or work)
    return L(kw, op, val)


_EXPLICIT_OPS = [
    (r"\b(?:is|are|was)\s+missing\s+or\s+null\b", "is_missing"),
    (r"\bcontains?\s+any\s+of\s+(?:these|the\s+following)\s*,?\s*(?:ignoring|regardless\s+of)\s+case\s*:?\s*", "contains_any"),
    (r"\bcontains?\s+any\s+of\s+an\s+empty", "contains_any_empty"),
    (r"\b(?:is|are|was)\s+none\s+of\s*", "not_in"),
    (r"\b(?:is|are|was)\s+one\s+of\s*", "in"),
    (r"\b(?:is|was)\s+not\s+equal\s+to\s+|\b(?:is|was)\s+(?:something|anything)\s+other\s+than\s+|\bdoes\s+not\s+equal\s+", "neq"),
    (r"\b(?:is\s+equal\s+to|equals|is\s+exactly|is|was)\s+(?=(?:the\s+number|the\s+string|\"|true\b|false\b|null\b|-?\d+\s*$))", "eq"),
]


def _explicit(s: str, window, flags):
    for rx, op in _EXPLICIT_OPS:
        m = re.search(rx, s, re.I)
        if not m:
            continue
        subj, rest = s[:m.start()], s[m.end():]
        if op == "contains_any_empty":
            op, vals = "contains_any", []
        elif op == "is_missing":
            vals = None
        else:
            try:
                if op in ("in", "not_in", "contains_any"):
                    vals = parse_values(rest)
                else:
                    vals = parse_value(rest)
            except ValueError:
                return None
        kw = subject_keyword(subj, window, flags)
        sl = subj.lower()
        if (re.search(r"\bever\s+paid|already\s+paid|paid\s+(?:this|the)\s+payee\s+before", sl)
                and not re.search(r"\bnever\b", sl) and op in ("eq", "neq", "in", "not_in", "is_missing")):
            # "has paid this payee before" is the opposite of counterparty.is_new.
            # Booleans are flipped; other types keep strict typing (never equal a boolean).
            if isinstance(vals, bool):
                vals = not vals
            elif isinstance(vals, list):
                vals = [(not v) if isinstance(v, bool) else v for v in vals]
            return L("counterparty.is_new", op, vals)
        if kw is None:
            if window is not None:
                return None
            kw = "unknown." + _slug(subj)
        return L(kw, op, vals)
    return None


def parse_condition(text: str):
    span = condition_span(text)
    if not span:
        return None
    return parse_group(_protect(span))
