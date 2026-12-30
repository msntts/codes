#!/usr/bin/env python3
"""決めたことが、どれもテストか確認方法につながっているかを調べる。標準ライブラリだけで動く。

使い方:
  python3 check_trace.py domain --tests <テストコードのフォルダー> [<フォルダー> ...] [--final]

domain/spec.md の「## 決めたこと」「## 見た目と使い心地」と、domain/tests.md の「## 確かめ方」を突き合わせる:
  spec.md   - D01 駒はどのマスへも動かせる
              - 理由：線は目安で、順番を縛るものではないため
  tests.md  - D01 → T03、T04
            - L01 → 画面で確認：山や道のある盤になっている
spec.md がなければ、分割前の形の questions.md を読む。確かめ方は、決めたことと同じ行に書く:
  - D01 駒はどのマスへも動かせる → T03、T04
「→」の右は、domain/tests.md の番号(T..)、禁止事項(F..)、「画面で確認：…」「テスト不要：理由」のどれか。

終了コード: 0=問題なし  1=要対応あり  2=読めない
「## 現行の機能」には、作り直すアプリの機能を1行1件で書く。新しく作るときは「- 対象外：新しく作る」とだけ書く:
  - K01 文字の色を選ぶ → 残す：D05
  - K02 表示のオンオフボタン → 無くす：常に流すため

--final を付けると、次のものが残っているときも 1 にする（業務の終わりと、公開の前に使う）。
  「## 質問中」、書いていない「## 現行の機能」、作り直しなのに無い model-current.json
【仮】と、decisions.md の自信の低い判断は、見返すために並べるだけで、止めない。
model.json がなければ、禁止事項の番号は approved.json だけから読む。
"""
import argparse
import json
import re
import sys
from pathlib import Path

SKIP = {"node_modules", "dist", "dist-demo", ".git", ".venv", "test-results"}


