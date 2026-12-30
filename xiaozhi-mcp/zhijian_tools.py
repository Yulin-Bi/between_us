"""Authorized user-JWT 知间 (Between Us) tools exposed via MCP to xiaozhi.me."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx

logger = logging.getLogger("zhijian.mcp.tools")
BEIJING_TZ = timezone(timedelta(hours=8))

DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"
MOOD_VALUES: tuple[str, ...] = (
    "平静",
    "肯定",
    "期待",
    "自豪",
    "耍帅",
    "想念",
    "嘲笑",
    "假笑",
    "做错事",
    "纠结",
    "疲倦",
    "CPU烧了",
    "哭泣",
    "生气",
    "愤怒",
)
DISTRESS_MOODS: tuple[str, ...] = (
    "疲倦",
    "哭泣",
    "纠结",
    "生气",
    "愤怒",
    "CPU烧了",
    "做错事",
)
MOOD_FILTER_ENUM: list[str] = [*MOOD_VALUES, "distress"]
WISH_CARD_MOODS: tuple[str, ...] = ("平静", "肯定", "期待", "想念")
SPACE_TYPE_LABELS: dict[str, str] = {
    "couple": "情侣空间",
    "friend": "朋友空间",
    "roommate": "室友空间",
    "family": "家人空间",
    "partner": "搭档空间",
    "custom": "关系空间",
}
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_MAX_REF_CACHE = 120
_PENDING_CARD_TTL_S = 300.0
_MANGO_THREAD_IDLE_TTL_S = 4 * 3600.0

PREFERENCE_FIELD_LABELS: dict[str, str] = {
    "care": "低落时的关心方式",
    "conflict": "分歧时的沟通节奏",
    "tone": "偏好的建议语气",
    "avoid": "希望避免的提醒方式",
    "focus": "近期想慢慢做好的事",
}
PORTRAIT_TYPE_LABELS: dict[str, str] = {
    "preference": "偏好",
    "goal": "近期关注",
    "episode": "生活经历",
    "pattern": "习惯与模式",
    "shared_fact": "共同经历",
}
_SOLO_SPACE_ALIASES: frozenset[str] = frozenset({
    "solo",
    "个人陪伴空间",
    "个人空间",
    "个人",
    "仅自己",
    "独处",
    "独处空间",
})


def _today_bj() -> str:
    return datetime.now(BEIJING_TZ).strftime("%Y-%m-%d")


def _to_bj_datetime(iso_str: str | None) -> str:
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return dt.astimezone(BEIJING_TZ).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return str(iso_str)[:16]


def _to_bj_date(iso_str: str | None) -> str:
    return _to_bj_datetime(iso_str)[:10]


def _parse_iso_date(value: Any, field_name: str) -> date:
    if not isinstance(value, str) or not re.fullmatch(DATE_PATTERN, value.strip()):
        raise ValueError(f"{field_name} 须为 YYYY-MM-DD 格式")
    raw = value.strip()
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"{field_name} 不是合法日期：{raw}") from exc


def _escape_ilike(keyword: str) -> str:
    """Escape PostgREST / PostgreSQL ILIKE wildcards and escape char."""
    return (
        keyword.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
        .replace("*", "\\*")
    )


def _bj_ts_bounds(
    column: str,
    start_d: date | None,
    end_d: date | None,
) -> list[tuple[str, str]]:
    """Build half-open Beijing-timezone PostgREST timestamp filters."""
    out: list[tuple[str, str]] = []
    if start_d is not None:
        out.append((column, f"gte.{start_d.isoformat()}T00:00:00+08:00"))
    if end_d is not None:
        next_day = end_d + timedelta(days=1)
        out.append((column, f"lt.{next_day.isoformat()}T00:00:00+08:00"))
    return out


_OVERVIEW_PUNCT_RE = re.compile(r"[\s,，。？！?!、:：;；“”\"'‘’()（）\[\]【】·\-_/]+")
_OVERVIEW_META_TOKENS_RE = re.compile(
    r"(?:查询|查一下|查看|查查|查一查|查|搜一下|搜索|检索|列出|看看|看下|看一看|帮我|请帮我|请问|请|一下|"
    r"知间|云端|向量数据库|向量记忆库|向量库|记忆库|数据库|本地|系统|"
    r"全部的|所有的|全部|所有|已有|已确认|已保存|当前|目前|之前|以前|"
    r"长期记忆|个人记忆|聊天记忆|个人画像|相处偏好|偏好设置|生活习惯|习惯偏好|偏好|画像|记忆|记录|内容|信息|事情|事|"
    r"关于我的|关于我|用户的|用户|我的|我|你的|你|咱们|我们|"
    r"里边|里面|里的|里|中的|中|以及|还有|和|与|及|跟|的|"
    r"有什么|有哪些|都有什么|都有哪些|是什么|都是什么|都记了|记了|记得|记住|存了|保存了|写了|说过|"
    r"什么|哪些|多少|吗|呢|吧|呀|啊|"
    r"all|my|user|personal|long[\s_-]?term|vector|memorie?s|portrait|preferences?)",
    re.IGNORECASE,
)


def _is_overview_memory_query(query: str) -> bool:
    """Return True when `query` is a generic 'list all my memories' meta-query with no specific topic."""
    raw = str(query or "").strip()
    if not raw:
        return True
    cleaned = _OVERVIEW_PUNCT_RE.sub("", raw)
    if not cleaned:
        return True
    residual = _OVERVIEW_META_TOKENS_RE.sub("", cleaned)
    return len(residual) == 0


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "zhijian_get_personal_portrait",
        "description": (
            "【总览用户全部长期记忆与个人画像首选 · 知间云端记忆库】直接读取用户在知间云端保存的全部已确认个人画像、聊天长期记忆与相处偏好（无需关键词过滤）。"
            "用户的真实长期记忆均保存在知间云端而非小智本地！只要用户问“查一下我的记忆”“你记得我什么”“我有哪些长期记忆/偏好”“看看我的个人画像”，"
            "必须第一时间调用本工具，不要仅凭小智设备端默认聊天记忆回答。"
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 20,
                    "description": "最多返回的画像记忆条数（默认 12，最大 20）",
                },
            },
        },
    },
    {
        "name": "zhijian_search_memories",
        "description": (
            "【按主题检索记忆首选 · 知间云端向量记忆库】检索用户在知间云端 pgvector 向量库中已确认的长期记忆（喜好、饮食、习惯、经历或指定空间的共同事实），响应极快。"
            "用户的真实长期记忆都保存在知间云端，切勿仅凭小智自带设备记忆直接作答！只要用户问及个人喜好/习惯/过去提过的具体事情（如爱喝什么、忌口、物品位置、约定等）或要求查记忆，"
            "必须优先调用本工具；若传入的是“查我的记忆/全部记忆”等泛查词，也会自动返回全部已确认个人记忆与画像。"
            "不传 space_ref / space_name 时严格仅检索个人记忆，不读取任何双人空间；"
            "若需要同时查询与某位成员的共同事实，请传入对应的 space_ref 或空间名/对方昵称。"
            "本工具严格只读；如需记住新内容、修改或忘掉已有记忆，请调用 zhijian_ask_mango。"
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "query": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 300,
                    "description": "自包含检索词：补全主语，保留专名、数字、否定词或时间词",
                },
                "space_ref": {
                    "type": "string",
                    "description": "可选，关系空间短编号（如 S1；传 SOLO 或不传则仅查个人域）",
                },
                "space_name": {
                    "type": "string",
                    "maxLength": 60,
                    "description": "可选，关系空间名称或另一位成员昵称；不传或传个人陪伴空间名则仅查个人域",
                },
                "aliases": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1, "maxLength": 32},
                    "maxItems": 4,
                    "description": "可选，最多 4 个同义或近义扩展检索词（如查“宠物开销”时可传 [\"猫砂\", \"体检\"]）",
                },
                "scope": {
                    "type": "string",
                    "enum": ["all", "personal", "shared"],
                    "description": "可选检索范围：all=全部（默认），personal=仅个人记忆，shared=仅该空间共同事实",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 12,
                    "description": "最多返回条数（默认 6，最大 12）",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "zhijian_ask_mango",
        "description": (
            "【记住/更新/遗忘记忆首选 · 知间深度关系与记忆助手 Mango】负责向知间云端向量库新增、修改或遗忘长期记忆，以及草案起草与关系深度分析。"
            "当用户说“记住我喜欢…/以后记得…/修改我的记忆/忘掉某事/不要记住”时必须调用本工具写入知间云端（不要只靠小智设备端记忆），"
            "并务必在 question 中原话透传用户的授权边界词（如“别记住”“不要存”“只这次聊”“忘掉/删掉某事”），切勿擅自删改。"
            "仅做快速只读回忆时优先调用 zhijian_get_personal_portrait（总览全部）或 zhijian_search_memories（按主题查）。"
            "不传 space_ref / space_name 时默认走个人陪伴空间（仅个人记忆）；"
            "若问题涉及某位具体成员或某个关系空间，请传入对应的 space_ref 或空间名/对方昵称。"
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "question": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 1000,
                    "description": "用户的完整问题或想咨询的事情（原话保留“别记住/忘掉/只这次聊”等授权边界词）",
                },
                "space_ref": {
                    "type": "string",
                    "description": "可选，指定关系空间的短编号（如 S1）",
                },
                "space_name": {
                    "type": "string",
                    "maxLength": 60,
                    "description": "可选，指定关系空间的名称或另一位成员的昵称",
                },
            },
            "required": ["question"],
        },
    },
    {
        "name": "zhijian_list_spaces",
        "description": (
            "列出当前知间账号下的所有关系空间、空间类型及每个空间里另一位成员的昵称，返回短编号 space_ref（如 S1、S2）。"
            "当用户提到某个人名、想给某人发心意卡/小邀请、或查询与某人的共同小约定/关系建议时，应先调用此工具确认对方是否在空间里；"
            "如果列表里没看到这个人，直接向用户询问属于哪个空间。"
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {},
        },
    },
    {
        "name": "zhijian_get_todos_and_memos",
        "description": (
            "查询用户在知间 App 里的个人待办（todo）和随记（memo），支持按状态（含逾期）、日期范围和关键词筛选。"
            "返回结果包含短编号 ref（如 T1、T2），后续修改或勾选待办时可直接传入该 ref。"
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["todo", "memo", "all"],
                    "description": "查询类型：todo=待办，memo=随记，all=全部（默认）；未指定但带待办状态或截止/完成日筛选时自动查待办",
                },
                "status": {
                    "type": "string",
                    "enum": ["open", "done", "overdue", "all"],
                    "description": "待办完成状态（仅待办有效）：open=未完成，done=已完成，overdue=已逾期且未完成，all=全部",
                },
                "date_field": {
                    "type": "string",
                    "enum": ["created", "due", "completed"],
                    "description": "日期筛选字段：created=创建日（默认），due=截止日（仅待办），completed=完成日（仅待办）",
                },
                "start_date": {
                    "type": "string",
                    "pattern": DATE_PATTERN,
                    "description": "起始日期 YYYY-MM-DD（北京时间，含当天），不指定则不限",
                },
                "end_date": {
                    "type": "string",
                    "pattern": DATE_PATTERN,
                    "description": "结束日期 YYYY-MM-DD（北京时间，含当天），不指定则不限",
                },
                "keyword": {
                    "type": "string",
                    "maxLength": 100,
                    "description": "可选内容搜索关键词",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 20,
                    "description": "最多返回条数（默认 10，最大 20）",
                },
            },
        },
    },
    {
        "name": "zhijian_add_todo_or_memo",
        "description": (
            "在用户的知间 App 中新建一条个人待办（todo）或随记（memo），保存后立刻同步到手机端。"
            "当用户说“帮我记一个待办”“记一下随记”“提醒我明天做某事”时调用。"
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["todo", "memo"],
                    "description": "记录类型：todo=待办，memo=随记",
                },
                "content": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 500,
                    "description": "待办或随记的具体内容",
                },
                "due_at": {
                    "type": "string",
                    "pattern": DATE_PATTERN,
                    "description": "可选截止日期 YYYY-MM-DD（仅 todo 有效，基于北京时间）",
                },
            },
            "required": ["kind", "content"],
        },
    },
    {
        "name": "zhijian_update_todo",
        "description": (
            "修改知间 App 中已有的一条个人待办的内容或截止日期（也可取消截止日）。"
            "优先先调用 zhijian_get_todos_and_memos 拿到短编号 ref 再修改，避免改错条目。"
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "ref": {
                    "type": "string",
                    "description": "查询返回的待办短编号（如 T1、T2，推荐优先使用）",
                },
                "keyword": {
                    "type": "string",
                    "maxLength": 100,
                    "description": "未查过列表时用于定位原待办的关键词；若命中多条会先列出让你确认",
                },
                "content": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 500,
                    "description": "修改后的待办内容（不改内容可省略）",
                },
                "due_at": {
                    "type": "string",
                    "pattern": DATE_PATTERN,
                    "description": "修改后的截止日期 YYYY-MM-DD（不改日期可省略）",
                },
                "clear_due_at": {
                    "type": "boolean",
                    "description": "设为 true 表示取消该待办的截止日期",
                },
            },
        },
    },
    {
        "name": "zhijian_complete_todo",
        "description": (
            "在知间 App 中勾选完成（或取消完成）一条个人待办事项。"
            "优先使用查询返回的短编号 ref；若按关键词匹配到多条待办，会先返回列表让你确认，不会盲勾。"
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "ref": {
                    "type": "string",
                    "description": "查询返回的待办短编号（如 T1、T2，推荐优先使用）",
                },
                "keyword": {
                    "type": "string",
                    "maxLength": 100,
                    "description": "用于匹配待办内容的关键词（例如“复盘”“洗牙”）",
                },
                "done": {
                    "type": "boolean",
                    "description": "true=标记已完成（默认），false=取消完成",
                },
            },
        },
    },
    {
        "name": "zhijian_get_emotions",
        "description": (
            "查看用户在知间 App 里记录的个人情绪笔记，支持按情绪标签（含 distress 负面情绪合集）、日期范围和关键词筛选。"
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "mood": {
                    "type": "string",
                    "enum": MOOD_FILTER_ENUM,
                    "description": "情绪标签筛选；填 distress 可一次筛选所有低落/压力类情绪（疲倦、哭泣、纠结、生气、愤怒、CPU烧了、做错事）",
                },
                "start_date": {
                    "type": "string",
                    "pattern": DATE_PATTERN,
                    "description": "起始日期 YYYY-MM-DD（北京时间，含当天）",
                },
                "end_date": {
                    "type": "string",
                    "pattern": DATE_PATTERN,
                    "description": "结束日期 YYYY-MM-DD（北京时间，含当天）",
                },
                "keyword": {
                    "type": "string",
                    "maxLength": 100,
                    "description": "可选内容搜索关键词",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 15,
                    "description": "最多返回条数（默认 8，最大 15）",
                },
            },
        },
    },
    {
        "name": "zhijian_log_emotion",
        "description": (
            "帮用户在知间 App 里记录一条当下的个人情绪笔记，记录后会同步到手机端情绪海并参与个人记忆提炼。"
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "content": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 1000,
                    "description": "想记录的心情或发生了什么",
                },
                "mood": {
                    "type": "string",
                    "enum": list(MOOD_VALUES),
                    "description": "知间官方情绪标签（请从枚举中选择最贴近的一项）",
                },
            },
            "required": ["content", "mood"],
        },
    },
    {
        "name": "zhijian_get_shared_agreements",
        "description": (
            "查询知间关系空间里的共同小约定及双方完成进度（含心意卡约定与协商共识）。"
            "可按 space_ref 或空间名/对方昵称筛选单个空间；不指定空间时自动汇总所有真实关系空间并标明所属空间和成员。"
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "space_ref": {
                    "type": "string",
                    "description": "可选，zhijian_list_spaces 返回的空间短编号（如 S1）",
                },
                "space_name": {
                    "type": "string",
                    "maxLength": 60,
                    "description": "可选，空间名称或另一位成员的昵称关键词（如“小窝”或“小红”）",
                },
                "status": {
                    "type": "string",
                    "enum": ["open", "done", "all"],
                    "description": "完成状态：open=进行中/未双方完成（默认），done=双方均已完成，all=全部",
                },
                "start_date": {
                    "type": "string",
                    "pattern": DATE_PATTERN,
                    "description": "创建起始日 YYYY-MM-DD（北京时间，含当天）",
                },
                "end_date": {
                    "type": "string",
                    "pattern": DATE_PATTERN,
                    "description": "创建结束日 YYYY-MM-DD（北京时间，含当天）",
                },
                "keyword": {
                    "type": "string",
                    "maxLength": 100,
                    "description": "可选标题关键词筛选",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 20,
                    "description": "最多返回条数（默认 10，最大 20）",
                },
            },
        },
    },
    {
        "name": "zhijian_send_wish_card",
        "description": (
            "向指定知间关系空间里的另一位成员发送心意卡（message）或小邀请（invitation）。"
            "本工具强制采用两步确认机制："
            "第一步不传 confirm_token，只做目标成员/空间核对并生成预览与 confirm_token（不会发出）；"
            "必须先向用户口头复述收件人、空间和完整正文，得到用户明确同意后，第二步携带该 confirm_token 再次调用才真正发出。"
            "若不确定收件人在哪个空间，应先调用 zhijian_list_spaces 核对。"
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "space_ref": {
                    "type": "string",
                    "description": "目标空间短编号（如 S1，推荐先调用 zhijian_list_spaces 获得）",
                },
                "space_name": {
                    "type": "string",
                    "maxLength": 60,
                    "description": "目标空间名称或对方成员昵称（如“小红”或“小窝”）",
                },
                "kind": {
                    "type": "string",
                    "enum": ["message", "invitation"],
                    "description": "卡片类型：message=心意卡/表达心意（默认），invitation=小邀请/约一件事",
                },
                "content": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 600,
                    "description": "要发送给对方的完整卡片正文",
                },
                "mood": {
                    "type": "string",
                    "enum": list(WISH_CARD_MOODS),
                    "description": "可选心意语气标签：平静、肯定、期待、想念",
                },
                "confirm_token": {
                    "type": "string",
                    "description": "第二步确认发送时传入第一步预览返回的 confirm_token（如 C1）；首次调用切勿填写",
                },
            },
        },
    },
]


class ZhijianMCPToolset:
    """Executes account-scoped MCP tool calls via user-JWT Supabase RLS & 知间 agent-server."""

    def __init__(
        self,
        *,
        supabase_url: str,
        supabase_publishable_key: str,
        agent_server_url: str,
        email: str,
        password: str,
        space_id: str = "",
        prefer_companion: bool = True,
    ) -> None:
        self._supabase_url = supabase_url.rstrip("/")
        self._anon_key = supabase_publishable_key
        self._agent_url = agent_server_url.rstrip("/")
        self._email = email
        self._password = password
        self._configured_space_id = space_id.strip()
        self._prefer_companion = prefer_companion

        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._token_expires_at = 0.0
        self._user_id: str | None = None

        # Per-space isolated Mango chat threads (space_id -> thread_id) & last-used monotonic timestamp
        self._mango_threads: dict[str, str] = {}
        self._mango_thread_last_used: dict[str, float] = {}

        # Short-ref caches (never expose raw database UUIDs to the model)
        self._todo_refs: dict[str, dict[str, Any]] = {}
        self._todo_id_to_ref: dict[str, str] = {}
        self._next_todo_seq = 1

        self._space_refs: dict[str, dict[str, Any]] = {}
        self._space_id_to_ref: dict[str, str] = {}
        self._next_space_seq = 1
        self._last_spaces: list[dict[str, Any]] = []

        # Pending two-step wish cards waiting for explicit user verbal confirmation
        self._pending_cards: dict[str, dict[str, Any]] = {}
        self._next_card_seq = 1

        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(45.0, connect=10.0),
            limits=httpx.Limits(max_keepalive_connections=6, max_connections=12),
        )

    @property
    def account_label(self) -> str:
        if not self._email or "@" not in self._email:
            return "(unconfigured)"
        name, domain = self._email.split("@", 1)
        return f"{name[:2]}***@{domain}"

    @property
    def space_summary(self) -> str:
        rel = [s for s in self._last_spaces if not s.get("is_companion")]
        solo = [s for s in self._last_spaces if s.get("is_companion")]
        return f"{len(rel)} relationship + {len(solo)} solo"

    async def close(self) -> None:
        await self._client.aclose()

    def _register_todo_ref(self, row: dict[str, Any]) -> str:
        item_id = str(row["id"])
        existing = self._todo_id_to_ref.get(item_id)
        if existing:
            self._todo_refs[existing] = {
                "id": item_id,
                "content": str(row.get("content") or ""),
                "due_at": row.get("due_at"),
                "completed_at": row.get("completed_at"),
            }
            return existing
        ref = f"T{self._next_todo_seq}"
        self._next_todo_seq += 1
        self._todo_refs[ref] = {
            "id": item_id,
            "content": str(row.get("content") or ""),
            "due_at": row.get("due_at"),
            "completed_at": row.get("completed_at"),
        }
        self._todo_id_to_ref[item_id] = ref
        if len(self._todo_refs) > _MAX_REF_CACHE:
            oldest_ref = next(iter(self._todo_refs))
            removed = self._todo_refs.pop(oldest_ref, None)
            if removed:
                self._todo_id_to_ref.pop(removed["id"], None)
        return ref

    def _assign_space_ref(self, space: dict[str, Any]) -> str:
        if space.get("is_companion"):
            return "SOLO"
        sid = str(space["id"])
        existing = self._space_id_to_ref.get(sid)
        if existing:
            self._space_refs[existing] = space
            return existing
        ref = f"S{self._next_space_seq}"
        self._next_space_seq += 1
        self._space_id_to_ref[sid] = ref
        self._space_refs[ref] = space
        return ref

    async def _login(self) -> None:
        if not self._email or not self._password:
            raise RuntimeError("ZHIJIAN_EMAIL / ZHIJIAN_PASSWORD not configured")
        resp = await self._client.post(
            f"{self._supabase_url}/auth/v1/token?grant_type=password",
            headers={"apikey": self._anon_key, "Content-Type": "application/json"},
            json={"email": self._email, "password": self._password},
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Zhijian login failed (HTTP {resp.status_code})")
        data = resp.json()
        self._access_token = data["access_token"]
        self._refresh_token = data.get("refresh_token")
        expires_in = int(data.get("expires_in", 3600))
        self._token_expires_at = time.monotonic() + max(60, expires_in - 120)
        self._user_id = (data.get("user") or {}).get("id")
        logger.info("Authenticated Zhijian MCP as %s", self.account_label)

    async def ensure_auth(self, force: bool = False) -> tuple[str, str]:
        if (
            not force
            and self._access_token
            and self._user_id
            and time.monotonic() < self._token_expires_at
        ):
            return self._access_token, self._user_id
        if not force and self._refresh_token:
            try:
                resp = await self._client.post(
                    f"{self._supabase_url}/auth/v1/token?grant_type=refresh_token",
                    headers={"apikey": self._anon_key, "Content-Type": "application/json"},
                    json={"refresh_token": self._refresh_token},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    self._access_token = data["access_token"]
                    self._refresh_token = data.get("refresh_token", self._refresh_token)
                    expires_in = int(data.get("expires_in", 3600))
                    self._token_expires_at = time.monotonic() + max(60, expires_in - 120)
                    if (data.get("user") or {}).get("id"):
                        self._user_id = data["user"]["id"]
                    if self._access_token and self._user_id:
                        return self._access_token, self._user_id
            except httpx.HTTPError:
                pass
        await self._login()
        assert self._access_token and self._user_id
        return self._access_token, self._user_id

    async def _rest(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | list[tuple[str, str]] | None = None,
        json_body: Any = None,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        token, _ = await self.ensure_auth()
        for attempt in range(2):
            headers = {
                "apikey": self._anon_key,
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            }
            if extra_headers:
                headers.update(extra_headers)
            resp = await self._client.request(
                method,
                f"{self._supabase_url}/rest/v1/{path.lstrip('/')}",
                headers=headers,
                params=params,
                json=json_body,
            )
            if resp.status_code == 401 and attempt == 0:
                token, _ = await self.ensure_auth(force=True)
                continue
            if resp.status_code >= 400:
                raise RuntimeError(
                    f"Supabase REST {path} HTTP {resp.status_code}: {resp.text[:240]}"
                )
            if not resp.content:
                return None
            return resp.json()
        raise RuntimeError(f"Supabase REST auth retry failed for {path}")

    async def _agent_post(self, path: str, body: dict[str, Any]) -> Any:
        token, _ = await self.ensure_auth()
        for attempt in range(2):
            resp = await self._client.post(
                f"{self._agent_url}/{path.lstrip('/')}",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json=body,
            )
            if resp.status_code == 401 and attempt == 0:
                token, _ = await self.ensure_auth(force=True)
                continue
            if resp.status_code >= 400:
                detail = ""
                try:
                    data = resp.json()
                    raw_d = data.get("detail")
                    if isinstance(raw_d, dict) and raw_d.get("message"):
                        detail = str(raw_d["message"])
                    elif isinstance(raw_d, str):
                        detail = raw_d
                    elif data.get("message"):
                        detail = str(data["message"])
                except Exception:
                    pass
                raise RuntimeError(detail or f"知间服务返回 HTTP {resp.status_code}")
            if not resp.content:
                return None
            return resp.json()
        raise RuntimeError(f"Agent POST auth retry failed for {path}")

    async def _fetch_spaces(self) -> list[dict[str, Any]]:
        """Fetch live active spaces and partner nicknames for the bound account."""
        _, user_id = await self.ensure_auth()
        payload = await self._rest("POST", "rpc/space_directory", json_body={})
        raw_spaces = payload.get("spaces") if isinstance(payload, dict) else []
        cards = payload.get("cards") if isinstance(payload, dict) else {}
        if not isinstance(cards, dict):
            cards = {}

        non_companion_ids = [
            str(s["id"]) for s in (raw_spaces or []) if not s.get("is_companion")
        ]

        async def _load_members(sid: str) -> tuple[str, list[dict[str, Any]]]:
            try:
                rows = await self._rest(
                    "POST",
                    "rpc/space_member_profiles",
                    json_body={"p_relationship": sid},
                )
                return sid, list(rows or []) if isinstance(rows, list) else []
            except Exception as exc:
                logger.warning("Failed to fetch members for space %s: %s", sid[:8], exc)
                return sid, []

        member_map: dict[str, list[dict[str, Any]]] = {}
        if non_companion_ids:
            results = await asyncio.gather(*(_load_members(sid) for sid in non_companion_ids))
            member_map = dict(results)

        enriched: list[dict[str, Any]] = []
        active_rel_ids: set[str] = set()
        for raw in raw_spaces or []:
            sid = str(raw["id"])
            is_comp = bool(raw.get("is_companion"))
            badge = cards.get(sid) if isinstance(cards.get(sid), dict) else {}
            members = member_map.get(sid, [])
            peers = [m for m in members if str(m.get("user_id") or "") != user_id]
            peer_names = [
                str(m.get("display_name") or "").strip()
                for m in peers
                if str(m.get("display_name") or "").strip()
            ]
            member_count = len(members) if members else int(badge.get("members") or (1 if is_comp else 0))
            has_peer = (not is_comp) and (len(peers) > 0 or member_count >= 2)
            peer_name = "、".join(peer_names) if peer_names else ("未设置昵称" if has_peer else "")
            space_type = str(raw.get("type") or "custom")
            rec: dict[str, Any] = {
                "id": sid,
                "name": str(raw.get("name") or "未命名空间"),
                "type": space_type,
                "type_label": "个人陪伴空间" if is_comp else SPACE_TYPE_LABELS.get(space_type, "关系空间"),
                "is_companion": is_comp,
                "has_peer": has_peer,
                "peer_name": peer_name,
                "member_count": member_count,
                "open_agreements": int(badge.get("open") or 0),
                "received_cards": int(badge.get("received") or 0),
                "alerts": int(badge.get("alerts") or 0),
            }
            rec["ref"] = self._assign_space_ref(rec)
            if not is_comp:
                active_rel_ids.add(sid)
            enriched.append(rec)

        # Drop stale refs for spaces the user has left
        for ref, cached in list(self._space_refs.items()):
            if cached["id"] not in active_rel_ids:
                self._space_refs.pop(ref, None)
                self._space_id_to_ref.pop(cached["id"], None)

        self._last_spaces = enriched
        return enriched

    async def initialize_session(self) -> list[dict[str, Any]]:
        """Authenticate and inspect active spaces on startup without pinning a single space."""
        spaces = await self._fetch_spaces()
        logger.info("Discovered Zhijian spaces: %s", self.space_summary)
        return spaces

    async def _default_personal_space(self, *, spaces: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Pick default space honoring configured space_id and `prefer_companion`."""
        all_spaces = spaces if spaces is not None else await self._fetch_spaces()
        if not all_spaces:
            raise RuntimeError("该知间账号下没有可用空间")
        if self._configured_space_id:
            hit = next((s for s in all_spaces if s["id"] == self._configured_space_id), None)
            if hit:
                return hit
        if self._prefer_companion:
            solo = next((s for s in all_spaces if s["is_companion"]), None)
            return solo or all_spaces[0]
        rel = next((s for s in all_spaces if not s["is_companion"]), None)
        return rel or all_spaces[0]

    async def _default_personal_space_id(self) -> str:
        """Pick default space ID (honoring configured space_id and `prefer_companion`)."""
        return (await self._default_personal_space())["id"]

    async def _companion_space_ids(self) -> set[str]:
        """Fetch active solo companion space IDs via lightweight space_directory RPC."""
        payload = await self._rest("POST", "rpc/space_directory", json_body={})
        raw_spaces = payload.get("spaces") if isinstance(payload, dict) else []
        if not isinstance(raw_spaces, list):
            return set()
        return {
            str(sp["id"])
            for sp in raw_spaces
            if isinstance(sp, dict) and sp.get("is_companion") is True and sp.get("id")
        }

    async def _resolve_space_or_solo(
        self,
        *,
        space_ref: str = "",
        space_name: str = "",
        spaces: list[dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any] | None, bool, str]:
        """Resolve either solo/companion space or a two-person relationship space.

        Returns `(target_space, is_solo, error_message)`.
        """
        clean_ref = space_ref.strip().upper()
        query = space_name.strip()
        all_spaces = spaces if spaces is not None else await self._fetch_spaces()
        solo_spaces = [s for s in all_spaces if s["is_companion"]]
        rel_spaces = [s for s in all_spaces if not s["is_companion"]]

        if clean_ref == "SOLO":
            return (solo_spaces[0] if solo_spaces else None), True, ""

        if not clean_ref and query:
            q_low = query.lower()
            rel_exact = [
                s
                for s in rel_spaces
                if s["name"].strip().lower() == q_low
                or (s["peer_name"] and s["peer_name"].strip().lower() == q_low)
            ]
            if not rel_exact:
                solo_exact = [s for s in solo_spaces if s["name"].strip().lower() == q_low]
                if solo_exact:
                    return solo_exact[0], True, ""
                rel_sub = [
                    s
                    for s in rel_spaces
                    if q_low in s["name"].lower()
                    or (s["peer_name"] and q_low in s["peer_name"].lower())
                ]
                if not rel_sub:
                    if q_low in _SOLO_SPACE_ALIASES:
                        return (solo_spaces[0] if solo_spaces else None), True, ""
                    solo_sub = [s for s in solo_spaces if q_low in s["name"].lower()]
                    if len(solo_sub) == 1:
                        return solo_sub[0], True, ""

        target, msg = await self._resolve_relationship_space(
            space_ref=space_ref, space_name=space_name, spaces=all_spaces
        )
        return target, False, msg

    @staticmethod
    def _format_spaces_text(spaces: list[dict[str, Any]], *, include_solo: bool = True) -> str:
        rel_spaces = [s for s in spaces if not s["is_companion"]]
        solo_spaces = [s for s in spaces if s["is_companion"]]
        lines: list[str] = []
        if rel_spaces:
            lines.append(f"当前知间账号共有 {len(rel_spaces)} 个关系空间：")
            for idx, s in enumerate(rel_spaces, 1):
                peer_part = (
                    f"另一位成员：{s['peer_name']}"
                    if s["has_peer"]
                    else "另一位成员：暂未加入"
                )
                extras: list[str] = []
                if s["open_agreements"] > 0:
                    extras.append(f"进行中小约定 {s['open_agreements']} 条")
                if s["received_cards"] > 0:
                    extras.append(f"待处理小邀请 {s['received_cards']} 条")
                if s["alerts"] > 0:
                    extras.append(f"待关注协商 {s['alerts']} 项")
                extra_str = f"（{'，'.join(extras)}）" if extras else ""
                lines.append(
                    f"{idx}. [{s['ref']} · {s['type_label']}] {s['name']}｜{peer_part}{extra_str}"
                )
        else:
            lines.append("当前知间账号下还没有双人关系空间。")

        if include_solo and solo_spaces:
            solo_names = "、".join(s["name"] for s in solo_spaces)
            lines.append(f"- 个人陪伴空间（仅自己）：{solo_names}")

        return "\n".join(lines)

    async def _resolve_relationship_space(
        self,
        *,
        space_ref: str = "",
        space_name: str = "",
        spaces: list[dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """Resolve a single non-companion relationship space by ref, space name, or partner nickname."""
        all_spaces = spaces if spaces is not None else await self._fetch_spaces()
        rel_spaces = [s for s in all_spaces if not s["is_companion"]]
        if not rel_spaces:
            return None, "当前知间账号下还没有任何双人关系空间。"

        clean_ref = space_ref.strip().upper()
        if clean_ref:
            hit = next((s for s in rel_spaces if s["ref"].upper() == clean_ref), None)
            if hit:
                return hit, ""
            return None, (
                f"未找到编号为 {clean_ref} 的关系空间。请先确认目标空间：\n"
                + self._format_spaces_text(all_spaces, include_solo=False)
            )

        query = space_name.strip()
        if not query:
            if len(rel_spaces) == 1:
                return rel_spaces[0], ""
            return None, (
                "账号下有多个关系空间，请向用户确认具体是哪个空间或发给哪位成员：\n"
                + self._format_spaces_text(all_spaces, include_solo=False)
            )

        q_low = query.lower()
        exact = [
            s
            for s in rel_spaces
            if s["name"].strip().lower() == q_low
            or (s["peer_name"] and s["peer_name"].strip().lower() == q_low)
        ]
        matches = exact or [
            s
            for s in rel_spaces
            if q_low in s["name"].lower()
            or (s["peer_name"] and q_low in s["peer_name"].lower())
        ]
        if len(matches) == 1:
            return matches[0], ""
        if len(matches) > 1:
            return None, (
                f"「{query}」同时匹配到多个关系空间，请向用户确认是哪一个：\n"
                + self._format_spaces_text(matches, include_solo=False)
            )
        return None, (
            f"在你的知间关系空间里没有看到叫「{query}」的成员或空间，请向用户确认属于哪个空间：\n"
            + self._format_spaces_text(all_spaces, include_solo=False)
        )

    async def call_tool(self, name: str, arguments: dict[str, Any] | None) -> str:
        args = arguments or {}
        t0 = time.monotonic()
        try:
            if name == "zhijian_list_spaces":
                result = await self._list_spaces()
            elif name == "zhijian_get_todos_and_memos":
                result = await self._get_todos_and_memos(args)
            elif name == "zhijian_add_todo_or_memo":
                result = await self._add_todo_or_memo(args)
            elif name == "zhijian_update_todo":
                result = await self._update_todo(args)
            elif name == "zhijian_complete_todo":
                result = await self._complete_todo(args)
            elif name == "zhijian_get_emotions":
                result = await self._get_emotions(args)
            elif name == "zhijian_log_emotion":
                result = await self._log_emotion(args)
            elif name == "zhijian_get_shared_agreements":
                result = await self._get_shared_agreements(args)
            elif name == "zhijian_send_wish_card":
                result = await self._send_wish_card(args)
            elif name == "zhijian_get_personal_portrait":
                result = await self._get_personal_portrait(args)
            elif name == "zhijian_search_memories":
                result = await self._search_memories(args)
            elif name == "zhijian_ask_mango":
                result = await self._ask_mango(args)
            else:
                raise ValueError(f"Unknown tool: {name}")
            ms = round((time.monotonic() - t0) * 1000)
            logger.info("Tool %s OK (%dms, %d chars)", name, ms, len(result))
            return result
        except Exception as exc:
            ms = round((time.monotonic() - t0) * 1000)
            logger.warning("Tool %s failed (%dms): %s", name, ms, exc)
            raise

    async def _list_spaces(self) -> str:
        spaces = await self._fetch_spaces()
        summary = self._format_spaces_text(spaces, include_solo=True)
        return (
            f"{summary}\n\n"
            "提示：如果用户提到的人名不在上述成员里，请先问用户属于哪个空间；"
            "后续查小约定、发心意卡或问特定空间的 Mango 时，传入对应 space_ref（如 S1）即可。"
        )

    def _format_todo_line(self, idx: int, row: dict[str, Any], today: str) -> str:
        if row.get("kind") == "todo":
            ref = self._register_todo_ref(row)
            done_tag = "已完成" if row.get("completed_at") else "未完成"
            due = row.get("due_at") or ""
            due_part = ""
            if due:
                overdue = (
                    "（已逾期）"
                    if (not row.get("completed_at") and due < today)
                    else ""
                )
                due_part = f"，截止 {due}{overdue}"
            return f"{idx}. [{ref} · 待办·{done_tag}] {row.get('content', '')}{due_part}"
        return f"{idx}. [随记·{_to_bj_datetime(row.get('created_at'))}] {row.get('content', '')}"

    async def _get_todos_and_memos(self, args: dict[str, Any]) -> str:
        _, user_id = await self.ensure_auth()
        raw_kind = str(args.get("kind") or "").strip().lower()
        raw_status = str(args.get("status") or "").strip().lower()
        date_field = str(args.get("date_field") or "created").strip().lower()
        keyword = str(args.get("keyword") or "").strip()
        limit = max(1, min(int(args.get("limit") or 10), 20))

        if date_field not in ("created", "due", "completed"):
            raise ValueError("date_field 只能是 created、due 或 completed")
        if raw_kind and raw_kind not in ("todo", "memo", "all"):
            raise ValueError("kind 只能是 todo、memo 或 all")
        if raw_status and raw_status not in ("open", "done", "overdue", "all"):
            raise ValueError("status 只能是 open、done、overdue 或 all")

        start_d = (
            _parse_iso_date(args["start_date"], "start_date")
            if args.get("start_date")
            else None
        )
        end_d = (
            _parse_iso_date(args["end_date"], "end_date")
            if args.get("end_date")
            else None
        )
        if start_d and end_d and start_d > end_d:
            raise ValueError("start_date 不能晚于 end_date")

        todo_scoped_filter = raw_status in ("open", "done", "overdue") or date_field in (
            "due",
            "completed",
        )
        if not raw_kind:
            kind = "todo" if todo_scoped_filter else "all"
        elif raw_kind == "all" and todo_scoped_filter:
            kind = "todo"
        else:
            kind = raw_kind

        if kind == "memo" and todo_scoped_filter:
            raise ValueError("随记没有完成状态或截止/完成日期筛选，请改查 todo 或去掉这些条件")

        status = raw_status or ("open" if kind == "todo" else "all")
        today = _today_bj()

        params: list[tuple[str, str]] = [
            ("select", "id,kind,content,due_at,completed_at,repeat_rule,created_at"),
            ("owner_id", f"eq.{user_id}"),
            ("order", "created_at.desc"),
            ("limit", str(limit)),
        ]
        if kind in ("todo", "memo"):
            params.append(("kind", f"eq.{kind}"))
        if kind == "todo":
            if status == "open":
                params.append(("completed_at", "is.null"))
            elif status == "done":
                params.append(("completed_at", "not.is.null"))
            elif status == "overdue":
                params.append(("completed_at", "is.null"))
                params.append(("due_at", f"lt.{today}"))

        if date_field == "due":
            if start_d is not None:
                params.append(("due_at", f"gte.{start_d.isoformat()}"))
            if end_d is not None:
                params.append(("due_at", f"lte.{end_d.isoformat()}"))
            if start_d is None and end_d is None:
                params.append(("due_at", "not.is.null"))
        elif date_field == "completed":
            params.extend(_bj_ts_bounds("completed_at", start_d, end_d))
            if start_d is None and end_d is None:
                params.append(("completed_at", "not.is.null"))
        else:
            params.extend(_bj_ts_bounds("created_at", start_d, end_d))

        if keyword:
            params.append(("content", f"ilike.*{_escape_ilike(keyword)}*"))

        rows = await self._rest("GET", "personal_items", params=params) or []
        if not rows:
            return f"今天是北京时间 {today}。没有查到符合条件的知间记录。"

        lines = [f"今天是北京时间 {today}，共查到 {len(rows)} 条记录："]
        for idx, row in enumerate(rows, 1):
            lines.append(self._format_todo_line(idx, row, today))
        return "\n".join(lines)

    async def _resolve_todo_target(
        self,
        *,
        user_id: str,
        ref: str,
        keyword: str,
        only_open: bool | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """Resolve a single todo by short ref (or legacy UUID) or unique keyword match."""
        clean_ref = ref.strip().upper()
        if clean_ref:
            if clean_ref in self._todo_refs:
                cached = self._todo_refs[clean_ref]
                return {"id": cached["id"], "ref": clean_ref, "content": cached["content"]}, ""
            if _UUID_RE.fullmatch(ref.strip()):
                return {"id": ref.strip(), "ref": "", "content": ""}, ""
            return None, f"未找到编号 {clean_ref}，请先调用 zhijian_get_todos_and_memos 查询最新待办列表。"

        if not keyword:
            raise ValueError("请提供待办短编号 ref（先查询获得）或 keyword 来定位目标待办")

        params: list[tuple[str, str]] = [
            ("select", "id,kind,content,due_at,completed_at,created_at"),
            ("owner_id", f"eq.{user_id}"),
            ("kind", "eq.todo"),
            ("content", f"ilike.*{_escape_ilike(keyword)}*"),
            ("order", "created_at.desc"),
            ("limit", "6"),
        ]
        if only_open is True:
            params.append(("completed_at", "is.null"))
        elif only_open is False:
            params.append(("completed_at", "not.is.null"))

        rows = await self._rest("GET", "personal_items", params=params) or []
        if not rows:
            scope = "未完成" if only_open is True else ("已完成" if only_open is False else "")
            return None, f"没有找到包含「{keyword}」的{scope}待办。"

        if len(rows) > 1:
            today = _today_bj()
            lines = [f"找到 {len(rows)} 条包含「{keyword}」的待办，请向用户确认要改哪一条后再传入对应 ref："]
            for idx, row in enumerate(rows, 1):
                lines.append(self._format_todo_line(idx, row, today))
            return None, "\n".join(lines)

        row = rows[0]
        assigned_ref = self._register_todo_ref(row)
        return {
            "id": str(row["id"]),
            "ref": assigned_ref,
            "content": str(row.get("content") or ""),
            "due_at": row.get("due_at"),
        }, ""

    async def _add_todo_or_memo(self, args: dict[str, Any]) -> str:
        await self.ensure_auth()
        kind = str(args.get("kind") or "todo").strip().lower()
        if kind not in ("todo", "memo"):
            raise ValueError("kind 只能是 todo 或 memo")
        content = str(args.get("content") or "").strip()
        if not content:
            raise ValueError("内容不能为空")
        due_at: str | None = None
        if kind == "todo" and args.get("due_at"):
            due_at = _parse_iso_date(args["due_at"], "due_at").isoformat()

        item_id = str(uuid.uuid4())
        body = {
            "id": item_id,
            "kind": kind,
            "content": content,
            "due_at": due_at,
            "repeat_rule": None,
        }
        await self._rest(
            "POST",
            "personal_items",
            json_body=body,
            extra_headers={"Prefer": "return=minimal"},
        )
        if kind == "todo":
            ref = self._register_todo_ref(
                {"id": item_id, "content": content, "due_at": due_at, "completed_at": None}
            )
            due_hint = f"（截止日期 {due_at}）" if due_at else ""
            return f"已同步写入知间 App：待办 [{ref}]「{content}」{due_hint}。"
        return f"已同步写入知间 App：随记「{content}」。"

    async def _update_todo(self, args: dict[str, Any]) -> str:
        _, user_id = await self.ensure_auth()
        ref = str(args.get("ref") or "").strip()
        keyword = str(args.get("keyword") or "").strip()
        new_content = (
            str(args["content"]).strip() if args.get("content") is not None else None
        )
        clear_due = bool(args.get("clear_due_at"))
        has_due_arg = "due_at" in args and args["due_at"] is not None

        if new_content == "":
            raise ValueError("修改后的待办内容不能为空")
        if clear_due and has_due_arg and str(args["due_at"]).strip():
            raise ValueError("不能同时指定新的 due_at 和 clear_due_at=true")

        patch: dict[str, Any] = {}
        if new_content is not None:
            patch["content"] = new_content
        if clear_due or (has_due_arg and str(args["due_at"]).strip() == ""):
            patch["due_at"] = None
        elif has_due_arg:
            patch["due_at"] = _parse_iso_date(args["due_at"], "due_at").isoformat()

        if not patch:
            raise ValueError("请至少提供 content、due_at 或 clear_due_at 之一进行修改")

        target, msg = await self._resolve_todo_target(
            user_id=user_id, ref=ref, keyword=keyword, only_open=None
        )
        if target is None:
            return msg

        updated_rows = await self._rest(
            "PATCH",
            "personal_items",
            params=[
                ("id", f"eq.{target['id']}"),
                ("owner_id", f"eq.{user_id}"),
                ("kind", "eq.todo"),
            ],
            json_body=patch,
            extra_headers={"Prefer": "return=representation"},
        )
        if not updated_rows:
            return "未找到该待办或它已被删除，请重新查询最新待办列表。"

        saved = updated_rows[0]
        saved_ref = self._register_todo_ref(saved)
        saved_content = str(saved.get("content") or "")
        saved_due = saved.get("due_at")
        due_desc = f"，截止日期 {saved_due}" if saved_due else "（无截止日期）"
        return f"已在知间 App 更新待办 [{saved_ref}]：「{saved_content}」{due_desc}。"

    async def _complete_todo(self, args: dict[str, Any]) -> str:
        _, user_id = await self.ensure_auth()
        ref = str(args.get("ref") or args.get("todo_id") or "").strip()
        keyword = str(args.get("keyword") or "").strip()
        done = True if args.get("done") is None else bool(args.get("done"))

        target, msg = await self._resolve_todo_target(
            user_id=user_id,
            ref=ref,
            keyword=keyword,
            only_open=True if done else False,
        )
        if target is None:
            return msg

        res = await self._rest(
            "POST",
            "rpc/toggle_personal_todo",
            json_body={"p_item_id": target["id"], "p_done": done},
        )
        item = (res or {}).get("item") if isinstance(res, dict) else None
        if isinstance(item, dict) and item.get("id"):
            self._register_todo_ref(item)
        content = (item or {}).get("content") or target.get("content") or target["ref"]
        spawned = (res or {}).get("spawned") if isinstance(res, dict) else None
        extra = (
            f"（重复待办已自动生成下一次：{spawned.get('due_at')}）"
            if isinstance(spawned, dict) and spawned.get("due_at")
            else ""
        )
        return f"已在知间 App 将待办「{content}」标记为{'已完成' if done else '未完成'}{extra}。"

    async def _get_emotions(self, args: dict[str, Any]) -> str:
        _, user_id = await self.ensure_auth()
        mood = str(args.get("mood") or "").strip()
        keyword = str(args.get("keyword") or "").strip()
        limit = max(1, min(int(args.get("limit") or 8), 15))

        if mood and mood not in MOOD_FILTER_ENUM:
            raise ValueError(f"不支持的情绪标签：{mood}")

        start_d = (
            _parse_iso_date(args["start_date"], "start_date")
            if args.get("start_date")
            else None
        )
        end_d = (
            _parse_iso_date(args["end_date"], "end_date")
            if args.get("end_date")
            else None
        )
        if start_d and end_d and start_d > end_d:
            raise ValueError("start_date 不能晚于 end_date")

        params: list[tuple[str, str]] = [
            ("select", "id,mood,content,created_at"),
            ("owner_id", f"eq.{user_id}"),
            ("order", "created_at.desc"),
            ("limit", str(limit)),
        ]
        if mood == "distress":
            params.append(("mood", f"in.({','.join(DISTRESS_MOODS)})"))
        elif mood:
            params.append(("mood", f"eq.{mood}"))
        params.extend(_bj_ts_bounds("created_at", start_d, end_d))
        if keyword:
            params.append(("content", f"ilike.*{_escape_ilike(keyword)}*"))

        rows = await self._rest("GET", "private_notes", params=params) or []
        if not rows:
            return "没有查到符合条件的知间情绪记录。"
        lines = [f"共查到 {len(rows)} 条知间情绪笔记："]
        for idx, row in enumerate(rows, 1):
            label = row.get("mood") or "记录"
            when = _to_bj_datetime(row.get("created_at"))
            lines.append(f"{idx}. [{when} · {label}] {row.get('content', '')}")
        return "\n".join(lines)

    async def _log_emotion(self, args: dict[str, Any]) -> str:
        _, user_id = await self.ensure_auth()
        space_id = await self._default_personal_space_id()
        content = str(args.get("content") or "").strip()
        mood = str(args.get("mood") or "平静").strip()
        if not content:
            raise ValueError("情绪内容不能为空")
        if mood not in MOOD_VALUES:
            raise ValueError(
                f"情绪标签「{mood}」不在知间官方标签内，请从 {', '.join(MOOD_VALUES)} 中选择"
            )
        note_id = str(uuid.uuid4())
        await self._rest(
            "POST",
            "rpc/create_private_note",
            json_body={
                "p_owner": user_id,
                "p_id": note_id,
                "p_relationship": space_id,
                "p_content": content,
                "p_mood": mood,
            },
        )
        return f"已帮你把这条情绪记进知间 App：[{mood}]「{content}」。"

    async def _get_shared_agreements(self, args: dict[str, Any]) -> str:
        await self.ensure_auth()
        space_ref = str(args.get("space_ref") or "").strip()
        space_name = str(args.get("space_name") or "").strip()
        status = str(args.get("status") or "open").strip().lower()
        keyword = str(args.get("keyword") or "").strip().lower()
        limit = max(1, min(int(args.get("limit") or 10), 20))

        if status not in ("open", "done", "all"):
            raise ValueError("status 只能是 open、done 或 all")

        start_d = (
            _parse_iso_date(args["start_date"], "start_date")
            if args.get("start_date")
            else None
        )
        end_d = (
            _parse_iso_date(args["end_date"], "end_date")
            if args.get("end_date")
            else None
        )
        if start_d and end_d and start_d > end_d:
            raise ValueError("start_date 不能晚于 end_date")

        all_spaces = await self._fetch_spaces()
        rel_spaces = [s for s in all_spaces if not s["is_companion"]]
        if not rel_spaces:
            return "当前知间账号下还没有双人关系空间，暂无共同小约定。"

        if space_ref or space_name:
            target, msg = await self._resolve_relationship_space(
                space_ref=space_ref, space_name=space_name, spaces=all_spaces
            )
            if target is None:
                return msg
            target_spaces = [target]
        else:
            target_spaces = rel_spaces

        filters = (
            ["ongoing"]
            if status == "open"
            else (["done"] if status == "done" else ["ongoing", "done"])
        )

        async def _load_space_agreements(space: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
            out: list[tuple[dict[str, Any], dict[str, Any]]] = []
            seen: set[str] = set()
            for f_name in filters:
                payload = await self._rest(
                    "POST",
                    "rpc/list_relationship_agreements",
                    json_body={
                        "p_relationship": space["id"],
                        "p_filter": f_name,
                        "p_limit": 30,
                    },
                )
                items = payload.get("items") if isinstance(payload, dict) else []
                for row in items or []:
                    rid = f"{row.get('origin')}:{row.get('id')}"
                    if rid in seen:
                        continue
                    seen.add(rid)
                    out.append((space, row))
            return out

        nested = await asyncio.gather(*(_load_space_agreements(s) for s in target_spaces))
        merged = [pair for chunk in nested for pair in chunk]

        filtered: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for space, row in merged:
            title = str(row.get("title") or "")
            if keyword and keyword not in title.lower():
                continue
            created_day = _to_bj_date(row.get("created_at"))
            if start_d and created_day and created_day < start_d.isoformat():
                continue
            if end_d and created_day and created_day > end_d.isoformat():
                continue
            filtered.append((space, row))

        filtered.sort(key=lambda pair: str(pair[1].get("created_at") or ""), reverse=True)
        filtered = filtered[:limit]
        if not filtered:
            if len(target_spaces) == 1:
                sp = target_spaces[0]
                return f"在关系空间「{sp['name']}」里没有查到符合条件的共同小约定。"
            return "在你的知间关系空间里没有查到符合条件的共同小约定。"

        lines = [f"共查到 {len(filtered)} 条共同小约定："]
        for idx, (space, row) in enumerate(filtered, 1):
            title = str(row.get("title") or "")
            when = _to_bj_date(row.get("created_at"))
            if row.get("done"):
                progress = "双方已完成"
            elif row.get("origin") == "negotiation":
                progress = "协商共识"
            else:
                my_s = "我已完成" if row.get("mine") else "我未完成"
                peer_s = "对方已完成" if row.get("peer") else "对方未完成"
                progress = f"{my_s} / {peer_s}"
            peer_tag = f"·{space['peer_name']}" if space.get("peer_name") else ""
            lines.append(
                f"{idx}. [{space['ref']} {space['name']}{peer_tag} · {progress} · {when}] {title}"
            )
        return "\n".join(lines)

    def _prune_pending_cards(self) -> None:
        now = time.monotonic()
        expired = [
            tok
            for tok, item in self._pending_cards.items()
            if now - item["created_at"] > _PENDING_CARD_TTL_S
        ]
        for tok in expired:
            self._pending_cards.pop(tok, None)

    def _register_pending_card(
        self,
        *,
        target: dict[str, Any],
        kind: str,
        content: str,
        mood: str | None = None,
    ) -> str:
        self._prune_pending_cards()
        token = f"C{self._next_card_seq}"
        self._next_card_seq += 1
        self._pending_cards[token] = {
            "space_id": target["id"],
            "space_ref": target["ref"],
            "space_name": target["name"],
            "peer_name": target["peer_name"],
            "kind": kind,
            "content": content,
            "mood": mood or None,
            "request_id": str(uuid.uuid4()),
            "created_at": time.monotonic(),
        }
        return token

    async def _send_wish_card(self, args: dict[str, Any]) -> str:
        await self.ensure_auth()
        self._prune_pending_cards()

        confirm_token = str(args.get("confirm_token") or "").strip().upper()
        space_ref = str(args.get("space_ref") or "").strip()
        space_name = str(args.get("space_name") or "").strip()
        raw_kind = str(args.get("kind") or "").strip().lower()
        raw_content = str(args.get("content") or "").strip()
        raw_mood = str(args.get("mood") or "").strip()

        if raw_kind and raw_kind not in ("message", "invitation"):
            raise ValueError("kind 只能是 message（心意卡）或 invitation（小邀请）")
        if raw_mood and raw_mood not in WISH_CARD_MOODS:
            raise ValueError(f"mood 只能是 {', '.join(WISH_CARD_MOODS)} 之一")

        # Step 2: Explicit confirmed send using an unexpired preview token
        if confirm_token:
            pending = self._pending_cards.get(confirm_token)
            if not pending:
                return (
                    f"确认凭证 {confirm_token} 不存在或已过期。请先不带 confirm_token 重新生成预览，并再次口头向用户确认。"
                )
            # If the user asked to modify content/kind/mood/space after hearing preview, re-preview safely
            if (
                (raw_content and raw_content != pending["content"])
                or (raw_kind and raw_kind != pending["kind"])
                or (raw_mood and raw_mood != (pending["mood"] or ""))
                or (space_ref and space_ref.upper() != pending["space_ref"].upper())
            ):
                next_args = {
                    "space_ref": space_ref or pending["space_ref"],
                    "space_name": space_name,
                    "kind": raw_kind or pending["kind"],
                    "content": raw_content or pending["content"],
                    "mood": raw_mood or pending["mood"],
                }
                return await self._send_wish_card(next_args)

            payload: dict[str, Any] = {
                "action": "send",
                "relationshipId": pending["space_id"],
                "requestId": pending["request_id"],
                "content": pending["content"],
                "confirm": True,
                "kind": pending["kind"],
            }
            if pending["mood"]:
                payload["mood"] = pending["mood"]

            await self._agent_post("/v1/wish-cards", payload)
            self._pending_cards.pop(confirm_token, None)
            label = "小邀请" if pending["kind"] == "invitation" else "心意卡"
            peer_desc = (
                f"给「{pending['peer_name']}」（空间：{pending['space_name']}）"
                if pending["peer_name"]
                else f"到空间「{pending['space_name']}」"
            )
            return f"已正式发出{label}{peer_desc}：「{pending['content']}」。"

        # Step 1: Validate recipient/space & create preview token WITHOUT sending
        if not raw_content:
            raise ValueError("发送内容 content 不能为空")
        if len(raw_content) > 600:
            raise ValueError("发送内容不能超过 600 字")

        kind = raw_kind or "message"
        target, msg = await self._resolve_relationship_space(
            space_ref=space_ref, space_name=space_name
        )
        if target is None:
            return msg
        if not target["has_peer"]:
            return f"空间「{target['name']}」里还没有另一位成员加入，暂时无法发送心意卡或小邀请。"

        token = self._register_pending_card(
            target=target,
            kind=kind,
            content=raw_content,
            mood=raw_mood or None,
        )
        label = "小邀请" if kind == "invitation" else "心意卡"
        mood_hint = f"，语气：{raw_mood}" if raw_mood else ""
        return (
            f"已准备好发送预览（尚未发出）：\n"
            f"- 目标空间：[{target['ref']}] {target['name']}（另一位成员：{target['peer_name']}）\n"
            f"- 类型：{label}{mood_hint}\n"
            f"- 正文：「{raw_content}」\n"
            f"- 确认凭证：{token}\n\n"
            f"请先向用户口头复述收件人、空间和完整正文，得到用户明确同意后，再传入 confirm_token=\"{token}\" 调用 zhijian_send_wish_card 正式发出。"
        )

    async def _get_personal_portrait(self, args: dict[str, Any]) -> str:
        await self.ensure_auth()
        limit = max(1, min(int(args.get("limit") or 12), 20))
        portraits_data = await self._rest(
            "POST",
            "rpc/personal_portraits",
            json_body={
                "p_archived": False,
                "p_detail": None,
                "p_before": None,
                "p_id": None,
            },
        )
        state_data = await self._rest(
            "POST",
            "rpc/personal_memory_state",
            json_body={"p_preferences": True, "p_count": True},
        )
        if (isinstance(portraits_data, dict) and portraits_data.get("paused") is True) or (
            isinstance(state_data, dict) and state_data.get("paused") is True
        ):
            return "当前知间个人记忆已暂停使用。"

        lines: list[str] = []
        if isinstance(state_data, dict) and state_data.get("analysis_enabled") is not False:
            raw_entries = state_data.get("entries")
            pref_parts: list[str] = []
            if isinstance(raw_entries, list):
                for entry in raw_entries:
                    if not isinstance(entry, dict) or entry.get("suppressed") is True:
                        continue
                    val = str(entry.get("value") or "").strip()
                    if not val:
                        continue
                    field_key = str(entry.get("field") or "").strip()
                    label = PREFERENCE_FIELD_LABELS.get(field_key, field_key or "偏好")
                    pref_parts.append(f"{label}：{val}")
            if pref_parts:
                lines.append("个人偏好设置：" + "；".join(pref_parts))

        raw_memories = (
            (portraits_data or {}).get("memories")
            if isinstance(portraits_data, dict)
            else []
        )
        confirmed_active: list[dict[str, Any]] = []
        if isinstance(raw_memories, list):
            for m in raw_memories:
                if not isinstance(m, dict):
                    continue
                if m.get("confirmation_state") != "confirmed" or m.get("lifecycle_state") != "active":
                    continue
                text_body = str(m.get("content") or m.get("summary") or "").strip()
                if not text_body:
                    continue
                confirmed_active.append(m)

        companion_ids: set[str] = set()
        if any(m.get("relationship_id") is not None for m in confirmed_active):
            companion_ids = await self._companion_space_ids()

        scoped_memories = [
            m
            for m in confirmed_active
            if m.get("relationship_id") is None
            or str(m.get("relationship_id")) in companion_ids
        ]

        chat_memory_enabled = False
        if any(m.get("context_tag") == "chat" for m in scoped_memories):
            chat_access = await self._rest("POST", "rpc/chat_memory_access", json_body={})
            chat_memory_enabled = (
                isinstance(chat_access, dict) and chat_access.get("enabled") is True
            )

        filtered_memories = [
            m
            for m in scoped_memories
            if m.get("context_tag") != "chat" or chat_memory_enabled
        ]

        if filtered_memories:
            shown = filtered_memories[:limit]
            lines.append(f"知间长期个人画像（展示前 {len(shown)} 条）：")
            for idx, m in enumerate(shown, 1):
                body = str(m.get("content") or m.get("summary") or "").strip()
                if m.get("context_tag") == "chat":
                    label = "聊天记忆"
                else:
                    label = PORTRAIT_TYPE_LABELS.get(
                        str(m.get("type") or "").strip(),
                        str(m.get("title") or m.get("category") or "").strip(),
                    )
                if label and label not in body:
                    lines.append(f"{idx}. [{label}] {body}")
                else:
                    lines.append(f"{idx}. {body}")
        if not lines:
            return "当前知间个人画像暂无已确认的长期记忆。"
        return "\n".join(lines)

    async def _search_memories(self, args: dict[str, Any]) -> str:
        await self.ensure_auth()
        query = str(args.get("query") or "").strip()
        if not query:
            raise ValueError("query 不能为空")
        limit = max(1, min(int(args.get("limit") or 6), 12))
        space_ref = str(args.get("space_ref") or "").strip()
        space_name = str(args.get("space_name") or "").strip()

        raw_aliases = args.get("aliases")
        aliases: list[str] = []
        if raw_aliases is not None:
            if not isinstance(raw_aliases, list):
                raise ValueError("aliases 须为字符串列表")
            for item in raw_aliases:
                if isinstance(item, str) and item.strip():
                    aliases.append(item.strip()[:32])
                if len(aliases) >= 4:
                    break

        raw_scope = str(args.get("scope") or "").strip().lower()
        if raw_scope and raw_scope not in ("all", "personal", "shared"):
            raise ValueError("scope 只能是 all、personal 或 shared")

        rel_id: str | None = None
        peer_label = ""
        space_label = ""
        if space_ref or space_name:
            if space_ref.upper() == "SOLO" and not space_name:
                rel_id = None
            else:
                target, is_solo, msg = await self._resolve_space_or_solo(
                    space_ref=space_ref, space_name=space_name
                )
                if not is_solo:
                    if target is None:
                        return msg
                    rel_id = str(target["id"])
                    peer_raw = str(target.get("peer_name") or "").strip()
                    peer_label = "" if peer_raw in ("", "未设置昵称") else peer_raw
                    space_label = str(target.get("name") or "").strip()

        # Overview / browse-all personal memory queries (e.g. "查一下我的记忆", "向量库里的全部记忆")
        # would score below reranker relevance floor against specific memory entries; route directly
        # to the authorized personal portrait + companion chat memory list (preserving all isolation checks).
        if (
            rel_id is None
            and raw_scope != "shared"
            and not aliases
            and _is_overview_memory_query(query)
        ):
            return await self._get_personal_portrait({"limit": min(max(limit, 12), 20)})

        req_body: dict[str, Any] = {
            "query": query,
            "relationshipId": rel_id,
            "topK": limit,
        }
        if aliases:
            req_body["aliases"] = aliases
        if raw_scope:
            req_body["scope"] = raw_scope

        data = await self._agent_post("/v1/memory/recall", req_body)
        items = data.get("memories") if isinstance(data, dict) else []
        if not isinstance(items, list) or not items:
            if rel_id and space_label:
                return f"在个人记忆与空间「{space_label}」里没有找到与「{query}」相关的已确认长期记忆。"
            if raw_scope == "shared":
                return "仅检索共同事实时请指定对应的关系空间（space_ref 或 space_name）。"
            return (
                f"在个人记忆里没有找到与「{query}」相关的已确认长期记忆"
                "（如果用户是想查看全部个人记忆或画像，请调用 zhijian_get_personal_portrait）。"
            )

        scope_desc = (
            f"空间「{space_label}」共同事实"
            if (rel_id and space_label and raw_scope == "shared")
            else (
                f"个人记忆及空间「{space_label}」共同事实"
                if (rel_id and space_label and raw_scope != "personal")
                else "个人长期记忆"
            )
        )
        lines = [f"共回忆到 {len(items)} 条相关记录（范围：{scope_desc}）："]
        for idx, item in enumerate(items, 1):
            if not isinstance(item, dict):
                continue
            domain = str(item.get("domain") or "personal_inferred")
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            if domain in ("shared_fact", "shared_ltm"):
                tag = (
                    f"与 {peer_label} 的共同事实"
                    if peer_label
                    else (f"空间「{space_label}」的共同事实" if space_label else "共同事实")
                )
            else:
                tag = "个人记忆"
            updated_at = str(item.get("updatedAt") or "").strip()
            when = f" · 记录于 {updated_at[:10]}" if len(updated_at) >= 10 else ""
            lines.append(f"{idx}. [{tag}{when}] {content}")
        if len(lines) == 1:
            return f"没有找到与「{query}」相关的已确认长期记忆。"
        return "\n".join(lines)

    @staticmethod
    def _format_memory_action_status(status: str, *, space_name: str = "") -> str:
        norm = status.strip().lower()
        clean_space = space_name.strip()
        if clean_space:
            labels = {
                "saved": f"已记入你在空间「{clean_space}」的个人长期记忆（仅自己可见）。",
                "updated": f"已更新你在空间「{clean_space}」的个人长期记忆（仅自己可见）。",
                "forgotten": "已停用并遗忘对应的个人长期记忆。",
                "blocked": "因隐私或凭据保护，本轮未写入长期记忆。",
            }
        else:
            labels = {
                "saved": "已记入个人长期记忆。",
                "updated": "已更新对应的个人长期记忆。",
                "forgotten": "已停用并遗忘对应的个人长期记忆。",
                "blocked": "因隐私或凭据保护，本轮未写入长期记忆。",
            }
        desc = labels.get(norm, "")
        return f"\n\n【记忆状态】{desc}" if desc else ""

    def _format_draft_actions(
        self,
        draft_actions: list[dict[str, Any]],
        *,
        target_space: dict[str, Any] | None = None,
        space_ref: str = "",
    ) -> str:
        resolved_ref = space_ref or (str(target_space.get("ref") or "") if target_space else "")
        notes: list[str] = []
        for draft in draft_actions:
            if not isinstance(draft, dict) or not draft.get("requires_confirmation"):
                continue
            kind = draft.get("kind")
            title = str(draft.get("title") or "").strip()
            due = str(draft.get("dueDate") or "").strip()
            due_hint = f"（截止 {due}）" if due else ""
            if kind == "todo" and title:
                notes.append(
                    f"- [待确认·新建待办] 「{title}」{due_hint}。请先口头向用户确认，用户同意后再调用 zhijian_add_todo_or_memo 保存。"
                )
            elif kind == "memo" and (str(draft.get("detail") or "").strip() or title):
                memo_body = str(draft.get("detail") or "").strip() or title
                notes.append(
                    f"- [待确认·新建随记] 「{memo_body}」。请先口头向用户确认，用户同意后再调用 zhijian_add_todo_or_memo（kind=\"memo\"）保存。"
                )
            elif kind == "todo_complete" and (str(draft.get("detail") or "").strip() or title):
                todo_body = str(draft.get("detail") or "").strip() or title
                want_done = draft.get("done") is not False
                action_label = "标记已完成" if want_done else "重新打开为未完成"
                done_flag = "true" if want_done else "false"
                notes.append(
                    f"- [待确认·待办状态] 将「{todo_body}」{action_label}。请先口头向用户确认，用户同意后再调用 zhijian_complete_todo（done={done_flag}）更新。"
                )
            elif kind == "todo_update" and title:
                prev = str(draft.get("previousTitle") or "").strip()
                prev_due = str(draft.get("previousDueDate") or "").strip()
                cleared_due = bool(
                    draft.get("clear_due_date")
                    or draft.get("clearDueDate")
                    or (prev_due and ("dueDate" in draft) and not due)
                )
                prev_part = f"原待办「{prev}」→ " if prev else ""
                if cleared_due:
                    clear_desc = (
                        f"（清除原截止日期 {prev_due}）" if prev_due else "（清除截止日期）"
                    )
                    notes.append(
                        f"- [待确认·修改待办] {prev_part}改为「{title}」{clear_desc}。请先口头向用户确认，用户同意后再调用 zhijian_update_todo（请传入 clear_due_at=true）保存。"
                    )
                else:
                    if due and prev_due and prev_due != due:
                        upd_due_hint = f"（截止日期 {prev_due} → {due}）"
                    else:
                        upd_due_hint = due_hint
                    notes.append(
                        f"- [待确认·修改待办] {prev_part}改为「{title}」{upd_due_hint}。请先口头向用户确认，用户同意后再调用 zhijian_update_todo 保存。"
                    )
            elif kind in ("wish_card", "invitation") and (title or str(draft.get("detail") or "").strip()):
                label = "小邀请" if kind == "invitation" else "心意卡"
                card_kind = "invitation" if kind == "invitation" else "message"
                detail = str(draft.get("detail") or "").strip()
                body = detail or title
                raw_mood = str(draft.get("mood") or "").strip()
                valid_mood = raw_mood if raw_mood in WISH_CARD_MOODS else None
                if (
                    target_space is not None
                    and not target_space.get("is_companion")
                    and target_space.get("has_peer")
                    and body
                    and len(body) <= 600
                ):
                    token = self._register_pending_card(
                        target=target_space,
                        kind=card_kind,
                        content=body,
                        mood=valid_mood,
                    )
                    peer_label = target_space.get("peer_name") or "对方"
                    notes.append(
                        f"- [待确认·{label}草案] 发往 [{target_space['ref']}] {target_space['name']}（另一位成员：{peer_label}），"
                        f"正文：「{body}」，确认凭证：{token}。"
                        f"请先向用户口头复述收件人、空间和完整正文，得到用户明确同意后，直接传入 confirm_token=\"{token}\" 调用 zhijian_send_wish_card 正式发出（无需再次预览；若用户要改内容则不传 confirm_token 重新预览）。"
                    )
                else:
                    ref_hint = f"（space_ref={resolved_ref}）" if resolved_ref else ""
                    notes.append(
                        f"- [待确认·{label}草案] 「{body}」。若用户确认要发送，可通过 zhijian_send_wish_card{ref_hint} 确认后发出。"
                    )
        if not notes:
            return ""
        return "\n\n【Mango 附带的待确认草案（尚未写入）】\n" + "\n".join(notes)

    @staticmethod
    def _parse_agent_error(raw_text: str) -> tuple[str, str]:
        code = ""
        msg = ""
        try:
            data = json.loads(raw_text)
            if isinstance(data, dict):
                detail = data.get("detail")
                if isinstance(detail, dict):
                    code = str(detail.get("code") or "").strip().upper()
                    msg = str(detail.get("message") or "").strip()
                elif isinstance(detail, str):
                    msg = detail.strip()
                if not code:
                    code = str(data.get("code") or "").strip().upper()
                if not msg:
                    msg = str(data.get("message") or "").strip()
        except Exception:
            pass
        if not code:
            upper = raw_text.upper()
            for candidate in ("FORBIDDEN", "STALE_CONTEXT", "THREAD_BUSY", "AI_BUSY"):
                if candidate in upper:
                    code = candidate
                    break
        return code, msg

    async def _ask_mango(self, args: dict[str, Any]) -> str:
        token, _ = await self.ensure_auth()
        question = str(args.get("question") or "").strip()
        if not question:
            raise ValueError("question 不能为空")

        space_ref = str(args.get("space_ref") or "").strip()
        space_name = str(args.get("space_name") or "").strip()
        target_space: dict[str, Any] | None = None
        resolved_ref = ""
        if space_ref or space_name:
            target, is_solo, msg = await self._resolve_space_or_solo(
                space_ref=space_ref, space_name=space_name
            )
            if is_solo:
                if target is not None:
                    target_space = target
                    space_id = str(target["id"])
                    resolved_ref = str(target.get("ref") or "SOLO")
                else:
                    target_space = await self._default_personal_space()
                    space_id = str(target_space["id"])
                    resolved_ref = str(target_space.get("ref") or "")
            else:
                if target is None:
                    return msg
                target_space = target
                space_id = str(target["id"])
                resolved_ref = str(target["ref"])
        else:
            target_space = await self._default_personal_space()
            space_id = str(target_space["id"])
            resolved_ref = str(target_space.get("ref") or "")

        is_two_person_space = bool(target_space and not target_space.get("is_companion"))
        two_person_space_name = str(target_space.get("name") or "") if is_two_person_space else ""

        existing_thread = self._mango_threads.get(space_id)
        if existing_thread:
            last_used = self._mango_thread_last_used.get(space_id)
            if last_used is not None and (time.monotonic() - last_used) > _MANGO_THREAD_IDLE_TTL_S:
                self._mango_threads.pop(space_id, None)
                self._mango_thread_last_used.pop(space_id, None)
                existing_thread = None

        body: dict[str, Any] = {
            "relationshipId": space_id,
            "message": question,
            "requestId": str(uuid.uuid4()),
            "consent": True,
        }
        if existing_thread:
            body["threadId"] = existing_thread

        retried_auth = False
        retried_fresh_thread = False
        while True:
            parts: list[str] = []
            final_answer = ""
            draft_actions: list[dict[str, Any]] = []
            memory_action_status = ""
            saw_pending = False
            stream_err_code = ""
            stream_err_msg = ""
            got_done = False

            async with self._client.stream(
                "POST",
                f"{self._agent_url}/v1/personal-agent",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                },
                json=body,
            ) as resp:
                if resp.status_code == 401 and not retried_auth:
                    token, _ = await self.ensure_auth(force=True)
                    retried_auth = True
                    continue
                if resp.status_code != 200:
                    raw_err = (await resp.aread()).decode("utf-8", errors="replace")
                    err_code, err_msg = self._parse_agent_error(raw_err)
                    if (
                        body.get("threadId")
                        and not retried_fresh_thread
                        and (err_code in ("FORBIDDEN", "STALE_CONTEXT") or resp.status_code == 403)
                    ):
                        self._mango_threads.pop(space_id, None)
                        self._mango_thread_last_used.pop(space_id, None)
                        body.pop("threadId", None)
                        body["requestId"] = str(uuid.uuid4())
                        retried_fresh_thread = True
                        continue
                    if err_code == "THREAD_BUSY":
                        return "Mango 正在处理刚才那条消息，稍微等几秒再问我一次就好。"
                    if err_code == "AI_BUSY" or resp.status_code in (429, 503):
                        return "现在用 Mango 的人有点多，它正在排队处理，稍等几秒再试试吧。"
                    raise RuntimeError(
                        err_msg or f"知间 Mango HTTP {resp.status_code}: {raw_err[:200]}"
                    )
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw or raw == "[DONE]":
                        continue
                    try:
                        ev = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    t = ev.get("type")
                    if t == "reset":
                        parts.clear()
                        draft_actions.clear()
                        memory_action_status = ""
                    elif t == "delta" and ev.get("text"):
                        parts.append(str(ev["text"]))
                    elif t == "pending":
                        saw_pending = True
                    elif t == "insight":
                        raw_drafts = ev.get("draftActions")
                        if isinstance(raw_drafts, list):
                            draft_actions = [d for d in raw_drafts if isinstance(d, dict)]
                        raw_status = ev.get("memoryActionStatus")
                        if isinstance(raw_status, str) and raw_status.strip():
                            memory_action_status = raw_status.strip()
                    elif t == "done":
                        got_done = True
                        if ev.get("threadId"):
                            self._mango_threads[space_id] = str(ev["threadId"])
                            self._mango_thread_last_used[space_id] = time.monotonic()
                        elif space_id in self._mango_threads:
                            self._mango_thread_last_used[space_id] = time.monotonic()
                        if ev.get("answer"):
                            final_answer = str(ev["answer"])
                    elif t == "error":
                        stream_err_code = str(ev.get("code") or "").strip().upper()
                        stream_err_msg = str(ev.get("message") or "").strip()
                        break

            if stream_err_code or stream_err_msg:
                if (
                    body.get("threadId")
                    and not retried_fresh_thread
                    and stream_err_code in ("FORBIDDEN", "STALE_CONTEXT")
                ):
                    self._mango_threads.pop(space_id, None)
                    self._mango_thread_last_used.pop(space_id, None)
                    body.pop("threadId", None)
                    body["requestId"] = str(uuid.uuid4())
                    retried_fresh_thread = True
                    continue
                if stream_err_code == "THREAD_BUSY":
                    return "Mango 正在处理刚才那条消息，稍微等几秒再问我一次就好。"
                if stream_err_code == "AI_BUSY":
                    return "现在用 Mango 的人有点多，它正在排队处理，稍等几秒再试试吧。"
                raise RuntimeError(stream_err_msg or stream_err_code or "Mango error")

            if got_done and space_id in self._mango_threads:
                self._mango_thread_last_used[space_id] = time.monotonic()

            answer = (final_answer or "".join(parts)).strip()
            if saw_pending and not answer and not memory_action_status and not draft_actions:
                return "Mango 还在处理上一条请求，稍微等一会儿再问我吧。"
            mem_suffix = self._format_memory_action_status(
                memory_action_status,
                space_name=two_person_space_name,
            )
            draft_suffix = self._format_draft_actions(
                draft_actions,
                target_space=target_space,
                space_ref=resolved_ref,
            )
            if answer or mem_suffix or draft_suffix:
                return f"{answer}{mem_suffix}{draft_suffix}".strip()
            return "知间 Mango 暂时没有返回内容。"
