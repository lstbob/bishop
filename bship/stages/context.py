"""Context pack node."""
from __future__ import annotations

from bship import context as pack
from bship import detect


def run(f, ctx) -> str:
    st = ctx.st
    st.stacks = detect.detect(ctx.wt)
    text = pack.build_context(ctx.wt, ctx.issue, ctx.project, st.stacks)
    (ctx.rd / "context.md").write_text(text)
    return "ok"
