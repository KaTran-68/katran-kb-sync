"""Quality audit for the generated Markdown corpus.

Usage: python scripts/audit_markdown.py [articles_dir]

Reports anything that suggests a conversion problem: raw HTML left outside
code blocks, in-page anchors that don't resolve to a heading, missing
"Article URL:" header lines, and very short documents.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kbsync.convert import github_slug  # noqa: E402

TAG = re.compile(r"</?(p|div|span|table|tr|td|ul|li|strong|br|img|h\d|iframe|font)\b[^>]*>", re.I)
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)


def audit(folder: Path) -> int:
    files = sorted(folder.glob("*.md"))
    problems: Counter[str] = Counter()
    examples: dict[str, str] = {}
    for f in files:
        md = f.read_text(encoding="utf-8")
        prose = CODE.sub("", md)
        checks = {
            "raw_html": bool(TAG.search(prose)),
            "missing_article_url": "\nArticle URL: https://" not in md,
            "short_doc(<300 chars)": len(md) < 300,
        }
        headings = [re.sub(r"[*_`]", "", re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", h))
                    for h in re.findall(r"^#+ (.*)$", md, re.M)]
        slugs = {github_slug(h) for h in headings}
        slugs |= {f"{s}-{i}" for s in slugs for i in range(1, 6)}
        checks["broken_anchor"] = any(a not in slugs for a in re.findall(r"\]\(#([^)\s]+)\)", md))
        for name, failed in checks.items():
            if failed:
                problems[name] += 1
                examples.setdefault(name, f.name)

    print(f"files: {len(files)}")
    for name in ["raw_html", "broken_anchor", "missing_article_url", "short_doc(<300 chars)"]:
        print(f"  {name:<24} {problems[name]:>4}   e.g. {examples.get(name, '-')}")
    return 1 if problems["missing_article_url"] else 0


if __name__ == "__main__":
    sys.exit(audit(Path(sys.argv[1] if len(sys.argv) > 1 else "articles")))
