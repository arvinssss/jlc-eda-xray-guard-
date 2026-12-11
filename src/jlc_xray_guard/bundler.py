"""Single-file zero-dependency offline HTML audit studio bundler."""
from __future__ import annotations

import json
from pathlib import Path

from .epcb_parser import extract_from_path

WEB_DIR = Path(__file__).resolve().parent / "web"
JS_ORDER = [
    "parser_browser.js",
    "renderer.js",
    "chain_engine.js",
    "reuse_diff_engine.js",
    "multimeter_engine.js",
    "isomorphism_engine.js",
    "test_vector_engine.js",
    "ui_app.js",
]


def build_offline_html(source_pcb: Path | None, out_html: Path) -> Path:
    """Bundle the complete X-Ray Audit Studio (optionally embedding a board) into one HTML file."""
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    html = html.replace(
        '  <!-- INLINE_CSS -->\n  <link rel="stylesheet" href="styles.css" />',
        f"  <style>\n{css}\n  </style>",
    )

    if source_pcb is not None:
        board = extract_from_path(source_pcb)
        title = board["meta"]["title"]
        html = html.replace(
            "<title>PCB X-Ray Audit Studio · 人工审板链路透视仪</title>",
            f"<title>{title} · PCB X-Ray Audit Studio</title>",
        )
        payload = json.dumps(board, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        data_tag = f"  <script>window.__EMBEDDED_BOARD__ = {payload};</script>"
    else:
        data_tag = ""
    html = html.replace("  <!-- INLINE_DATA -->", data_tag)

    script_tags = "\n".join(f'  <script src="{name}"></script>' for name in JS_ORDER)
    inlined_js = "\n\n".join(
        f"// === {name} ===\n" + (WEB_DIR / name).read_text(encoding="utf-8").replace("</script>", "<\\/script>")
        for name in JS_ORDER
    )
    html = html.replace(
        f"  <!-- INLINE_SCRIPTS -->\n{script_tags}",
        f"  <script>\n{inlined_js}\n  </script>",
    )

    out_html = Path(out_html).resolve()
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html, encoding="utf-8")
    return out_html
