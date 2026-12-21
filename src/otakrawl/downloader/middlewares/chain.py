"""The middlewares of a crawl as one unit: requests go down the list, responses back up."""

from __future__ import annotations

from ...core.models import Request, Response
from .base import BaseMiddleware
from .headers import DEFAULT_USER_AGENT, DefaultHeadersMiddleware
from .redirect import RedirectMiddleware
from .retry import RetryMiddleware
from .robots import RobotsTxtMiddleware
from .throttle import AutoThrottleMiddleware


def default_middlewares(
    user_agent: str | None,
    rotate_user_agents: bool,
    site_delays: dict[str, float],
    obey_robots: bool,
    proxy: str | None = None,
) -> list[BaseMiddleware]:
    """The stack an engine uses when it is given none."""
    middlewares: list[BaseMiddleware] = [
        DefaultHeadersMiddleware(user_agent=user_agent, rotate=rotate_user_agents),
        RedirectMiddleware(),
        RetryMiddleware(),
        AutoThrottleMiddleware(site_delays=site_delays),
    ]
    if obey_robots:
        # Rules for the bot's own name apply to it, not only the "*" group.
        middlewares.insert(0, RobotsTxtMiddleware(agent=user_agent or DEFAULT_USER_AGENT, proxy=proxy))
    return middlewares


class MiddlewareChain:
    """Runs the hooks of every middleware, in the order each kind of hook needs."""

    def __init__(self, middlewares: list[BaseMiddleware]) -> None:
        self.middlewares = middlewares

    def ready_in(self, request: Request) -> float:
        """Seconds before the middlewares would let ``request`` through without waiting."""
        return max((mw.ready_in(request) for mw in self.middlewares), default=0.0)

    def claim(self, request: Request) -> None:
        for mw in self.middlewares:
            mw.claim(request)

    def release(self, request: Request) -> None:
        for mw in self.middlewares:
            mw.release(request)

    async def process_request(self, request: Request) -> tuple[Response | None, int]:
        """Pass ``request`` down the chain.

        Returns the response of a middleware that answered it itself (blocked by
        robots.txt, cached), if any, and how many middlewares ran before that one.
        """
        for i, mw in enumerate(self.middlewares):
            response = await mw.process_request(request)
            if response is not None:
                return response, i
        return None, len(self.middlewares)

    async def process_response(
        self, request: Request, response: Response, ran: int
    ) -> tuple[Response, Request | None]:
        """Pass ``response`` back up through the first ``ran`` middlewares.

        Only middlewares that saw the request see the response: a robots.txt block
        was never downloaded, so AutoThrottle must not time it. Returns the response,
        and the request to send instead of handing it on (a retry or a redirect), if any.
        """
        for mw in reversed(self.middlewares[:ran]):
            result = await mw.process_response(request, response)
            if isinstance(result, Request):
                return response, result
            response = result
        return response, None

    async def process_exception(self, request: Request, exc: Exception) -> Request | None:
        """The request to send again after a failed fetch, if a middleware wants one."""
        for mw in reversed(self.middlewares):
            retry = await mw.process_exception(request, exc)
            if retry is not None:
                return retry
        return None
