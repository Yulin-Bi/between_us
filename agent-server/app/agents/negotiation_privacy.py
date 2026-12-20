"""Keep explicit off-the-record passages out of both editable and shared text."""
import re
import unicodedata

_PRIVATE = re.compile(
    r"保密|只(?:跟|和|对)你说|只有你(?:能看|知道)|不要外传|不想被知道"
    r"|(?:不要|不许|不能|不想|别|请勿|不用|不可以|不希望|不愿意?)(?:再|跟|向|对|直接|在建议里|在方案里|在草稿里|和)*"
    r"(?:(?:他|她|TA|对方|别人|伴侣)(?:说起?|提起?|知道|看到|看见)|(?:说给|告诉)(?:他|她|TA|对方|别人|伴侣)"
    r"|让(?:他|她|TA|对方|别人|伴侣)(?:看见|看到|知道|得知)|透露|泄露|提起|提及|公开(?:原因|这件事|我的)|写进(?:建议|方案|草稿))",
    re.IGNORECASE,
)
_DISCUSS = re.compile(r"^(?:我)?(?:只是|只|还是|更|其实|但我|只要)?(?:想|希望|需要|在意|要求|能不能)|^(?:请|只谈|这次|周[一二三四五六日末])")


def public_intent(text: str) -> str:
    """Do not guess boundaries within a private sentence or expose earlier setup.

    Only keep a clearly separated new request following the last secrecy instruction.
    An empty result means we need clarification, not consent to the other side.
    """
    sentences = re.split(r"(?<=[。！？!?；;\n])", text)
    last = -1
    for i, line in enumerate(sentences):
        if _PRIVATE.search(re.sub(r"\s+", "", unicodedata.normalize("NFKC", line))):
            last = i
    if last == -1:
        return text
    for line in sentences[last + 1:]:
        if _DISCUSS.search(line.strip()):
            return line.strip()
    return ""
