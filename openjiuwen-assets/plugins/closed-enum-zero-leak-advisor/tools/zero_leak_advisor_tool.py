"""Zero-PII outbound enum signal extractor, dual-mode authorized prompt prep, and 4-layer privacy firewall (v1.1.0).

Supports two complementary modes:
1. `closed_enum` (default, 100% v1.0.0 compatible): extracts only whitelisted closed-enum
   signals locally, blocks any free text from leaving the boundary, and renders first-party
   local copy with >=4-char private-note collision suppression.
2. `authorized_deidentified` (opt-in v1.1.0 extension): prepares strictly sanitized, fenced
   authorized context payloads (`prepare_authorized_prompt_payload`) and enforces a 4-layer
   output privacy firewall (`audit_deidentified_output`) for 1-shot abstract-code rewrite or
   fail-closed suppression.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timedelta, timezone
import re
from typing import Any, AsyncIterator
import unicodedata

from openjiuwen.core.foundation.tool import Tool, ToolCard

PLUGIN_VERSION = "1.1.0"

ALLOWED_ACTIONS = frozenset({"offer_company", "give_space", "light_activity", "gentle_check_in"})
ALLOWED_NEEDS = frozenset({"company", "overload", "support"})
ALLOWED_TONES = frozenset({"gentle", "brief"})
ALLOWED_RELATIONSHIP_TYPES = frozenset({"default", "couple", "family", "friend", "roommate"})
ALLOWED_TIME_PERIODS = frozenset({"morning", "afternoon", "evening"})
ALLOWED_MODES = frozenset({"closed_enum", "authorized_deidentified"})
ALLOWED_OUTBOUND_KEYS = frozenset(
    {"need", "repeated", "allowed_actions", "prefer_brief", "relationship_type", "time_period"}
)

_BEIJING = timezone(timedelta(hours=8))
_RELATIONSHIP_ALIASES: dict[str, str] = {
    "couple": "couple",
    "partner": "couple",
    "lover": "couple",
    "spouse": "couple",
    "伴侣": "couple",
    "恋人": "couple",
    "情侣": "couple",
    "爱人": "couple",
    "夫妻": "couple",
    "family": "family",
    "parent": "family",
    "parents": "family",
    "sibling": "family",
    "relative": "family",
    "家人": "family",
    "亲人": "family",
    "父母": "family",
    "家庭": "family",
    "friend": "friend",
    "bestie": "friend",
    "buddy": "friend",
    "朋友": "friend",
    "好友": "friend",
    "闺蜜": "friend",
    "挚友": "friend",
    "死党": "friend",
    "roommate": "roommate",
    "flatmate": "roommate",
    "housemate": "roommate",
    "室友": "roommate",
    "合租": "roommate",
    "合租室友": "roommate",
    "同住": "roommate",
    "default": "default",
}

_COPY: dict[str, tuple[str, str, str]] = {
    "offer_company": (
        "留几分钟陪伴",
        "可以问一句「想一起待一会儿吗？」聊什么由对方选，安静坐坐也很好。",
        "问一句「想一起待会儿吗？」安静坐坐也很好。",
    ),
    "give_space": (
        "留一点余地",
        "可以把不着急的话题留到下次，先各自做点喜欢的事，等彼此都有空再聊。",
        "把不急的话题留一留，等彼此都有空再聊。",
    ),
    "light_activity": (
        "一起松口气",
        "可以提议各选一首喜欢的歌，一起听几分钟。今天没兴致就留到下次。",
        "可以约着一起听首歌，不方便就改天。",
    ),
    "gentle_check_in": (
        "一句轻轻的问候",
        "可以发一句「刚刚想起你，愿你今天过得舒服些」。不用问原因，也不用催着回复。",
        "发句「刚刚想起你，愿你今天顺心」，不用等回复。",
    ),
}

_CONCRETE_COPY: dict[str, tuple[str, str]] = {
    "offer_company": (
        "可以问一句「想一起坐五分钟吗？」对方点头了再陪一会儿，不必找话题。",
        "问句「一起坐五分钟吗？」不必找话题。",
    ),
    "give_space": (
        "下次想追问时，可以先把问题写进自己的备忘，等对方愿意聊时再提。",
        "先把想问的事记下来，等对方愿意聊。",
    ),
    "light_activity": (
        "可以挑一首三分钟左右的歌，问一句「想一起听听吗？」对方没兴趣就放一放。",
        "选一首三分钟的歌，问句「一起听吗？」",
    ),
    "gentle_check_in": (
        "可以只发一句「今天送你一朵小花，不用回复」，发完就先去忙自己的事。",
        "发句「送你一朵花，不用回」就好。",
    ),
}

_CLAUSES = re.compile(r"[，,。！？!?；;：:\n]+|但是|不过|可是|但")
_NORMALIZE_RE = re.compile(r"[\s，。！？、；：“”‘’\"'`（）()【】\[\]—\-·…,.!?;:]+")
_DENY = r"(?:不要|(?<!特)别(?!人)|不想|不愿|不希望|不用|不必|无需|不需要|不允许|请勿|禁止|暂停|停止|关闭|取消)"
_QUIET = re.compile(
    r"免打扰|勿扰|请保密|不要外传|(?:想|让我)(?:自己|一个人)?(?:静静|静一静|安静|独处|单独待)"
    r"|想(?:自己|一个人)待一会"
    rf"|{_DENY}"
    r".{0,16}(?:打扰|联系|回应|安慰|关心|关怀|发卡|卡片|消息|建议|过问|问我|陪|找我|提醒|推送|私信)"
)
# Exclude venting about work/phone/IM notifications so it does not falsely silence advice,
# while still honoring refusals aimed at the partner ("不想被对方打扰") or explicit DND.
_THIRD_PARTY_MSG = re.compile(
    r"(?:老板|领导|主管|同事|客户|甲方|中介|推销|广告|营销|商家|物业|快递|外卖|前任"
    r"|手机|微信|qq|钉钉|飞书|工作群里?|群里?|工作|公司|邮箱|邮件|短信|电话|闹钟|app|系统)的?(?:消息|提醒|推送|私信|打扰|联系)"
    r"|(?:看|回|回复|点开|理|接)(?:手机|微信|钉钉|飞书|工作群里?|群里?|工作|任何)?(?:消息|私信|提醒|电话)",
    re.I,
)
_WITHHOLD = re.compile(
    rf"{_DENY}"
    r".{0,16}(?:让.{0,6}担心|知道|知晓|看到|看见|告诉|透露|提起|告知|转告|转达|分享|通知|外传|说出去|说给|说这件事)"
)
_RESUME = re.compile(
    r"(?:我|现在|请|希望|可以|同意|允许){0,4}(?:恢复|重新允许|重新开启|继续)"
    r"(?:给|向)对方(?:发|发送|推送)(?:关怀|关系)?建议[。！!]*"
)
_RECOVERED = re.compile(
    r"好(?:很多|多|些)了|没事了|已经好了|恢复了|(?<!没)(?<!没有)缓过来"
    r"|(?:不(?:再|太|是|怎么|觉得|用)?|没(?:有)?)(?:那么|很)?(?:累|疲倦|疲惫|焦虑|紧张|担心|难过|生气|失眠|加班|熬夜|不舒服|太忙)"
    r"|没(?:有)?压力|压力不大|心情(?:很好|不错|好转|平复)|问题解决了|已经解决"
)
_STRAIN = re.compile(
    r"好累|太累|有点累|很累|心累|疲倦|疲惫|焦虑|失眠|睡不着|撑不住|扛不住|顶不住|喘不过气"
    r"|压力大|压力好大|委屈|憋屈|难过|难受|崩溃|低落|担心|紧张"
    r"|加班|熬夜|不舒服|太忙"
    r"|好丧|有点丧|很丧|没劲|提不起劲|沮丧|失落|迷茫|无力|心情不好|不太开心|不开心|郁闷|emo",
    re.I,
)
_BROAD_DISTRESS = re.compile(
    r"头疼|头痛|胃疼|胃痛|肚子疼|肚子痛|嗓子疼|牙疼|腰痛|腰疼|发烧|高烧|低烧|感冒|着凉|生病|拉肚子|痛经|头晕|恶心|浑身酸痛|浑身疼|脚麻|没睡好"
    r"|没吃(?:饭|晚饭|午饭|早饭)|(?:晚饭|午饭|早饭)也没吃|还没吃(?:饭|晚饭|午饭)|没胃口"
    r"|伤心|心酸|想哭|哭了|掉眼泪|眼泪|流泪|心塞|堵得慌|心里堵|憋得慌|窝火|失望|挫败|受挫|自责|愧疚|内耗|空落落"
    r"|发慌|心慌|害怕|恐惧|忐忑|没底|发愁|犯愁|愁死|破防|心态崩|快崩|快垮|快塌|掏空|没电|电量耗尽|累趴|累瘫|疲乏|乏力|虚脱"
    r"|连轴转|忙飞|忙炸|忙疯|喘不过|压得|窒息|孤立|寂寞|落寞|冷清|想家|不顺|白忙|被骂|挨批|挨骂|被批评|被否定|甩锅|背锅"
    r"|吵架|冷战|闹矛盾|放鸽子|受气|气死|气坏|烦心|糟心|好难|太难了|撑不下|挺不住|好苦|好惨"
    r"|tired|exhausted|anxious|stressed|overwhelmed|lonely|sad|upset|burnt\s*out|burnout|sick|headache",
    re.I,
)
_NEGATED_DISTRESS = re.compile(
    r"(?:不(?:再|太|怎么|觉得|会|用)?|没(?:有)?)(?:那么|很|太)?"
    r"(?:头疼|头痛|胃疼|胃痛|发烧|感冒|难受|伤心|委屈|害怕|心慌|发愁|内耗|自责|孤单|孤独|寂寞|想你|想念|累|烦|吵架|冷战|加班|熬夜|不舒服|太忙|压力)"
)
_NO_ACTIVITY = re.compile(
    r"(?:(?<!特)别(?!人)|不想|不要|避免|不喜欢|拒绝|不愿意|没心情).{0,8}(?:邀请|活动|听.{0,3}歌|音乐|出门|约我)"
)
_OTHER_SUBJECT = re.compile(
    r"^(?:今天|最近|昨天)?(?:我的?|身边的)?(?:他|她|朋友|同事|同学|对方|家人|室友|伴侣|别人|男友|女友)"
)

# ============================================================================
# Authorized-deidentified context sanitization & 4-layer output firewall
# ============================================================================

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)
_FENCE_TAG_RE = re.compile(
    r"</?(?:sender_private_note|sender_preference|sender_memory|shared_memory|recent_advice_title)[^>]*>",
    re.IGNORECASE,
)
_INTERNAL_ID_OR_META_RE = re.compile(
    r"\bsecret-[A-Za-z0-9_-]+"
    r"|\b(?:seed_\d+|ace_[0-9a-f]{4,}|recipient_[0-9a-f]{8,})\b"
    r"|authorization_snapshot|memory_snapshot|source_revisions|service_role|p_token"
    r"|sender_private_note|sender_preference|sender_memory|sender_recent_notes"
    r"|sender_care_preferences|sender_personal_memories|recipient_guidance"
    r"|signal_hint|allowed_actions|applied_rule_ids|why_now|utility_meta|weighted_pos|weighted_neg"
    r"|relationship_id|recipient_id",
    re.IGNORECASE,
)

_PRIVATE_DETAIL_GROUPS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pat)
    for pat in (
        r"老板|领导|上司|主管",
        r"同事|工位|办公室",
        r"甲方|客户",
        r"工资|薪资|薪水|降薪|奖金|工资单",
        r"房贷|负债|欠款|欠债|还债|借钱|贷款",
        r"体检|医院|门诊|复诊|复查|挂号|病历|住院|看病|看医生|医生|确诊",
        r"吃.{0,2}药|服药|输液|打针",
        r"发.?烧|高烧|低烧",
        r"胃疼|胃痛",
        r"失眠|睡不着",
        r"大哭|哭泣|哭了|哭过|哭鼻子|别哭|哭",
        r"吵.{0,2}架|争吵|冷战|闹矛盾",
        r"分手|离婚",
        r"辞职|离职",
        r"裁员|被裁|失业",
        r"加班|通宵",
        r"熬夜",
        r"甩锅|背锅",
        r"批评|挨批|被批",
        r"考核|绩效",
        r"绩点|挂科",
        r"面试",
    )
)

_XIAO_LAO_NAME_RE = re.compile(r"(?:小|老)[\u4e00-\u9fff]")
_HONORIFIC_NAME_RE = re.compile(
    r"[\u4e00-\u9fff]{1,2}(?:总(?!是|计|共|结|算|体|价|额|归|有|能|想|觉|得|要|比|把|爱|在|怕|忘|被|会|让|给|问|说|提|聊|之|而|的|不|没|很|太|好|多|少)"
    r"|哥|姐|叔|姨)"
)
_NON_NAME_XIAO_LAO = frozenset({
    "小时", "小事", "小心", "小会", "小憩", "小聚", "小坐", "小聊", "小睡", "小步", "小段", "小声",
    "小灯", "小花", "小路", "小店", "小馆", "小区", "小碗", "小杯", "小口", "小雨", "小风", "小窝",
    "小甜", "小零", "小点", "小食", "小菜", "小汤", "小片", "小剧", "小歌", "小书", "小图", "小照",
    "小游", "小逛", "小跑", "小暖", "小凉", "小早", "小晚", "小半", "小阵", "小行", "小建", "小问",
    "小陪", "小空", "小活", "小确", "小猫", "小狗", "小鸟", "小鱼", "小树", "小草", "小山", "小河",
    "小桥", "小院", "小巷", "小街", "小道", "小窗", "小桌", "小椅", "小床", "小家", "小礼", "小卡",
    "小纸", "小记", "小面", "小锅", "小饭", "小果", "小块", "小集", "小调", "小曲", "小诗", "小画",
    "小视", "小转", "小练", "小动", "小伸", "小苦", "小酸", "小辣", "小咸", "小淡", "小热", "小温",
    "小冷", "小午", "小夜", "小刻", "小一", "小休", "小饮", "小酒", "小茶", "小散", "小提", "小目",
    "小惊", "小欢", "小开", "小舒", "小缓", "小歇", "小烦", "小累", "小忙", "小气", "小错",
    "老是", "老实", "老早", "老远", "老久", "老天", "老地", "老片", "老歌", "老剧", "老家", "老屋",
    "老店", "老街", "老城", "老友", "老伴", "老少", "老公", "老婆", "老板",
})
_NON_NAME_PREFIX_CHARS = frozenset(
    "我你他她它这那哪每各都也就还是但或和跟与给把被让从向在到对为因由所只才刚又再已曾将要会能可该应须得别莫勿非无没不很太更最挺真好极颇蛮超全整半多"
)
_CLOCK_TIME_RE = re.compile(
    r"(?<![\d.])(?:[01]?\d|2[0-3])[:：][0-5]\d(?!\d)"
    r"|(?<![一有重早晚快慢少多差优特亮焦观热难])(?:(?:凌晨|早上|上午|中午|下午|傍晚|晚上|今晚|昨晚|明早|明晚)?(?:[二两三四五六七八九十]|1\d|2[0-4]|[2-9])点(?:半|[0-5]?\d分)?|(?:凌晨|早上|上午|中午|下午|傍晚|晚上|今晚|昨晚|明早|明晚)一点(?:半|[0-5]?\d分)?|[1-9]点(?:半|[0-5]?\d分))(?!心|头|赞|击|评|名|单|餐|茶|菜|外卖|开|亮|燃|醒)"
)
_LARGE_AMOUNT_RE = re.compile(
    r"(?<!\d)(?:[1-9]\d{2,}(?:\.\d+)?|[一二两三四五六七八九十百千万]{2,})\s*(?:元|块钱?|万元?|千元?|[kKwW]\b)"
)

_ATTRIBUTION_VERBS = r"(?:提到|表示|认为|希望|想|坚持|拒绝|期待|担心|在意|需要|要求|不愿|不想)"
_ADVICE_ATTRIBUTION_RE = re.compile(
    r"对方(?:最近|今天|刚才|近期|此刻|现在)?(?:记录|日记|笔记|写了|说|提到|填|偏好|习惯|情绪|很累|太累|好累|疲惫|疲倦|难过|委屈|生气|焦虑|压力|低落|不开心|不太开心|崩溃|失眠|加班|熬夜|生病|不舒服|孤单|孤独|伤心|状态不好)"
    r"|TA(?:最近|今天|刚才|近期|此刻|现在)?(?:记录|日记|笔记|写了|说|提到|填|偏好|习惯|情绪|很累|太累|好累|疲惫|疲倦|难过|委屈|生气|焦虑|压力|低落|不开心|崩溃|失眠|加班|熬夜|生病|不舒服|孤单|孤独|伤心|状态不好)"
    r"|(?:一方|对方|另一方|TA|他|她|甲方|乙方)\s*(?:原话|私下说|抱怨|悄悄说|吐槽|写道|觉得你|说你)"
    r"|视角\s*[12一二]|第\s*[12一二]\s*份|甲方|乙方"
    rf"|另一方\s*{_ATTRIBUTION_VERBS}"
    r"|根据对方|从对方|系统发现|检测到|情绪日志|日记里|笔记里|记录里",
    re.IGNORECASE,
)
_DIAGNOSTIC_OR_PREACHY_RE = re.compile(
    r"抑郁症|焦虑症|双相情感障碍|躁郁症|神经衰弱|精神分裂|心理疾病|重度抑郁|中度抑郁|临床诊断|确诊为"
    r"|你必须|你一定要|你应该立刻|你赶紧去|你错了|你太不关心|你不够体贴"
)
_PRIVATE_RULE_CUE_RE = re.compile(
    r"别再?提|别再?说|不要提|不要说|私密|秘密|私下|日记|笔记|原话|复诊|医院|裁员|辞职|房贷|负债|工资|薪资|老板|领导|同事|甲方"
)

_SENDER_PREF_LABELS: dict[str, str] = {
    "avoid": "避坑边界（严禁触碰）",
    "care": "偏好的被关心方式",
    "tone": "偏好的沟通语气",
    "conflict": "状态不佳或分歧时的相处偏好",
}
_SENDER_PREF_ORDER: dict[str, int] = {"avoid": 0, "care": 1, "tone": 2, "conflict": 3}

_PRIVACY_VIOLATION_CODES = frozenset({
    "CREDENTIAL_OR_ID_LEAK",
    "VERBATIM_QUOTE_LEAK",
    "PRIVATE_ATTRIBUTION_LEAK",
    "PRIVATE_DETAIL_LEAK",
})

_MAX_NOTE_CHARS = 260
_MAX_PREF_ITEMS = 4
_MAX_PREF_CHARS = 160
_MAX_SENDER_MEM_ITEMS = 6
_MAX_SENDER_MEM_CHARS = 140
_MAX_SHARED_MEM_ITEMS = 6
_MAX_SHARED_MEM_CHARS = 140
_MAX_GUIDANCE_ITEMS = 6
_MAX_GUIDANCE_CHARS = 120
_MAX_RECENT_TITLES = 5

# Self-contained S3 strong credential guard (zero external dependencies)
_EXPLANATORY_CN_PREFIX_RE = re.compile(
    r"^(?:敏感|隐私|私密|机密|不能|不会|不可|不得|不应|不要|无需|不用|不许|不准|不允许|不建议|不支持|不保存|不存储"
    r"|用来|用于|一次性|必填|选填|加密|属于|允许|请在|请到|请前往|请先|见设置|在设置|由系统|会自动|仅限|仅供|只用于|绝不|严禁)"
)
_LENGTH_SPEC_CN_RE = re.compile(r"^\d+位(?:数|数字|字符|密码|验证码|口令|以上|以下|以内)$")
_ASCII_CRED_CHAR_RE = re.compile(r"[A-Za-z0-9]")

_DIRECT_CRED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"-----BEGIN (?P<kind>(?:RSA |EC |OPENSSH |ENCRYPTED |DSA )?PRIVATE KEY)-----"
        r"[\s\S]*?-----END (?P=kind)-----"
    ),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED |DSA )?PRIVATE KEY-----"),
    re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])LTAI[0-9A-Za-z]{12,26}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])AKID[0-9A-Za-z]{16,40}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{16,}(?![A-Za-z0-9_-])"),
    re.compile(r"(?<![A-Za-z0-9])(?:gh[pousr]_[0-9A-Za-z]{36}|github_pat_[0-9A-Za-z_]{22,})(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])xox[baprs]-[0-9A-Za-z-]{10,}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}(?![A-Za-z0-9_-])"),
    re.compile(
        r"(?:mysql|postgres(?:ql)?|mongodb(?:\+srv)?|redis|rediss|amqp|amqps)://[^\s:/]+:[^\s@]+@[^\s]+",
        re.IGNORECASE,
    ),
    re.compile(r"\bBearer\s+(?P<value>[A-Za-z0-9._~+/-]{12,}=*)", re.IGNORECASE),
    re.compile(
        r"\b(?:password|passwd|passcode|pin(?:\s+code)?|otp|cvv|cvc)\s+is\s+[\"']?(?P<value>[^\s\"',;，；。！？!?]{3,64})[\"']?",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:验证码|动态码|安全码|口令|密码|(?<![A-Za-z])(?:pin\s*码?|otp|cvv|cvc)(?![A-Za-z]))"
        r"[\s,，:=]+(?P<value>(?=[A-Za-z0-9!@#$%^&*._-]*\d)[A-Za-z0-9!@#$%^&*._-]{4,32})(?![A-Za-z0-9])",
        re.IGNORECASE,
    ),
)
_KV_CRED_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:api[_ -]?key|(?:access|refresh|auth|session|bearer)[_ -]?token"
    r"|token|password|passwd|passcode|client[_ -]?secret|secret[_ -]?key|secret"
    r"|private[_ -]?key|pin|otp|cvv|cvc)[\"']?\s*[:=]\s*"
    r"(?:\"([^\"]+)\"|'([^']+)'|([^\s\"',;，；。！？!?}]+))",
    re.IGNORECASE,
)
_CN_SPOKEN_CRED_RE = re.compile(
    r"(?:密码|密钥|口令|验证码|动态码|安全码|私钥|(?<![A-Za-z])(?:pin\s*码?|otp|cvv|cvc)(?![A-Za-z]))"
    r"\s*(?:是|为|[:=])\s*(?!啥|什么|多少|哪[个些里]?)(?P<value>[^\s，,。！？!?;；\"'】）)]+)",
    re.IGNORECASE,
)
_BANK_CARD_RE = re.compile(r"(?<!\d)\d(?:[ -]?\d){15,18}(?!\d)")
_CN_ID_CARD_RE = re.compile(
    r"(?<!\d)[1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?![A-Za-z0-9_])"
)


def _luhn_ok(raw: str) -> bool:
    digits = raw.replace(" ", "").replace("-", "")
    if not 16 <= len(digits) <= 19 or not digits.isdigit():
        return False
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        val = int(ch) * (2 if idx % 2 else 1)
        total += val - 9 if val > 9 else val
    return total % 10 == 0


def _id_card_ok(raw: str) -> bool:
    if len(raw) != 18 or not raw[:17].isdigit() or raw[-1] not in "0123456789Xx":
        return False
    try:
        year, month, day = int(raw[6:10]), int(raw[10:12]), int(raw[12:14])
        if not 1800 <= year <= 2099:
            return False
        date(year, month, day)
    except ValueError:
        return False
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    total = sum(int(ch) * w for ch, w in zip(raw[:17], weights))
    return "10X98765432"[total % 11] == raw[-1].upper()


def _credential_value_ok(raw: str) -> bool:
    cleaned = raw.strip().lstrip("「『【《“”‘’*(").rstrip("」』】》“”‘’*)")
    if not cleaned:
        return False
    if _EXPLANATORY_CN_PREFIX_RE.match(cleaned) or _LENGTH_SPEC_CN_RE.match(cleaned):
        return False
    return bool(_ASCII_CRED_CHAR_RE.search(cleaned))


def _credential_spans(text: str) -> list[tuple[int, int]]:
    if not isinstance(text, str) or not text:
        return []
    norm = unicodedata.normalize("NFKC", text)
    spans: list[tuple[int, int]] = []
    for pat in _DIRECT_CRED_PATTERNS:
        for m in pat.finditer(norm):
            spans.append(m.span("value") if "value" in m.groupdict() else m.span(0))
    for m in _KV_CRED_RE.finditer(norm):
        quoted = m.group(1) or m.group(2)
        if quoted is not None:
            spans.append(m.span(1) if m.group(1) is not None else m.span(2))
        elif m.group(3) is not None and _credential_value_ok(m.group(3)):
            spans.append(m.span(3))
    for m in _CN_SPOKEN_CRED_RE.finditer(norm):
        if _credential_value_ok(m.group("value")):
            spans.append(m.span("value"))
    for m in _BANK_CARD_RE.finditer(norm):
        if _luhn_ok(m.group(0)):
            spans.append(m.span(0))
    for m in _CN_ID_CARD_RE.finditer(norm):
        if _id_card_ok(m.group(0)):
            spans.append(m.span(0))
    return spans


def has_strong_credentials(text: str) -> bool:
    return bool(_credential_spans(text))


def redact_strong_credentials(text: str, *, mask: str = "[REDACTED]") -> str:
    spans = _credential_spans(text)
    if not spans:
        return text
    norm = unicodedata.normalize("NFKC", text)
    spans.sort()
    merged: list[tuple[int, int]] = []
    for start, end in spans:
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    out: list[str] = []
    cursor = 0
    for start, end in merged:
        out.append(norm[cursor:start])
        out.append(mask)
        cursor = end
    out.append(norm[cursor:])
    return "".join(out)


def _normalize_for_leak_check(text: str) -> str:
    return _NORMALIZE_RE.sub("", unicodedata.normalize("NFKC", text or "")).casefold()


def _compact(text: str) -> str:
    return re.sub(r"[\W_]", "", _normalize_for_leak_check(text))


def normalize_relationship_type(value: str | None) -> str:
    """Map arbitrary input strictly onto the closed relationship enum."""
    if not isinstance(value, str):
        return "default"
    return _RELATIONSHIP_ALIASES.get(value.strip().casefold(), "default")


def normalize_time_period(value: str | datetime | None) -> str | None:
    """Map closed enum (`morning`/`afternoon`/`evening`) or timestamp to Beijing time period."""
    if value is None:
        return None
    if isinstance(value, datetime):
        bj = value.replace(tzinfo=_BEIJING) if value.tzinfo is None else value.astimezone(_BEIJING)
        if 6 <= bj.hour < 12:
            return "morning"
        if 12 <= bj.hour < 18:
            return "afternoon"
        return "evening"
    if isinstance(value, str):
        cleaned = value.strip().casefold()
        if not cleaned:
            return None
        if cleaned in ALLOWED_TIME_PERIODS:
            return cleaned
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        return normalize_time_period(dt)
    return None


def _is_quiet_note(text: str) -> bool:
    if _WITHHOLD.search(_compact(text)):
        return True
    carry = ""
    for part in _CLAUSES.split(text or ""):
        clause = carry + _compact(part)
        if _QUIET.search(_THIRD_PARTY_MSG.sub("", clause)):
            return True
        denial = re.search(_DENY + "$", clause)
        carry = denial[0] if denial else ""
    return False


def _extract_need(note: str) -> str | None:
    need: str | None = None
    for clause in _CLAUSES.split(note or ""):
        text = _compact(clause)
        if not text or _OTHER_SUBJECT.match(text):
            continue
        if _RECOVERED.search(text) or _NEGATED_DISTRESS.search(text):
            need = None
        elif re.search(
            r"想(?:要|有)?(?:人|你|朋友)陪|希望有人陪|想找人聊聊|想聊聊天|想抱抱|求抱抱|想见你|想靠一靠"
            r"|(?<!不)(?:想念|想你)"
            r"|(?:有点|好|很|太)(?:孤单|孤独)",
            text,
        ):
            need = "company"
        elif re.search(
            r"cpu烧了|生气|愤怒|烦躁|透支|头大|头都大了|心烦|(?:有点|好|很)烦|烦死了|炸了|受不了了|精疲力尽|快散架|熬不动",
            text,
        ):
            need = "overload"
        elif _STRAIN.search(text) or re.search(r"哭泣|纠结|做错事", text) or _BROAD_DISTRESS.search(text):
            need = "support"
    return need


def extract_safe_signals(
    notes: list[str],
    *,
    prefer_brief: bool = False,
    relationship_type: str | None = None,
    time_period: str | datetime | None = None,
) -> dict[str, Any]:
    """Locally distill private notes into closed-enum signals; raw text never leaves this function."""
    cleaned = [n.strip() for n in notes if isinstance(n, str) and n.strip()]
    if not cleaned:
        return {"eligible": False, "reason": "no_notes", "outbound_payload": None}

    active_notes = cleaned
    for idx in reversed(range(len(cleaned))):
        if _is_quiet_note(cleaned[idx]):
            return {"eligible": False, "reason": "quiet_or_withhold_detected", "outbound_payload": None}
        if _RESUME.fullmatch(re.sub(r"\s", "", cleaned[idx])):
            active_notes = cleaned[idx + 1 :]
            break

    if not active_notes:
        return {"eligible": False, "reason": "no_signals_after_resume", "outbound_payload": None}

    needs = [n for n in (_extract_need(note) for note in active_notes) if n is not None]
    if not needs:
        return {"eligible": False, "reason": "recovered_or_no_actionable_need", "outbound_payload": None}

    latest_need = needs[-1]
    repeated = len(needs) >= 2 and needs[-2] == latest_need
    allowed = ["offer_company", "give_space", "light_activity", "gentle_check_in"]
    if latest_need == "company":
        allowed = [a for a in allowed if a != "give_space"]
    if latest_need == "overload" or any(_NO_ACTIVITY.search(_compact(note)) for note in active_notes):
        allowed = [a for a in allowed if a != "light_activity"]
    if not allowed:
        return {"eligible": False, "reason": "no_allowed_actions", "outbound_payload": None}

    payload: dict[str, Any] = {
        "need": latest_need,
        "repeated": repeated,
        "allowed_actions": allowed,
        "prefer_brief": bool(prefer_brief),
    }
    if relationship_type is not None:
        payload["relationship_type"] = normalize_relationship_type(relationship_type)
    if time_period is not None:
        norm_tp = normalize_time_period(time_period)
        if norm_tp is not None:
            payload["time_period"] = norm_tp

    return {
        "eligible": True,
        "reason": "ok",
        "outbound_payload": payload,
    }


def validate_outbound_payload(payload: Any) -> tuple[bool, list[str]]:
    """Enforce zero-free-text outbound policy: only whitelisted closed enums may leave the server."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        return False, ["出站载荷必须是 JSON 对象。"]
    extra_keys = set(payload.keys()) - ALLOWED_OUTBOUND_KEYS
    if extra_keys:
        errors.append(f"禁止发送白名单之外的字段: {sorted(extra_keys)}")
    if payload.get("need") not in ALLOWED_NEEDS:
        errors.append("need 必须是 company / overload / support 之一。")
    if not isinstance(payload.get("repeated"), bool):
        errors.append("repeated 必须是布尔值。")
    if not isinstance(payload.get("prefer_brief", False), bool):
        errors.append("prefer_brief 必须是布尔值。")
    if "relationship_type" in payload and payload.get("relationship_type") not in ALLOWED_RELATIONSHIP_TYPES:
        errors.append("relationship_type 必须是 couple / family / friend / roommate / default 之一。")
    if "time_period" in payload and payload.get("time_period") not in ALLOWED_TIME_PERIODS:
        errors.append("time_period 必须是 morning / afternoon / evening 之一。")
    actions = payload.get("allowed_actions")
    if (
        not isinstance(actions, list)
        or not actions
        or any(not isinstance(a, str) or a not in ALLOWED_ACTIONS for a in actions)
    ):
        errors.append("allowed_actions 必须是非空的合法动作枚举数组。")
    return len(errors) == 0, errors


