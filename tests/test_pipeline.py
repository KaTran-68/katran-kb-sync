"""The whole daily job (main.py) offline: a fake help center and an in-memory store.

Runs the real conversion, delta planning, parallel upload/delete and summary code; only
the two network edges (Zendesk API, vector store API) are replaced.
"""

import itertools
import json
import threading
from datetime import datetime, timezone

import pytest

import main
from kbsync.delta import RemoteFile
from kbsync.stores.base import Store, file_attributes
from kbsync.zendesk import Article


def article(aid, body, title=None):
    return Article(aid, title or f"Article {aid}", f"https://support.optisigns.com/hc/en-us/articles/{aid}",
                   datetime(2026, 1, 1, tzinfo=timezone.utc), (), body)


class FakeStore(Store):
    """Keeps files in a dict, the way the real stores keep `article_id` + `content_hash` as metadata."""

    provider = "fake"

    def __init__(self):
        super().__init__("fake-store", workers=4)
        self.files: dict[str, dict] = {}
        self.fail_ids: set[str] = set()
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def list_files(self):
        return [RemoteFile(fid, f["article_id"], f["content_hash"]) for fid, f in self.files.items()], []

    def _upload_one(self, doc):
        if doc.article.id in self.fail_ids:
            raise RuntimeError("quota exceeded")
        with self._lock:
            self.files[f"file-{next(self._ids)}"] = {**file_attributes(doc), "markdown": doc.markdown}

    def _delete_file(self, file_id):
        with self._lock:
            self.files.pop(file_id, None)

    def _raw_stats(self):
        return {"store_files_indexed": len(self.files), "store_files_pending": 0, "store_files_failed": 0}

    def articles(self):
        return sorted(f["article_id"] for f in self.files.values())


@pytest.fixture
def job(monkeypatch, tmp_path, capsys):
    """Run main.main() against a help center the test controls; returns (run, help_center, store, out)."""
    help_center = {"1": article("1", "<h2>Add a video</h2><p>Open <b>Files</b>.</p>"),
                   "2": article("2", "<p>Caching keeps content offline.</p><pre><code>cache: on</code></pre>"),
                   "3": article("3", '<p>See <a href="/hc/en-us/articles/1">videos</a>.</p>')}
    store = FakeStore()
    monkeypatch.setattr(main, "fetch_articles", lambda limit=0: list(help_center.values())[:limit or None])
    monkeypatch.setattr(main, "open_store", lambda create=True: store)
    monkeypatch.setattr(main, "load_dotenv", lambda: None)  # never read the developer's real .env
    monkeypatch.setenv("PROVIDER", "gemini")
    out = tmp_path / "articles"

    def run(*args):
        capsys.readouterr()
        code = main.main(["--out", str(out), *args])
        summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert summary["exit_code"] == code
        assert json.loads((out / "last_run.json").read_text(encoding="utf-8")) == summary
        return code, summary

    return run, help_center, store, out


def test_first_run_uploads_everything_and_writes_clean_markdown(job):
    run, _, store, out = job
    code, s = run()
    assert code == 0
    assert (s["scraped"], s["added"], s["skipped"], s["files_uploaded"]) == (3, 3, 0, 3)
    assert s["store_files_indexed"] == 3 and s["est_chunks_total"] == s["est_chunks_uploaded"] >= 3
    assert store.articles() == ["1", "2", "3"]
    md = {p.name: p.read_text(encoding="utf-8") for p in out.glob("*.md")}
    assert len(md) == 3
    first = next(v for k, v in md.items() if k.startswith("1-"))
    assert "Article URL: https://support.optisigns.com/hc/en-us/articles/1" in first
    assert "## Add a video\n\nOpen **Files**." in first
    assert "```\ncache: on\n```" in next(v for k, v in md.items() if k.startswith("2-"))
    assert "(https://support.optisigns.com/hc/en-us/articles/1)" in next(v for k, v in md.items() if k.startswith("3-"))


def test_second_run_with_no_changes_uploads_nothing(job):
    run, _, store, _ = job
    run()
    before = dict(store.files)
    code, s = run()
    assert code == 0
    assert (s["added"], s["updated"], s["skipped"], s["removed"], s["files_uploaded"]) == (0, 0, 3, 0, 0)
    assert store.files == before


def test_edit_add_and_remove_upload_only_the_delta(job):
    run, help_center, store, out = job
    run()
    help_center["2"] = article("2", "<p>Caching now keeps 7 days of content.</p>")
    help_center["4"] = article("4", "<p>Brand new article.</p>")
    del help_center["3"]

    code, s = run()
    assert code == 0
    assert (s["added"], s["updated"], s["skipped"], s["removed"]) == (1, 1, 1, 1)
    assert s["files_uploaded"] == 2 and s["files_deleted"] == 2  # old version of 2, and 3
    assert store.articles() == ["1", "2", "4"]  # exactly one file per live article
    assert "7 days" in next(f["markdown"] for f in store.files.values() if f["article_id"] == "2")
    assert sorted(p.name.split("-")[0] for p in out.glob("*.md")) == ["1", "2", "4"]


def test_failed_upload_exits_1_and_keeps_the_old_version(job):
    run, help_center, store, _ = job
    run()
    help_center["1"] = article("1", "<p>Changed.</p>")
    store.fail_ids = {"1"}

    code, s = run()
    assert code == 1
    assert (s["updated"], s["failed"], s["files_deleted"]) == (1, 1, 0)
    assert store.articles() == ["1", "2", "3"]  # article 1 still answerable from its previous version

    store.fail_ids = set()
    code, s = run()  # the next run retries it
    assert code == 0 and s["updated"] == 1 and store.articles() == ["1", "2", "3"]


def test_empty_scrape_aborts_without_touching_the_store(job, monkeypatch):
    run, _, store, out = job
    run()
    before = dict(store.files)
    monkeypatch.setattr(main, "fetch_articles", lambda limit=0: [])
    assert main.main(["--out", str(out)]) == 1
    assert store.files == before


def test_partial_scrape_never_deletes(job):
    run, _, store, _ = job
    run()
    code, s = run("--limit", "2")  # 2 of 3 passes the 50% guard; only --limit stops removals
    assert code == 0 and s["removed"] == 0 and store.articles() == ["1", "2", "3"]


def test_dry_run_reports_the_plan_and_changes_nothing(job, monkeypatch):
    run, help_center, store, _ = job
    run()
    help_center["5"] = article("5", "<p>New.</p>")
    before = dict(store.files)
    code, s = run("--dry-run")
    assert code == 0 and s["added"] == 1 and "files_uploaded" not in s
    assert store.files == before


def test_scrape_only_needs_no_store(job, monkeypatch):
    run, _, _, out = job

    def no_store(create=True):
        raise AssertionError("--scrape-only must not open the store")

    monkeypatch.setattr(main, "open_store", no_store)
    code, s = run("--scrape-only")
    assert code == 0 and s["scraped"] == 3 and len(list(out.glob("*.md"))) == 3


def test_missing_key_is_exit_code_2(job, monkeypatch):
    run, _, _, _ = job

    def no_key(create=True):
        raise PermissionError("no API key: set one of GEMINI_API_KEY, API_KEY")

    monkeypatch.setattr(main, "open_store", no_key)
    assert main.main(["--out", str(job[3])]) == 2
