"""Standard JSON Schema helpers shared by the private assistant's model-facing tools."""

DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"
MOOD_VALUES = (
    "平静", "肯定", "期待", "自豪", "耍帅", "想念", "嘲笑", "假笑",
    "做错事", "纠结", "疲倦", "CPU烧了", "哭泣", "生气", "愤怒",
)
MOOD_ENUM = [*MOOD_VALUES, "distress"]


def parameters(properties, *required):
    schema = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema["required"] = list(required)
    return schema


def string(description, **constraints):
    return {"type": "string", "description": description, **constraints}


def integer(description, minimum=1, **constraints):
    return {"type": "integer", "description": description, "minimum": minimum, **constraints}


def boolean(description, **constraints):
    return {"type": "boolean", "description": description, **constraints}


def string_array(description, *, max_items=5, min_length=2, max_length=32):
    return {
        "type": "array",
        "items": {"type": "string", "minLength": min_length, "maxLength": max_length},
        "maxItems": max_items,
        "description": description,
    }


def record_parameters(limit, maximum, q, **extra):
    return parameters({
        "q": string(q, maxLength=200),
        "start_date": string("起始日 YYYY-MM-DD，不指定则不限", pattern=DATE_PATTERN),
        "end_date": string("结束日 YYYY-MM-DD，不指定则不限", pattern=DATE_PATTERN),
        "mode": string("列表、条数或匹配记录的去重天数", enum=["list", "count", "days"], default="list"),
        "page": integer("列表页码", maximum=10000, default=1),
        "limit": integer("每页条数", maximum=maximum, default=limit),
        **extra,
    })


MEMORY_CONTENT = {
    "content": string(
        "完整、独立、带主语的个人长期记忆陈述（结合当前对话上下文提炼，如“我平时喝咖啡习惯点热美式不加糖”，换个会话也能直接看懂；不存凭据或残缺短语）",
        minLength=2,
        maxLength=200,
    ),
}
MEMORY_HORIZON = string(
    "记忆时效层级：'long_term'（默认）用于稳定偏好、长期习惯或持久事实；"
    "'recent' 用于近期阶段性安排或短期状态（如“这周在准备答辩”“最近在忌口养胃”，自动设 21 天有效期，避免挤占长期画像）。"
    "严禁保存任何密码、密钥、Token、银行卡号或身份证号等凭据。",
    enum=["long_term", "recent"],
    default="long_term",
)
MEMORY_REF = integer("本轮回忆返回的可操作 ref")
MEMORY_REFS = {
    "type": "array",
    "items": {"type": "integer", "minimum": 1},
    "minItems": 1,
    "maxItems": 6,
    "description": "多条同主题或复述个人记忆的可操作 ref 列表（最多 6 条），用于一次性彻底停用",
}

DRAFT_NEW_MEMO_PARAMS = parameters({
    "content": string("随记内容（1–500 字）", minLength=1, maxLength=500),
}, "content")

DRAFT_COMPLETE_TODO_PARAMS = parameters({
    "todo_ref": integer("本轮 read_my_memos 返回的待办 todo_ref（支持未完成或已完成待办）"),
    "done": boolean("true 表示标记为已完成，false 表示重新打开为未完成", default=True),
}, "todo_ref")