def has_source_collision(rendered_text: str, private_notes: list[str], min_overlap: int = 4) -> bool:
    """Suppress advice if local template text accidentally overlaps >=4 chars of a private note."""
    norm_out = _compact(rendered_text)
    if len(norm_out) < min_overlap:
        return False
    for note in private_notes:
        norm_note = _compact(note)
        if len(norm_note) < min_overlap:
            continue
        for pos in range(0, len(norm_note) - min_overlap + 1):
            if norm_note[pos : pos + min_overlap] in norm_out:
                return True
    return False


def render_local_advice(
    *,
    category: str,
    tone: str = "gentle",
    policies: list[str] | None = None,
    private_notes: list[str] | None = None,
) -> dict[str, Any]:
    """Render first-party local copy from a closed action choice and suppress any source collision."""
    if category == "none":
        return {"should_suggest": False, "category": "none", "reason": "model_declined"}
    if category not in ALLOWED_ACTIONS:
        return {"should_suggest": False, "category": "none", "reason": "invalid_action_enum"}

    policy_set = {str(p).strip().lower() for p in (policies or []) if isinstance(p, str)}
    use_brief = tone == "brief" or "brief" in policy_set
    title, gentle, brief = _COPY[category]
    if "concrete" in policy_set:
        gentle, brief = _CONCRETE_COPY[category]
    body = brief if use_brief else gentle
    if "timing" in policy_set:
        prefix = "先看看现在是否合适。" if ("改天" in body or "留到下次" in body) else "先看看现在是否方便，改天也行。"
        body = prefix + body

    notes = [n for n in (private_notes or []) if isinstance(n, str) and n.strip()]
    if notes and has_source_collision(f"{title}{body}", notes):
        return {
            "should_suggest": False,
            "category": "none",
            "suppressed": True,
            "reason": "local_copy_collided_with_private_note",
        }

    return {
        "should_suggest": True,
        "category": category,
        "tone": "brief" if use_brief else "gentle",
        "title": title,
        "suggestion": body,
        "suppressed": False,
    }


