"""Static scan of src/bili2nb: every user-visible CJK string sits in the zh side of a t()/tr() pair,
and every English side is non-empty and CJK-free."""
import ast
from pathlib import Path

from bili2nb.i18n import has_cjk

SRC = Path(__file__).resolve().parents[2] / "src" / "bili2nb"
NAMES = {"t", "tr"}
# CJK that is intentionally NOT translated (not shown to the user as text of ours).
ALLOWED_FILES = {"i18n.py"}


def _strings(node):
    """All literal string pieces under node."""
    for n in ast.walk(node):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            yield n.value


def _is_pair(node):
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in NAMES
            and len(node.args) == 2 and not node.keywords)


def _walk(tree):
    """Yield (node, inside_zh_arg) for every node."""
    def rec(node, in_zh):
        yield node, in_zh
        if _is_pair(node):
            for a in node.args[:1]:
                yield from rec(a, True)
            for a in node.args[1:]:
                yield from rec(a, in_zh)
            yield from rec(node.func, in_zh)
            return
        for ch in ast.iter_child_nodes(node):
            yield from rec(ch, in_zh)
    yield from rec(tree, False)


def _docstring_ids(tree):
    ids = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            b = getattr(n, "body", [])
            if b and isinstance(b[0], ast.Expr) and isinstance(b[0].value, ast.Constant):
                ids.add(id(b[0].value))
    return ids


def test_every_english_side_is_filled_and_cjk_free():
    pairs = 0
    for p in SRC.rglob("*.py"):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node, _ in _walk(tree):
            if _is_pair(node):
                pairs += 1
                zh, en = node.args
                en_text = "".join(_strings(en))
                where = f"{p.relative_to(SRC)}:{node.lineno}"
                assert en_text.strip(), f"empty English side at {where}"
                assert not has_cjk(en_text), f"CJK in English side at {where}: {en_text[:60]!r}"
                assert "".join(_strings(zh)).strip(), f"empty Chinese side at {where}"
    assert pairs > 150  # the catalog really is being scanned


def test_no_chinese_string_outside_a_translation_pair():
    bad = []
    for p in SRC.rglob("*.py"):
        if p.name in ALLOWED_FILES:
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"))
        docs = _docstring_ids(tree)
        for node, in_zh in _walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and has_cjk(node.value)
                    and not in_zh and id(node) not in docs):
                bad.append(f"{p.relative_to(SRC)}:{node.lineno}: {node.value[:40]!r}")
    assert not bad, "untranslated Chinese strings:\n" + "\n".join(bad)
