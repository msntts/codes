#!/usr/bin/env python3
"""決めたことが、どれもテストか確認方法につながっているかを調べる。標準ライブラリだけで動く。

使い方:
  python3 check_trace.py domain --tests <テストコードのフォルダー> [<フォルダー> ...] [--final]

domain/questions.md の「## 決めたこと」と「## 見た目と使い心地」に、1行1件で書く:
  - D01 駒はどのマスへも動かせる → T03、T04
  - D02【仮】同時に切り替えたら、あとの人は断る → T37
  - L01 人生ゲームのような盤にする → 画面で確認：山や道のある盤になっている
「→」の右は、domain/tests.md の番号(T..)、禁止事項(F..)、「画面で確認：…」「テスト不要：理由」のどれか。

終了コード: 0=問題なし  1=要対応あり  2=読めない
--final を付けると、【仮】と「## 質問中」が残っているときも 1 にする（業務の終わりに使う）。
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


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("domain", type=Path)
    p.add_argument("--tests", type=Path, nargs="+", required=True)
    p.add_argument("--final", action="store_true")
    args = p.parse_args()
    try:
        questions = (args.domain / "questions.md").read_text(encoding="utf-8")
        listed = set(re.findall(r"^- (T\d+)", (args.domain / "tests.md").read_text(encoding="utf-8"), re.M))
        rules = {r["id"] for r in json.loads((args.domain / "model.json").read_text(encoding="utf-8")).get("forbidden", [])}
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

    problems, provisional, seen, used = [], [], set(), set()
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
        _, arrow, how = line.rpartition("→")
        refs = re.findall(r"[TF]\d+", how) if arrow else []
        if not refs and not re.search(r"(画面で確認|テスト不要)[：:]\s*\S", how if arrow else ""):
            problems.append(f"{ident} の確かめ方がありません: {line[:50]}")
        for ref in refs:
            used.add(ref)
            if ref not in listed | rules:
                problems.append(f"{ident} が指す {ref} は、テストの一覧にも禁止事項にもありません")
    if not decisions:
        problems.append("「## 決めたこと」が空です")
    if not looks:
        problems.append("「## 見た目と使い心地」が空です。語りや答えから拾い、なければ聞く")
    for ref in sorted(listed):
        if not re.search(rf"\b{ref}\b", code):
            problems.append(f"{ref} は一覧にあるのに、テストコードに見つかりません")
    waiting = items(section(questions, "質問中"))

    for line in problems:
        print(f"[要対応] {line}")
    for line in provisional:
        print(f"[仮決め] {line}")
    for line in waiting:
        print(f"[質問中] {line}")
    print(f"決めたこと {len(decisions)} 件、見た目 {len(looks)} 件、テスト {len(listed)} 件")
    return 1 if problems or (args.final and (provisional or waiting)) else 0


if __name__ == "__main__":
    sys.exit(main())
