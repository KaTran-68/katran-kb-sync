from kbsync.chunking import estimate_chunks
from kbsync.delta import RemoteFile, plan_sync


def test_new_changed_and_unchanged_articles():
    remote = [RemoteFile("f1", "1", "h1"), RemoteFile("f2", "2", "old")]
    plan = plan_sync({"1": "h1", "2": "new", "3": "h3"}, remote)
    assert plan.added == ["3"]
    assert plan.updated == ["2"]
    assert plan.skipped == ["1"]
    assert plan.stale == {"2": ["f2"]}  # old version replaced only after the new upload


def test_second_run_is_all_skipped():
    remote = [RemoteFile("f1", "1", "h1"), RemoteFile("f2", "2", "h2")]
    plan = plan_sync({"1": "h1", "2": "h2"}, remote)
    assert plan.counts() == {"added": 0, "updated": 0, "skipped": 2, "removed": 0}
    assert plan.stale == {}


def test_removed_articles_are_deleted_only_when_allowed():
    remote = [RemoteFile("f1", "1", "h1"), RemoteFile("f9", "9", "h9")]
    assert plan_sync({"1": "h1"}, remote).removed == ["9"]
    guarded = plan_sync({"1": "h1"}, remote, allow_removals=False)
    assert guarded.removed == [] and guarded.stale == {}


def test_duplicate_remote_files_are_cleaned_up():
    remote = [RemoteFile("old", "1", "h1", created_at=1), RemoteFile("new", "1", "h1", created_at=2)]
    plan = plan_sync({"1": "h1"}, remote)
    assert plan.skipped == ["1"]
    assert plan.stale == {"1": ["old"]}


def test_chunk_estimate_matches_sliding_window():
    assert estimate_chunks(0) == 0
    assert estimate_chunks(600) == 1
    assert estimate_chunks(601) == 2      # second window starts at token 500
    assert estimate_chunks(1100) == 2
    assert estimate_chunks(1101) == 3
