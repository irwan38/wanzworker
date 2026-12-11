#!/usr/bin/env python3
"""
WanzWorker 1.0.0 — PR.SOCIAL Worker API client for Instagram follow/like tasks.

You run this with YOUR OWN PR.SOCIAL API key and YOUR OWN Instagram accounts.
The program never asks for or stores your Instagram password: you log in
manually in the browser window it opens, and the session stays in a local
browser profile folder on your computer.

Usage:
    python wanzworker.py                 # run worker (config.json)
    python wanzworker.py --login USER    # open browser to log in one account
    python wanzworker.py --demo          # simulated run, no key / no Instagram
    python wanzworker.py --once          # do at most one task per account

Docs: https://api.pr.social/docs/worker
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

PROGRAM_CODE = "wanzworker"
VERSION = "1.0.0"
API_BASE = "https://api.pr.social/api/v1"
USER_AGENT = f"WanzWorker/{VERSION} (+https://pr.social)"

# Instagram service ids on PR.SOCIAL (verified from /services).
SERVICE_FOLLOW = 1
SERVICE_LIKE = 2

# --------------------------------------------------------------------------
# Market / program errors: shown to the buyer with the link from the API.
# --------------------------------------------------------------------------
PROGRAM_ERROR_MESSAGES = {
    "program_not_bought": (
        "This PR.SOCIAL account has not bought WanzWorker. "
        "Buy it here: {program_url}"
    ),
    "program_updates_ended": (
        "Your free-update period has ended and this version is newer than "
        "your purchase. Renew updates or download your version here: "
        "{purchases_url}"
    ),
    "program_version_unknown": (
        "This build version is not registered on PR.SOCIAL Market. "
        "Please download the program again from your Market purchases."
    ),
    "program_not_on_sale": (
        "WanzWorker is not on sale yet (in review). Only the developer and "
        "the PR.SOCIAL team can use it until it is published."
    ),
    "program_removed": (
        "WanzWorker was removed from PR.SOCIAL Market and no longer works."
    ),
    "program_header": (
        "Program identification header was rejected. Please download the "
        "program again from your Market purchases."
    ),
}


class ProgramError(Exception):
    """A Market program error that must be shown to the buyer, then stop."""

    def __init__(self, code: str, payload: dict):
        self.code = code
        template = PROGRAM_ERROR_MESSAGES.get(code, "Program error: {code}")
        message = template.format(
            code=code,
            program_url=payload.get("program_url", "https://pr.social/market"),
            purchases_url=payload.get("purchases_url", "https://pr.social/market"),
        )
        super().__init__(message)


class ApiError(Exception):
    def __init__(self, code: str, payload: dict | None = None):
        self.code = code
        self.payload = payload or {}
        self.retry_after = int(self.payload.get("retry_after") or 0)
        super().__init__(code)


def mask_key(key: str) -> str:
    if not key:
        return "(empty)"
    if len(key) <= 10:
        return key[:5] + "***"
    return key[:8] + "***" + key[-2:]


# --------------------------------------------------------------------------
# API client (stdlib only). `transport` is injectable for tests.
# --------------------------------------------------------------------------
def _urllib_transport(method: str, url: str, headers: dict, body: bytes | None):
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:  # 400/404/429/500 still carry JSON
        return e.code, e.read().decode("utf-8", "replace")


class ApiClient:
    def __init__(self, api_key: str, transport=None, base: str = API_BASE):
        self.api_key = api_key
        self.transport = transport or _urllib_transport
        self.base = base.rstrip("/")

    def call(self, method: str, path: str, params: dict | None = None,
             body: dict | None = None) -> dict:
        query = dict(params or {})
        query["api_token"] = self.api_key
        url = f"{self.base}{path}?{urllib.parse.urlencode(query)}"
        headers = {
            "User-Agent": USER_AGENT,
            # Required by PR.SOCIAL Market on EVERY request.
            "X-PR-Program": f"{PROGRAM_CODE}/{VERSION}",
        }
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        status, text = self.transport(method, url, headers, data)
        try:
            payload = json.loads(text) if text else {}
        except json.JSONDecodeError:
            raise ApiError("server_error", {"http_status": status})
        error = payload.get("error")
        if error:
            if error in PROGRAM_ERROR_MESSAGES:
                raise ProgramError(error, payload)
            raise ApiError(error, payload)
        return payload

    # -- endpoints ---------------------------------------------------------
    def services(self) -> list:
        return self.call("GET", "/services").get("services", [])

    def add_accounts(self, usernames: list[str]) -> dict:
        return self.call("POST", "/accounts/add",
                         body={"platform": "instagram", "usernames": usernames})

    def confirm_state(self, usernames: list[str], post: bool = False) -> dict:
        params = {"usernames": ",".join(usernames)}
        if post:
            params["post"] = "1"
        return self.call("GET", "/accounts/confirm", params)

    def limits(self, usernames: list[str]) -> dict:
        return self.call("GET", "/accounts/limits",
                         {"usernames": ",".join(usernames)})

    def get_order(self, service_id: int, username: str) -> dict:
        payload = self.call("GET", "/getOrder",
                            {"service_id": service_id,
                             "account_identity": username})
        return payload.get("response") or {}

    def check(self, order_id, username: str) -> dict:
        return self.call("GET", "/check",
                         {"order_id": order_id, "account_identity": username})

    def ignore(self, order_id, username: str) -> dict:
        return self.call("GET", "/ignore",
                         {"order_id": order_id, "account_identity": username})

    def cancel(self, order_id, username: str) -> dict:
        return self.call("GET", "/cancel",
                         {"order_id": order_id, "account_identity": username})


# --------------------------------------------------------------------------
# Instagram actor (Playwright). Result codes:
#   done | already_done | requested | broken_link | checkpoint | limited |
#   not_logged_in | failed
# --------------------------------------------------------------------------
FOLLOW_TEXTS = ["Follow", "Follow Back", "Ikuti", "Ikuti Balik"]
FOLLOWING_TEXTS = ["Following", "Requested", "Diikuti", "Diminta", "Message",
                   "Kirim Pesan"]
LIKE_LABELS = ["Like", "Suka"]
UNLIKE_LABELS = ["Unlike", "Batal Suka"]


class InstagramActor:
    def __init__(self, username: str, profile_root: str = "profiles",
                 headless: bool = False):
        self.username = username
        self.profile_dir = os.path.join(profile_root, username)
        self.headless = headless
        self._pw = None
        self._ctx = None
        self.page = None

    def start(self):
        from playwright.sync_api import sync_playwright  # lazy import
        os.makedirs(self.profile_dir, exist_ok=True)
        self._pw = sync_playwright().start()
        self._ctx = self._pw.chromium.launch_persistent_context(
            self.profile_dir,
            headless=self.headless,
            viewport={"width": 1280, "height": 900},
            locale="en-US",
        )
        self.page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        return self

    def stop(self):
        try:
            if self._ctx:
                self._ctx.close()
        finally:
            if self._pw:
                self._pw.stop()
            self._ctx = self._pw = self.page = None

    def _blocked_state(self) -> str | None:
        url = (self.page.url or "").lower()
        if "challenge" in url or "checkpoint" in url or "suspended" in url:
            return "checkpoint"
        try:
            text = self.page.inner_text("body", timeout=3000).lower()
        except Exception:
            return None
        if "try again later" in text or "action blocked" in text \
                or "coba lagi nanti" in text:
            return "limited"
        if "confirm it's you" in text or "suspicious login" in text:
            return "checkpoint"
        return None

    def ensure_logged_in(self, interactive: bool = True) -> bool:
        self.page.goto("https://www.instagram.com/", wait_until="domcontentloaded")
        self.page.wait_for_timeout(2500)
        if "/accounts/login" not in self.page.url and \
                not self.page.locator("input[name='username']").count():
            return True
        if not interactive or self.headless:
            return False
        print(f"\n[{self.username}] Please log in to Instagram in the browser "
              f"window that just opened.")
        print("Your password is typed only into Instagram and is never seen "
              "or stored by this program.")
        input("Press Enter here after you are logged in... ")
        self.page.goto("https://www.instagram.com/", wait_until="domcontentloaded")
        self.page.wait_for_timeout(2500)
        return "/accounts/login" not in self.page.url

    def follow(self, url: str) -> str:
        try:
            self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Exception:
            return "broken_link"
        self.page.wait_for_timeout(2500)
        blocked = self._blocked_state()
        if blocked:
            return blocked
        for text in FOLLOWING_TEXTS:
            if self.page.get_by_role("button", name=text, exact=True).count():
                return "already_done"
        for text in FOLLOW_TEXTS:
            btn = self.page.get_by_role("button", name=text, exact=True)
            if btn.count():
                btn.first.click()
                self.page.wait_for_timeout(2500)
                blocked = self._blocked_state()
                if blocked:
                    return blocked
                for done_text in ("Following", "Diikuti"):
                    if self.page.get_by_role(
                            "button", name=done_text, exact=True).count():
                        return "done"
                for req_text in ("Requested", "Diminta"):
                    if self.page.get_by_role(
                            "button", name=req_text, exact=True).count():
                        return "requested"
                return "done"
        # No follow button at all: deleted/private-without-access profile.
        return "broken_link"

    def like(self, url: str) -> str:
        try:
            self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Exception:
            return "broken_link"
        self.page.wait_for_timeout(2500)
        blocked = self._blocked_state()
        if blocked:
            return blocked
        for label in UNLIKE_LABELS:
            if self.page.locator(f"svg[aria-label='{label}']").count():
                return "already_done"
        for label in LIKE_LABELS:
            icon = self.page.locator(f"svg[aria-label='{label}']")
            if icon.count():
                icon.first.click()
                self.page.wait_for_timeout(2000)
                blocked = self._blocked_state()
                if blocked:
                    return blocked
                return "done"
        return "broken_link"


# --------------------------------------------------------------------------
# Worker
# --------------------------------------------------------------------------
@dataclass
class Stats:
    done: int = 0
    on_check: int = 0
    skipped: int = 0
    estimated_earnings: float = 0.0
    per_account: dict = field(default_factory=dict)

    def summary(self) -> str:
        return (f"Tasks reported: {self.done} | on check: {self.on_check} | "
                f"skipped: {self.skipped} | "
                f"estimated earnings: ${self.estimated_earnings:.4f}")


class Worker:
    def __init__(self, api, actors: dict, config: dict,
                 sleeper=time.sleep, log=print):
        self.api = api
        self.actors = actors            # username -> actor with follow/like
        self.config = config
        self.sleep = sleeper
        self.log = log
        self.stats = Stats()
        self.cooldown_until: dict = {}  # (username, service_id) -> epoch
        self.paused_until: dict = {}    # username -> epoch
        self.confirmed: dict = {}       # username -> bool

    # -- helpers -----------------------------------------------------------
    def _wait(self, seconds: float, why: str):
        seconds = max(0.0, float(seconds))
        if seconds > 0:
            self.log(f"  Waiting {int(seconds)}s ({why})...")
            self.sleep(seconds)

    def _services_for(self, username: str) -> list[int]:
        # Unconfirmed accounts must do a like first (their exam).
        if not self.confirmed.get(username, False):
            return [SERVICE_LIKE]
        services = []
        if self.config.get("do_follows", True):
            services.append(SERVICE_FOLLOW)
        if self.config.get("do_likes", True):
            services.append(SERVICE_LIKE)
        return services or [SERVICE_LIKE]

    def link_accounts(self):
        usernames = list(self.actors)
        result = self.api.add_accounts(usernames)
        for key in ("taken", "on_site", "invalid", "limit_reached"):
            for name in result.get(key) or []:
                self.log(f"[{name}] Cannot be linked ({key}). It will get "
                         f"no tasks. See README troubleshooting.")
        for item in result.get("confirm") or []:
            self.confirmed[item.get("username")] = \
                item.get("state") == "confirmed"
        self.log(f"Linked accounts: {result.get('total_active', '?')} active "
                 f"on your key.")

    # -- one task attempt for one account ----------------------------------
    def run_account_once(self, username: str) -> str:
        """Returns: worked | idle | paused"""
        now = time.time()
        if self.paused_until.get(username, 0) > now:
            return "paused"
        actor = self.actors[username]
        for service_id in self._services_for(username):
            if self.cooldown_until.get((username, service_id), 0) > now:
                continue
            action = "follow" if service_id == SERVICE_FOLLOW else "like"
            try:
                order = self.api.get_order(service_id, username)
            except ApiError as e:
                if self._handle_api_error(e, username, service_id):
                    return "paused"
                continue
            if not order:
                continue
            order_id, url = order.get("id"), order.get("url", "")
            reward = float(order.get("reward") or 0)
            self.log(f"[{username}] {action} task #{order_id} "
                     f"(${reward:.5f}): {url}")
            result = actor.follow(url) if action == "follow" else actor.like(url)
            self._settle(username, order_id, reward, result)
            delay = float(order.get("retry_after") or
                          self.config.get("action_delay_seconds", 15))
            self._wait(delay + random.uniform(0, 5), "action pacing")
            return "worked"
        return "idle"

    def _settle(self, username, order_id, reward, result):
        if result in ("done", "requested"):
            try:
                answer = self.api.check(order_id, username)
            except ApiError as e:
                self.log(f"[{username}] Report answered {e.code}; "
                         f"task not counted.")
                return
            self.stats.done += 1
            self.stats.estimated_earnings += float(answer.get("reward") or reward)
            if answer.get("status") == "on_check":
                self.stats.on_check += 1
                self.log(f"[{username}] Reported. Status: on check — paid "
                         f"once PR.SOCIAL sees the action. Keep it in place!")
            else:
                self.log(f"[{username}] Reported and paid.")
            if not self.confirmed.get(username):
                # First like is the exam; confirmation follows the check.
                self.confirmed[username] = True
        elif result == "already_done":
            # PR.SOCIAL cannot detect a pre-existing like/follow: release it
            # instead of reporting, or the task would be rejected.
            self._release(username, order_id, cancel=False)
            self.stats.skipped += 1
            self.log(f"[{username}] Already done before the task started — "
                     f"released without reporting.")
        elif result == "broken_link":
            self._release(username, order_id, cancel=True)
            self.stats.skipped += 1
            self.log(f"[{username}] Target unavailable — released as broken.")
        elif result in ("checkpoint", "limited"):
            self._release(username, order_id, cancel=False)
            pause = int(self.config.get("checkpoint_pause_minutes", 60)) * 60
            self.paused_until[username] = time.time() + pause
            self.log(f"[{username}] Instagram shows a checkpoint / action "
                     f"limit. Account paused for {pause // 60} minutes. "
                     f"Open Instagram yourself and resolve it if asked.")
        else:
            self._release(username, order_id, cancel=False)
            self.stats.skipped += 1
            self.log(f"[{username}] Could not perform the action ({result}) "
                     f"— released.")

    def _release(self, username, order_id, cancel: bool):
        try:
            (self.api.cancel if cancel else self.api.ignore)(order_id, username)
        except ApiError:
            pass  # assignment may already have expired; nothing to fix

    def _handle_api_error(self, e: ApiError, username, service_id) -> bool:
        """True = pause this account. Always waits the full retry_after."""
        code = e.code
        if code in ("empty", "flood"):
            wait = e.retry_after or 60
            self.cooldown_until[(username, service_id)] = time.time() + wait
            self.log(f"[{username}] No task right now ({code}). "
                     f"Next try in {wait}s.")
            return False
        if code in ("account_limit", "account_paused"):
            wait = e.retry_after or 300
            self.paused_until[username] = time.time() + wait
            kind = e.payload.get("limit", "")
            self.log(f"[{username}] Account pace limit ({code} {kind}). "
                     f"Resting {wait}s — this protects your account.")
            return True
        if code == "account_not_confirmed":
            self.confirmed[username] = False
            self._confirm_with_post(username)
            return False
        if code in ("account_not_linked", "account_check_failed",
                    "account_check_pending", "platform_not_allowed",
                    "service_not_for_software"):
            self.paused_until[username] = time.time() + 3600
            self.log(f"[{username}] {code}. Paused 1 hour. "
                     f"See README troubleshooting.")
            return True
        if code == "api_token_invalid":
            raise SystemExit("Your API key was rejected (api_token_invalid). "
                             "Check api_key in config.json.")
        if code == "service_unavailable":
            self._wait(60, "PR.SOCIAL API maintenance")
            return False
        self.log(f"[{username}] API answered {code}; skipping this round.")
        return False

    def _confirm_with_post(self, username: str):
        """Like PR.SOCIAL's own post to confirm a new Instagram account."""
        try:
            state = self.api.confirm_state([username], post=True)
        except ApiError as e:
            self.log(f"[{username}] Confirmation post unavailable ({e.code}); "
                     f"a like task will confirm the account instead.")
            return
        for item in state.get("accounts") or []:
            if item.get("username") != username:
                continue
            if item.get("state") == "confirmed":
                self.confirmed[username] = True
            elif item.get("post_url"):
                self.log(f"[{username}] Confirming account: liking the "
                         f"PR.SOCIAL post...")
                result = self.actors[username].like(item["post_url"])
                if result in ("done", "already_done"):
                    self.log(f"[{username}] Confirmation like placed; "
                             f"the check may take a few minutes.")
                    self.confirmed[username] = True
            elif item.get("retry_after"):
                self.cooldown_until[(username, SERVICE_LIKE)] = \
                    time.time() + int(item["retry_after"])

    # -- main loop -----------------------------------------------------------
    def run(self, max_tasks: int | None = None):
        self.link_accounts()
        self.log("Worker started. Press Ctrl+C to stop.")
        try:
            while True:
                worked = False
                for username in list(self.actors):
                    if self.run_account_once(username) == "worked":
                        worked = True
                    if max_tasks and self.stats.done >= max_tasks:
                        self.log(self.stats.summary())
                        return
                if not worked:
                    # Respect the soonest cooldown instead of polling early:
                    # polling inside a cooldown only earns a flood answer.
                    waits = [t - time.time() for t in
                             list(self.cooldown_until.values()) +
                             list(self.paused_until.values())]
                    waits = [w for w in waits if w > 0]
                    self._wait(min(waits) if waits else 60,
                               "waiting for new tasks / cooldowns")
                    self.log(self.stats.summary())
        except KeyboardInterrupt:
            self.log("\nStopped by user.")
            self.log(self.stats.summary())


