"""Relevance for authorized ledger candidates. Age influences order only."""

import re


# A topic match alone cannot answer an explicit request for a measurement.
# Keep this narrow. Mixed questions need evidence from more than one row.
_NUMBER = r"[\d零〇一二两三四五六七八九十百千万亿半]"
_MEASUREMENTS = [
    (re.compile(question, re.I), re.compile(evidence, re.I))
    for question, evidence in (
        (r"(?:几|多少)岁", rf"{_NUMBER}\s*(?:周?岁|个月|年生|年出生)|出生于"),
        (r"几点(?!建议|意见|想法|要求|经验|原因|注意|钟?的问题)", rf"{_NUMBER}\s*[点时]|\d[:：]\d|正午|午夜"),
        (r"多少钱|(?:费用|价格|学费|票价)(?:是|要)?多少",
         rf"{_NUMBER}\s*(?:元|块钱|块(?=$|[，。！？ ])|圆|美元|人民币|日元|欧元|港币|成|%)"
         r"|[￥¥$€]|免费|免单|不花钱|平摊|均摊|各半|AA制"),
        (r"(?:几|多少)次", rf"{_NUMBER}\s*(?:次|回|趟)|隔[天周月]|每天都"),
        (r"多大容量|容量(?:有|是)?多大|多少[GMT]B", rf"{_NUMBER}\s*(?:[KMGT]B?|兆|毫升|升|L|mL|毫安时|mAh)"),
        (r"(?:几|多少)度", rf"{_NUMBER}\s*(?:[°℃℉]|度|摄氏度|华氏度)"),
    )
]


def required_measurement(query: str) -> re.Pattern[str] | None:
    matches = [evidence for question, evidence in _MEASUREMENTS if question.search(query)]
    return matches[0] if len(matches) == 1 else None


# A bare attribute needs a subject from the conversation, not a nearest
# neighbour chosen from the user's entire history. Qualifiers are preserved.
_UNBOUND = frozenset("这个 那个 这件事 那件事 这个事 那个事 事情 时间 地点 地址 哪里 哪儿 位置 什么时候".split())
_QUERY_PUNCTUATION = " \t\r\n，,。！？!?；;"


def recall_topic(query: str) -> str:
    """Remove conversational framing only when a substantive query remains."""
    raw = query.strip(_QUERY_PUNCTUATION)
    topic = re.sub(
        r"^(?:你还记得|你记不记得|帮我回忆一下|我之前提过的|"
        r"我(?:以前|之前)?(?:说|提|聊)过(?:几|多少)次(?:想要?)?)", "", raw,
    )
    topic = re.sub(r"(?:来着|吗|呢)$", "", topic).strip(_QUERY_PUNCTUATION)
    return topic if sum(ch.isalnum() for ch in topic) >= 2 else raw


def needs_subject(topic: str) -> bool:
    return topic in _UNBOUND or re.sub(r"^[这那][个次件]", "", topic) in _UNBOUND


def lexical_topic(topic: str) -> str:
    """An isolated attribute should not be the sole source of word overlap."""
    parts = [word for word in topic.split() if not needs_subject(word)]
    return " ".join(parts) if parts else topic


_GENERIC_LABELS = frozenset("记录 随记 备忘 待办 记忆 内容 信息 详情 最近 之前 我们 自己".split())


def _is_measurement(term: str) -> bool:
    return any(q.fullmatch(term) or q.fullmatch(term + "多少") for q, _ in _MEASUREMENTS)


def recall_aliases(query: str) -> tuple[str, tuple[str, ...]]:
    """Only explicit alternatives can stand alone. Spaces still mean coverage."""
    primary, sep, rest = query.partition("|")
    if not sep:
        return query, ()
    primary = primary.strip()
    phrases = [primary.lower(), *(part.strip().lower() for part in rest.split("|", 4))]

    def usable(phrase: str) -> bool:
        return (
            2 <= len(phrase) <= 32 and phrase.isprintable() and sum(ch.isalnum() for ch in phrase) >= 2
            and not needs_subject(phrase) and phrase not in _GENERIC_LABELS and not _is_measurement(phrase)
        )

    # A bare attribute cannot expand a search. A stray label in a mixed
    # query should not erase independently useful alternatives either.
    if len(phrases) > 5 or not usable(phrases[0]):
        return primary, ()
    return primary, tuple(dict.fromkeys(p for p in phrases if usable(p)))[1:]


