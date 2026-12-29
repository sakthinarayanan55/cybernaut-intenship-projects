"""Lightweight middleware for DB query count & latency logging in DEBUG mode."""
import logging
import time

from django.conf import settings
from django.db import connection

logger = logging.getLogger("core.query_debug")


class QueryCountDebugMiddleware:
    """Attach X-DB-Query-Count and X-DB-Query-Time-Ms headers and log slow/heavy requests in DEBUG."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not settings.DEBUG or settings.TESTING:
            return self.get_response(request)

        start = time.perf_counter()
        initial_queries = len(connection.queries)
        response = self.get_response(request)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        query_count = max(0, len(connection.queries) - initial_queries)

        response["X-DB-Query-Count"] = str(query_count)
        response["X-DB-Query-Time-Ms"] = f"{elapsed_ms:.1f}"

        if not request.path.startswith(("/static/", "/media/", "/api/poll/")):
            logger.info(
                "%s %s -> %s | queries=%d | %.1fms",
                request.method,
                request.path,
                response.status_code,
                query_count,
                elapsed_ms,
            )
        return response
