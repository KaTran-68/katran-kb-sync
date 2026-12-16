"""Fetch articles from the public Zendesk Help Center API of support.optisigns.com."""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass
from datetime import datetime

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .convert import html_to_markdown, slugify

log = logging.getLogger(__name__)

API_URL = "https://support.optisigns.com/api/v2/help_center/{locale}/articles.json"


@dataclass(frozen=True)
class Article:
    id: str
    title: str
    url: str
    updated_at: datetime
    labels: tuple[str, ...]
    body_html: str

    @property
    def filename(self) -> str:
        # The id keeps the name stable if the title is edited; the slug keeps it readable.
        return f"{self.id}-{slugify(self.title)}.md"

    def to_markdown(self) -> str:
        header = [f"# {self.title.strip()}", "", f"Article URL: {self.url}"]
        if self.labels:
            header.append(f"Keywords: {', '.join(self.labels)}")
        return "\n".join(header) + "\n\n" + html_to_markdown(self.body_html)


@dataclass(frozen=True)
class Document:
    """A converted article, ready to be written to disk and uploaded."""

    article: Article
    markdown: str

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.markdown.encode("utf-8")).hexdigest()


def _session() -> requests.Session:
    retry = Retry(total=5, backoff_factor=1.5, status_forcelist=[429, 500, 502, 503, 504],
                  respect_retry_after_header=True, allowed_methods=["GET"])
    s = requests.Session()
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.headers["User-Agent"] = "kb-sync/1.0 (+help-center-mirror)"
    return s


def _get_json(session: requests.Session, url: str, attempts: int = 4) -> dict:
    """GET a page, retrying timeouts / dropped connections that happen while the body streams.

    urllib3's Retry covers connect errors and 5xx/429 statuses, but not a read
    timeout in the middle of a 100-article page, which we have seen in practice.
    """
    for attempt in range(1, attempts + 1):
        try:
            resp = session.get(url, timeout=(10, 60))
            resp.raise_for_status()
            return resp.json()
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as exc:
            if attempt == attempts:
                raise
            wait = 5 * attempt
            log.warning("fetch failed (%s), retry %d/%d in %ds", type(exc).__name__, attempt, attempts - 1, wait)
            time.sleep(wait)
    raise AssertionError("unreachable")


def fetch_articles(locale: str = "en-us", limit: int = 0) -> list[Article]:
    """Return every published article (or the first `limit`), following API pagination."""
    session = _session()
    url: str | None = API_URL.format(locale=locale) + "?per_page=100&sort_by=created_at&sort_order=asc"
    articles: list[Article] = []
    while url:
        data = _get_json(session, url)
        for raw in data["articles"]:
            if raw.get("draft") or not raw.get("body"):
                continue
            articles.append(Article(
                id=str(raw["id"]),
                title=raw["title"],
                url=raw["html_url"],
                updated_at=datetime.fromisoformat(raw["updated_at"].replace("Z", "+00:00")),
                labels=tuple(raw.get("label_names") or ()),
                body_html=raw["body"],
            ))
        if limit and len(articles) >= limit:
            return articles[:limit]
        url = data.get("next_page")
    log.info("fetched %d articles from %s", len(articles), API_URL.format(locale=locale))
    return articles


def build_documents(articles: list[Article]) -> list[Document]:
    return [Document(article=a, markdown=a.to_markdown()) for a in articles]
