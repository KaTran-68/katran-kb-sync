"""Turn Zendesk article HTML into clean, retrieval-friendly Markdown.

The Help Center API already returns only the article body (no site header,
footer or sidebar), so "removing nav/ads" here means stripping the noise that
editors paste *inside* articles: inline styling, empty paragraphs, the
"Related Articles" link list and the marketing sign-off paragraph.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag
from markdownify import MarkdownConverter

SITE = "https://support.optisigns.com"

HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"]

# Sections that are navigation, not content. They hurt retrieval because their
# link titles match unrelated questions (e.g. a Zoom article listing "YouTube Live").
NAV_SECTION_TITLES = {"related articles", "related article", "see also"}

# Marketing sign-off pasted at the bottom of many articles.
BOILERPLATE_PATTERNS = [
    re.compile(r"OptiSigns is the leader in digital signage software", re.I),
]

# Tags whose markup carries no meaning once styling is gone.
UNWRAP_TAGS = ["span", "font", "div", "section", "article", "u", "colgroup", "col"]
DROP_TAGS = ["script", "style", "noscript", "button", "form", "input", "svg"]
KEEP_ATTRS = {"href", "src", "alt", "title", "colspan", "rowspan"}

_LITERAL_OPEN = re.compile(r"<\s*([a-zA-Z][\w-]*)(?=[\s>/])")
_YOUTUBE_ID = re.compile(r"(?:youtube(?:-nocookie)?\.com/(?:embed/|watch\?v=)|youtu\.be/)([\w-]{6,})")


def github_slug(text: str) -> str:
    """Approximate GitHub's heading-anchor algorithm."""
    text = text.strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def slugify(text: str, max_len: int = 80) -> str:
    """Filesystem-safe slug used in file names."""
    text = text.encode("ascii", "ignore").decode().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:max_len].rstrip("-") or "article"


def _abs_url(url: str) -> str:
    url = url.strip()
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return urljoin(SITE, url)
    return url


def _text(tag: Tag) -> str:
    return re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()


# --------------------------------------------------------------------------- #
# HTML clean-up passes (each one small and independently testable)
# --------------------------------------------------------------------------- #

def _drop_noise(soup: BeautifulSoup) -> None:
    for tag in soup.find_all(DROP_TAGS):
        tag.decompose()


def _drop_nav_sections(soup: BeautifulSoup) -> None:
    """Remove a 'Related Articles' heading and everything up to the next heading of the same or higher level."""
    for heading in soup.find_all(HEADINGS):
        if _text(heading).lower().rstrip(":") not in NAV_SECTION_TITLES:
            continue
        level = int(heading.name[1])
        # The heading may be wrapped (<div><h3>…</h3></div>); start from the outermost
        # wrapper that holds nothing else, so the link list after it is reached too.
        start = heading
        while start.parent is not None and start.parent is not soup and _text(start.parent) == _text(heading):
            start = start.parent
        node = start.next_sibling
        start.decompose()
        while node is not None:
            nxt = node.next_sibling
            if isinstance(node, Tag):
                h = node if node.name in HEADINGS else node.find(HEADINGS)
                if h is not None and int(h.name[1]) <= level:
                    break
            node.extract()
            node = nxt


def _drop_boilerplate(soup: BeautifulSoup) -> None:
    for p in soup.find_all("p"):
        if any(pattern.search(_text(p)) for pattern in BOILERPLATE_PATTERNS):
            p.decompose()


def _embeds_to_links(soup: BeautifulSoup) -> None:
    """iframes/videos have no Markdown form: keep them as links so the content isn't silently lost."""
    for tag in soup.find_all(["iframe", "video"]):
        src = tag.get("src") or (tag.find("source") or {}).get("src", "")
        if not src:
            tag.decompose()
            continue
        src = _abs_url(src)
        yt = _YOUTUBE_ID.search(src)
        if yt:
            href, label = f"https://www.youtube.com/watch?v={yt.group(1)}", "Watch the video on YouTube"
        elif "canva.com" in src:
            href, label = src.split("?")[0], "View the embedded Canva design"
        elif "wistia" in src or tag.name == "video":
            href, label = src, "Watch the video"
        else:
            href, label = src, "Open embedded content"
        p = soup.new_tag("p")
        a = soup.new_tag("a", href=href)
        a.string = label
        p.append(a)
        tag.replace_with(p)


def _callout_tables_to_quotes(soup: BeautifulSoup) -> None:
    """Single-column tables are used as NOTE/TIP boxes; a blockquote expresses that better than a 1-col table."""
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if not rows or any(len(r.find_all(["td", "th"], recursive=False)) != 1 for r in rows):
            continue
        quote = soup.new_tag("blockquote")
        for row in rows:
            cell = row.find(["td", "th"], recursive=False)
            block = soup.new_tag("p")
            for child in list(cell.children):
                block.append(child.extract())
            quote.append(block)
        table.replace_with(quote)


