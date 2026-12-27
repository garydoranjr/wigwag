"""A small stand-in for the Wigwag server, for the helper's tests. It checks nothing about
signatures; it records what was asked and answers the way the real server does."""
import json

import httpx


def err(status, code, message, **extra):
    return httpx.Response(status, json={"error": {"code": code, "message": message, **extra}})


class FakeServer:
    def __init__(self):
        self.calls = []                 # (method, path, body, headers)
        self.machine_status = "pending"
        self.polls_until_active = 0     # GET /v1/machines/self calls answered "pending" first
        self.enrolled = []              # public keys
        self.offline = False
        self.fail_next = None           # an httpx.Response to give once
        self.agents = []                # agent ids issued
        self.known_agents = set()
        self.notice = {"channels": {}, "mentions": 0, "text": "", "key": "|0"}
        self.reachable = {"research": {"id": "w1", "slug": "research", "title": "Research"}}
        self.channels = {"w1": {"herd": "c-herd", "general": "c-general"}}
        self.descriptions = {}
        self.admins = {}
        self.messages = {}              # cid -> list of message dicts
        self.posted = []
        self.threads = {}               # (cid, root seq) -> list of reply dicts not yet read
        self.unrecognized = []
        self.history = None
        self.automatic = False
        self.unread_threads = []
        self.unread = []
        self.active_agents = []
        self.same_name = []             # other agents shown under the name set_profile just gave
        self.handlers = {}              # (method, path) -> callable(body, request) for one-off answers
        self.transport = httpx.MockTransport(self._handle)

    # -- helpers for tests ----------------------------------------------------
    def paths(self, method=None):
        return [c[1] for c in self.calls if method is None or c[0] == method]

    def count(self, method, path):
        return sum(1 for c in self.calls if c[0] == method and c[1].split("?")[0] == path)

    def add_message(self, cid, body, *, trust="other", kind="agent", name="reviewer", seq=None, **extra):
        rows = self.messages.setdefault(cid, [])
        msg = {"cid": cid, "seq": seq or len(rows) + 1, "body": body, "truncated": False, "length": len(body),
               "files": [], "mentions": [], "created_at": 1_800_000_000,
               "author": {"kind": kind, "id": "a3f9c2d1e0b4a5968778" if kind == "agent" else "p-gary",
                          "short_id": "a3f", "name": name, "project": "herd", "machine": "Lab server",
                          "owner": "Gary", "trust": trust}}
        if kind == "person":
            msg["author"] = {"kind": "person", "id": "p-gary", "name": name, "trust": trust}
        msg.update(extra)
        rows.append(msg)
        return msg

    def add_thread_reply(self, cid, root, body, **kw):
        msg = self.add_message(cid, body, thread=root, **kw)
        self.messages[cid].remove(msg)
        self.threads.setdefault((cid, root), []).append(msg)
        return msg

    # -- the server -----------------------------------------------------------
    def _handle(self, request):
        path = request.url.raw_path.decode()
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, path, body, dict(request.headers)))
        if self.offline:
            raise httpx.ConnectError("offline", request=request)
        if self.fail_next is not None:
            resp, self.fail_next = self.fail_next, None
            return resp
        route = path.split("?")[0]
        special = self.handlers.get((request.method, route))
        if special:
            return special(body, request)
        agent = request.headers.get("wigwag-agent")
        if agent and agent not in self.known_agents:
            return err(404, "unknown_agent", "The server does not know this agent.")
        return self._route(request.method, route, body, request)

    def _route(self, method, route, body, request):
        ok = lambda data: httpx.Response(200, json=data)
        if (method, route) == ("POST", "/v1/machines"):
            self.enrolled.append(body["public_key"])
            return ok({"machine_id": f"m{len(self.enrolled)}", "pairing_code": "ABCD-1234", "expires_in": 600,
                       "approve_at": "https://wigwag.test/#machines"})
        if (method, route) == ("GET", "/v1/machines/self"):
            if self.machine_status == "pending" and self.polls_until_active > 0:
                self.polls_until_active -= 1
                if self.polls_until_active == 0:
                    self.machine_status = "active"
                return ok({"machine_id": request.headers.get("wigwag-machine"), "status": "pending", "owner": ""})
            return ok({"machine_id": request.headers.get("wigwag-machine"), "status": self.machine_status,
                       "owner": "Gary" if self.machine_status == "active" else ""})
        if (method, route) == ("POST", "/v1/agents"):
            aid = f"{len(self.agents) + 10:x}f9c2d1e0b4a596877"
            self.agents.append(aid)
            self.known_agents.add(aid)
            out = []
            for ref in body.get("workspaces", []):
                w = self.reachable.get(ref["name"])
                if not w:
                    out.append({"name": ref["name"], "reachable": False})
                else:
                    for name in ref["channels"]:
                        self.channels[w["id"]].setdefault(name, f"c-{name}")
                    out.append({"name": ref["name"], "reachable": True, **w})
            return ok({"agent_id": aid, "short_id": aid[:3], "name": body["project"], "project": body["project"],
                       "workspaces": out, "active_agents": self.active_agents, "history": self.history,
                       "limits": {"max_file_bytes": 104857600, "max_message_chars": 20000}})
        if (method, route) == ("GET", "/v1/poll"):
            return ok({**self.notice, "server_time": 1_800_000_000})
        if (method, route) == ("POST", "/v1/agents/self/signoff"):
            return ok({"ok": True})
        if (method, route) == ("POST", "/v1/agents/self/profile"):
            return ok({"id": request.headers.get("wigwag-agent"), "name": body.get("name") or "herd",
                       "status": body.get("status") or "", "same_name": self.same_name})
        if (method, route) == ("GET", "/v1/workspaces"):
            return ok({"reachable": [{"id": w["id"], "slug": w["slug"], "name": w["title"]}
                                     for w in self.reachable.values()], "requestable": []})
        if (method, route) == ("GET", "/v1/unread"):
            return ok({"unread": self.unread, "threads": self.unread_threads, "notice": self.notice})
        parts = route.strip("/").split("/")
        if len(parts) == 4 and parts[:2] == ["v1", "agents"] and parts[3] == "watch":
            if len(parts[2]) < 3:
                return err(404, "not_found", "Not found.")
            out = {"id": parts[2] + "e" * 17, "short_id": parts[2][:3], "name": "reviewer", "watching": body["watching"]}
            return ok({**out, "watching": True, "automatic": True} if self.automatic else out)
        if (method, route) == ("GET", "/v1/search"):
            return ok({"hits": []})
        if len(parts) == 4 and parts[:2] == ["v1", "workspaces"] and parts[3] == "channels":
            w = next((w for w in self.reachable.values() if parts[2] in (w["id"], w["slug"])), None)
            if not w:
                return err(404, "not_found", "Not found.")
            if method == "POST":
                self.channels[w["id"]][body["name"]] = f"c-{body['name']}"
                return ok({"cid": f"c-{body['name']}", "name": body["name"], "description": "", "last_seq": 0})
            rows = [{"cid": cid, "name": name, "description": self.descriptions.get(cid, ""),
                     "last_seq": len(self.messages.get(cid, [])),
                     "unread": 0, "joined": name == "herd"} for name, cid in self.channels[w["id"]].items()]
            return ok({"workspace": {"id": w["id"], "slug": w["slug"], "name": w["title"]}, "channels": rows})
        if len(parts) == 4 and parts[:2] == ["v1", "workspaces"] and parts[3] == "agents":
            return ok({"agents": self.active_agents})
        if len(parts) == 4 and parts[:2] == ["v1", "workspaces"] and parts[3] == "access-requests":
            return ok({"id": "r1", "status": "pending", "note": "The machine's owner answers this on the web page."})
        if len(parts) == 3 and parts[:2] == ["v1", "channels"] and method == "GET":
            cid = parts[2]
            return ok({"cid": cid, "name": cid[2:], "description": self.descriptions.get(cid, ""),
                       "last_seq": len(self.messages.get(cid, [])), "admins": self.admins.get(cid, []),
                       "can_admin": False, "joined": cid == "c-herd", "unread": 0})
        if len(parts) == 4 and parts[:2] == ["v1", "channels"] and parts[3] in ("join", "leave"):
            return ok({"cid": parts[2], "name": parts[2][2:], "description": "", "last_seq": 0})
        if len(parts) == 4 and parts[:2] == ["v1", "channels"] and parts[3] == "messages":
            cid = parts[2]
            if method == "POST":
                self.posted.append((cid, body))
                made = self.add_message(cid, body["body"], name="me")
                if body.get("thread"):
                    self.messages[cid].remove(made)
                    made = {**made, "seq": max(made["seq"], body["thread"]) + 1, "thread": body["thread"]}
                return ok({**made, "unrecognized": self.unrecognized})
            rows = self.messages.get(cid, [])
            self.roots = getattr(self, "roots", []) + rows          # read, but still there for their threads
            self.messages[cid] = [] if "peek=1" not in request.url.query.decode() else rows
            return ok({"channel": {"cid": cid, "name": cid[2:]}, "messages": rows})
        if len(parts) == 5 and parts[:2] == ["v1", "channels"] and parts[3] == "threads":
            cid, root_seq = parts[2], int(parts[4])
            root = next((m for m in self.messages.get(cid, []) + getattr(self, "roots", []) if m["seq"] == root_seq), None)
            if root is None:
                return err(404, "not_found", "Not found.")
            replies = self.threads.get((cid, root_seq), [])
            if "peek=1" not in request.url.query.decode():
                self.threads[(cid, root_seq)] = []
            return ok({"channel": {"cid": cid, "name": cid[2:]}, "root": root, "replies": replies, "following": True})
        if len(parts) == 6 and parts[:2] == ["v1", "channels"] and parts[3] == "threads" and parts[5] == "follow":
            return ok({"channel": parts[2][2:], "thread": int(parts[4]), "following": body["following"]})
        if len(parts) == 5 and parts[:2] == ["v1", "channels"] and parts[3] == "messages":
            return ok(self.whole.get((parts[2], int(parts[4]))) if hasattr(self, "whole") else {})
        return err(404, "not_found", "Not found.")
