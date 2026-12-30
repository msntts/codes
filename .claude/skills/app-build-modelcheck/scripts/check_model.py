#!/usr/bin/env python3
"""業務モデル(JSON)を総当たりで調べる小さな検査器。標準ライブラリだけで動く。

使い方:
  python3 check_model.py domain/model.json [--approved domain/approved.json]
                         [--root .] [--json] [--limit 200000]
  --approved を省くと、モデルと同じフォルダーの approved.json を使う。
  引用を公開しないときは、出典を同じフォルダーの sources.json に {"A1": {"file":…, "quote":…}} の形で分けて置ける。
  --json の paths は、テストにする手順。1手ごとに期待する状態が付く。

終了コード: 0=問題なし  1=要対応あり  2=モデルの書式が不正、または調べきれなかった
"""
import argparse
import json
import re
import sys
from collections import deque
from pathlib import Path

ORIGINS = {"story", "document", "code", "answer", "fact", "policy", "decision"}
COMMON_POLICIES = Path(__file__).resolve().parents[2] / "story-decide" / "references" / "policies.md"
TRIAL_LIMIT = 3_000_000  # 効き目の検査で調べる状態の数の目安。これを超える大きさなら調べずに知らせる


def as_list(value):
    return value if isinstance(value, list) else [value]


def matches(state, cond):
    return all(state[k] in as_list(v) for k, v in cond.items())


def squash(text):
    return re.sub(r"\s+", "", text)


def user_words(text, origin):
    """利用者の言葉だけを取り出す。AI が書いた見出し、質問、まとめを出典にしないため。
    語り(story)は最初の「## 」より前、答え(answer)は「> 」で始まる行だけ。"""
    lines = text.splitlines()
    if origin == "story":
        end = next((i for i, line in enumerate(lines) if line.startswith("## ")), len(lines))
        return "\n".join(line for line in lines[:end] if not line.startswith("#"))
    if origin == "answer":
        return "\n".join(line.lstrip()[1:] for line in lines if line.lstrip().startswith(">"))
    return text


def basis_error(origin, source, folder):
    """事実、方針、判断の根拠が、書いてある場所に本当にあるか。問題がなければ None"""
    if origin == "fact":
        return None if str(source.get("check") or "").strip() else "事実は、source の check に、どう確かめたかを書いてください"
    ident = str(source.get("id") or "")
    if origin == "policy":
        places = {"P": (COMMON_POLICIES, "- "), "S": (folder / "policies.md", "- ")}
    else:
        spec = folder / "spec.md"
        if not spec.is_file():
            spec = folder / "questions.md"  # story-decide と分ける前の形
        places = {"J": (folder / "decisions.md", "## "), "D": (spec, "- "), "L": (spec, "- ")}
    if not re.fullmatch(r"[A-Z]\d+", ident) or ident[0] not in places:
        return f"source の id は {'、'.join(k + '..' for k in places)} のどれかにしてください"
    file, mark = places[ident[0]]
    if not file.is_file() or not re.search(rf"^{mark}{ident}(?!\d)", file.read_text(encoding="utf-8"), re.M):
        return f"{ident} が {file.name} にありません"
    if origin == "policy" and not str(source.get("why") or "").strip():
        return "方針は、source の why に、どう当てはめたかを書いてください"
    return None


