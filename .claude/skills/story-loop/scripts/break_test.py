#!/usr/bin/env python3
"""実装をわざと壊し、テストが気づくかを調べる。標準ライブラリだけで動く。

使い方（git のリポジトリのフォルダーで）:
  python3 break_test.py domain/breakages.json

breakages.json:
  {"command": "pnpm --filter core test", "timeout": 60,
   "breakages": [{"name": "切り替えで前の年度の履歴が消える", "for": "F2",
                  "file": "src/service.ts", "find": "元のコード", "replace": "壊したコード"}]}

ファイルを1つずつ書き換えて command を動かし、終わったら必ず元に戻す。
戻せなくなる事故を防ぐため、コミットしていない変更があるファイルは壊さない。
承認済みの禁止事項(approved.json)ごとに、"for" がその番号の壊し方を1つ以上求める。

終了コード: 0=すべて気づいた  1=気づかなかったものがある  2=試験が成り立たない
"""
import json
import subprocess
import sys
from pathlib import Path


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    path = Path(sys.argv[1])
    spec = json.loads(path.read_text(encoding="utf-8"))
    breakages = spec["breakages"]
    approved = path.with_name("approved.json")
    rules = json.loads(approved.read_text(encoding="utf-8"))["forbidden"] if approved.is_file() else []
    missing = [r["id"] for r in rules if not any(b.get("for") == r["id"] for b in breakages)]
    errors = [f"承認済みの禁止事項 {i} の壊し方がありません" for i in missing]
    for b in breakages:
        file = Path(b["file"])
        if not file.is_file():
            errors.append(f"{b['name']}: ファイルがありません {file}")
            continue
        count = file.read_bytes().decode("utf-8").count(b["find"])
        if count != 1 or b["find"] == b["replace"]:
            errors.append(f"{b['name']}: find が {count} か所あります（1か所だけに当たるようにする）")
    for file in sorted({b["file"] for b in breakages}):
        git = subprocess.run(["git", "status", "--porcelain", "--ignored", "--", file], capture_output=True, text=True)
        if git.returncode or git.stdout.strip():
            errors.append(f"{file}: コミットしていない変更があるか、git で管理していません")
    if errors:
        print("\n".join(f"[試験できない] {e}" for e in errors))
        return 2

    def run():
        """0=合格 1=失敗。時間切れも、異常に気づいたとみなす"""
        try:
            return subprocess.run(spec["command"], shell=True, capture_output=True, timeout=spec.get("timeout", 60)).returncode
        except subprocess.TimeoutExpired:
            return -1

    if run() != 0:
        print("[試験できない] 壊す前からテストが失敗しています")
        return 2
    missed = 0
    for b in breakages:
        file = Path(b["file"])
        original = file.read_bytes()
        try:
            file.write_bytes(original.decode("utf-8").replace(b["find"], b["replace"]).encode("utf-8"))
            caught = run() != 0
        finally:
            file.write_bytes(original)
        missed += not caught
        print(f"{'気づいた　　　' if caught else '気づかなかった'} {b['name']}", flush=True)
    if run() != 0:
        print("[試験できない] 元に戻したあとのテストが失敗しました。git diff を確かめる")
        return 2
    print(f"{len(breakages)} 件中 {len(breakages) - missed} 件に気づいた")
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
