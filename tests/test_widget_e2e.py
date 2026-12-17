"""The chat widget in a real browser (Playwright + Chromium) against the real web server.

Only the model call is faked, so no API key is needed; the page, its JavaScript, the HTTP
server and the history validation are all the real thing.

    pip install -r requirements-dev.txt && python -m playwright install chromium
"""

import threading

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import Page, expect  # noqa: E402

import ask  # noqa: E402
from web import server  # noqa: E402

YOUTUBE = "How do I add a YouTube video?"
YOUTUBE_ANSWER = """To add a YouTube video:
1. Go to **Files/Assets** and click **Add Asset**.
2. Choose **YouTube** and paste the link.
3. Click **Save**, then assign it to a screen.
- Tip: playlists work too, see [YouTube Playlist](https://support.optisigns.com/hc/en-us/articles/2)."""
SOURCE = {"title": "How to Use YouTube with OptiSigns",
          "url": "https://support.optisigns.com/hc/en-us/articles/360051014713"}


@pytest.fixture
def chat_server(monkeypatch):
    """The real server on a free port; returns (url, list of (question, history) the model received)."""
    calls = []

    def fake_answer(question, history=()):
        calls.append((question, list(history)))
        if question == "busy?":
            raise ask.ModelsBusy("all busy")
        if question == "inject":
            return ask.Answer('<img src=x onerror="window.pwned=1"> **ok**', [], "fake-model", "gemini")
        if question == YOUTUBE:
            return ask.Answer(YOUTUBE_ANSWER, [SOURCE], "fake-model", "gemini")
        return ask.Answer(f"About: {question}", [], "fake-model", "gemini")

    monkeypatch.setattr(server, "answer", fake_answer)
    httpd = server.Server(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", calls
    httpd.shutdown()


def open_chat(page: Page, url: str) -> None:
    page.goto(url)
    expect(page.locator("#panel")).to_be_visible()  # the demo opens the chat on load


def bot_bubbles(page: Page):
    return page.locator(".row.bot .bubble")


def test_youtube_question_renders_numbered_steps_and_cited_article(page: Page, chat_server):
    url, calls = chat_server
    open_chat(page, url)
    page.locator(".chips button", has_text=YOUTUBE).click()

    answer = bot_bubbles(page).nth(1)
    expect(answer.locator("ol > li")).to_have_count(3)
    expect(answer.locator("ol > li").first).to_contain_text("Go to Files/Assets")
    expect(answer.locator("strong", has_text="Add Asset")).to_be_visible()
    expect(answer.locator("ul > li a")).to_have_attribute("href", "https://support.optisigns.com/hc/en-us/articles/2")
    chip = answer.locator(".sources a")
    expect(chip).to_have_attribute("href", SOURCE["url"])
    expect(chip).to_have_attribute("target", "_blank")
    expect(chip).to_contain_text(SOURCE["title"])
    expect(chip.locator("small")).to_have_text(f"Article URL: {SOURCE['url']}")
    expect(answer.locator(".meta")).to_contain_text("fake-model")
    expect(page.locator(".row.user .bubble")).to_contain_text(YOUTUBE)
    expect(page.locator("#input")).to_be_focused()
    assert calls == [(YOUTUBE, [])]


def test_follow_up_carries_the_earlier_turns(page: Page, chat_server):
    url, calls = chat_server
    open_chat(page, url)
    page.locator(".chips button", has_text=YOUTUBE).click()
    expect(bot_bubbles(page)).to_have_count(2)

    page.locator("#input").fill("Can I trim it?")
    page.keyboard.press("Enter")
    expect(bot_bubbles(page).nth(2)).to_contain_text("About: Can I trim it?")
    assert calls[1] == ("Can I trim it?", [("user", YOUTUBE), ("assistant", YOUTUBE_ANSWER)])


def test_model_output_is_escaped_not_executed(page: Page, chat_server):
    url, _ = chat_server
    open_chat(page, url)
    page.locator("#input").fill("inject")
    page.keyboard.press("Enter")
    answer = bot_bubbles(page).nth(1)
    expect(answer).to_contain_text('<img src=x onerror="window.pwned=1">')
    expect(answer.locator("img")).to_have_count(0)
    expect(answer.locator("strong")).to_have_text("ok")
    assert page.evaluate("window.pwned") is None


def test_busy_model_shows_an_error_and_the_chat_recovers(page: Page, chat_server):
    url, calls = chat_server
    open_chat(page, url)
    page.locator("#input").fill("busy?")
    page.keyboard.press("Enter")
    expect(page.locator(".bubble.error")).to_have_text("OptiBot is busy right now, please try again in a moment.")
    expect(page.locator("#input")).to_be_enabled()
    expect(page.locator("#send")).to_be_enabled()

    page.locator("#input").fill("hello")
    page.keyboard.press("Enter")
    expect(bot_bubbles(page).last).to_contain_text("About: hello")
    assert calls[-1] == ("hello", [])  # the failed turn is not replayed as history


def test_empty_question_is_not_sent(page: Page, chat_server):
    url, calls = chat_server
    open_chat(page, url)
    page.locator("#input").fill("   ")
    page.keyboard.press("Enter")
    expect(page.locator(".row.user")).to_have_count(0)
    assert calls == []


def test_minimize_and_reopen(page: Page, chat_server):
    url, _ = chat_server
    open_chat(page, url)
    page.locator("#minimize").click()
    expect(page.locator("#panel")).to_be_hidden()
    fab = page.locator("#fab")
    expect(fab).to_have_attribute("aria-label", "Open OptiBot chat")
    expect(fab).to_be_focused()
    fab.click()
    expect(page.locator("#panel")).to_be_visible()
    expect(fab).to_have_attribute("aria-label", "Close OptiBot chat")
    expect(page.locator("#input")).to_be_focused()


def test_page_suggestion_opens_the_chat_and_asks(page: Page, chat_server):
    url, calls = chat_server
    open_chat(page, url)
    page.locator("#minimize").click()
    page.locator(".try button", has_text=YOUTUBE).click()
    expect(page.locator("#panel")).to_be_visible()
    expect(bot_bubbles(page).nth(1).locator(".sources a")).to_have_attribute("href", SOURCE["url"])
    assert calls == [(YOUTUBE, [])]


def test_phone_layout_is_full_screen_without_ios_zoom(browser, chat_server):
    url, _ = chat_server
    context = browser.new_context(viewport={"width": 375, "height": 812}, is_mobile=True, has_touch=True)
    page = context.new_page()
    try:
        open_chat(page, url)
        box = page.locator("#panel").bounding_box()
        assert (box["x"], box["y"], box["width"], box["height"]) == (0, 0, 375, 812)
        expect(page.locator("#fab")).to_be_hidden()  # it would cover the send button
        assert page.locator("#input").evaluate("e => getComputedStyle(e).fontSize") == "16px"
        assert page.evaluate("document.documentElement.scrollWidth") <= 375  # no sideways scroll

        page.locator("#minimize").click()
        expect(page.locator("#fab")).to_be_visible()
        expect(page.locator(".hero h1")).to_be_visible()
    finally:
        context.close()


@pytest.mark.parametrize("width,height", [(1366, 768), (1024, 768), (375, 812)])
def test_opening_and_closing_the_chat_never_moves_the_page(page: Page, chat_server, width, height):
    url, _ = chat_server
    page.set_viewport_size({"width": width, "height": height})
    open_chat(page, url)

    def layout():
        return page.evaluate("""() => ['.app-bar', '.hero', '.stats', '.try', '.screens'].map((sel) => {
            const r = document.querySelector(sel).getBoundingClientRect();
            return [sel, r.x, r.y, r.width, r.height];
        })""")

    opened = layout()
    page.locator("#minimize").click()
    expect(page.locator("#panel")).to_be_hidden()
    closed = layout()
    page.locator("#fab").click()
    expect(page.locator("#panel")).to_be_visible()
    assert closed == opened
    assert layout() == opened


@pytest.mark.parametrize("width", [1280, 1366, 1920])
def test_desktop_page_content_stays_clear_of_the_open_panel(page: Page, chat_server, width):
    url, _ = chat_server
    page.set_viewport_size({"width": width, "height": 800})
    open_chat(page, url)
    panel = page.locator("#panel").bounding_box()
    for sel in (".hero", ".section-title", ".screens"):
        box = page.locator(sel).bounding_box()
        assert box["x"] + box["width"] <= panel["x"], sel