def section(text, title):
    m = re.search(rf"^## {re.escape(title)}[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1) if m else ""


def items(text):
    return [line[2:].strip() for line in text.splitlines() if line.startswith("- ")]


def checks(text):
    """tests.md の「## 確かめ方」を {番号: →の右} にする。同じ番号が2度あれば、つなげる"""
    found = {}
    for line in items(section(text, "確かめ方")):
        left, _, how = line.partition("→")
        ident = re.match(r"([A-Z]\d+)", left)
        ident = ident.group(1) if ident else left.strip()
        found[ident] = f"{found.get(ident, '')} {how}".strip()
    return found


def has_reason(text, ident):
    """決めたことの下の、字下げした行に「理由：」があるか"""
    m = re.search(rf"^- {ident}(?!\d)[^\n]*\n((?:[ \t]+[^\n]*(?:\n|\Z))*)", text + "\n", re.M)
    return bool(m and re.search(r"理由[：:]\s*\S", m.group(1)))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("domain", type=Path)
    p.add_argument("--tests", type=Path, nargs="+", required=True)
    p.add_argument("--final", action="store_true")
    args = p.parse_args()
    try:
        split = (args.domain / "spec.md").is_file()
        questions = (args.domain / ("spec.md" if split else "questions.md")).read_text(encoding="utf-8")
        tests = (args.domain / "tests.md").read_text(encoding="utf-8")
        listed = set(re.findall(r"^- (T\d+)", tests, re.M))
        rules = set()
        for name in ("model.json", "approved.json"):
            if (args.domain / name).is_file():
                rules |= {r["id"] for r in json.loads((args.domain / name).read_text(encoding="utf-8")).get("forbidden", [])}
        notes = args.domain / "decisions.md"
        judged = re.findall(r"^## (J\d+[^\n]*)\n(.*?)(?=^## |\Z)", notes.read_text(encoding="utf-8"), re.M | re.S) if notes.is_file() else []
        code = ""
        for root in args.tests:
            if not root.is_dir():
                raise OSError(f"テストのフォルダーがありません: {root}")
            for f in sorted(root.rglob("*")):
                if f.is_file() and not SKIP & set(f.parts) and re.search(r"test|spec|e2e|contract", str(f), re.I):
                    code += f.read_text(encoding="utf-8", errors="ignore")
    except (OSError, json.JSONDecodeError) as e:
        print(f"[読み込みエラー] {e}", file=sys.stderr)
        return 2

    problems, provisional, seen = [], [], set()
    ways = checks(tests) if split else {}
    decisions = items(section(questions, "決めたこと"))
    looks = items(section(questions, "見た目と使い心地"))
    for line in decisions + looks:
        m = re.match(r"([DL]\d+)", line)
        if not m:
            problems.append(f"番号がありません: {line[:50]}")
            continue
        ident = m.group(1)
        if ident in seen:
            problems.append(f"{ident} が重複しています")
        seen.add(ident)
        if "【仮】" in line:
            provisional.append(line)
        if split:
            arrow = how = ways.pop(ident, "")
            if ident[0] == "D" and not has_reason(section(questions, "決めたこと"), ident):
                problems.append(f"{ident} に理由がありません: {line[:50]}")
        else:
            _, arrow, how = line.rpartition("→")
        refs = re.findall(r"[TF]\d+", how) if arrow else []
        if not refs and not re.search(r"(画面で確認|テスト不要)[：:]\s*\S", how if arrow else ""):
            problems.append(f"{ident} の確かめ方がありません: {line[:50]}")
        for ref in refs:
            if ref not in listed | rules:
                problems.append(f"{ident} が指す {ref} は、テストの一覧にも禁止事項にもありません")
    for ident in ways:
        problems.append(f"「## 確かめ方」の {ident} は、決めたことにも見た目にもないか、重複しています")
    if not decisions:
        problems.append("「## 決めたこと」が空です")
    if not looks:
        problems.append("「## 見た目と使い心地」が空です。話から拾い、なければ聞く")
    for ref in sorted(listed):
        # T01_… や T01コメント… のように、すぐ後ろに文字が続く名前も認める
        if not re.search(rf"(?<![A-Za-z0-9]){ref}(?!\d)", code):
            problems.append(f"{ref} は一覧にあるのに、テストコードに見つかりません")
    waiting = items(section(questions, "質問中"))

    unfinished = []
    doubtful = [title for title, body in judged if "自信：低い" in body and "見返し：まだ" in body]
    features = items(section(questions, "現行の機能"))
    if not features:
        unfinished.append("「## 現行の機能」がありません。作り直しなら機能を並べ、新しく作るなら「- 対象外：新しく作る」と書く")
    elif not features[0].startswith("対象外"):
        if (args.domain / "model.json").is_file() and not (args.domain / "model-current.json").is_file():
            unfinished.append("model-current.json がありません。現行コードを独立して読ませる手順が抜けています")
        for line in features:
            m = re.match(r"(K\d+)", line)
            ident = m.group(1) if m else line[:20]
            if not m or ident in seen:
                problems.append(f"現行の機能の番号がないか、重複しています: {line[:50]}")
            seen.add(ident)
            if "【仮】" in line:
                provisional.append(line)
            _, arrow, how = line.rpartition("→")
            if not arrow or not re.search(r"(残す|無くす)[：:]\s*\S", how):
                unfinished.append(f"{ident} を残すか無くすかが決まっていません: {line[:50]}")
            for ref in re.findall(r"[DLTF]\d+", how) if arrow else []:
                if ref not in seen | listed | rules:
                    problems.append(f"{ident} が指す {ref} がありません")

    for line in problems:
        print(f"[要対応] {line}")
    for line in unfinished:
        print(f"[終わる前に] {line}")
    for line in provisional:
        print(f"[仮決め] {line}")
    for line in doubtful:
        print(f"[見返す] {line}")
    for line in waiting:
        print(f"[質問中] {line}")
    print(f"決めたこと {len(decisions)} 件、見た目 {len(looks)} 件、テスト {len(listed)} 件、現行の機能 {len(features)} 件")
    return 1 if problems or (args.final and (waiting or unfinished)) else 0


if __name__ == "__main__":
    sys.exit(main())
