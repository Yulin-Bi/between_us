"""Standalone next-page request detector for server-side search continuation."""

import re


def wants_next_page(message: str) -> bool:
    """Accept only a standalone request to continue an authorized search."""
    text = re.sub(r"[\s，。？、！,.!?]+", "", message)
    return bool(re.fullmatch(
        r"(?:请|麻烦|帮我|能不能|可以|再|继续|接着|接下来|看看?|查查?|翻到|翻|显示|给我|列出){0,6}"
        r"(?:下(?:一|1)?页|继续翻页|往前查查?|(?:查|看)更早的记录)"
        r"(?:还有吗|还有没有|吗|呢|吧|谢谢){0,2}", text,
    ))
