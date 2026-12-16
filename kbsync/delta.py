"""Decide what to upload: pure logic, no I/O, so it is fully unit-testable.

State lives in the vector store itself: every uploaded file carries
`article_id` and `content_hash` attributes. Comparing those with a fresh
scrape tells us exactly what changed, so the daily container needs no disk
or database and can be thrown away after each run.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class RemoteFile:
    file_id: str
    article_id: str
    content_hash: str
    created_at: int = 0


@dataclass
class SyncPlan:
    added: list[str] = field(default_factory=list)      # article ids to upload for the first time
    updated: list[str] = field(default_factory=list)    # article ids whose content changed
    skipped: list[str] = field(default_factory=list)    # unchanged
    removed: list[str] = field(default_factory=list)    # gone from the help center
    # Remote files to delete, per article. For updated articles they are deleted
    # only after the replacement upload succeeds.
    stale: dict[str, list[str]] = field(default_factory=dict)

    def counts(self) -> dict[str, int]:
        return {"added": len(self.added), "updated": len(self.updated),
                "skipped": len(self.skipped), "removed": len(self.removed)}


def plan_sync(local: dict[str, str], remote: list[RemoteFile], allow_removals: bool = True) -> SyncPlan:
    """Compare {article_id: content_hash} from the scrape with files already in the store.

    - Unchanged articles are skipped.
    - Changed articles get a new file; the old file id is queued for deletion
      (deleted only after the new upload succeeds, so search never loses the article).
    - Duplicate remote files for one article (e.g. from an interrupted run) are cleaned up.
    - Removals are only applied on a complete scrape; a partial or failed scrape must
      never wipe the knowledge base.
    """
    by_article: dict[str, list[RemoteFile]] = {}
    for f in remote:
        by_article.setdefault(f.article_id, []).append(f)

    plan = SyncPlan()
    for article_id, content_hash in local.items():
        files = sorted(by_article.get(article_id, []), key=lambda f: f.created_at, reverse=True)
        if not files:
            plan.added.append(article_id)
            continue
        keep = next((f for f in files if f.content_hash == content_hash), None)
        if keep is None:
            plan.updated.append(article_id)
            plan.stale[article_id] = [f.file_id for f in files]
        else:
            plan.skipped.append(article_id)
            if len(files) > 1:
                plan.stale[article_id] = [f.file_id for f in files if f is not keep]

    if allow_removals:
        for article_id in sorted(set(by_article) - set(local)):
            plan.removed.append(article_id)
            plan.stale[article_id] = [f.file_id for f in by_article[article_id]]
    return plan
