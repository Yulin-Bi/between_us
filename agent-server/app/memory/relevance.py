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


def lexical_relevance(query: str, content: str, overlap: float, *, has_vector: bool) -> float:
    """Require stronger word overlap when a vector was available for this row."""
    if not 0.0 <= overlap <= 1.0:
        return 0.0
    score = 0.15 + 0.65 * overlap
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


def rank_score(relevance: float, decay: float) -> float:
    """Use recency to break close matches without disqualifying older records."""
    return relevance * (0.97 + 0.03 * decay)