def _rewrite_anchors(soup: BeautifulSoup) -> None:
    """In-page links point at ids / <a name> targets that Markdown drops; retarget them to GitHub-style heading slugs.

    Zendesk editors place targets either on the heading itself or as an empty
    <a name="X"></a> just before it, so a target maps to the heading that
    contains it or, failing that, the next heading in the document.
    """
    heading_slug: dict[int, str] = {}
    seen: dict[str, int] = {}
    for heading in soup.find_all(HEADINGS):
        # GitHub slugs the rendered text, where inline tags add no spaces ("Wi<b>Fi</b>" -> "wifi").
        base = github_slug(re.sub(r"\s+", " ", heading.get_text()))
        n = seen.get(base, 0)
        seen[base] = n + 1
        heading_slug[id(heading)] = base if n == 0 else f"{base}-{n}"

    # Single pass in document order: targets seen before a heading attach to it.
    id_to_slug: dict[str, str] = {}
    pending: list[str] = []
    for el in soup.find_all(True):
        if el.name in HEADINGS:
            for key in pending:
                id_to_slug.setdefault(key, heading_slug[id(el)])
            pending = []
        key = el.get("id") or (el.get("name") if el.name == "a" else None)
        if not key:
            continue
        heading = el if el.name in HEADINGS else el.find_parent(HEADINGS)
        if heading is not None:
            id_to_slug.setdefault(key, heading_slug[id(heading)])
        else:
            pending.append(key)
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.startswith("#") and href[1:] in id_to_slug:
            a["href"] = "#" + id_to_slug[href[1:]]


def _literal_markup_to_code(soup: BeautifulSoup) -> None:
    """Some articles show embed snippets as text (e.g. "&lt;iframe ...&gt;"); keep them as code so they aren't rendered as HTML.

    Editors often bold part of the snippet ("<iframe src=<b>Your-URL</b>...>"), so the
    snippet can span several sibling nodes: collect from the opening "<tag" up to its
    closing "</tag>" (or the end of the line) and replace that run with one code span.
    """
    skip: set[int] = set()
    while True:
        text = next((t for t in soup.find_all(string=_LITERAL_OPEN)
                     if id(t) not in skip and t.find_parent(["code", "pre"]) is None), None)
        if text is None:
            return
        raw = str(text)
        m = _LITERAL_OPEN.search(raw)
        closer = re.compile(rf"<\s*/\s*{re.escape(m.group(1))}\s*>|/>", re.I)
        run, joined, node = [], raw[m.start():], text.next_sibling
        while not closer.search(joined) and node is not None and not (isinstance(node, Tag) and node.name == "br"):
            run.append(node)
            joined += node.get_text() if isinstance(node, Tag) else str(node)
            node = node.next_sibling
        end = closer.search(joined)
        if end is None and ">" not in joined:  # a lone "<" in prose, e.g. "a <b"
            skip.add(id(text))
            continue
        cut = end.end() if end else len(joined)
        code = soup.new_tag("code")
        code.string = joined[:cut].strip()
        for extra in run:
            extra.extract()
        parts = [raw[:m.start()], code, joined[cut:]]
        text.replace_with(*[x for x in parts if x != ""])


def _absolutize(soup: BeautifulSoup) -> None:
    for a in soup.find_all("a", href=True):
        if not a["href"].startswith(("#", "mailto:", "tel:")):
            a["href"] = _abs_url(a["href"])
    for img in soup.find_all("img", src=True):
        img["src"] = _abs_url(img["src"])


def _strip_styling(soup: BeautifulSoup) -> None:
    for tag in soup.find_all(UNWRAP_TAGS):
        tag.unwrap()
    for tag in soup.find_all(True):
        tag.attrs = {k: v for k, v in tag.attrs.items() if k in KEEP_ATTRS}
    # Links wrapping nothing visible (e.g. empty anchors used as targets).
    for a in soup.find_all("a"):
        if not a.get_text(strip=True) and not a.find("img"):
            a.unwrap()
    # Paragraphs that are only whitespace / &nbsp;.
    for p in soup.find_all(["p", "li", "strong", "em", "b", "i"]):
        if not p.get_text(strip=True) and not p.find(["img", "a"]):
            p.decompose()


def _demote_h1(soup: BeautifulSoup) -> None:
    """The document title is the only H1; body H1s become H2."""
    for h in soup.find_all("h1"):
        h.name = "h2"


class _Converter(MarkdownConverter):
    def convert_pre(self, el, text, parent_tags):
        # Use raw text so syntax-highlighting <span>s (Prism tokens) don't leak in.
        code = el.get_text().strip("\n")
        return f"\n\n```\n{code}\n```\n\n"


def html_to_markdown(html: str) -> str:
    soup = BeautifulSoup(html or "", "html.parser")
    _drop_noise(soup)
    _drop_nav_sections(soup)
    _drop_boilerplate(soup)
    _embeds_to_links(soup)
    _callout_tables_to_quotes(soup)
    _rewrite_anchors(soup)
    _literal_markup_to_code(soup)
    _absolutize(soup)
    _strip_styling(soup)
    _demote_h1(soup)

    md = _Converter(
        heading_style="ATX",
        bullets="-",
        strong_em_symbol="*",
        keep_inline_images_in=["td", "th", "a", "li", "p", "strong", "em"],
        table_infer_header=True,
    ).convert_soup(soup)
    return _tidy(md)


def _tidy(md: str) -> str:
    out, in_code = [], False
    for line in md.splitlines():
        if line.lstrip().startswith("```"):
            in_code = not in_code
        if not in_code:
            line = line.replace("\xa0", " ").rstrip()
            line = re.sub(r"\*\*\s*\*\*", "", line)  # empty bold left by editors
        out.append(line)
    md = "\n".join(out)
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip() + "\n"

