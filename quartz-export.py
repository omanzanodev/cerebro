#!/usr/bin/env python3
"""quartz-export.py — exporta las notas tag 'publicar' del vault al content de Quartz.

Limpia ~/quartz/content, copia las notas marcadas y escribe index.md (landing).
Es idempotente y no toca el vault: solo lee.
"""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from publish import VAULT, TAG, has_tag, parse_front  # noqa: E402

CONTENT = Path.home() / "quartz" / "content"
LANDING = """---
title: 🧠 Cerebro de Óscar
---

> Lo que decido publicar de mi segundo cerebro. El resto es privado.

Notas publicadas:
"""


def main() -> None:
    if CONTENT.exists():
        shutil.rmtree(CONTENT)
    CONTENT.mkdir(parents=True)
    links, n = [], 0
    for p in sorted(Path(VAULT).rglob("*.md")):
        if p.name == "index.md":
            continue
        fm, _ = parse_front(p.read_text(encoding="utf-8", errors="replace"))
        if not has_tag(fm, TAG):
            continue
        (CONTENT / (p.stem + ".md")).write_text(
            p.read_text(encoding="utf-8", errors="replace"), encoding="utf-8"
        )
        title = fm.get("title") or p.stem
        links.append(f"- [[{p.stem}|{title}]]")
        n += 1
    (CONTENT / "index.md").write_text(LANDING + "\n".join(links) + "\n", encoding="utf-8")
    print(f"quartz-export: {n} notas → {CONTENT}")


if __name__ == "__main__":
    main()
