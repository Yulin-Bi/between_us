"""Check a small set of exact calculations from the public round and authorized facts."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

_AMOUNT = r"(\d{1,9}(?:\.\d{1,2})?)元"
_LIMIT = r"(?:上限(?:是|为)?|最多|至多|不超(?:过)?|不能超(?:过)?|别(?:超)?过|不能多于)"
_PERIOD = r"((?:本|这|下|每)个?(?:月|季度|年|周))"
_BUDGET = re.compile(
    _PERIOD + r"([\u4e00-\u9fff]{0,12}?)(?:预算|开销|支出|花费|费用)?"
    + _LIMIT + r"(?:花费?|用|支出|投入)?" + _AMOUNT
)
_SPENT = re.compile(
    _PERIOD + r"([\u4e00-\u9fff]{0,12}?)(?:已经|已|累计)(?:花费?|支出|用掉?|消费)了?" + _AMOUNT
)
_SHARE = re.compile(r"(?:我|个人)?" + _LIMIT + r"(?:承担|支付|出|付)" + _AMOUNT)
_TOTAL = re.compile(r"(?:总共|合计|两人加起来|一共|总额|总预算)" + _LIMIT + _AMOUNT)
_HALF = re.compile(
    r"平分|均摊|平摊|对半|一人一半|(?:各|我(?:可以|愿意|能)?)(?:付|出|承担)一半|(?<![a-z])AA(?![a-z])", re.I
)
_PAID = re.compile(r"已(?:经)?(?:花|用|付|支出|消费|开销|投入)|用掉|扣除|减去|花了|花掉|支出了")


def _period(text: str) -> str:
    return text.replace("个", "").replace("这", "本")


def _amount(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _has(text: str, amount: str) -> bool:
    return bool(re.search(r"(?<![\d.])" + re.escape(amount) + "元", text))


@dataclass(frozen=True)
class Spending:
    period: str
    ceiling: str
    spent: str
    remaining: str

    def hint(self) -> str:
        return (f"{self.period}上限{self.ceiling}元，已用{self.spent}元，剩余最多{self.remaining}元。"
                "摘要列明这三项。行动和备选只用余额，不再出现周期上限和已用金额。")

    def issue(self, text: str) -> str:
        if not all(_has(text, v) for v in (self.ceiling, self.spent, self.remaining)):
            return self.hint()
        # A correct summary cannot license spending the full cap again in the steps.
        for sentence in re.split(r"[。！？；\n]", text):
            # A deadline for taking action may differ from the accounting
            # period. Only check dates that qualify a monetary limit.
            for period in re.findall(
                _PERIOD + r"(?:(?!(?:本|这|下|每)个?(?:季度|年|月|周)|按|核实|检查|核对|查看|查|看|确认|支付|执行|安排|内)[\u4e00-\u9fff]){0,6}"
                r"(?:预算|额度|余额|剩余资金|开销上限|花费上限)", sentence,
            ):
                if _period(period) != self.period:
                    return self.hint() + "各步骤沿用相同的核算周期。"
            if _has(sentence, self.ceiling) and self.period not in _period(sentence):
                return self.hint()
            if self.spent != self.remaining and self.spent != self.ceiling:
                for clause in re.split(r"[,，]", sentence):
                    if _has(clause, self.spent) and not _PAID.search(clause):
                        return self.hint()
                    if _has(clause, self.remaining) and _PAID.search(clause) and not _has(clause, self.spent):
                        return self.hint()
        return ""


@dataclass(frozen=True)
class Split:
    personal: str
    total: str
    joint_limit: str

    def hint(self) -> str:
        return (f"个人最多出{self.personal}元，合计上限{self.total}元。"
                f"仅在两人平分时合计最多{self.joint_limit}元。先确认分担方式，不默认平分或谁补差。")

    def issue(self, text: str) -> str:
        clarify = re.search(r"(?:确认|商量|问清|核实).{0,10}(?:分担|分摊|分配|平分|均摊|各付|各出|付款)", text)
        if not _has(text, self.personal) or not (clarify or _HALF.search(text)):
            return self.hint()
        if _HALF.search(text) and not _has(text, self.joint_limit) and not clarify:
            return self.hint()
        if self.total != self.joint_limit:
            for sentence in re.split(r"[。！？；\n]", text):
                half = _HALF.search(sentence)
                if half and _has(sentence[half.end():], self.total) and not _has(sentence, self.joint_limit):
                    return self.hint()
        return ""


def spending(current: str, shared: str) -> Spending | None:
    """Only derive a remainder for one matching purpose, period and cumulative spend."""
    caps = _BUDGET.findall(current)
    if len(caps) != 1:
        return None
    period, purpose, cap = caps[0]
    used = []
    for line in shared.splitlines():
        for p, activity, n in _SPENT.findall(line):
            if _period(p) != _period(period) or purpose != activity:
                continue
            if re.search(r"[吗？?]|更正|改为|改成|作废|取消|不是|大约|可能|估计|不确定|待确认|如果|假如", line):
                return None
            used.append(n)
    if len(used) != 1 or Decimal(used[0]) > Decimal(cap):
        return None
    return Spending(_period(period), cap, used[0], _amount(Decimal(cap) - Decimal(used[0])))


def split(current: str) -> Split | None:
    """A conditional comparison, never proof that both parties accepted an equal split."""
    personal, total = _SHARE.findall(current), _TOTAL.findall(current)
    # Distinct named purposes cannot license each other's amounts. If scope is
    # ambiguous, keep the explicit caps and ask instead of computing a new one.
    purposes = set()
    for clause in re.split(r"[，,。！？；\n]", current):
        for rule in (_HALF, _SHARE, _TOTAL):
            match = rule.search(clause)
            if match:
                prefix = re.sub(r"不过|但是|我们|我|可以|希望|想|愿意|两个人|两人|俩人|咱俩|但|能", "", clause[:match.start()])
                if prefix:
                    purposes.add(prefix)
    if (len(personal) != 1 or len(total) != 1 or not _HALF.search(current)
            or len(purposes) > 1
            or re.search(r"(?:不|别|拒绝|不要|不想|不能|不愿意)(?:再|按)?"
                         r"(?:平分|均摊|平摊|对半|AA|一人一半|(?:出|付|承担)一半)", current, re.I)
            or not re.search(r"两个人|两人|二人|俩人|我俩|咱俩", current)):
        return None
    return Split(personal[0], total[0], _amount(min(Decimal(personal[0]) * 2, Decimal(total[0]))))