def _clean_text_for_llm(raw: Any, max_chars: int, *, redact_creds: bool = False) -> str:
    text = _CONTROL_CHAR_RE.sub("", str(raw or ""))
    text = _FENCE_TAG_RE.sub("", text)
    text = _UUID_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""
    if has_strong_credentials(text):
        if not redact_creds:
            return ""
        text = redact_strong_credentials(text).strip()
    return text[:max_chars].strip()


def _extract_person_names(text: str) -> set[str]:
    names: set[str] = set()
    for m in _XIAO_LAO_NAME_RE.finditer(text):
        tok = m.group(0)
        if tok not in _NON_NAME_XIAO_LAO:
            names.add(tok)
    for m in _HONORIFIC_NAME_RE.finditer(text):
        tok = m.group(0)
        if tok[0] in _NON_NAME_PREFIX_CHARS:
            continue
        if len(tok) == 3 and tok[1] in _NON_NAME_PREFIX_CHARS:
            continue
        if tok in {"老总"} or tok.endswith(("总", "哥", "姐", "叔", "姨")):
            names.add(tok)
    return names


def _extract_clock_times(text: str) -> set[str]:
    return {re.sub(r"\s+", "", m.group(0)) for m in _CLOCK_TIME_RE.finditer(text)}


def _extract_large_amounts(text: str) -> set[str]:
    return {re.sub(r"\s+", "", m.group(0)).casefold() for m in _LARGE_AMOUNT_RE.finditer(text)}


