"""Project public constraints for validation, without trimming the model's input."""
import re
import unicodedata

PUBLIC_QUESTION = "请补充一句你愿意用于协商的诉求，不需要说明私下的原因。"
_PEER = r"(?:他|她|TA|对方|伴侣|另一半|对象)"
_DOC_OBJ = r"(?:这(?:段|些|句|篇|件事|个)|那(?:段|些|句|篇|件事|个)|原稿|草稿|原文|私密|原因|秘密|我(?:刚)?写)"
_META_NEG = r"(?:不要|不许|不能|别|请勿|不用|不可以)"
_SOFT_NEG = r"(?:不要|不许|不能|不想|别|请勿|不用|不可以|不希望|不愿意?)"
_PRIVATE = re.compile(
    r"保密|只(?:跟|和|对)你说|(?:只有|仅限?)你(?:能看|知道|知晓|可见)|(?:不要|别|请勿)外传|不想被知道"
    rf"|只?(?:留|放)在(?:(?:咱们|我们|你我)(?:俩|两个)?|咱俩|我俩)之间|瞒着{_PEER}"
    rf"|(?:希望|想让|最好让?){_PEER}(?:还|先|暂时)?(?:不|别)(?:会|要)?(?:知道|得知|知晓|(?:看到|看见){_DOC_OBJ})"
    rf"|{_META_NEG}把[^,。!?;]{{1,32}}(?:(?:告诉|说给|发给|转给|透露给){_PEER}|(?:写进|放进|列入)(?:建议|方案|草稿|确认稿))"
    r"|(?:这|那)(?:个|件事|段话)(?:先|暂时)?(?:别说|别提)(?:啊|了)?(?:$|[。!,?;])"
    rf"|(?<!希望你)(?<!想让你)(?<!让你)(?<!要你){_META_NEG}(?:先|暂时|千万|跟|向|对|直接|在建议里|在方案里|在草稿里|和)*"
    rf"(?:(?:说给|告诉){_PEER}|{_PEER}(?:说起?|提起?)|透露|泄露|公开(?:原因|这件事|我的)|(?:写进|放进|列入)(?:建议|方案|草稿|确认稿)|在(?:建议|方案|草稿|确认稿)里(?:提|说|写|放|出现))"
    rf"|(?<!希望你)(?<!想让你)(?<!让你)(?<!要你)(?:(?<=请你)|(?<!你)){_META_NEG}(?:先|暂时|千万|直接|在建议里|在方案里|在草稿里)*"
    r"(?:提起|提及|提(?!前|醒|供|示|交|升|高|议|案|问|出|条件|要求))"
    rf"|(?<!希望你)(?<!想让你)(?<!让你)(?<!要你){_SOFT_NEG}(?:先|暂时|千万|直接|在建议里|在方案里|在草稿里)*"
    rf"(?:让?{_PEER}(?:知道|得知|知晓|(?:看见|看到){_DOC_OBJ})|(?:告诉|说给){_PEER}|透露|泄露|(?:写进|放进|列入)(?:建议|方案|草稿|确认稿)|在(?:建议|方案|草稿|确认稿)里(?:提|说|写|放|出现))",
    re.IGNORECASE,
)
_FORWARD = re.compile(r"^(?:请|帮我)?(?:下面|下边|接下来|以下|后面|下一句|只(?:和|跟|对)你说)")
_ALL = re.compile(r"(?:全都|全部|所有|都要|都请|全篇|整段).{0,6}(?:保密|别说|别告诉|不要告诉)")
_DISCUSS = re.compile(
    r"^(?:但(?:是)?|不过|其实)?(?:(?:这|下|本|明|今|周|星期|礼拜|关于|这次|这趟|最近)[^，,。！？]{0,8})?"
    r"(?:我(?:们)?)?(?:也|只是|只|还是|更|其实|只要|先|尽量|倾向|打算|计划|准备|建议|最多|至少)?"
    r"(?:想|希望|需要|在意|要求|倾向|打算|计划|建议|能不能|可不可以|请|只谈|不同意|不接受|不愿意|不想|不希望|最多|至少|控制)"
    r"|^(?:房租|租金|通勤|预算|总价|费用|时间|行程|安排)(?:上限|下限|最[多少]|不能|不超过|控制在|先|改|调)"
)
_CAUSE = re.compile(r"[,，](?:因为|原因是|其实是|毕竟|主要是|我之所以|由于)")
_CAUSE_HEAD = re.compile(r"^(?:因为|原因是|其实是|毕竟|主要是|我之所以|由于)")
_BACKREF_WORD = re.compile(r"前面|之前|上述|刚才|上面|这些|以上|那件事|这件事|这段|刚写|一起|都|整段|全部|全都|所有")
_REQUEST_CUE = re.compile(
    r"(?:吧|吗|呢|分开|管理|安排|商量|讨论|均摊|轮流|改到|改为|提前|控制|保持|暂停|缓冲)$"
    r"|(?:分开|管理|均摊|轮流|各自|一起|尽量|优先|最好|改到|改为|不要|别再)"
)
# Used on private-only material, including originals superseded by an edit.
# A short paraphrase such as 离职 can escape the ordinary eight-character audit.
_DETAILS = tuple(re.compile(words) for words in (
    r"复诊|复查|就医|看病|医院|病历|确诊|住院|治疗|心理咨询|抑郁|怀孕|就诊|看医生|医疗|身体检查|检查身体",
    r"辞职|离职|裁员|失业|被裁|面试|换工作|工作不稳|丢了工作|工作有变|岗位变动|工作变动|工作.{0,3}不确定|工作.{0,3}风险",
    r"工资|收入|薪水|奖金|降薪|工资单|存款|积蓄",
    r"欠款|还债|负债|借钱|欠债|债务|贷款|垫了钱",
    r"身份证|密码|银行卡",
))
_FACT = re.compile(r"\d+(?:[.:]\d+)*|(?:星期|周|礼拜)[一二三四五六日天末]|明天|后天|今晚")


