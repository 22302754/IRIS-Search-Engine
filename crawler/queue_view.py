"""
IRIS - the crawl queue (URL frontier), made visible.

Scrapy keeps the links it still has to visit in its scheduler, in memory. QueueTracker keeps a copy of that
queue as the crawl runs, so the Indexing page can show it live:

    ObservedScheduler.enqueue_request  -> a link enters the queue      (or is dropped: already seen)
    ObservedScheduler.next_request     -> the link at the front leaves the queue and is downloaded

The real queue gives priority to pages close to the start address (DEPTH_PRIORITY = 1, breadth-first) and is
first-in-first-out (FIFO) among pages at the same depth, so the copy is shown in that order: depth, then arrival.
"""
import itertools
import time
from collections import deque

from scrapy.core.scheduler import Scheduler

SHOWN = 25          # links of the queue the page lists
RECENT = 12         # links just taken from the queue


class QueueTracker:
    """A copy of the scheduler's queue plus counts. Pure Python, so it is easy to test."""

    def __init__(self):
        self._order = itertools.count()
        self.pending = {}                 # key -> (depth, arrival, url)
        self.recent = deque(maxlen=RECENT)
        self.enqueued = 0                 # links that entered the queue
        self.dequeued = 0                 # links taken from the queue to be downloaded
        self.duplicates = 0               # links refused because they were already queued or visited

    def added(self, key, url, depth):
        self.pending[key] = (depth, next(self._order), url)
        self.enqueued += 1

    def refused(self):
        self.duplicates += 1

    def taken(self, key, url, depth):
        self.pending.pop(key, None)
        self.dequeued += 1
        self.recent.appendleft({"url": url, "depth": depth, "at": round(time.time())})

    def snapshot(self, shown=SHOWN):
        """What the page shows: the next links in queue order, the last ones taken, and the counts."""
        waiting = sorted(self.pending.values())[:shown]
        return {
            "size": len(self.pending),
            "next": [{"position": i + 1, "url": url, "depth": depth} for i, (depth, _, url) in enumerate(waiting)],
            "recent": list(self.recent),
            "enqueued": self.enqueued,
            "dequeued": self.dequeued,
            "duplicates": self.duplicates,
        }


class ObservedScheduler(Scheduler):
    """Scrapy's own scheduler; it only also tells a QueueTracker what goes in and out."""

    tracker = None                        # set by the job runner (crawler.index_job)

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
            self.tracker.taken(id(request), request.url, request.meta.get("depth", 0))
        return request
