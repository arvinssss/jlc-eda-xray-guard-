"""静态 API 校验：在跑编辑器之前，先把 JS 里的方法名对一遍真 API。

为什么值：一次 `invoke` 失败要 30~120 秒（要开 Electron、等就绪、跑脚本、超时），
而拼错一个方法名（``getRatline`` vs ``getRatlines``）在本地 5 毫秒就能查出来。

索引来源：``lceda-pro doc api --class-name X``，已固化在 ``docs/api-index.json``。
索引里没有的类会被标成 ``unindexed``（不算错），避免"没收录=拼错"的误报。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass

HERE = os.path.dirname(os.path.abspath(__file__))
INDEX_PATH = os.path.join(HERE, "api_index.json")

_CALL = re.compile(r"\beda\.([A-Za-z_]\w*)\.([A-Za-z_]\w*)\b")
_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)


@dataclass
class Issue:
    level: str  # error | warn
    code: str
    message: str
    line: int
    snippet: str

    def to_dict(self) -> dict:
        return {"level": self.level, "code": self.code, "message": self.message,
                "line": self.line, "snippet": self.snippet}


def load_index(path: str | None = None) -> dict:
    p = path or INDEX_PATH
    if not os.path.isfile(p):
        return {}
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def _strip_comments(text: str) -> str:
    """把注释替换成等长空白，保持行号不变。"""
    def repl(m):
        return re.sub(r"[^\n]", " ", m.group(0))
    return _COMMENT.sub(repl, text)


def scan(text: str) -> list[tuple[str, str, int, str]]:
    clean = _strip_comments(text)
    out = []
    for m in _CALL.finditer(clean):
        line = clean.count("\n", 0, m.start()) + 1
        out.append((m.group(1), m.group(2), line, m.group(0)))
    return out


def validate(text: str, index: dict | None = None) -> list[Issue]:
    idx = index if index is not None else load_index()
    if not idx:
        return []
    by_lower = {k.lower(): k for k in idx}
    issues: list[Issue] = []
    for cls, method, line, snippet in scan(text):
        real = by_lower.get(cls.lower())
        if not real:
            continue  # 未收录：可能是新类，也可能是笔误，但不误报
        methods = idx[real].get("methods") or {}
        if method in methods:
            continue
        near = [m for m in methods if m.lower() == method.lower()]
        hint = f"（大小写？应为 {near[0]}）" if near else ""
        candidates = sorted(m for m in methods if method[:4].lower() in m.lower())[:5]
        tail = f" 相近的有: {', '.join(candidates)}" if candidates else ""
        issues.append(Issue(
            level="error", code="UNKNOWN_METHOD",
            message=f"{real}.{method} 不在 API 索引里{hint}{tail}",
            line=line, snippet=snippet,
        ))
    return issues


def validate_file(path: str, index: dict | None = None) -> list[Issue]:
    with open(path, encoding="utf-8", errors="replace") as fh:
        return validate(fh.read(), index)


def validate_dir(path: str, index: dict | None = None) -> dict[str, list[Issue]]:
    idx = index if index is not None else load_index()
    out: dict[str, list[Issue]] = {}
    for root, _dirs, files in os.walk(path):
        for fn in files:
            if not fn.endswith(".js"):
                continue
            p = os.path.join(root, fn)
            issues = validate_file(p, idx)
            if issues:
                out[p] = issues
    return out