def validate(model, root, folder):
    errors = []
    variables = model.get("variables") or {}
    if not variables:
        errors.append("variables が空です")
    for name, spec in variables.items():
        if spec.get("initial") not in spec.get("values", []):
            errors.append(f"変数「{name}」の initial が values にありません")

    def check_cond(where, cond, single=False):
        for var, value in cond.items():
            if var not in variables:
                errors.append(f"{where}: 未定義の変数「{var}」")
                continue
            if single and isinstance(value, list):
                errors.append(f"{where}: set の値は1つだけにしてください「{var}」")
                continue
            for v in as_list(value):
                if v not in variables[var].get("values", []):
                    errors.append(f"{where}: 「{var}」に値「{v}」はありません")

    def check_source(where, item):
        origin = item.get("origin")
        if origin not in ORIGINS:
            errors.append(f"{where}: 根拠がありません。origin は {'、'.join(sorted(ORIGINS))} のどれか。なければ spec.md に決めたことを足し、decision にする")
            return
        source = item.get("source") or {}
        if origin in ("fact", "policy", "decision"):
            problem = basis_error(origin, source, folder)
            if problem:
                errors.append(f"{where}: {problem}")
            return
        file, quote = source.get("file"), source.get("quote")
        if not file or not quote or not squash(quote):
            errors.append(f"{where}: 出典(file と quote)がありません")
            return
        path = root / file
        if not path.is_file():
            errors.append(f"{where}: 出典ファイルがありません: {file}")
            return
        text = path.read_text(encoding="utf-8")
        if squash(quote) not in squash(text):
            errors.append(f"{where}: 引用が {file} の原文と一致しません:「{quote}」")
        elif squash(quote) not in squash(user_words(text, origin)):
            errors.append(f"{where}: 引用が利用者の言葉ではありません（AI が書いた部分です）:「{quote}」")

    seen = set()
    for kind in ("actions", "forbidden"):
        for item in model.get(kind, []):
            ident = item.get("id")
            where = f"{kind}:{ident}"
            if not ident or ident in seen:
                errors.append(f"{where}: id がないか重複しています")
            seen.add(ident)
            if not item.get("text"):
                errors.append(f"{where}: text がありません")
            check_cond(where, item.get("when", {}))
            if kind == "actions":
                if not item.get("set"):
                    errors.append(f"{where}: set がありません")
                check_cond(where, item.get("set", {}), single=True)
            elif not item.get("when"):
                errors.append(f"{where}: when がありません")
            check_source(where, item)
    for i, cond in enumerate(model.get("ends", [])):
        check_cond(f"ends[{i}]", cond)
    if not model.get("actions"):
        errors.append("actions が空です")
    return errors


def explore(model, limit):
    names = list(model["variables"])
    initial = tuple(model["variables"][n]["initial"] for n in names)
    parent = {initial: None}
    queue = deque([initial])
    fired, stuck = {}, []
    while queue:
        key = queue.popleft()
        state = dict(zip(names, key))
        enabled = [a for a in model["actions"] if matches(state, a.get("when", {}))]
        if not enabled and not any(matches(state, c) for c in model.get("ends", [])):
            stuck.append(key)
        for action in enabled:
            fired.setdefault(action["id"], key)
            nxt = tuple({**state, **action["set"]}[n] for n in names)
            if nxt not in parent:
                if len(parent) >= limit:
                    return names, parent, fired, stuck, False
                parent[nxt] = (key, action)
                queue.append(nxt)
    return names, parent, fired, stuck, True


def endless(model, names, parent, stuck):
    """操作は続くのに、終わり方(ends)へ着けない状態。行き止まりへ進める状態は、行き止まりとして報告するので除く"""
    if not model.get("ends"):
        return []
    before = {key: [] for key in parent}
    good = set(stuck)
    for key in parent:
        state = dict(zip(names, key))
        if any(matches(state, c) for c in model["ends"]):
            good.add(key)
        for a in model["actions"]:
            if matches(state, a.get("when", {})):
                before[tuple({**state, **a["set"]}[n] for n in names)].append(key)
    queue = deque(good)
    while queue:
        for key in before[queue.popleft()]:
            if key not in good:
                good.add(key)
                queue.append(key)
    return [key for key in parent if key not in good]


def weakened(model):
    """操作の条件か変更を1つだけ外したモデルを、外した所の説明と一緒に順に返す"""
    for i, action in enumerate(model["actions"]):
        for part, label in (("when", "条件"), ("set", "変更")):
            for var in action.get(part, {}):
                changed = {**action, part: {k: v for k, v in action[part].items() if k != var}}
                yield (f"{action['id']} の{label}「{var}」",
                       {**model, "actions": model["actions"][:i] + [changed] + model["actions"][i + 1:]})


