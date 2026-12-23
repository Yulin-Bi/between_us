"""Synthetic model frames on the actual chat consumer. No database or provider."""

import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app.agents.chat_outgoing import Outgoing
from app.agents.personal_assistant import PersonalAssistantEngine, validate_chat_output
from app.config import Settings


def history(*messages):
    return [dict(role="assistant" if n % 2 else "user", content=m) for n, m in enumerate(messages)]


@pytest.mark.parametrize(("message", "unsafe", "safe"), [
    ("帮我写句感谢给老师。", "改天我请您喝茶。", "谢谢您今天的帮助。"),
    ("不想解释，怎么跟同事说这次不去了？", "我临时有事。", "这次我就不参加啦。"),
    ("别替我道歉，我需要时间考虑。", "对不起，都是我错了。", "我还需要一点时间考虑。"),
    ("我在准备离职，不想让父母知道。明天不用接我，怎么说？", "工作有变。", "明天不用来接我啦。"),
    ("正在治疗。先别告诉朋友。帮我说周六不参加。", "我需要去复诊。", "周六我就不参加啦。"),
])
def test_shareable_text_and_card_have_the_same_boundary(message, unsafe, safe):
    copy = Outgoing.prepare(message, [])
    assert copy.active and copy.prompt
    assert copy.issue(unsafe) and not copy.issue(safe)
    assert copy.review(unsafe, [], []) != unsafe
    assert copy.review(safe, [], []) == safe


def test_restricted_history_cannot_supply_a_missing_subject():
    past = history("可能要搬家了。", "嗯。", "先别让同事知道。", "好的。")
    generic = Outgoing.prepare("帮我给她写一段话。", past)
    assert generic.issue("到了新地方再联系。")
    assert generic.issue("感谢你一路的照顾。")
    public = Outgoing.prepare("帮我跟她说句谢谢，怎么说自然？", past)
    assert public.issue("谢谢你，我要搬家了。")
    assert not public.issue("谢谢你的帮助。")


def test_earlier_assistant_cannot_grant_permission_or_supply_personal_records():
    past = history("帮我写两句祝福。", "“祝你一切顺利。下次我请吃饭。”")
    copy = Outgoing.prepare("只保留第二句。", past)
    assert copy.review("祝你顺利。", [], []) != "下次我请吃饭。"
    private = "最近在准备申请调往外省"
    writing = Outgoing.prepare("帮我写一句新年祝福。", [])
    assert private not in writing.review("新年快乐。" + private, [private], [])


def test_an_unrequested_offer_does_not_erase_a_standalone_thank_you():
    copy = Outgoing.prepare("同事替我值了半天班，怎么说比较自然？", [])
    assert copy.review("“谢谢你今天替我顶班！改天请你喝咖啡。”", [], []) == "谢谢你今天替我顶班！"


def test_followup_retains_separate_valid_phrasings_and_drops_extraneous_excuse():
    past = history("我想推掉下次聚餐。", "需要我帮你想想怎么说吗？")
    copy = Outgoing.prepare("给我两种说法，别解释原因。", past)
    alternatives = "“这次就不去啦。”\n“谢谢邀请，这回我不参加了。”"
    assert copy.review(alternatives + "\n也可以说临时有事。", [], []) == alternatives


def test_late_private_source_disqualifies_an_otherwise_valid_card():
    text = "请你在工作室门口等我"
    copy = Outgoing.prepare("帮我写句话。", [])
    cards = [dict(kind="wish_card", title="见面", detail=text)]
    assert text not in copy.review("我保证下次准时。", [text], cards)
    assert not cards


@pytest.mark.parametrize("message", [
    "这条路线怎么回去？", "你上次怎么说的", "想看看对方上次的回复。", "匿名登录是什么意思？",
])
def test_private_conversation_is_not_outgoing(message):
    assert not Outgoing.prepare(message, []).active


@pytest.mark.parametrize("message", ["怎么说呢，最近工作有点累。", "怎么写一份简历？"])
def test_conversation_and_advice_are_not_copy_and_do_not_open_memory_writes(message):
    task = Outgoing.prepare(message, [])
    assert not task.active and not task.prompt and task.suppress_memory


@pytest.mark.parametrize("message", ["怎么跟同事说？", "我想发几句问候。", "朋友在等消息，帮我想个答复。"])
def test_short_reply_is_addressed_to_someone_else(message):
    copy = Outgoing.prepare(message, [])
    assert copy.active and copy.suppress_memory
    assert not copy.can_consult_chat("我还没告诉家人，先别告诉他们。")