def semantic_query(topic: str) -> bool:
    """Also embed short Han topics, but not short codes, noise or bare referents."""
    compact = "".join(topic.split())
    return not needs_subject(topic) and (
        (len(compact) >= 4 and sum(ch.isalnum() for ch in compact) >= 2)
        or bool(re.fullmatch(r"[\u3400-\u9fff]{2,3}", compact))
    )


def agreement_bonus(lexical: dict[str, float], semantic: dict[str, float]) -> dict[str, float]:
    """A bounded reciprocal-rank tie breaker. Never admit a row by fusion alone."""
    def ranks(scores: dict[str, float]) -> dict[float, int]:
        return {value: i for i, value in enumerate(sorted(set(scores.values()), reverse=True), 1)}

    both = lexical.keys() & semantic.keys()
    if not both:
        return {}
    words, meanings = ranks(lexical), ranks(semantic)
    # Even agreement at rank one cannot overturn a 0.05 relevance gap.
    return {k: 0.04 * (1 / (1 + words[lexical[k]]) + 1 / (1 + meanings[semantic[k]])) for k in both}


def semantic_threshold(embedding_model: str) -> float:
    """Raw cosine thresholds are specific to the embedding model."""
    return 0.65 if embedding_model.strip().lower() == "text-embedding-v3" else 0.48


_CONTACT = re.compile(r"联系|联络|沟通|交流")
_CHANNEL = re.compile(r"文字|打字|短信|消息|电话|微信|语音|邮件|视频|当面|面谈|见面|发信息")


def _contact_preference(query: str, content: str) -> bool:
    """Recover a named channel, never infer a preference from contact details."""
    return bool(
        _CONTACT.search(query)
        and re.search(r"偏好|喜[欢好]|倾向|方式|怎么|如何", query)
        and not re.search(r"号码|账号|地址|几点|时间|频率|多久|何时", query)
        and _CONTACT.search(content)
        and re.search(r"喜欢|偏好|倾向|优先|最好|习惯|希望", content)
        and _CHANNEL.search(content)
    )


def _query_terms(topic: str) -> set[str]:
    parts = topic.split()
    if not 2 <= len(parts) <= 5:
        return set()
    return {word for word in parts if re.fullmatch(r"[\u3400-\u9fff]{2,}", word) and not needs_subject(word)}


def measurement_subjects(topic: str) -> set[str]:
    """Separate a standalone measurement word from the model's named topic."""
    terms = _query_terms(topic)
    if len(terms) < 2:
        return set()
    attributes = {term for term in terms if _is_measurement(term)}
    return terms - attributes if attributes else set()


def lexical_relevance(query: str, content: str, overlap: float, *, has_vector: bool) -> float:
    """Require stronger word overlap when a vector was available for this row."""
    if not 0.0 <= overlap <= 1.0:
        return 0.0
    score = 0.15 + 0.65 * overlap
    # For several distinct Han terms, balance overlap with query coverage.
    # A very short caption repeating just one term can win on cosine alone.
    terms = _query_terms(query)
    if terms:
        matched = sum(term in content for term in terms)
        if matched == 1 and len(terms) > 2:
            # Do not promote a lone keyword in a broad query. Independent
            # semantic evidence is evaluated separately.
            return 0.0
        if matched and len(terms) > 1:
            return max(0.30, 0.15 + 0.65 * (overlap + matched / len(terms)) / 2)
        if matched:
            return max(0.30, score)
    if overlap >= (0.55 if has_vector else 0.28):
        return score
    if not has_vector and _contact_preference(query, content):
        return max(0.30, score)
    # A two-character name in a long note can have very little token overlap.
    # Do not give the same exception to punctuation or one-character fragments.
    phrase = query.strip().casefold()
    if len(phrase) >= 2 and phrase in content.casefold() and sum(ch.isalnum() for ch in phrase) >= 2:
        return max(0.30, score)
    return 0.0


def ownership_bonus(query: str, content: str) -> float:
    """Break close personal ties on a bare subject, without removing other people."""
    if re.fullmatch(r"[\u3400-\u9fff]{2,3}", query) and content.startswith(("我的" + query, "我" + query)):
        return 0.02
    return 0.0


def rank_score(relevance: float, decay: float) -> float:
    """Use recency to break close matches without disqualifying older records."""
    return relevance * (0.97 + 0.03 * decay)