def breakers(model, rules, limit):
    """禁止事項ごとに、1つ外すと破れる所を集める。1つもなければ、その検査は何も守っていない"""
    found = {rule["id"]: [] for rule in rules}
    for where, trial in weakened(model) if rules else ():
        names, parent, _, _, _ = explore(trial, limit)
        states = [dict(zip(names, k)) for k in parent]
        for rule in rules:
            if any(matches(s, rule["when"]) for s in states):
                found[rule["id"]].append(where)
    return found


def test_paths(model, names, parent):
    """テストにする手順。操作を1つずつ、続けて行える操作の組、禁止事項まであと一歩の状態を通る。"""
    order = {key: i for i, key in enumerate(parent)}
    goals = {}  # 操作の並び -> (手順, 通すもの)

    def add(steps, label):
        goals.setdefault(tuple(s["action"] for s in steps), (steps, []))[1].append(label)

    def then(key, action):
        return tuple({**dict(zip(names, key)), **action["set"]}[n] for n in names)

    def step(key, action):
        return {"action": action["id"], "text": action["text"], "after": dict(zip(names, then(key, action)))}

    seen = set()
    for key in order:
        state = dict(zip(names, key))
        for a in (a for a in model["actions"] if matches(state, a.get("when", {}))):
            if a["id"] not in seen:
                seen.add(a["id"])
                add(steps_to(names, parent, key) + [step(key, a)], a["id"])
            after = then(key, a)
            for b in model["actions"]:
                pair = f"{a['id']}→{b['id']}"
                if pair not in seen and matches(dict(zip(names, after)), b.get("when", {})):
                    seen.add(pair)
                    add(steps_to(names, parent, key) + [step(key, a), step(after, b)], pair)
    for rule in model.get("forbidden", []):
        for var in rule["when"]:
            rest = {k: v for k, v in rule["when"].items() if k != var}
            near = next((k for k in order if matches(dict(zip(names, k)), rest)), None)
            if near is not None and parent[near] is not None:
                add(steps_to(names, parent, near), f"{rule['id']} まであと一歩（{var}）")
    # 長い手順の途中で確かめられるものは、まとめる
    result = []
    for ids in sorted(goals, key=len, reverse=True):
        longer = next((r for r in result if tuple(s["action"] for s in r["steps"][:len(ids)]) == ids), None)
        if longer:
            longer["covers"] += goals[ids][1]
        else:
            result.append({"covers": goals[ids][1], "steps": goals[ids][0]})
    return result[::-1]


def steps_to(names, parent, key):
    steps = []
    while parent[key] is not None:
        prev, action = parent[key]
        steps.append({"action": action["id"], "text": action["text"],
                      "after": dict(zip(names, key))})
        key = prev
    return steps[::-1]


def check(model, approved, limit):
    names, parent, fired, stuck, complete = explore(model, limit)
    states = [dict(zip(names, k)) for k in parent]
    keys = list(parent)
    result = {"states": len(parent), "complete": complete, "violations": [], "vacuous": [],
              "ineffective": [], "breakers": {}, "untested": [],
              "unused_actions": [], "stuck": [], "endless": [], "approval": [], "no_rules": [],
              "paths": test_paths(model, names, parent)}
    if not model.get("forbidden"):
        result["no_rules"].append("禁止事項が1つもありません。検査できるのは操作の抜けだけです")

    held = []
    for rule in model.get("forbidden", []):
        hit = next((k for k, s in zip(keys, states) if matches(s, rule["when"])), None)
        if hit is not None:
            result["violations"].append({"id": rule["id"], "text": rule["text"],
                                         "steps": steps_to(names, parent, hit)})
            continue
        never = [v for v, val in rule["when"].items()
                 if not any(s[v] in as_list(val) for s in states)]
        if never:
            result["vacuous"].append({"id": rule["id"], "text": rule["text"],
                                      "never_happens": never})
        else:
            held.append(rule)
    trials = sum(len(a.get("when", {})) + len(a["set"]) for a in model["actions"])
    if held and complete and len(parent) * trials > TRIAL_LIMIT:
        result["untested"].append(f"モデルが大きく、禁止事項の効き目を調べていません（{len(parent)} 状態 × {trials} 通り）。業務を分けて小さくする")
    elif complete:
        result["breakers"] = breakers(model, held, limit)
        result["ineffective"] = [{"id": r["id"], "text": r["text"]} for r in held if not result["breakers"][r["id"]]]
    for action in model["actions"]:
        if action["id"] not in fired:
            result["unused_actions"].append({"id": action["id"], "text": action["text"]})
    for key in stuck:
        result["stuck"].append({"state": dict(zip(names, key)),
                                "steps": steps_to(names, parent, key)})
    if complete:
        lost = endless(model, names, parent, stuck)
        if lost:  # 1つ目が、いちばん短い手順で着く状態
            result["endless"].append({"count": len(lost), "state": dict(zip(names, lost[0])),
                                      "steps": steps_to(names, parent, lost[0])})
    current = {r["id"]: r for r in model.get("forbidden", [])}
    for rule in (approved or {}).get("forbidden", []):
        now = current.get(rule["id"])
        if now is None:
            result["approval"].append(f"承認済みの禁止事項 {rule['id']} が消えています: {rule['text']}")
        elif now["when"] != rule["when"] or now["text"] != rule["text"]:
            result["approval"].append(f"承認済みの禁止事項 {rule['id']} が書き換わっています: {rule['text']}")
    return result