# --------------------------------------------------------------------------
# Demo mode: full simulated cycle, no key, no Instagram. For screenshots,
# the guide video, and trying the program before buying.
# --------------------------------------------------------------------------
class DemoApi:
    def __init__(self):
        self._orders = [
            {"id": 900101, "url": "https://www.instagram.com/travel.with.ana/",
             "reward": 0.00144, "retry_after": 15, "action": "follow"},
            {"id": 900102, "url": "https://www.instagram.com/p/DEMOpost1/",
             "reward": 0.00036, "retry_after": 15, "action": "like"},
            {"id": 900103, "url": "https://www.instagram.com/fitness.daily/",
             "reward": 0.00144, "retry_after": 15, "action": "follow"},
            {"id": 900104, "url": "https://www.instagram.com/p/DEMOpost2/",
             "reward": 0.00036, "retry_after": 15, "action": "like"},
        ]

    def add_accounts(self, usernames):
        return {"ok": True, "total_active": len(usernames),
                "confirm": [{"username": u, "state": "confirmed"}
                            for u in usernames]}

    def get_order(self, service_id, username):
        for i, order in enumerate(self._orders):
            want = "follow" if service_id == SERVICE_FOLLOW else "like"
            if order["action"] == want:
                return self._orders.pop(i)
        raise ApiError("empty", {"retry_after": 60})

    _REWARDS = {900101: 0.00144, 900102: 0.00036,
                900103: 0.00144, 900104: 0.00036}

    def check(self, order_id, username):
        return {"ok": True, "status": "on_check",
                "reward": self._REWARDS.get(order_id, 0)}

    def ignore(self, order_id, username):
        return {"ok": True}

    def cancel(self, order_id, username):
        return {"ok": True}

    def confirm_state(self, usernames, post=False):
        return {"accounts": [{"username": u, "state": "confirmed"}
                             for u in usernames]}


