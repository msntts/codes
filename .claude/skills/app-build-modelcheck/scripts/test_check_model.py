#!/usr/bin/env python3
"""検査器のテスト。使い方: python -X utf8 -B test_check_model.py"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import check_model as c

HERE = Path(__file__).parent


def act(ident, when, set_):
    return {"id": ident, "text": f"操作{ident}", "when": when, "set": set_, "origin": "fact"}


def model(values, actions, forbidden=(), ends=()):
    return {"variables": {k: {"values": v, "initial": v[0]} for k, v in values.items()},
            "actions": actions, "ends": list(ends),
            "forbidden": [{"id": f"F{i}", "text": "禁止", "when": w, "origin": "fact"} for i, w in enumerate(forbidden, 1)]}


def check(m):
    return c.check(m, None, 1000)


class Effect(unittest.TestCase):
    VALUES = {"送信": ["まだ", "待ち", "送れた"], "到達": ["まだ", "届いた"]}
    BAD = {"送信": "送れた", "到達": "まだ"}

    def test_1つの操作で両方決めると_変更を外したときだけ破れる(self):
        r = check(model(self.VALUES, [act("A1", {"送信": "まだ"}, {"送信": "送れた", "到達": "届いた"})], [self.BAD]))
        self.assertEqual(r["breakers"]["F1"], ["A1 の変更「到達」"])

    def test_分けて書けば_条件を外すと破れる(self):
        r = check(model(self.VALUES, [
            act("A1", {"送信": "まだ"}, {"送信": "待ち"}),
            act("A2", {"送信": "待ち"}, {"到達": "届いた"}),
            act("A3", {"送信": "待ち", "到達": "届いた"}, {"送信": "送れた"})], [self.BAD]))
        self.assertEqual(r["violations"], [])
        self.assertIn("A3 の条件「到達」", r["breakers"]["F1"])

    def test_どこを外しても破れないものを知らせる(self):
        r = check(model({"x": ["a", "b"], "y": ["c", "d"], "z": ["e", "f"]}, [
            act("A1", {"x": "a", "y": "c", "z": "e"}, {"x": "b"}),
            act("A2", {"x": "a", "y": "c", "z": "e"}, {"y": "d"}),
            act("A3", {"x": "a", "y": "c", "z": "e"}, {"z": "f"})], [{"x": "b", "y": "d", "z": "f"}]))
        self.assertEqual([v["id"] for v in r["ineffective"]], ["F1"])


class Endless(unittest.TestCase):
    VALUES = {"x": ["a", "b", "c", "完"]}
    LOOP = [act("A1", {"x": "a"}, {"x": "b"}), act("A2", {"x": "b"}, {"x": "c"}), act("A3", {"x": "c"}, {"x": "b"})]

    def test_往復し続けて終われない(self):
        r = check(model(self.VALUES, self.LOOP, ends=[{"x": "完"}]))
        self.assertEqual((r["stuck"], r["endless"][0]["count"]), ([], 3))

    def test_出口があれば問題ない(self):
        r = check(model(self.VALUES, self.LOOP + [act("A4", {"x": "c"}, {"x": "完"})], ends=[{"x": "完"}]))
        self.assertEqual((r["stuck"], r["endless"]), ([], []))

    def test_行き止まりは二重に報告しない(self):
        r = check(model(self.VALUES, [act("A1", {"x": "a"}, {"x": "b"})], ends=[{"x": "完"}]))
        self.assertEqual((len(r["stuck"]), r["endless"]), (1, []))


class Basis(unittest.TestCase):
    def errors(self, origin, source, **files):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for name, text in files.items():
                (root / f"{name}.md").write_text(text, encoding="utf-8")
            m = model({"x": ["a", "b"]}, [act("A1", {"x": "a"}, {"x": "b"})], ends=[{"x": "b"}])
            m["actions"][0].update(origin=origin, source=source)
            return c.validate(m, root, root)

    def test_根拠があれば通る(self):
        self.assertEqual(self.errors("fact", {"check": "通信は切れる"}), [])
        self.assertEqual(self.errors("policy", {"id": "P03", "why": "書いた文を残す"}), [])
        self.assertEqual(self.errors("policy", {"id": "S01", "why": "理由"}, policies="- S01 方針"), [])
        self.assertEqual(self.errors("decision", {"id": "J01"}, decisions="## J01 判断"), [])
        self.assertEqual(self.errors("decision", {"id": "D01"}, spec="- D01 決めた"), [])
        self.assertEqual(self.errors("decision", {"id": "D01"}, questions="- D01 決めた → T01"), [])

    def test_specがあれば_古いquestionsは根拠にならない(self):
        self.assertEqual(len(self.errors("decision", {"id": "D01"}, spec="- D02 別", questions="- D01 決めた → T01")), 1)

    def test_根拠がなければ書いた時点で止まる(self):
        for origin, source in (("guess", {}), ("fact", {}), ("policy", {"id": "P99", "why": "x"}), ("policy", {"id": "P03"}),
                               ("decision", {"id": "J01"}), ("decision", {"id": "P03"})):
            self.assertEqual(len(self.errors(origin, source, decisions="## J011 別の判断")), 1, (origin, source))


class Final(unittest.TestCase):
    def test_モデルがなくても動き_質問中だけが止める(self):
        base = ("## 決めたこと\n- D01【仮】a → T01\n- D02 b → F1\n## 見た目と使い心地\n- L01 a → T01\n"
                "## 現行の機能\n- 対象外：新しく作る\n")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "tests").mkdir()
            (root / "tests/a.txt").write_text("T01", encoding="utf-8")
            (root / "tests.md").write_text("- T01 a", encoding="utf-8")
            (root / "approved.json").write_text(json.dumps({"forbidden": [{"id": "F1"}]}), encoding="utf-8")
            (root / "decisions.md").write_text("## J01 迷い\n- 自信：低い\n- 見返し：まだ\n", encoding="utf-8")
            for extra, code in (("", 0), ("## 質問中\n- Q1 a\n", 1)):
                (root / "questions.md").write_text(base + extra, encoding="utf-8")
                done = subprocess.run([sys.executable, "-X", "utf8", HERE / "check_trace.py", root, "--tests", root / "tests", "--final"],
                                      capture_output=True)
                out = done.stdout.decode("utf-8")
                self.assertEqual(done.returncode, code, out)
                self.assertIn("[見返す] J01", out)


class Spec(unittest.TestCase):
    """決めたこと(spec.md)と、確かめ方(tests.md)を分けた形"""
    SPEC = ("## 決めたこと\n- D01【合意】a\n  - 理由：b\n- D02 c\n  - 理由：d\n"
            "## 見た目と使い心地\n- L01 a\n## 現行の機能\n- 対象外：新しく作る\n")
    TESTS = "- T01 a\n## 確かめ方\n- D01 → T01\n- D02 → テスト不要：理由\n- L01 → 画面で確認：a\n"

    def trace(self, spec, tests):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "tests").mkdir()
            (root / "tests/a.txt").write_text("T01", encoding="utf-8")
            (root / "spec.md").write_text(spec, encoding="utf-8")
            (root / "tests.md").write_text(tests, encoding="utf-8")
            done = subprocess.run([sys.executable, "-X", "utf8", HERE / "check_trace.py", root, "--tests", root / "tests", "--final"],
                                  capture_output=True)
            return done.returncode, done.stdout.decode("utf-8")

    def test_そろっていれば通る(self):
        code, out = self.trace(self.SPEC, self.TESTS)
        self.assertEqual(code, 0, out)

    def test_抜けを知らせる(self):
        for spec, tests, expected in (
                (self.SPEC.replace("  - 理由：d\n", ""), self.TESTS, "D02 に理由がありません"),
                (self.SPEC, self.TESTS.replace("- D01 → T01\n", ""), "D01 の確かめ方がありません"),
                (self.SPEC, self.TESTS.replace("D01 → T01", "D01 → T09"), "D01 が指す T09"),
                (self.SPEC, self.TESTS + "- D09 → T01\n", "「## 確かめ方」の D09"),
                (self.SPEC + "## 質問中\n- Q1 a\n", self.TESTS, "[質問中] Q1")):
            code, out = self.trace(spec, tests)
            self.assertEqual(code, 1, out)
            self.assertIn(expected, out)


if __name__ == "__main__":
    unittest.main()
