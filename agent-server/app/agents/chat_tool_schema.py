"""Parameters shared by the private assistant's model-facing tools."""


def parameters(properties, *required):
    schema = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema["required"] = list(required)
    return schema


def string(description, **constraints):
    return {"type": "string", "description": description, **constraints}


def integer(description, minimum=1, **constraints):
    return {"type": "integer", "description": description, "minimum": minimum, **constraints}


def record_parameters(limit, maximum, q, **extra):
    return parameters({
        "q": string(q, maxLength=200),
        "start_date": string("起始日 YYYY-MM-DD"),
        "end_date": string("结束日 YYYY-MM-DD"),
        "mode": string("列表、条数或匹配记录的去重天数", enum=["list", "count", "days"], default="list"),
        "page": integer("列表页码", maximum=10000, default=1),
        "limit": integer("每页条数", maximum=maximum, default=limit),
        **extra,
    })


QUOTE = {
    "quote": string("本轮用户原话中的连续摘录", maxLength=300),
    "whole": {"type": "boolean", "description": "整段原话最多 300 字，传 true 时省略 quote", "default": False},
}
MEMORY_REF = integer("本轮回忆返回的可操作 ref")