class DemoActor:
    def follow(self, url):
        print(f"    (demo browser) Opening {url} ... clicking Follow")
        return "done"

    def like(self, url):
        print(f"    (demo browser) Opening {url} ... clicking Like")
        return "done"


def run_demo():
    print("=" * 64)
    print(f"  WanzWorker {VERSION} — DEMO MODE (simulated, no real tasks)")
    print("=" * 64)
    print("API key: prsa_demo*** (demo)   Accounts: demo_account")
    config = {"do_follows": True, "do_likes": True,
              "action_delay_seconds": 0}
    worker = Worker(DemoApi(), {"demo_account": DemoActor()}, config,
                    sleeper=lambda s: None)
    worker.confirmed["demo_account"] = True
    worker.run(max_tasks=4)
    print("Demo finished. In real mode the same cycle runs with your own")
    print("API key and Instagram account, at PR.SOCIAL's safe pace.")


# --------------------------------------------------------------------------
# Config / CLI
# --------------------------------------------------------------------------
DEFAULT_CONFIG = {
    "api_key": "prsa_PUT_YOUR_KEY_HERE",
    "accounts": ["your_instagram_username"],
    "do_follows": True,
    "do_likes": True,
    "action_delay_seconds": 15,
    "checkpoint_pause_minutes": 60,
    "headless": False,
    "profile_dir": "profiles",
}