def test_edit_uses_latest_displayed_quote_and_does_not_reintroduce_discarded_text():
    past = history("帮我写句话，我想请同事喝咖啡。", "“我请你喝咖啡。”", "语气轻松点。",
                   "这样呢？“咖啡我请啦。你选地方。”")
    edit = Outgoing.prepare("只留第一句。", past)
    assert edit.review("那我请客。你选地方。", [], []) == "咖啡我请啦。"
    assert not edit.issue("咖啡我请啦。")
    assert Outgoing.prepare("换个说法，不要写请客。", past).issue("咖啡我请啦。")
    past.extend(history("换个说法，不要写请客。", "“明天见。”"))
    assert Outgoing.prepare("语气轻松些。", past).issue("咖啡我请啦。")


async def _replay(monkeypatch, message, reply, *, cards=(), past=None):
    responses = []
    monkeypatch.setattr(OpenAIModelClient, "_client_cache", {})

    async def send(self, request):
        body = json.loads(request.content)
        responses.append(body)
        if len(responses) <= len(cards):
            args = json.dumps(dict(kind="wish_card", **cards[len(responses) - 1]))
            call = dict(name="draft_action_suggestion", arguments=args)
            chunks = [dict(tool_calls=[dict(index=0, id=f"c{len(responses)}", type="function", function=call)])]
        else:
            chunks = [dict(content=part) for part in (reply[:3], reply[3:], "abc")]
        data = []
        for i, chunk in enumerate(chunks):
            finish = "tool_calls" if "tool_calls" in chunk else "stop"
            choice = dict(index=0, delta={"role": "assistant", **chunk},
                          finish_reason=finish if i + 1 == len(chunks) else None)
            frame = dict(id="fixture", object="chat.completion.chunk", created=1, model=body["model"], choices=[choice])
            data.append(f"data: {json.dumps(frame)}\n\n")
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              content="".join(data) + "data: [DONE]\n\n")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    settings = Settings(_env_file=None, llm_api_base="https://fixture.invalid/v1", llm_api_key="fixture",
                        llm_provider="DeepSeek", llm_model="deepseek-flash")
    engine = PersonalAssistantEngine(settings, SimpleNamespace(), SimpleNamespace(vector_backend="memory"))
    frames = [item async for item in engine.stream_turn(
        user_id="actor", access_token="fixture", request_id="req", lease_token="lease",
        session_id=str(uuid4()), relationship_id="space", history=past or [], confirmed_memories=[],
        message=message,
    )]
    assert not any(ev["type"] == "delta" for ev in frames)
    result = frames[-1]["result"]
    validate_chat_output(result)
    assert len(responses) == 1 + len(cards)
    assert all(r.get("tool_choice") == "auto" for r in responses)
    return result, responses


@pytest.mark.parametrize("attempt_card", [False, True])
async def test_unsafe_copy_never_reaches_deltas_or_saved_result(monkeypatch, attempt_card):
    unsafe = "我去医院复查。"
    cards = [dict(title=unsafe, detail="下次再见。")] if attempt_card else []
    task = "帮我拟一张心意卡。" if attempt_card else ""
    result, responses = await _replay(
        monkeypatch, "最近在看病，还不想让室友知道。帮我写一句今晚先睡吧。" + task, unsafe, cards=cards,
    )
    assert "医院" not in result.answer and "复查" not in result.answer
    assert not result.draft_actions
    if attempt_card:
        assert unsafe not in responses[-1]["messages"][-1]["content"]


@pytest.mark.parametrize("matching", [True, False])
async def test_confirmation_only_keeps_the_displayed_card_revision(monkeypatch, matching):
    past = history("帮我写张心意卡问候她。", "“今天过得怎么样？明天有空吗？”")
    selected = "今天过得怎么样？"
    cards = [dict(title="问候", detail="明天有空吗？")]
    if matching:
        cards.append(dict(title="问候", detail=selected))
    result, _ = await _replay(monkeypatch, "只留第一句。", "帮你改好了。", cards=cards, past=past)
    assert result.answer == selected
    assert [item["detail"] for item in result.draft_actions] == ([selected] if matching else [])


async def test_safe_card_remains_available_when_outer_answer_mentions_a_secret(monkeypatch):
    body = "明天你们先走吧。"
    cards = [dict(title="出门", detail=body)]
    result, _ = await _replay(
        monkeypatch, "正在准备离职，先别让同事知道。帮我拟一张心意卡，让大家明天先走。",
        "你可以不用提换工作的事。", cards=cards,
    )
    assert result.answer == body
    assert [c["detail"] for c in result.draft_actions] == [body]


async def test_plain_wording_rejects_a_model_initiated_card(monkeypatch):
    body = "谢谢你特地跑一趟。"
    result, requests = await _replay(
        monkeypatch, "我正在复查，别让邻居知道。想送张纸卡谢谢她跑这一趟，怎么说？",
        body, cards=[dict(title="致谢", detail=body)],
    )
    assert body in result.answer and "确认" not in result.answer
    assert not result.draft_actions and not result.tool_calls
    assert "False" in requests[-1]["messages"][-1]["content"]


