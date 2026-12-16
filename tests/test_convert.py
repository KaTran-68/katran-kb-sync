from datetime import datetime, timezone

from kbsync.convert import github_slug, html_to_markdown, slugify
from kbsync.zendesk import Article, Document


def md(html: str) -> str:
    return html_to_markdown(html)


def test_headings_become_atx_and_body_h1_is_demoted():
    out = md("<h1>Intro</h1><h2>Setup</h2><h3>Step</h3>")
    assert "## Intro" in out and "## Setup" in out and "### Step" in out
    assert "\n# " not in "\n" + out


def test_inline_styling_is_stripped():
    out = md('<p><span style="color:#434343">Hello <strong>world</strong></span></p>')
    assert out.strip() == "Hello **world**"
    assert "<" not in out


def test_code_blocks_are_fenced_and_keep_raw_text():
    html = ('<pre><code class="language-js"><span class="token">const</span> a = '
            '<span class="token">1</span>;\nfoo();</code></pre>')
    out = md(html)
    assert "```\nconst a = 1;\nfoo();\n```" in out


def test_anchor_before_heading_is_rewritten_to_heading_slug():
    html = ('<ul><li><a href="#WhatYoullNeed">What you need</a></li></ul>'
            '<p><a name="WhatYoullNeed"></a></p><h2 id="h_01ABC">What You\'ll Need</h2><p>x</p>')
    out = md(html)
    assert "[What you need](#what-youll-need)" in out
    assert "## What You'll Need" in out


def test_anchor_on_heading_id_and_duplicate_headings():
    html = '<a href="#b">go</a><h2>FAQ</h2><h2 id="b">FAQ</h2>'
    assert "[go](#faq-1)" in md(html)


def test_root_relative_links_and_images_become_absolute():
    out = md('<p><a href="/hc/en-us/articles/1">Doc</a> <img src="/img/a.png" alt="Shot"></p>')
    assert "[Doc](https://support.optisigns.com/hc/en-us/articles/1)" in out
    assert "![Shot](https://support.optisigns.com/img/a.png)" in out


def test_mailto_and_anchor_links_are_untouched():
    out = md('<p><a href="mailto:support@optisigns.com">mail</a></p>')
    assert "(mailto:support@optisigns.com)" in out


def test_youtube_iframe_becomes_watch_link():
    out = md('<iframe src="//www.youtube-nocookie.com/embed/4w4SchZCq18?rel=0"></iframe>')
    assert "[Watch the video on YouTube](https://www.youtube.com/watch?v=4w4SchZCq18)" in out


def test_single_column_table_becomes_blockquote():
    html = "<table><tr><td><p><strong>NOTE</strong></p></td></tr><tr><td>Files count.</td></tr></table>"
    out = md(html)
    assert out.startswith("> **NOTE**")
    assert "> Files count." in out
    assert "|" not in out


def test_multi_column_table_stays_a_table():
    out = md("<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>")
    assert "| A | B |" in out and "| 1 | 2 |" in out


def test_related_articles_section_is_removed_but_later_sections_stay():
    html = ("<h2>Steps</h2><p>Do it.</p><h3>Related Articles</h3><ul><li><a href='x'>Other</a></li></ul>"
            "<h2>Contact</h2><p>Email us.</p>")
    out = md(html)
    assert "Related Articles" not in out and "Other" not in out
    assert "Do it." in out and "## Contact" in out


def test_marketing_boilerplate_is_removed():
    out = md("<p>Real content.</p><p>OptiSigns is the leader in digital signage software.</p>")
    assert out.strip() == "Real content."


def test_literal_html_only_paragraph_is_code():
    out = md("<p>&lt;iframe src=&quot;https://x&quot;&gt;&lt;/iframe&gt;</p>")
    assert out.strip() == '`<iframe src="https://x"></iframe>`'


def test_empty_paragraphs_and_nbsp_are_cleaned():
    out = md("<p>A</p><p>&nbsp;</p><p></p><p>B&nbsp;</p>")
    assert out == "A\n\nB\n"


def test_slugs():
    assert slugify("How to Use YouTube with OptiSigns ") == "how-to-use-youtube-with-optisigns"
    assert slugify("日本語") == "article"
    assert github_slug("Option 2 (Recommended)") == "option-2-recommended"


def test_document_has_title_url_header_and_stable_hash():
    a = Article("42", "Add a Video", "https://support.optisigns.com/hc/en-us/articles/42-Add-a-Video",
                datetime(2026, 1, 1, tzinfo=timezone.utc), ("youtube",), "<p>Body</p>")
    doc = Document(a, a.to_markdown())
    assert doc.markdown.startswith("# Add a Video\n\nArticle URL: https://support.optisigns.com/")
    assert "Keywords: youtube" in doc.markdown
    assert a.filename == "42-add-a-video.md"
    assert doc.content_hash == Document(a, a.to_markdown()).content_hash


def test_wrapped_related_articles_heading_still_removes_its_list():
    out = md("<div><h3>Related Articles</h3></div><ul><li><a href='x'>Other</a></li></ul><h2>C</h2><p>k</p>")
    assert out == "## C\n\nk\n"


def test_anchor_slug_matches_github_for_inline_tags():
    assert "[go](#wifi-setup)" in md('<a href="#x">go</a><h2 id="x">Wi<b>Fi</b> setup</h2>')


def test_only_the_literal_snippet_becomes_code():
    out = md("<p>Paste &lt;iframe src=x&gt;&lt;/iframe&gt; into the box</p>")
    assert out.strip() == "Paste `<iframe src=x></iframe>` into the box"


def test_code_block_inside_list_item_stays_in_the_list():
    out = md("<ol><li>Run<pre>cmd</pre></li><li>Next</li></ol>")
    assert "   ```\n   cmd\n   ```\n2. Next" in out
