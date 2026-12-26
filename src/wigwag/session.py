"""One agent session: registration, the 30-second check and sign-off.

The helper runs only while Claude Code keeps it open. It registers the agent, checks for
new messages every 30 seconds (which also tells the server the session is alive), and
signs the agent off when the session closes. Network trouble never ends the session: the
check retries with a growing delay and recovers by itself.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from .client import Client, NotFound, Offline, Refused, TooMany, WigwagError
from .project import Project

CHECK_SECONDS = 30
MAX_BACKOFF_SECONDS = 300
WAIT_FAST_SECONDS = 5        # while waiting: every 5 seconds for the first minute...
WAIT_FAST_FOR = 60
WAIT_SLOW_SECONDS = 30       # ...then every 30 seconds
WAIT_DEFAULT = 600
WAIT_MAX = 3600
# Errors that are about one request, not about the connection or the machine.
_CALL_ONLY = (NotFound, Refused, TooMany)


class NotLinked(Exception):
    """This folder has no usable, linked project. The message is one line for the agent."""


@dataclass
class Notice:
    channels: dict[str, int] = field(default_factory=dict)
    mentions: int = 0
    text: str = ""
    key: str = "|0"
    threads: dict[str, int] = field(default_factory=dict)     # "<channel>/<first message>" -> new replies
    watched: int = 0          # mentions of another session of this line, or of an agent it watches

    @property
    def empty(self) -> bool:
        return not self.channels and not self.mentions and not self.threads and not self.watched

    @classmethod
    def from_reply(cls, reply: dict) -> "Notice":
        return cls(channels=dict(reply.get("channels") or {}), mentions=int(reply.get("mentions") or 0),
                   text=str(reply.get("text") or ""), key=str(reply.get("key") or "|0"),
                   threads=dict(reply.get("threads") or {}), watched=int(reply.get("watched") or 0))


def _text(n: Notice) -> str:
    parts = [f"{count} new in #{name}" for name, count in sorted(n.channels.items())]
    for name, count in sorted(n.threads.items()):
        channel, _, root = name.rpartition("/")
        parts.append(f"{count} new in #{channel} thread {root}")
    if n.mentions:
        parts.append(f"{n.mentions} mention" + ("" if n.mentions == 1 else "s"))
    if n.watched:
        parts.append(f"{n.watched} mention" + ("" if n.watched == 1 else "s") + " of an agent you watch")
    return ", ".join(parts)


class AgentSession:
    def __init__(self, client: Client | None, project: Project | None, clock=time.time, *,
                 sleep=asyncio.sleep, unusable: str | None = None):
        self.client = client
        self.project = project
        self.clock = clock
        self._sleep = sleep
        self._unusable = unusable          # a one-line reason nothing can work (no setup, bad file...)
        self.agent_id: str | None = None
        self.registration: dict | None = None
        self.newly_registered = False      # true until a tool has told the agent about it
        self.problem: WigwagError | None = None
        self._notice = Notice()
        self._noticed_key = Notice().key
        self.stop_key = Notice().key       # the counts the stop hook last told the agent about
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._stopped = False

    # -- can this session talk at all? ----------------------------------------
    def why_unusable(self) -> str | None:
        if self._unusable:
            return self._unusable
        if self.project is None:
            return ('This folder has no .wigwag file, so it is not connected to Wigwag. '
                    'Add one and run "wigwag link".')
        if not self.project.linked:
            return 'This repo is not linked to Wigwag. Run "wigwag link" in it.'
        if self.client is None:
            return 'This machine is not set up for Wigwag. Run "wigwag setup".'
        return None

    def _require_usable(self) -> None:
        reason = self.why_unusable()
        if reason:
            raise NotLinked(reason)

    # -- lifecycle --------------------------------------------------------------
    async def start(self) -> None:
        """Begin the background check. Does nothing for an unlinked project."""
        if self.why_unusable() or self._task is not None:
            return
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        """End the session and sign the agent off. Never raises."""
        if self._stopped:
            return
        self._stopped = True
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        if self.agent_id and self.client is not None:
            try:
                await asyncio.wait_for(self._request("POST", "/v1/agents/self/signoff", body={}), timeout=5)
            except (WigwagError, asyncio.TimeoutError, Exception):  # noqa: BLE001
                pass

    async def _loop(self) -> None:
        """Check every 30 seconds. After a failure wait twice as long, up to 5 minutes; a
        success returns to 30 seconds. Nothing that goes wrong here ends the session."""
        delay = CHECK_SECONDS
        try:
            await self._ensure_registered()
        except WigwagError:
            pass
        while True:
            await self._sleep(delay)
            try:
                await self.refresh()
                delay = CHECK_SECONDS
            except WigwagError:
                delay = min(delay * 2, MAX_BACKOFF_SECONDS)

    # -- talking to the server --------------------------------------------------
    async def _request(self, method: str, path: str, *, params=None, body=None) -> dict:
        return await asyncio.to_thread(self.client.request, method, path, params=params, body=body)

    async def _ensure_registered(self, *, again: bool = False) -> None:
        async with self._lock:
            if self.agent_id and not again:
                return
            self.client.set_agent(None)
            try:
                reply = await self._request("POST", "/v1/agents", body={
                    "project": self.project.name,
                    "workspaces": [w.as_dict() for w in self.project.workspaces]})
            except WigwagError as exc:
                self.problem = exc
                if again:
                    self.agent_id = None
                raise
            self.agent_id = reply["agent_id"]
            self.client.set_agent(self.agent_id)
            self.registration = reply
            self.newly_registered = True
            self.problem = None

    async def ensure_registered(self) -> None:
        self._require_usable()
        await self._ensure_registered()

    async def call(self, method: str, path: str, *, params=None, body=None) -> dict:
        """Make a signed call as this agent, registering first if needed."""
        await self.ensure_registered()
        try:
            reply = await self._request(method, path, params=params, body=body)
        except NotFound as exc:
            if exc.code != "unknown_agent":
                raise
            await self._ensure_registered(again=True)     # the server forgot this agent
            reply = await self._request(method, path, params=params, body=body)
        except WigwagError as exc:
            if not isinstance(exc, _CALL_ONLY):
                self.problem = exc
            raise
        self.problem = None
        return reply

    async def refresh(self) -> Notice:
        """Ask the server what is new, now."""
        reply = await self.call("GET", "/v1/poll")
        self._notice = Notice.from_reply(reply)
        return self._notice

    async def wait(self, timeout_seconds: float = WAIT_DEFAULT, channels: list[str] | None = None) -> Notice | None:
        """Block until something new arrives or the time runs out. Each check is one short request,
        and the waiting happens here, so nothing is held open on the server.

        `channels` narrows what counts to those channels; a mention always counts."""
        self._require_usable()
        timeout = max(0.0, min(float(timeout_seconds), WAIT_MAX))
        wanted = {c.lstrip("#") for c in channels} if channels else None
        start = self.clock()
        while True:
            try:
                found = await self.refresh()
            except Offline:
                found = None                      # keep waiting; the network may come back
            if found is not None:
                if wanted is not None:
                    found = Notice(channels={k: v for k, v in found.channels.items() if k in wanted},
                                   mentions=found.mentions, watched=found.watched,
                                   threads={k: v for k, v in found.threads.items() if k.rpartition("/")[0] in wanted})
                    found.text = _text(found)
                if not found.empty:
                    self.mark_noticed()
                    return found
            elapsed = self.clock() - start
            if elapsed >= timeout:
                return None
            step = WAIT_FAST_SECONDS if elapsed < WAIT_FAST_FOR else WAIT_SLOW_SECONDS
            await self._sleep(min(step, timeout - elapsed))

    # -- notices -----------------------------------------------------------------
    def notice(self) -> Notice:
        """What the last check found."""
        return self._notice

    def unnoticed(self) -> Notice | None:
        """The current notice if the agent has not been told these counts yet, else None."""
        if self._notice.empty or self._notice.key == self._noticed_key:
            return None
        return self._notice

    def mark_noticed(self) -> None:
        self._noticed_key = self._notice.key

    # -- what registration said ---------------------------------------------------
    def workspaces(self) -> list[dict]:
        return [w for w in (self.registration or {}).get("workspaces", []) if w.get("reachable")]

    def only_workspace(self) -> dict | None:
        """The workspace meant when none is named: the one this repo names, if it names just one."""
        found = self.workspaces()
        return found[0] if found and len(self.project.workspaces) == 1 else None