def _compact(text: str) -> str:
    return re.sub(r"[\s\u200b\ufeff]+", "", unicodedata.normalize("NFKC", text))


def confidential(text: str) -> bool:
    return bool(_PRIVATE.search(_compact(text)))


def _requests(
    lines: list[str],
    *,
    explicit_answer: bool = False,
    secret_patterns: tuple[re.Pattern[str], ...] = (),
) -> str:
    kept = []
    for line in lines:
        raw = line.strip()
        if not raw:
            continue
        request = _CAUSE.split(raw, maxsplit=1)[0]
        compact = _compact(request)
        bare = compact.rstrip("。!?;")
        if not bare:
            continue
        if any(pattern.search(compact) for pattern in secret_patterns):
            continue
        if any(pattern.search(compact) for pattern in _DETAILS):
            if (
                not explicit_answer
                and not _DISCUSS.match(compact)
                and not _PLAN.fullmatch(bare)
                and not _REQUEST_CUE.search(bare)
            ):
                continue
        if re.search(r"不要说原因|不愿透露|秘密|私下|不公开", compact):
            continue
        if request and request != raw:
            request += "。"
        kept.append(request)
    return "".join(kept)


def _local_secret(sentence: str) -> bool:
    """A concrete private fact or self-contained reason and the restriction are in the same sentence."""
    marker = _PRIVATE.search(sentence)
    if not marker or _BACKREF_WORD.search(sentence):
        return False
    subject = sentence[:marker.start()].rstrip("，,：:。 ")
    subject_core = re.sub(r"(?:先|请|帮我|麻烦|暂时|千万){1,4}$", "", subject).rstrip("，,：:。 ")
    tail = sentence[marker.end():].lstrip("，,：:。")
    if not _DISCUSS.match(subject) and (
        any(p.search(subject) for p in _DETAILS)
        or (bool(_CAUSE_HEAD.match(subject_core)) and len(subject_core) >= 4)
    ):
        return True
    # Self-contained confidential explanation after the privacy marker (e.g. "不要告诉对方是因为我刚体检查出胃炎").
    return len(tail) >= 4 and not _DISCUSS.match(subject)


def _split_mixed_comma_sentence(line: str) -> tuple[list[str], list[str]] | None:
    """Split a comma-separated sentence mixing public clauses and a local secret clause."""
    parts = [p.strip() for p in re.split(r"[,，]+", line) if p.strip()]
    if len(parts) < 2:
        return None
    # Pattern A1: [public..., self-contained local secret]
    last_compact = _compact(parts[-1]).rstrip("。!?;")
    if not any(confidential(p) for p in parts[:-1]) and _local_secret(last_compact):
        return parts[:-1], parts[-1:]
    # Pattern A2: [public..., secret/cause clause, trailing confidentiality marker ("请保密"/"帮我保密"/"别告诉对方")]
    if (
        len(parts) >= 3
        and not any(confidential(p) for p in parts[:-2])
        and confidential(parts[-1])
        and not _local_secret(last_compact)
        and _local_secret(_compact(parts[-2] + "," + parts[-1]).rstrip("。!?;"))
    ):
        return parts[:-2], parts[-2:]
    # Pattern B: [self-contained local secret ending with marker, public...]
    first_compact = _compact(parts[0]).rstrip("。!?;")
    if (
        confidential(parts[0])
        and not any(confidential(p) for p in parts[1:])
        and _local_secret(first_compact)
    ):
        m = _PRIVATE.search(first_compact)
        if m and not first_compact[m.end():].lstrip("，,：:。"):
            return parts[1:], parts[:1]
    return None