def load_config(path: str) -> dict:
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(DEFAULT_CONFIG, fh, indent=2)
        raise SystemExit(
            f"Created {path}. Put your PR.SOCIAL API key and Instagram "
            f"username(s) in it, then run again.")
    with open(path, encoding="utf-8") as fh:
        config = {**DEFAULT_CONFIG, **json.load(fh)}
    if not str(config["api_key"]).startswith("prsa_") or \
            "PUT_YOUR_KEY" in str(config["api_key"]):
        raise SystemExit("Set a real api_key (starts with prsa_) in config.json. "
                         "Get one via PR.SOCIAL Support > API key.")
    config["accounts"] = [str(a).strip().lstrip("@").lower()
                          for a in config["accounts"] if str(a).strip()]
    if not config["accounts"]:
        raise SystemExit("Add at least one Instagram username to config.json.")
    return config


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=f"WanzWorker {VERSION} — PR.SOCIAL Instagram worker")
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--demo", action="store_true",
                        help="simulated run without a key or Instagram")
    parser.add_argument("--login", metavar="USERNAME",
                        help="open the browser to log in one account")
    parser.add_argument("--once", action="store_true",
                        help="at most one task per account, then stop")
    parser.add_argument("--max-tasks", type=int, default=None)
    args = parser.parse_args(argv)

    if args.demo:
        run_demo()
        return 0

    config = load_config(args.config)
    print(f"WanzWorker {VERSION} | API key {mask_key(config['api_key'])} | "
          f"accounts: {', '.join(config['accounts'])}")

    if args.login:
        actor = InstagramActor(args.login.strip().lstrip("@").lower(),
                               config["profile_dir"]).start()
        try:
            ok = actor.ensure_logged_in(interactive=True)
            print("Logged in. Session saved in the local profile folder."
                  if ok else "Login not completed.")
        finally:
            actor.stop()
        return 0

    actors = {}
    try:
        for username in config["accounts"]:
            actor = InstagramActor(username, config["profile_dir"],
                                   headless=bool(config["headless"])).start()
            if not actor.ensure_logged_in(interactive=not config["headless"]):
                print(f"[{username}] Not logged in. Run: "
                      f"python wanzworker.py --login {username}")
                actor.stop()
                continue
            actors[username] = actor
        if not actors:
            raise SystemExit("No logged-in accounts to work with.")
        worker = Worker(ApiClient(config["api_key"]), actors, config)
        worker.run(max_tasks=(len(actors) if args.once else args.max_tasks))
    except ProgramError as e:
        print(f"\n{e}")
        return 2
    finally:
        for actor in actors.values():
            actor.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
