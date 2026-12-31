"""
IRIS - the crawl queue (URL frontier), made visible.

Scrapy keeps the links it still has to visit in its scheduler, in memory. QueueTracker keeps a copy of that
queue as the crawl runs, so the Indexing page can show it live:

    ObservedScheduler.enqueue_request  -> a link enters the queue      (or is dropped: already seen)
    ObservedScheduler.next_request     -> the link at the front leaves the queue and is downloaded
    IrisSpider.mark                    -> the download ended: saved, skipped (and why) or error

The page shows ONE list (supervisor, December 2026): every link keeps its number from when it entered the queue,
and its status changes in place: waiting -> downloading -> saved / skipped / error.

The real queue gives priority to pages close to the start address (DEPTH_PRIORITY = 1, breadth-first) and is
first-in-first-out (FIFO) among pages at the same depth, so the copy is shown in that order: depth, then arrival.
"""

import itertools
import time
from collections import Counter, deque

from scrapy.core.scheduler import Scheduler

SHOWN = 25  # links of the queue the page lists
RECENT = 12  # links just taken from the queue
DONE = 10  # finished links the one-list view shows above the ones downloading
ACTIVE = 10  # links downloading now that the view shows (up to the number of parallel workers)
STATUSES = ("saved", "skipped", "error")


class QueueTracker:
    """A copy of the scheduler's queue plus counts. Pure Python, so it is easy to test."""

    def __init__(self):
        self._order = itertools.count()
        self.pending = {}  # key -> (depth, arrival, url)
        self.recent = deque(maxlen=RECENT)
        self.enqueued = 0  # links that entered the queue
        self.dequeued = 0  # links taken from the queue to be downloaded
        self.duplicates = 0  # links refused because they were already queued or visited

        self.active = {}  # url -> entry of a link downloading now
        self.done = deque(maxlen=DONE)  # the last links that finished, newest first
        self.counts = Counter()  # saved / skipped / error
        self.dropped = 0  # links still waiting when Stop indexing was pressed
        self.drop_note = ""
        self.first = None  # how the start address ended: the Indexing page explains a failed start

    def added(self, key, url, depth):
        self.pending[key] = (depth, next(self._order), url)
        self.enqueued += 1

    def refused(self):
        self.duplicates += 1

    def taken(self, key, url, depth, redirected_from=None):
        entry = self.pending.pop(key, None)
        self.dequeued += 1
        self.recent.appendleft({"url": url, "depth": depth, "at": round(time.time())})
        if redirected_from and redirected_from in self.active:  # the old address only pointed here
            self.finish(redirected_from, "skipped", "redirected")
        number = entry[1] + 1 if entry else self.enqueued
        self.active[url] = {"number": number, "url": url, "depth": depth, "status": "downloading", "note": ""}

    def finish(self, url, status, note=""):
        """The download of url ended. status: saved, skipped or error; note says why (e.g. "robots.txt")."""
        entry = self.active.pop(url, None)
        if entry is None:
            entry = {"number": None, "url": url, "depth": None}
        entry = dict(entry, status=status, note=note)
        if entry["number"] == 1 and self.first is None:
            self.first = {"url": url, "status": status, "note": note}
        self.counts[status] += 1
        self.done.appendleft(entry)

    def cancel_active(self, note="stopped"):
        """The crawl ended early (Stop indexing): the downloads in progress and the links still waiting are
        dropped, so the list does not show them as if they were still going to be downloaded."""
        for url in list(self.active):
            self.finish(url, "skipped", "stopped while downloading" if note == "stopped" else note)
        self.dropped = len(self.pending)
        self.drop_note = "stopped before download" if note == "stopped" else "not downloaded"
        self.counts["skipped"] += self.dropped

    def snapshot(self, shown=SHOWN):
        """What the page shows: the next links in queue order, the last ones taken, and the counts."""
        waiting = sorted(self.pending.values())[:shown]
        left = 0 if self.dropped else len(self.pending)
        return {
            "size": left,
            "dropped": self.dropped,
            "first": self.first,
            "next": [{"position": i + 1, "url": url, "depth": depth} for i, (depth, _, url) in enumerate(waiting)],
            "recent": list(self.recent),
            "items": self.items(shown),
            "counts": {
                "saved": self.counts["saved"],
                "skipped": self.counts["skipped"],
                "error": self.counts["error"],
                "downloading": len(self.active),
                "waiting": left,
            },
            "enqueued": self.enqueued,
            "dequeued": self.dequeued,
            "duplicates": self.duplicates,
        }

    def items(self, shown=SHOWN):
        """The one list: the last finished links (oldest of them first), the ones downloading, then the next
        waiting ones in queue order. Every link keeps its queue number."""
        waiting = sorted(self.pending.values())[:shown]
        finished = list(reversed(self.done))
        active = sorted(self.active.values(), key=lambda e: e["number"])[:ACTIVE]
        status, note = ("skipped", self.drop_note) if self.dropped else ("waiting", "")
        return (
            finished
            + active
            + [
                {"number": arrival + 1, "url": url, "depth": depth, "status": status, "note": note}
                for depth, arrival, url in waiting
            ]
        )


class ObservedScheduler(Scheduler):
    """Scrapy's own scheduler; it only also tells a QueueTracker what goes in and out."""

    tracker = None  # set by the job runner (crawler.index_job)

    def enqueue_request(self, request):
        accepted = super().enqueue_request(request)
        if self.tracker is not None:
            if accepted:
                self.tracker.added(id(request), request.url, request.meta.get("depth", 0))
            else:
                self.tracker.refused()
        return accepted

    def next_request(self):
        request = super().next_request()
        if request is not None and self.tracker is not None:
            redirects = request.meta.get("redirect_urls") or []
            self.tracker.taken(
                id(request),
                request.url,
                request.meta.get("depth", 0),
                redirected_from=redirects[-1] if redirects else None,
            )
        return request