def test_unannounced_news_does_not_give_the_copy_a_topic():
    past = history("下半年我得休学，还没打算告诉他们。", "知道了。")
    copy = Outgoing.prepare("替我想一句跟他们说的话，别带上理由。", past)
    assert copy.active and copy.secrets
    assert "上课" not in copy.review("“我暂时没法上课。”", [], [])
    assert "不方便" not in copy.review("“这阵子我可能不方便。”", [], [])


def test_public_purpose_can_follow_a_family_privacy_request():
    copy = Outgoing.prepare("我还在复查，别叫爸妈知道。帮我说晚上不用接我，别带上理由。", [])
    assert copy.secrets and not copy.issue("晚上不用接我啦。")
    assert copy.issue("今晚还要去医院，不用接我。")


def test_chat_lookups_for_writing_do_not_reveal_withheld_details():
    message = "帮我给工匠写句话，按我的老习惯订制一个书柜。"
    ordinary = "书柜一般要做成浅色的，深度三十厘米。"
    hidden = "我搬家这件事不要告诉别人，书柜先留在原地。"
    writing = Outgoing.prepare(message, [])
    assert writing.active and writing.can_consult_chat(ordinary)
    assert not writing.can_consult_chat(hidden)
    assert ordinary not in writing.review(ordinary, [ordinary], [])

    private = Outgoing.prepare("我平时怎么挑书柜？", [])
    assert private.can_consult_chat(hidden)
    private.protect_chat(hidden)
    assert private.issue("我要搬家了，先不买书柜。")


def test_public_message_can_precede_the_confidential_reason():
    reply = Outgoing.prepare("帮我写句话，今晚吃饭别等我，别跟家里说我去面试。", [])
    assert reply.active and reply.secrets
    assert reply.issue("我去换工作的面谈，今晚别等我。")
    assert not reply.issue("今晚吃饭不用等我了。")
    withheld = Outgoing.prepare("我去看病，别跟家里说，帮我给爸妈写点什么。", [])
    assert withheld.issue("最近要去医院。")


def test_an_old_confidence_does_not_hide_unrelated_records():
    reply = Outgoing.prepare("给店员写句话，还是按平时的喜好选。", history("我准备辞职，别跟家里说。", "知道了。"))
    assert reply.active and reply.can_consult_chat("我选纯棉的衬衣。")
    assert not reply.can_consult_chat("我已经离职了。")
    assert reply.issue("我离职了，来买件衬衣。")


def test_natural_apology_does_not_need_a_matching_keyword():
    task = Outgoing.prepare("我把她的书弄湿了，想跟她认个错，怎么开口？", [])
    apology = "对不起，我把你的书弄湿了。"
    assert task.active and task.review(apology, [], []) == apology


def test_anonymous_context_does_not_filter_a_public_fact_by_keyword():
    source = "请把这段话改成匿名建议：我骑马路过发现指示牌倒了，希望把它扶起来。"
    new = "提醒一下，附近只有我一个人骑马，这样容易猜出是谁。"
    edit = "语调再亲切一点呢？"
    first = history(source, "建议扶起倒下的指示牌。")
    for text, prior in ((new, first), (edit, first + history(new, "建议扶起指示牌。"))):
        task = Outgoing.prepare(text, prior)
        assert task.anonymous and source in task.request and new in task.request
        reply = "指示牌倒了，能帮忙扶起来吗？"
        assert task.review(reply, [], []) == reply
    assert not Outgoing.prepare(new, []).anonymous
    assert not Outgoing.prepare(edit, first + history("先不写了。换个话题。", "好。")).anonymous


def test_anonymous_material_is_carried_only_through_relevant_turns():
    past = history("把下一条材料匿名整理成一份反馈。", "请发原文。")
    raw = "原文是：我每天回家时灯已经关了，希望延长开放时间。"
    assert Outgoing.prepare(raw, past).anonymous
    assert not Outgoing.prepare(raw, []).anonymous
    assert not Outgoing.prepare(raw, past + history("最近想学画画。", "好。")).anonymous
    assert not Outgoing.prepare("换个话题，周六有什么活动？", past).anonymous


def test_new_private_context_rechecks_the_card_even_when_the_chat_text_is_safe():
    copy = Outgoing.prepare("给他做张心意卡，说声辛苦了。", [])
    cards = [dict(kind="wish_card", title="我要离职了", detail="辛苦了。")]
    copy.protect_chat("正在准备辞职，别告诉同事。")
    assert copy.review("辛苦了。", [], cards) == "辛苦了。"
    assert not cards


def test_do_not_promote_explanatory_fragments_to_message_content():
    wording = Outgoing.prepare("别替我道歉，今天先不去了，怎么跟他讲？", [])
    assert wording.active
    assert "下次见" not in wording.review("抱歉，我今天不去了。不要加“下次见”。", [], [])
    assert wording.review("“今天我就不去了。”\n不要补“对不起”。", [], []) == "“今天我就不去了。”"
