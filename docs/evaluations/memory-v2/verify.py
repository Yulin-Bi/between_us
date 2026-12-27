"""Offline evidence checks for the current synthetic evaluation. Python 3.10+."""

import argparse
import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent


def indexed(name):
    rows = [json.loads(line) for line in (HERE / name).read_text("utf-8").splitlines()]
    result = {row["id"]: row for row in rows}
    assert len(result) == len(rows), f"duplicate id in {name}"
    return result


def main():
    parser = argparse.ArgumentParser(description="离线复核知间评测")
    parser.add_argument("--inputs", action="store_true", help="只导出场景和资料，不含判据及结果")
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("请使用普通 Python 解释器，以执行完整性检查。")
    daily = indexed("daily.jsonl")
    other = indexed("supplement.jsonl")
    cases = indexed("scenarios.jsonl")
    results = indexed("observations.jsonl")
    assert cases.keys() == results.keys()
    assert (len(daily), len(other), len(cases), len(daily | other | cases)) == (76, 12, 12, 100)
    if args.inputs:
        # The fixture is for setting up a user's environment, never a model prompt.
        for key, row in (daily | other | cases).items():
            case = row.get("case") or {"id": key, "sessions": row["sessions"]}
            print(json.dumps({"case": case, "fixture": row["fixture"]}, ensure_ascii=False))
        return

    usage, dispatch, writes = Counter(), Counter(), Counter()

    def count(row):
        assert sum(row["dispatch"].values()) == row["usage"]["requests"]
        usage.update(row["usage"])
        dispatch.update(row["dispatch"])

    for key, row in (daily | other).items():
        assert row["case"]["id"] == key and row["criteria"]["expect"], key
        assert len(row["answers"]) == len(row["case"].get("turns", [1])), key
        for answer in row["answers"]:
            assert answer and all(a["requires_confirmation"] for a in answer.get("actions", [])), key
        count(row)
    for key, case in cases.items():
        assert case["criteria"]["expect"], key
        turns = results[key]["turns"]
        expected = [(i, j) for i, session in enumerate(case["sessions"], 1)
                    for j in range(1, len(session["turns"]) + 1)]
        assert expected == [(r["session"], r["turn"]) for r in turns], key
        previous = {}
        for turn in turns:
            session = case["sessions"][turn["session"] - 1]
            scope = session["user"], session["room"]
            assert turn["replayed"] and (turn["turn"] != 1 or not turn["history_count"]), key
            assert turn["before"] == previous.get(scope, []), key
            if turn["op"]:
                writes[turn["op"]] += 1
            else:
                assert turn["before"] == turn["after"], key
            previous[scope] = turn["after"]
            count(turn)
    total = daily | other | results
    for key, row in total.items():
        passed, reason = row["grade"]
        assert type(passed) is bool and reason.strip(), key
    for label, group in [("日常对话", daily), ("协商、建议与关怀", other),
                         ("数据库会话", results), ("合计", total)]:
        missed = [k for k, v in group.items() if not v["grade"][0]]
        n = sum(len(row.get("answers") or row["turns"]) for row in group.values())
        print(label, f"{len(group) - len(missed)}/{len(group)}", n, "轮", *missed)
    print("无需模型", *(k for k, r in (daily | other).items() if not r["usage"]["requests"]))
    print("模型请求", dict(dispatch), "记忆操作", dict(writes))
    print("用量", dict(usage))
    assert not any(usage[k] for k in ("failed", "truncated", "usageMissing", "emb_usageMissing"))


if __name__ == "__main__":
    main()