def story(steps):
    return " → ".join(s["text"] for s in steps) or "(最初の状態)"


def report(r):
    print(f"調べた状態の数: {r['states']}" + ("" if r["complete"] else "（上限に達し、調べきれていません）"))
    for v in r["violations"]:
        print(f"[違反] {v['id']} {v['text']}\n  手順: {story(v['steps'])}")
    for v in r["vacuous"]:
        print(f"[空振り] {v['id']} {v['text']}\n  一度も起きない条件: {', '.join(v['never_happens'])}")
    for v in r["ineffective"]:
        print(f"[効き目なし] {v['id']} {v['text']}\n  操作の条件や変更をどれか1つ外しても、一度も破れない")
    for line in r["untested"]:
        print(f"[効き目を未調査] {line}")
    for a in r["unused_actions"]:
        print(f"[使われない操作] {a['id']} {a['text']}")
    for s in r["stuck"]:
        print(f"[行き止まり] {s['state']}\n  手順: {story(s['steps'])}")
    for s in r["endless"]:
        print(f"[終われない] {s['state']} など {s['count']} 状態。操作は続くが、終わり方(ends)に着けない\n  手順: {story(s['steps'])}")
    for line in r["approval"]:
        print(f"[承認が必要] {line}")
    for line in r["no_rules"]:
        print(f"[ルールなし] {line}")
    for ident, places in r["breakers"].items():
        if places:
            print(f"{ident} を守っている所: {'、'.join(places)}")
    print(f"テストにする手順: {len(r['paths'])} 本（--json で詳細）")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("model")
    p.add_argument("--approved")
    p.add_argument("--root", default=".")
    p.add_argument("--json", action="store_true")
    p.add_argument("--limit", type=int, default=200000)
    args = p.parse_args()
    beside = Path(args.model).with_name("approved.json")
    if not args.approved and beside.is_file():
        args.approved = str(beside)
    try:
        model = json.loads(Path(args.model).read_text(encoding="utf-8"))
        sources = Path(args.model).with_name("sources.json")
        if sources.is_file():
            quotes = json.loads(sources.read_text(encoding="utf-8"))
            for item in model.get("actions", []) + model.get("forbidden", []):
                if "source" not in item and item.get("id") in quotes:
                    item["source"] = quotes[item["id"]]
        approved = json.loads(Path(args.approved).read_text(encoding="utf-8")) if args.approved else None
    except (OSError, json.JSONDecodeError) as e:
        print(f"[読み込みエラー] {e}", file=sys.stderr)
        return 2
    errors = validate(model, Path(args.root), Path(args.model).resolve().parent)
    if errors:
        for e in errors:
            print(f"[書式エラー] {e}", file=sys.stderr)
        return 2
    result = check(model, approved, args.limit)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        report(result)
    if not result["complete"]:
        return 2
    bad = ("violations", "vacuous", "ineffective", "untested", "unused_actions", "stuck", "endless", "approval", "no_rules")
    return 1 if any(result[k] for k in bad) else 0


if __name__ == "__main__":
    sys.exit(main())