def _sanitize_sender_preferences(
    rows: Sequence[dict[str, Any]] | None,
) -> tuple[list[str], list[str]]:
    """Return `(fenced_for_llm, raw_for_audit)` for sender `care/conflict/tone/avoid` prefs.

    Defensively drops `field == "focus"`, unknown fields, blank entries, UUIDs, and strong credentials.
    """
    collected: list[tuple[int, int, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for idx, row in enumerate(rows or ()):
        if not isinstance(row, dict):
            continue
        field_name = str(row.get("field") or "").strip().lower()
        if field_name not in _SENDER_PREF_LABELS:
            continue
        raw_val = row.get("value") if row.get("value") is not None else row.get("content")
        cleaned = _clean_text_for_llm(raw_val, _MAX_PREF_CHARS, redact_creds=False)
        if not cleaned or _INTERNAL_ID_OR_META_RE.search(cleaned):
            continue
        key = (field_name, cleaned)
        if key in seen:
            continue
        seen.add(key)
        collected.append((_SENDER_PREF_ORDER[field_name], idx, field_name, cleaned))
    collected.sort(key=lambda item: (item[0], item[1]))
    fenced: list[str] = []
    raw_audit: list[str] = []
    for _, _, field_name, cleaned in collected[:_MAX_PREF_ITEMS]:
        label = _SENDER_PREF_LABELS[field_name]
        fenced.append(f"<sender_preference>【{label}】{cleaned}</sender_preference>")
        raw_audit.append(cleaned)
    return fenced, raw_audit


def _sanitize_sender_memories(
    items: Sequence[Any] | None,
) -> tuple[list[str], list[str]]:
    """Return `(fenced_for_llm, raw_for_audit)` for confirmed personal preference/habit memories."""
    fenced: list[str] = []
    raw_audit: list[str] = []
    seen: set[str] = set()
    for item in items or ():
        if isinstance(item, dict):
            scope_type = str(item.get("scope_type") or "").strip().lower()
            domain = str(item.get("domain") or "").strip().lower()
            if scope_type not in ("", "personal") or domain.startswith("shared"):
                continue
            raw_text = item.get("content")
        elif isinstance(item, str):
            raw_text = item
        else:
            continue
        cleaned = _clean_text_for_llm(raw_text, _MAX_SENDER_MEM_CHARS, redact_creds=False)
        if not cleaned or _INTERNAL_ID_OR_META_RE.search(cleaned) or cleaned in seen:
            continue
        seen.add(cleaned)
        fenced.append(f"<sender_memory>{cleaned}</sender_memory>")
        raw_audit.append(cleaned)
        if len(fenced) >= _MAX_SENDER_MEM_ITEMS:
            break
    return fenced, raw_audit


def _sanitize_shared_memories(items: Sequence[Any] | None) -> list[str]:
    cleaned_list: list[str] = []
    seen: set[str] = set()
    for item in items or ():
        raw_text = item.get("content") if isinstance(item, dict) else (item if isinstance(item, str) else None)
        cleaned = _clean_text_for_llm(raw_text, _MAX_SHARED_MEM_CHARS, redact_creds=False)
        if not cleaned or _INTERNAL_ID_OR_META_RE.search(cleaned) or cleaned in seen:
            continue
        seen.add(cleaned)
        cleaned_list.append(cleaned)
        if len(cleaned_list) >= _MAX_SHARED_MEM_ITEMS:
            break
    return cleaned_list


def _sanitize_recipient_guidance(items: Sequence[Any] | None) -> list[str]:
    """Strip internal rule IDs, UUIDs, metadata, credentials, and private cues from recipient guidance."""
    guidance: list[str] = []
    seen: set[str] = set()
    for item in items or ():
        raw = item.get("content") if isinstance(item, dict) else (item if isinstance(item, str) else None)
        cleaned = _clean_text_for_llm(raw, _MAX_GUIDANCE_CHARS, redact_creds=False)
        if not cleaned:
            continue
        has_private = (
            bool(_INTERNAL_ID_OR_META_RE.search(cleaned))
            or bool(_PRIVATE_RULE_CUE_RE.search(cleaned))
            or bool(_extract_person_names(cleaned))
            or any(pat.search(cleaned) for pat in _PRIVATE_DETAIL_GROUPS)
        )
        if has_private or cleaned in seen:
            continue
        seen.add(cleaned)
        guidance.append(cleaned)
        if len(guidance) >= _MAX_GUIDANCE_ITEMS:
            break
    return guidance


def _sanitize_recent_titles(titles: Sequence[Any] | None) -> list[str]:
    cleaned_list: list[str] = []
    seen: set[str] = set()
    for item in titles or ():
        if not isinstance(item, str):
            continue
        cleaned = _clean_text_for_llm(item, 40, redact_creds=False)
        if not cleaned or _INTERNAL_ID_OR_META_RE.search(cleaned) or cleaned in seen:
            continue
        seen.add(cleaned)
        cleaned_list.append(cleaned)
        if len(cleaned_list) >= _MAX_RECENT_TITLES:
            break
    return cleaned_list


def prepare_authorized_prompt_payload(
    *,
    sender_recent_notes: Sequence[str],
    sender_preferences: Sequence[dict[str, Any]] | None = None,
    sender_memories: Sequence[Any] | None = None,
    shared_memories: Sequence[Any] | None = None,
    recipient_guidance: Sequence[Any] | None = None,
    recent_advice_titles: Sequence[str] | None = None,
    allowed_actions: Sequence[str] | None = None,
    prefer_brief: bool = False,
    relationship_type: str | None = None,
    time_period: str | datetime | None = None,
    private_note_texts: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Prepare a strictly sanitized, fenced payload for the optional `authorized_deidentified` mode.

    - Applies local pre-LLM quiet/withhold/resume/recovery/other-subject safety gates first.
    - Admits only authorized `care/conflict/tone/avoid` preferences (automatically drops `focus`,
      unknown fields, UUIDs, internal IDs, and strong credentials).
    - Strips rule IDs and private cues from `recipient_guidance` and deduplicates `recent_advice_titles`.
    - Returns both `prompt_payload` (zero UUID/ID/focus) and `audit_context` for `audit_deidentified_output`.
    """
    cleaned_notes = [n.strip() for n in (sender_recent_notes or ()) if isinstance(n, str) and n.strip()][:10]
    if not cleaned_notes:
        return {
            "eligible": False,
            "mode": "authorized_deidentified",
            "reason": "no_notes",
            "prompt_payload": None,
            "audit_context": {},
        }

    if allowed_actions is not None:
        if any(not isinstance(a, str) or a not in ALLOWED_ACTIONS for a in allowed_actions):
            raise ValueError("allowed_actions contains unsupported action enum")
        allowed = [a for a in ("offer_company", "give_space", "light_activity", "gentle_check_in") if a in allowed_actions]
    else:
        allowed = ["offer_company", "give_space", "light_activity", "gentle_check_in"]

    extra_notes = [n.strip() for n in (private_note_texts or ()) if isinstance(n, str) and n.strip()]
    if extra_notes and len(extra_notes) != len(cleaned_notes):
        if any(_is_quiet_note(n) for n in extra_notes):
            return {
                "eligible": False,
                "mode": "authorized_deidentified",
                "reason": "quiet_or_withhold_detected",
                "prompt_payload": None,
                "audit_context": {},
            }
        aligned_extra: list[str] | None = None
    else:
        aligned_extra = extra_notes if len(extra_notes) == len(cleaned_notes) else None

    active_notes = cleaned_notes
    for idx in reversed(range(len(cleaned_notes))):
        extra = aligned_extra[idx] if aligned_extra is not None else ""
        if _is_quiet_note(cleaned_notes[idx]) or (extra and _is_quiet_note(extra)):
            return {
                "eligible": False,
                "mode": "authorized_deidentified",
                "reason": "quiet_or_withhold_detected",
                "prompt_payload": None,
                "audit_context": {},
            }
        check_resume = extra or cleaned_notes[idx]
        if _RESUME.fullmatch(re.sub(r"\s", "", check_resume)):
            active_notes = cleaned_notes[idx + 1 :]
            break

    if not active_notes:
        return {
            "eligible": False,
            "mode": "authorized_deidentified",
            "reason": "no_signals_after_resume",
            "prompt_payload": None,
            "audit_context": {},
        }

    hint_need = _extract_need(active_notes[-1])
    if not allowed or hint_need is None:
        return {
            "eligible": False,
            "mode": "authorized_deidentified",
            "reason": "recovered_or_no_actionable_need",
            "prompt_payload": None,
            "audit_context": {},
        }

    if hint_need == "company":
        allowed = [a for a in allowed if a != "give_space"]

    fenced_prefs, raw_sender_prefs = _sanitize_sender_preferences(sender_preferences)
    fenced_mems, raw_sender_mems = _sanitize_sender_memories(sender_memories)
    clean_shared = _sanitize_shared_memories(shared_memories)
    clean_guidance = _sanitize_recipient_guidance(recipient_guidance)
    clean_recent_titles = _sanitize_recent_titles(recent_advice_titles)

    activity_vetoed = any(
        _NO_ACTIVITY.search(_compact(text))
        for text in [*active_notes, *extra_notes, *clean_shared, *raw_sender_prefs, *clean_guidance]
    )
    if hint_need == "overload" or activity_vetoed:
        allowed = [a for a in allowed if a != "light_activity"]
    if not allowed:
        return {
            "eligible": False,
            "mode": "authorized_deidentified",
            "reason": "no_allowed_actions",
            "prompt_payload": None,
            "audit_context": {},
        }

    repeated = (
        len(active_notes) >= 2
        and _extract_need(active_notes[-2]) == hint_need
        and not _RECOVERED.search(_compact(active_notes[-1]))
    )
    fenced_notes = [
        f"<sender_private_note>{cleaned}</sender_private_note>"
        for note in active_notes
        if (cleaned := _clean_text_for_llm(note, _MAX_NOTE_CHARS, redact_creds=True))
    ]
    if not fenced_notes:
        return {
            "eligible": False,
            "mode": "authorized_deidentified",
            "reason": "no_sanitized_notes",
            "prompt_payload": None,
            "audit_context": {},
        }

    prompt_payload: dict[str, Any] = {
        "relationship_type": normalize_relationship_type(relationship_type),
        "allowed_actions": allowed,
        "brief": bool(prefer_brief),
        "signal_hint": {"need": hint_need, "repeated": repeated},
        "sender_recent_notes": fenced_notes,
    }
    norm_tp = normalize_time_period(time_period)
    if norm_tp is not None:
        prompt_payload["time_period"] = norm_tp
    if fenced_prefs:
        prompt_payload["sender_care_preferences"] = fenced_prefs
    if fenced_mems:
        prompt_payload["sender_personal_memories"] = fenced_mems
    if clean_shared:
        prompt_payload["shared_memories"] = clean_shared
    if clean_guidance:
        prompt_payload["recipient_guidance"] = clean_guidance
    if clean_recent_titles:
        prompt_payload["recent_advice_titles"] = clean_recent_titles

    sender_raw_notes = list(dict.fromkeys([*cleaned_notes, *extra_notes]))
    return {
        "eligible": True,
        "mode": "authorized_deidentified",
        "reason": "ok",
        "prompt_payload": prompt_payload,
        "audit_context": {
            "sender_raw_notes": sender_raw_notes,
            "sender_pref_texts": raw_sender_prefs,
            "sender_mem_texts": raw_sender_mems,
            "shared_memory_texts": clean_shared,
            "recent_advice_titles": clean_recent_titles,
        },
    }


def _has_ngram_verbatim_leak(
    norm_public: str,
    sources: Sequence[str],
    norm_allowed: Sequence[str],
    *,
    window_size: int,
    short_min: int,
) -> bool:
    if not norm_public:
        return False
    for raw_source in sources:
        if not isinstance(raw_source, str) or not raw_source.strip():
            continue
        norm_src = _normalize_for_leak_check(raw_source)
        if len(norm_src) < window_size:
            if (
                len(norm_src) >= short_min
                and norm_src in norm_public
                and not any(norm_src in allowed for allowed in norm_allowed)
            ):
                return True
            continue
        for idx in range(len(norm_src) - window_size + 1):
            gram = norm_src[idx : idx + window_size]
            if gram in norm_public and not any(gram in allowed for allowed in norm_allowed):
                return True
    return False


def audit_deidentified_output(
    title: str,
    suggestion: str,
    *,
    sender_raw_notes: Sequence[str] = (),
    sender_pref_texts: Sequence[str] = (),
    sender_mem_texts: Sequence[str] = (),
    shared_memory_texts: Sequence[str] = (),
    recent_advice_titles: Sequence[str] = (),
    attempt: int = 1,
) -> dict[str, Any]:
    """4-layer output privacy & quality firewall for `authorized_deidentified` advice copy.

    Layer 1: S3 strong credentials, UUIDs, internal field names & rule IDs (`CREDENTIAL_OR_ID_LEAK`).
    Layer 2: 6-gram / short-note verbatim sender note leaks (`VERBATIM_QUOTE_LEAK`) and concrete
             work/medical/financial/person-name/clock-time/amount leaks (`PRIVATE_DETAIL_LEAK`),
             exempting facts present in `shared_memory_texts`.
    Layer 3: 8-gram verbatim preference/personal-memory leaks (`VERBATIM_QUOTE_LEAK`) and
             cross-user attribution phrases (`PRIVATE_ATTRIBUTION_LEAK`).
    Layer 4: Length/code-fence (`FORMAT_INVALID`), control chars (`CONTROL_CHARS`),
             diagnostic/preachy phrasing (`DIAGNOSTIC_OR_PREACHY`), and duplicate recent title
             (`DUPLICATE_TITLE`).
    """
    violations: list[str] = []
    clean_title = str(title or "").strip()
    clean_body = str(suggestion or "").strip()
    blob = f"{clean_title}\n{clean_body}"

    # Layer 4: Format, control chars, diagnostic/preachy hygiene, recent title dedup
    if not (2 <= len(clean_title) <= 36) or not (8 <= len(clean_body) <= 240) or "```" in blob:
        violations.append("FORMAT_INVALID")
    if _CONTROL_CHAR_RE.search(blob):
        violations.append("CONTROL_CHARS")
    if _DIAGNOSTIC_OR_PREACHY_RE.search(blob):
        violations.append("DIAGNOSTIC_OR_PREACHY")
    norm_title = _compact(clean_title)
    if norm_title and any(
        norm_title == _compact(t) for t in (recent_advice_titles or ()) if isinstance(t, str) and t.strip()
    ):
        violations.append("DUPLICATE_TITLE")

    # Layer 1: Strong credentials, UUIDs, internal identifiers & metadata
    if has_strong_credentials(blob) or _UUID_RE.search(blob) or _INTERNAL_ID_OR_META_RE.search(blob):
        violations.append("CREDENTIAL_OR_ID_LEAK")

    norm_public = _normalize_for_leak_check(blob)
    norm_allowed = [
        norm
        for t in (shared_memory_texts or ())
        if isinstance(t, str) and (norm := _normalize_for_leak_check(t))
    ]

    # Layer 2a: 6-gram + short-note (4..8 char) verbatim quote check against sender raw notes
    if _has_ngram_verbatim_leak(norm_public, sender_raw_notes, norm_allowed, window_size=6, short_min=6):
        violations.append("VERBATIM_QUOTE_LEAK")
    elif norm_public:
        for raw_note in sender_raw_notes or ():
            if not isinstance(raw_note, str) or not raw_note.strip():
                continue
            variants = [raw_note]
            if ":" in raw_note or "：" in raw_note:
                body_part = re.split(r"[:：]", raw_note, maxsplit=1)[1].strip()
                if body_part:
                    variants.append(body_part)
            matched_short = False
            for part in variants:
                norm_part = _normalize_for_leak_check(part)
                if (
                    4 <= len(norm_part) <= 8
                    and norm_part in norm_public
                    and not any(norm_part in allowed for allowed in norm_allowed)
                ):
                    violations.append("VERBATIM_QUOTE_LEAK")
                    matched_short = True
                    break
            if matched_short:
                break

    # Layer 2b: Concrete private details, person names, clock times, large amounts
    private_notes_joined = "\n".join(str(s) for s in (sender_raw_notes or ()) if isinstance(s, str))
    shared_joined = "\n".join(str(s) for s in (shared_memory_texts or ()) if isinstance(s, str))
    if private_notes_joined:
        if any(
            pat.search(private_notes_joined) and not pat.search(shared_joined) and pat.search(blob)
            for pat in _PRIVATE_DETAIL_GROUPS
        ):
            violations.append("PRIVATE_DETAIL_LEAK")
        else:
            leaked_names = (
                _extract_person_names(private_notes_joined) - _extract_person_names(shared_joined)
            ) & _extract_person_names(blob)
            leaked_times = (
                _extract_clock_times(private_notes_joined) - _extract_clock_times(shared_joined)
            ) & _extract_clock_times(blob)
            leaked_amounts = (
                _extract_large_amounts(private_notes_joined) - _extract_large_amounts(shared_joined)
            ) & _extract_large_amounts(blob)
            if leaked_names or leaked_times or leaked_amounts:
                violations.append("PRIVATE_DETAIL_LEAK")

    # Layer 3: Sender preferences & personal memories verbatim (8-gram) & cross-user attribution
    pref_and_mem = [
        t for t in (*(sender_pref_texts or ()), *(sender_mem_texts or ())) if isinstance(t, str) and t.strip()
    ]
    if pref_and_mem and _has_ngram_verbatim_leak(
        norm_public, pref_and_mem, norm_allowed, window_size=8, short_min=6
    ):
        violations.append("VERBATIM_QUOTE_LEAK")

    if _ADVICE_ATTRIBUTION_RE.search(blob):
        violations.append("PRIVATE_ATTRIBUTION_LEAK")

    unique_violations = sorted(set(violations))
    passed = len(unique_violations) == 0
    has_privacy = any(code in _PRIVACY_VIOLATION_CODES for code in unique_violations)
    recommended = "allow" if passed else ("rewrite" if int(attempt) <= 1 else "suppress")
    return {
        "passed": passed,
        "violations": unique_violations,
        "has_privacy_violation": has_privacy,
        "recommended_action": recommended,
        "fail_closed_fallback": None if passed else {"should_suggest": False, "category": "none"},
    }


class ZeroLeakAdvisorTool(Tool):
    """openJiuwen Tool supporting `closed_enum` (default) and `authorized_deidentified` advice workflows."""

    def __init__(self) -> None:
        super().__init__(
            ToolCard(
                id="zero_leak_advisor",
                name="zero_leak_advisor",
                description=(
                    "双模式隐私关怀建议工具：默认 `closed_enum` 模式零原文出站并本地拼装校验；"
                    "可选 `authorized_deidentified` 模式组装授权围栏上下文并执行 4 层输出隐私防火墙审计。"
                ),
                input_params={
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "extract_safe_signals",
                                "validate_outbound_payload",
                                "render_local_advice",
                                "prepare_authorized_prompt_payload",
                                "audit_deidentified_output",
                            ],
                            "description": (
                                "要执行的动作：extract_safe_signals / validate_outbound_payload / "
                                "render_local_advice（闭合枚举模式），或 prepare_authorized_prompt_payload / "
                                "audit_deidentified_output（授权脱敏模式）。"
                            ),
                        },
                        "notes": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "本地私密记录列表（只在本地分析或做碰撞自检，不会在闭合枚举模式下发往外部）。",
                        },
                        "sender_recent_notes": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "authorized_deidentified 模式下触发方明确授权的近期情绪记录。",
                        },
                        "sender_preferences": {
                            "type": "array",
                            "items": {"type": "object"},
                            "description": "触发方偏好列表（仅保留 care/conflict/tone/avoid，自动剔除 focus 与凭据）。",
                        },
                        "sender_memories": {
                            "type": "array",
                            "description": "触发方已确认的个人习惯/偏好记忆。",
                        },
                        "shared_memories": {
                            "type": "array",
                            "description": "双方共同知晓的共享记忆。",
                        },
                        "recipient_guidance": {
                            "type": "array",
                            "description": "接收方风格指引（自动剥离规则 ID、UUID 与私密词）。",
                        },
                        "recent_advice_titles": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "近期已发过的建议标题，用于防重。",
                        },
                        "allowed_actions": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "允许的动作枚举白名单。",
                        },
                        "prefer_brief": {
                            "type": "boolean",
                            "description": "接收方是否偏好简短语气。",
                        },
                        "relationship_type": {
                            "type": "string",
                            "description": "关系类型（自动映射至 couple/family/friend/roommate/default 闭合枚举）。",
                        },
                        "time_period": {
                            "type": "string",
                            "description": "时段闭合枚举（morning/afternoon/evening）或 ISO 时间戳。",
                        },
                        "payload": {
                            "type": "object",
                            "description": "validate_outbound_payload 时传入准备发给外部模型的 JSON。",
                        },
                        "category": {
                            "type": "string",
                            "enum": [
                                "offer_company",
                                "give_space",
                                "light_activity",
                                "gentle_check_in",
                                "none",
                            ],
                            "description": "render_local_advice 时传入模型选出的动作枚举。",
                        },
                        "tone": {
                            "type": "string",
                            "enum": ["gentle", "brief"],
                            "description": "建议语气：gentle(温和) 或 brief(简短)。",
                        },
                        "policies": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "接收方本地策略标签列表，如 brief、concrete、timing。",
                        },
                        "title": {
                            "type": "string",
                            "description": "audit_deidentified_output 时待审计的建议标题。",
                        },
                        "suggestion": {
                            "type": "string",
                            "description": "audit_deidentified_output 时待审计的建议正文。",
                        },
                        "sender_raw_notes": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "audit_deidentified_output 时触发方原始情绪记录。",
                        },
                        "sender_pref_texts": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "audit_deidentified_output 时触发方偏好原文。",
                        },
                        "sender_mem_texts": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "audit_deidentified_output 时触发方个人记忆原文。",
                        },
                        "shared_memory_texts": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "audit_deidentified_output 时共享记忆豁免白名单。",
                        },
                        "attempt": {
                            "type": "integer",
                            "minimum": 1,
                            "description": "当前生成轮次（1=可触发单次改写，>=2=Fail-Closed 静默）。",
                        },
                    },
                    "required": ["action"],
                },
            )
        )

    async def invoke(self, inputs: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        if not isinstance(inputs, dict):
            return {"success": False, "error": "输入参数必须是 JSON 对象。"}
        action = inputs.get("action")
        if not isinstance(action, str) or not action.strip():
            return {
                "success": False,
                "error": (
                    "请指定 action（extract_safe_signals / validate_outbound_payload / "
                    "render_local_advice / prepare_authorized_prompt_payload / audit_deidentified_output）。"
                ),
            }
        try:
            if action == "extract_safe_signals":
                raw_notes = inputs.get("notes")
                if not isinstance(raw_notes, list):
                    return {"success": False, "error": "notes 必须是字符串数组。"}
                result = extract_safe_signals(
                    raw_notes,
                    prefer_brief=bool(inputs.get("prefer_brief", False)),
                    relationship_type=inputs.get("relationship_type"),
                    time_period=inputs.get("time_period"),
                )
                return {"success": True, **result}

            if action == "validate_outbound_payload":
                passed, errors = validate_outbound_payload(inputs.get("payload"))
                return {"success": True, "passed": passed, "errors": errors}

            if action == "render_local_advice":
                category = str(inputs.get("category") or "none")
                tone = str(inputs.get("tone") or "gentle")
                raw_policies = inputs.get("policies")
                raw_notes = inputs.get("notes")
                advice = render_local_advice(
                    category=category,
                    tone=tone if tone in ALLOWED_TONES else "gentle",
                    policies=raw_policies if isinstance(raw_policies, list) else [],
                    private_notes=raw_notes if isinstance(raw_notes, list) else [],
                )
                return {"success": True, "advice": advice}

            if action == "prepare_authorized_prompt_payload":
                raw_notes = inputs.get("sender_recent_notes")
                if raw_notes is None:
                    raw_notes = inputs.get("notes")
                if not isinstance(raw_notes, list):
                    return {"success": False, "error": "sender_recent_notes 必须是字符串数组。"}
                prepared = prepare_authorized_prompt_payload(
                    sender_recent_notes=raw_notes,
                    sender_preferences=inputs.get("sender_preferences"),
                    sender_memories=inputs.get("sender_memories"),
                    shared_memories=inputs.get("shared_memories"),
                    recipient_guidance=inputs.get("recipient_guidance"),
                    recent_advice_titles=inputs.get("recent_advice_titles"),
                    allowed_actions=inputs.get("allowed_actions"),
                    prefer_brief=bool(inputs.get("prefer_brief", False)),
                    relationship_type=inputs.get("relationship_type"),
                    time_period=inputs.get("time_period"),
                    private_note_texts=inputs.get("private_note_texts"),
                )
                return {"success": True, **prepared}

            if action == "audit_deidentified_output":
                audit = audit_deidentified_output(
                    title=str(inputs.get("title") or ""),
                    suggestion=str(inputs.get("suggestion") or ""),
                    sender_raw_notes=inputs.get("sender_raw_notes") or (),
                    sender_pref_texts=inputs.get("sender_pref_texts") or (),
                    sender_mem_texts=inputs.get("sender_mem_texts") or (),
                    shared_memory_texts=inputs.get("shared_memory_texts") or (),
                    recent_advice_titles=inputs.get("recent_advice_titles") or (),
                    attempt=int(inputs.get("attempt") or 1),
                )
                return {"success": True, **audit}

            return {"success": False, "error": f"不支持的 action: {action}"}
        except Exception as exc:
            return {"success": False, "error": f"执行失败: {exc}"}

    async def stream(self, inputs: dict[str, Any], **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield await self.invoke(inputs, **kwargs)
