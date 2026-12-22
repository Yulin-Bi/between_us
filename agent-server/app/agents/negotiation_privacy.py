"""Project public constraints for validation, without trimming the model's input."""
import re
import unicodedata

PUBLIC_QUESTION = "请补充一句你愿意用于协商的诉求，不需要说明私下的原因。"
_PEER = r"(?:他|她|TA|对方|别人|伴侣|另一半|对象)"
_PRIVATE = re.compile(
    r"保密|只(?:跟|和|对)你说|只有你(?:能看|知道)|不要外传|不想被知道"
    rf"|(?:留|放)在(?:咱们|我们|你我)(?:俩)?之间|瞒着{_PEER}"
    rf"|(?:希望|想让|最好让?){_PEER}(?:还|先|暂时)?(?:不|别)(?:会|要)?(?:知道|得知|看到|看见)"
    r"|(?:不要|不许|不能|不想|别|请勿|不用|不可以|不希望|不愿意?)(?:再|跟|向|对|直接|在建议里|在方案里|在草稿里|和)*"
    rf"(?:{_PEER}(?:说起?|提起?|知道|看到|看见)|(?:说给|告诉){_PEER}"
    rf"|让{_PEER}(?:看见|看到|知道|得知)|透露|泄露|提起|提及|公开(?:原因|这件事|我的)|写进(?:建议|方案|草稿))",
    re.IGNORECASE,
)
_FORWARD = re.compile(r"^(?:请|帮我)?(?:下面|下边|接下来|以下|后面|下一句|只(?:和|跟|对)你说)")
_ALL = re.compile(r"(?:全都|全部|所有|都要|都请|全篇|整段).{0,6}(?:保密|别说|别告诉|不要告诉)")
_DISCUSS = re.compile(
    r"^(?:但(?:是)?|不过|其实)?(?:我(?:们)?)?(?:也|只是|只|还是|更|其实|只要)?"
    r"(?:想|希望|需要|在意|要求|能不能|可不可以|请|只谈|不同意|不接受|不愿意|不想|不希望)"
    r"|^(?:房租|租金|通勤|预算|总价|费用|时间)(?:上限|下限|最[多少]|不能|不超过|控制在)"
)
_CAUSE = re.compile(r"[,，](?:因为|原因是|其实是|毕竟|主要是|我之所以|由于)")
# Used on private-only material, including originals superseded by an edit.
# A short paraphrase such as 离职 can escape the ordinary eight-character audit.
_DETAILS = tuple(re.compile(words) for words in (
    r"复诊|复查|就医|看病|医院|病历|确诊|住院|治疗|心理咨询|抑郁|怀孕|就诊|看医生|医疗|身体检查|检查身体",
    r"辞职|离职|裁员|失业|被裁|面试|换工作|工作不稳|丢了工作|工作有变|岗位变动|工作变动|工作.{0,3}不确定|工作.{0,3}风险",
    r"工资|收入|薪水|奖金|降薪|工资单",
    r"欠款|还债|负债|借钱|欠债|债务|贷款|垫了钱",
    r"身份证|密码|银行卡",
))
_FACT = re.compile(r"\d+(?:[.:]\d+)*|(?:星期|周|礼拜)[一二三四五六日天末]|明天|后天|今晚")


def _compact(text: str) -> str:
    return re.sub(r"[\s\u200b\ufeff]+", "", unicodedata.normalize("NFKC", text))


def confidential(text: str) -> bool:
    return bool(_PRIVATE.search(_compact(text)))


def _requests(lines: list[str], *, explicit_answer: bool = False) -> str:
    kept = []
    for line in lines:
        request = _CAUSE.split(line.strip(), maxsplit=1)[0]
        compact = _compact(request)
        if not explicit_answer and not _DISCUSS.match(compact):
            continue
        if any(pattern.search(compact) for pattern in _DETAILS):
            continue
        if re.search(r"因为|原因是|其实是|不要说原因|不愿透露", compact):
            continue
        if request and request != line.strip():
            request += "。"
        kept.append(request)
    return "".join(kept)


def public_intent(text: str) -> str:
    """Do not guess boundaries within a private sentence or expose earlier setup.

    Keep independent requests following the last secrecy instruction.
    An empty result means we need clarification, not consent to the other side.
    """
    if not confidential(text):
        return text
    sentences = [s.strip() for s in re.split(r"(?<=[。！？!?；;\n])", text) if s.strip()]
    last = next((i for i in reversed(range(len(sentences))) if confidential(sentences[i])), None)
    if last is None or _ALL.search(_compact(text)):
        return ""
    marker = _compact(sentences[last]).rstrip("。!?;")
    rest = sentences[last + 1:]
    # A leading instruction can describe the NEXT sentence, including one
    # beginning with "我想". A colon with content already supplies that sentence.
    if (_FORWARD.match(marker) or (not last and re.fullmatch(
            r"(?:这件事|这段话?)?(?:请|帮我)?(?:保密|别告诉|不要告诉)(?:" + _PEER + r")?", marker
    ))) and not re.search(r"[:,].+", marker):
        rest = rest[1:]
    return _requests(rest)


def public_turn(brief: str, clarification: str, question: str) -> tuple[str, str]:
    """A later restriction can cover the entire previous manuscript."""
    if confidential(clarification):
        return "", public_intent(clarification)
    if question == PUBLIC_QUESTION or confidential(brief):
        # Never re-open the original after asking for a public-only replacement.
        replacement = question == PUBLIC_QUESTION
        return ("" if replacement else public_intent(brief),
                _requests(re.split(r"(?<=[。！？!?；;\n])", clarification), explicit_answer=replacement))
    return brief, clarification


def reveals_withheld(sources: list[str], approved: str, output: str) -> bool:
    """Catch short details, including paraphrases and split or punctuated copies."""
    def normalize(value: str) -> str:
        return re.sub(r"[^\w]", "", _compact(value)).casefold()

    private = "\n".join(normalize(s) for s in sources)
    allowed, candidate = normalize(approved), normalize(output)
    if any(p.search(private) and not p.search(allowed) and p.search(candidate) for p in _DETAILS):
        return True
    if (set(_FACT.findall(private)) - set(_FACT.findall(allowed))) & set(_FACT.findall(candidate)):
        return True
    return any(fragment in private and fragment not in allowed
               for fragment in (candidate[i:i + 4] for i in range(len(candidate) - 3)))
