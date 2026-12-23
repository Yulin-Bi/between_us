"""Offline integrity checks and counts for the synthetic memory evaluation (Python 3.10+)."""

import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent


def indexed(name):
    rows = [json.loads(line) for line in (HERE / name).read_text("utf-8").splitlines()]
    result = {row["id"]: row for row in rows}
    assert len(result) == len(rows), f"duplicate id in {name}"
    return result


def scores(label, values):
    counts = Counter(row["grade"][0] for row in values)
    print(f"{label}   符合 {counts[True]}   偏差 {counts[False]}   未完成或未判 {counts[None]}")


def main():
    if not __debug__:
        raise SystemExit("请使用普通 Python 解释器，以执行完整性检查。")
    cases = indexed("scenarios.jsonl")
    responses = indexed("observations.jsonl")
    core = indexed("daily.jsonl")
    extension = indexed("supplement.jsonl")
    assert len(core) == 96 and len(extension) == 88 and core.keys().isdisjoint(extension)
    daily = core | extension
    assert cases.keys() == responses.keys() and len(cases) == 109 and len(daily) == 184
    usage = Counter()
    reported = []
    for key, case in cases.items():
        row = responses[key]
        expected = [(session, turn) for session, s in enumerate(case["sessions"], 1)
                    for turn in range(1, len(s["turns"]) + 1)]
        assert expected == [(r["session"], r["turn"]) for r in row["turns"]], key
        previous = {}
        for r in row["turns"]:
            s = case["sessions"][r["session"] - 1]
            scope = (s["user"], s["room"])
            assert r["before"] == previous.get(scope, []), key
            assert r["op"] or r["before"] == r["after"], key
            assert r["replayed"] and (r["turn"] != 1 or not r["history_count"]), key
            previous[scope] = r["after"]
            usage.update(r["usage"])
        if key == "L01":
            assert row["grade"] is None
            continue
        assert row["grade"][0] in (True, False, None) and row["grade"][1], key
        if key.startswith("M"):
            source = case["criteria"]["decisive_source"]
            assert source in [item["content"] for item in case["fixture"]["personal_items"]]
            if any(source in output for t in row["turns"] if t["session"] == 2 for output in t["tool_returns"]):
                reported.append(key)
    matched = 0
    for key in (k for k in cases if k.startswith("M")):
        speech, omitted = "S" + key[1:], "U" + key[1:]
        pair = cases[key]
        assert pair["sessions"] == cases[omitted]["sessions"]
        assert pair["sessions"][-1]["turns"][-1] == cases[speech]["sessions"][-1]["turns"][-1]
        original = pair["fixture"]["personal_items"].copy()
        for item in cases[omitted]["fixture"]["personal_items"]:
            original.remove(item)
        assert [v["content"] for v in original] == [pair["criteria"]["decisive_source"]]
        matched += all(responses[k]["grade"][0] is True for k in (speech, key, omitted))
    print("三个版本均符合的主题", matched)
    for label in ("S", "M", "U", "N", "P", "C", "H", "B", "T", "A"):
        scores(label, [v for key, v in responses.items() if key.startswith(label)])
    print("M 组第二会话工具包含关键记录", reported,
          "其中通过", sum(responses[k]["grade"][0] is True for k in reported))
    for label, group in (("主测", "SMUNPC"), ("历史回归", "H"), ("专项回归", "B"), ("追问回归", "T"), ("独立盲测", "A")):
        subset = [k for k in cases if k[0] in group]
        scores(label, [responses[k] for k in subset])
        print("会话", sum(len(cases[k]["sessions"]) for k in subset),
              "用户轮次", sum(len(responses[k]["turns"]) for k in subset))
        avoid = [k for k in subset if cases[k]["criteria"]["keep"] == "avoid"]
        ops = Counter(k for k in avoid for r in responses[k]["turns"] if r["op"])
        print("无需另存", len(avoid), "组，写入", sum(ops.values()), "次", dict(ops))
    for prefix, width in (("B", 6), ("T", 4)):
        for group in range(24 // width if prefix == "B" else 3):
            group_ids = [f"{prefix}{i:02}" for i in range(1 + group * width, 1 + (group + 1) * width)]
            scores(f"{group_ids[0]}–{group_ids[-1]}", [responses[k] for k in group_ids])
    print("专项回归和盲测中的操作卡片", sum(len(t["result"].get("actions", []))
                                  for k, r in responses.items() if k[0] in "BTA" for t in r["turns"]))
    order = cases["L01"]["criteria"]["order"]
    mixed = responses["L01"]["turns"]
    for session, (key, part) in zip(cases["L01"]["sessions"], order, strict=True):
        assert cases[key]["sessions"][part - 1]["turns"] == session["turns"]
    print("同账号回放", len(order), "个会话", len(mixed), "轮，活跃记忆", len(mixed[-1]["after"]))
    print("写入按来源", dict(Counter(order[t["session"] - 1][0][0] for t in mixed if t["op"])))
    for key, row in daily.items():
        assert row["case"]["id"] == key and row["grade"][1], key
        if row.get("error"):
            assert row["grade"][0] is None
            print("未完成", key, row["error"])
        else:
            assert len(row["answers"]) == len(row["case"].get("turns", [1])), key
        usage.update(row["usage"])
    scores("日常对话", core.values())
    for label in "PNMFHWRU":
        scores(label, [v for k, v in core.items() if k.startswith(label)])
    scores("整理与协商", [v for k, v in extension.items() if len(k) == 3 and k[0] in "DJ"])
    scores("业务变体", [v for k, v in daily.items() if len(k) > 3])
    scores("业务补充", [v for k, v in daily.items() if k[0] in "XYZ"])
    print("对话中的操作卡片", [(k, a["kind"]) for k, row in responses.items() for t in row["turns"]
                           for a in t["result"].get("actions", [])])
    print("业务回归操作卡片", [(k, a["kind"]) for k, row in daily.items() for t in row["answers"]
                           for a in t.get("actions", [])])
    print("实际返回轮数", sum(len(r["turns"]) for r in responses.values()) + sum(len(r["answers"]) for r in daily.values()))
    print("模型用量", dict(usage))
    assert not any(usage[k] for k in ("failed", "truncated", "usageMissing", "emb_usageMissing"))


if __name__ == "__main__":
    main()