# A named restriction can follow a concrete plan in the same sentence.
# Preserve only whole, independently actionable clauses before the private
# explanation. Ambiguous or blanket withdrawals still discard earlier text.
_PLAN = re.compile(
    r"(?:(?:我(?:们)?)?(?:最多|至多|只能)(?:先)?(?:垫付?|出|付|承担)[零〇一二两三四五六七八九十百千万\d]+(?:块钱?|元)?"
    r"|(?:剩下的?|余款|其他费用|差额|剩余费用|其余的?)(?:得|要|需要)?(?:先|再)?(?:商量|讨论|协商)"
    r"|(?:出发|见面|回家|返程|到达|吃饭|集合|会面)时间(?:听你的|你定|都可以|再商量)"
    r"|(?:反正|但|不过)?(?:我)?[零一二两三四五六七八九十\d]+点(?:半)?前(?:我)?(?:得|要|必须)(?:回来|回家|到家|返回|离开|走|出发|到达|赶到)"
    r"|(?:周|星期)[一二三四五六日天](?:上午|下午|晚上|中午)?(?:能|可以)?改(?:到|成)?"
    r"(?:周|星期)[一二三四五六日天](?:上午|下午|晚上|中午)?(?:吗|么)?)"
)


def _plan_before_secret(lines: list[str], marker: str) -> str:
    match = _PRIVATE.search(marker)
    if (not match or _PRIVATE.search(marker, match.end())
            or re.search(r"以上|之前|这些|前面|一起|也|都|整段|上面|所有|刚才", marker)):
        return ""
    subject = marker[:match.start()].rsplit(",", 1)[-1]
    detail = re.sub(r"(?:那件事|这件事|的事)?(?:先|请|帮我|要|需要|麻烦|暂时){0,4}$", "", subject)
    if not any(pattern.fullmatch(detail) for pattern in _DETAILS):
        return ""
    sections = [_compact(line).rstrip("。!?;") for line in lines] + [marker]
    plan = []
    for part in ",".join(sections).split(","):
        if not _PLAN.fullmatch(part):
            break
        plan.append(part)
    return "，".join(plan)


def public_intent(text: str) -> str:
    """A blanket or ambiguous restriction can still withdraw prior requests."""
    if not confidential(text):
        return text
    if _ALL.search(_compact(text)):
        return ""
    kept: list[str] = []
    secret_patterns: list[re.Pattern[str]] = []
    hide_next = False
    plan = ""
    sentences = (part.strip() for part in re.split(r"(?<=[。！？!?；;\n])", text))

    def _record_secrets(blob: str) -> None:
        for pat in _DETAILS:
            if pat not in secret_patterns and pat.search(blob):
                secret_patterns.append(pat)

    for index, line in enumerate(filter(None, sentences)):
        marker = _compact(line).rstrip("。!?;")
        if confidential(line):
            # Only preserve earlier standalone requests when the user has
            # identified a separate private fact in this very sentence.
            if hide_next:
                _record_secrets(line)
                kept.clear()
                plan = ""
            else:
                mixed = _split_mixed_comma_sentence(line)
                if mixed is not None:
                    pub_parts, sec_parts = mixed
                    _record_secrets("".join(sec_parts))
                    kept = [
                        s for s in kept
                        if not re.search(r"秘密|私下|不公开|原因", s)
                        and not any(p.search(s) for p in secret_patterns)
                    ]
                    clean_pub = [
                        p.rstrip("。!?;")
                        for p in pub_parts
                        if not re.search(r"秘密|私下|不公开|原因", p)
                        and not _CAUSE_HEAD.match(_compact(p))
                        and not any(pat.search(p) for pat in secret_patterns)
                    ]
                    if clean_pub:
                        kept.append("，".join(clean_pub) + "。")
                elif _local_secret(marker):
                    _record_secrets(line)
                    plan = _plan_before_secret([], marker)
                    kept = [
                        s for s in kept
                        if not re.search(r"秘密|私下|不公开|原因", s)
                        and not any(p.search(s) for p in secret_patterns)
                    ]
                else:
                    _record_secrets("".join(kept) + line)
                    plan = _plan_before_secret(kept, marker)
                    kept.clear()
            forward = _FORWARD.match(marker) or (not index and re.fullmatch(
                r"(?:这件事|这段话?)?(?:请|帮我)?(?:保密|别告诉|不要告诉)(?:" + _PEER + r")?", marker
            ))
            hide_next = bool(forward and not re.search(r"[:,].+", marker))
        elif hide_next:
            _record_secrets(line)
            hide_next = False
        else:
            kept.append(line)
    return (plan + "。" if plan else "") + _requests(kept, secret_patterns=tuple(secret_patterns))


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


def withheld_clauses(source: str, allowed: str) -> list[str]:
    """Return sub-clauses from `source` that are NOT present in `allowed`."""
    if not source or not source.strip():
        return []
    allowed_norm = re.sub(r"[^\w]", "", _compact(allowed)).casefold()
    out: list[str] = []
    for part in re.split(r"[。！？!?；;，、\n]+|(?<!\d),(?!\d)", source):
        clause = part.strip()
        if not clause:
            continue
        norm = re.sub(r"[^\w]", "", _compact(clause)).casefold()
        if not norm:
            continue
        if allowed_norm and norm in allowed_norm:
            continue
        out.append(clause)
    return out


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
