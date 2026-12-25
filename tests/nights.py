"""Made-up nights for the real server and the real box program, with everything that
goes wrong decided by dice: Wi-Fi that drops, answers that get lost, a server that
restarts, a database that goes away, a clock that gets corrected, and neighbours who
say yes and never come. After every minute it checks one rule, from what the pages show:
while a call for help is open, somebody is being asked or is on the way, or everybody has
been asked and the page says so.

    python -m tests.nights              4,000 nights
    python -m tests.nights --night 41   one of them again, minute by minute
"""
import argparse
import asyncio
import json
import random
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

from fastapi import HTTPException

import server.app as app
from server import grid
from server.rules import Engine, Resident
from server.store import MemoryStore, PgStore

BOX_PROGRAM = Path(__file__).resolve().parents[1] / "device/porchlight-box/python/main.py"
HOMES = [Resident.from_json(dict(r, simulated=False, script={})) for r in app.PEOPLE["residents"] if r["id"] in ("margaret", "walter")]
NAME = {r.id: r.name for r in HOMES}
MINUTES = 120
THIS_COMPUTER = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))


def run(handler):
    """Call one of the server's handlers. Nothing here is slow, so none of them ever has to wait."""
    try:
        handler.send(None)
    except StopIteration as done:
        return done.value
    raise RuntimeError("a handler stopped to wait for something")


class Database(PgStore):
    """Stands in for Postgres: the rows outlive the server, and queue up while it's away."""
    night = None

    def __init__(self, url):
        self.queue, self.error = [], None

    async def init(self):
        if self.night.database_away:
            raise OSError("no database")

    def add(self, row):
        self.queue.append(row)
        self.flush()

    def flush(self):
        if not self.night.database_away:
            self.night.stored += self.queue
            self.queue = []

    async def saved(self):
        pass

    async def since(self, start):
        return [r for r in self.night.stored if r["time"] >= start]

    def add_access(self, who, what):
        pass


class Box:
    """The program from the box, with a stand-in for the half of the board that reads the button."""
    program = compile(BOX_PROGRAM.read_text(), str(BOX_PROGRAM), "exec")

    def __init__(self, night, rid, folder):
        self.night, self.rid, self.folder = night, rid, folder / rid
        self.wifi, self.online_for, self.heard_at, self.visited_at = True, 0, 0, 0
        self.untold = None          # when Help was pressed, while the server doesn't know about it
        if not self.folder.exists():
            self.folder.mkdir()
            (self.folder / "device_config.json").write_text(json.dumps({"server": "", "resident": rid}))
        (self.folder / "help_unsent").unlink(missing_ok=True)
        self.power_on()

    def power_on(self):
        self.pressed, self.repeat_help = 0, False
        sys.modules["arduino.app_utils"].Bridge = SimpleNamespace(call=self.sketch)
        self.linux = {"__file__": str(self.folder / "main.py"), "print": lambda *_: None}
        exec(self.program, self.linux)
        self.linux["request"] = self.request
        self.linux["time"] = SimpleNamespace(monotonic=lambda: self.night.minute * 60.0, sleep=lambda _: None)

    def press(self, kind):
        self.pressed |= {"ok": 1, "help": 2, "motion": 4}[kind]
        if kind == "help":
            self.repeat_help = True
            if self.untold is None:
                self.untold = self.night.minute

    def sketch(self, name, *args):      # what sketch.ino does when the Linux half calls it
        if name == "read_inputs":
            bits, self.pressed = self.pressed | (2 if self.repeat_help else 0), 0
            if self.night.roll(self.night.loose_wire):
                raise TimeoutError("lost between the two halves of the board")
            return bits
        if name == "help_state" and args[0] & 4:
            self.repeat_help = False
        return 0

    def request(self, method, path, body=None):
        if not self.wifi or self.night.server_down:
            raise OSError("no network")
        if method == "POST":
            answer = run(app.device_event(self.rid, body["kind"], body["age_s"]))
            if body["kind"] == "help":
                self.night.help_arrived(self.rid)
        else:
            answer = run(app.device_poll(self.rid))
        self.heard_at = self.night.minute
        if self.night.roll(self.night.lost_answers):
            raise TimeoutError("the answer got lost on the way back")
        return answer


class Night:
    def __init__(self, seed, folder, tell=None):
        self.dice, self.tell = random.Random(seed), tell
        often = lambda *chances: self.dice.choice(chances)
        self.wifi_drops, self.lost_answers, self.loose_wire = often(0, .01, .04), often(0, 0, .15), often(0, 0, .1)
        self.crashes, self.database_trouble, self.clock_trouble = often(0, .01, .05), often(0, 0, .01), often(0, 0, .02)
        self.power_cuts, self.presses_again = often(0, 0, .01), often(.01, .05, .3)
        self.neighbours = {who: SimpleNamespace(looks=often(0, .05, .3), says_yes=self.dice.random(),
                                                arrives=often(0, .1, .1), backs_out=often(0, .05))
                           for who in ("priya", "sam", "coordinator")}
        self.minute, self.server_down, self.database_away, self.booted = 0, 0, 0, 0
        self.clock = datetime(2026, 1, 13, 17, 30, tzinfo=grid.TZ)
        self.stored, self.open_help, self.watching, self.calls = [], set(), {}, 0
        self.promise, self.lost_rows = {}, False
        Database.night = self
        app.clock = SimpleNamespace(mode="live", speed=1.0, now=lambda: self.clock + timedelta(minutes=self.minute))
        app._time = SimpleNamespace(monotonic=lambda: self.minute * 60.0)
        app.live.last.update(temp_c=often(-10.0, -30.0), level=often("normal", "alert"))
        self.boot()
        self.boxes = {r.id: Box(self, r.id, folder) for r in HOMES}
        for rid in self.boxes:
            run(app.device_event(rid, "ok", 9 * 3600.0))

    def play(self):
        """Returns what went wrong with a call, or None."""
        for self.minute in range(1, MINUTES + 1):
            wrong = self.trouble()
            self.press_buttons()
            if not self.server_down:
                run(app.tick(app.clock.now()))
                for rid in self.boxes:
                    wrong = wrong or self.check(rid)
                self.neighbours_answer()
            if wrong:
                self.say(f"STUCK: {wrong}")
                return f"{self.minute} minutes in, {wrong}"

    def roll(self, chance):
        return bool(chance) and self.dice.random() < chance

    def say(self, text):
        if self.tell:
            self.tell(f"{self.minute:4} min  {text}")

    # ---- what goes wrong --------------------------------------------------------
    def boot(self):
        """Start a server that has nothing in memory."""
        app.engine, app.store, app.store_error = Engine(HOMES, app.PEOPLE["volunteers"]), MemoryStore(), None
        app.last_poll = {rid: self.minute * 60.0 for rid in NAME}
        self.booted = self.minute
        run(app.connect_store())

    def trouble(self):
        for box in self.boxes.values():
            if self.roll(self.wifi_drops if box.wifi else .1):
                box.wifi = not box.wifi
                self.say(f"{NAME[box.rid]}'s Wi-Fi {'comes back' if box.wifi else 'drops'}")
            if self.roll(self.power_cuts):
                self.say(f"{NAME[box.rid]}'s power blinks and the box restarts")
                never_read = box.repeat_help and "help" not in box.linux["unsent"]
                box.power_on()
                if never_read:          # the red light went out, so she presses again
                    box.press("help")
        if self.database_away:
            self.database_away -= 1
            if not self.database_away and not self.server_down:
                self.say("the database is back")
                app.store.flush() if isinstance(app.store, Database) else run(app.connect_store())
        elif self.roll(self.database_trouble):
            self.database_away = self.dice.randrange(1, 30)
            self.say(f"the database goes away for {self.database_away} minutes")
        if self.server_down:
            self.server_down -= 1
            if not self.server_down:
                return self.restart()
        elif self.roll(self.crashes):
            self.page_before = None if self.database_away else self.page()
            self.server_down = self.dice.choice([0, 0, 1, 3])
            self.say(f"the server crashes{f' for {self.server_down} minutes' if self.server_down else ''}")
            if not self.server_down:
                return self.restart()
        elif self.roll(self.clock_trouble):
            by = self.dice.choice([-120, -60, -7, 7, 60])
            run(app.tick(app.clock.now()))      # the real one ticks twice a second, so there's a tick on both sides
            self.clock += timedelta(minutes=by)
            self.say(f"the server's clock is moved by {by} minutes")
            run(app.tick(app.clock.now()))

    def restart(self):
        self.boot()
        after = self.page()
        self.say("the server is back")
        if self.page_before is None or self.database_away:
            for rid in self.open_help:      # what wasn't stored is gone, and only the box still knows
                self.boxes[rid].untold = self.minute
            self.open_help, self.watching, self.lost_rows = set(), {}, True
            self.promise = {rid: self.minute + 30 for rid in NAME}      # a clock change may be among it, so allow the longest
        elif after != self.page_before:
            return f"the restart changed {self.page_before} into {after}"

    def page(self):
        return {rid: a and {k: a[k] for k in ("id", "rule", "opened_at", "asking", "asked", "going", "eta", "nobody")}
                for rid in NAME for a in [app.resident_view(rid)["alert"]]}

    # ---- what people do -----------------------------------------------------------
    def press_buttons(self):
        for rid, box in self.boxes.items():
            waiting = rid in self.open_help or box.untold is not None
            for kind, chance in (("help", self.presses_again if waiting else .012), ("ok", .015), ("motion", .1)):
                if self.roll(chance):
                    box.press(kind)
                    if kind != "motion":
                        self.say(f"{NAME[rid]} presses {kind}{' again' if waiting and kind == 'help' else ''}")
            box.online_for = box.online_for + 1 if box.wifi and not self.server_down else 0
            for _ in range(5 if box.untold is not None else 1):     # it really goes round six times a second
                box.linux["loop"]()

    def help_arrived(self, rid):
        self.boxes[rid].untold = None
        if rid not in self.open_help:
            self.open_help.add(rid)
            self.calls += 1
            self.say(f"the server has {NAME[rid]}'s call for help")

    def neighbours_answer(self):
        for who, n in self.neighbours.items():
            if not self.roll(n.looks):
                continue
            if who == "coordinator":
                requests = [dict(a, name=NAME[rid], mine=a["going"] == "the coordinator") for rid, a in self.page().items() if a]
            else:
                requests = run(app.volunteer_home(f"{who}-demo", THIS_COMPUTER))["tasks"]
            for r in requests:
                if r["mine"]:
                    action = "resolved" if self.roll(n.arrives) else "cant" if self.roll(n.backs_out) else None
                else:
                    action = "going" if self.roll(n.says_yes) else self.dice.choice(["cant", None])
                if action and not self.roll(self.lost_answers):
                    self.answer(who, r, action)

    def answer(self, who, request, action):
        rid = next(rid for rid in NAME if NAME[rid] == request["name"])
        minutes = 20 if who == "coordinator" else self.dice.choice([10, 20, 30])
        try:
            if who == "coordinator":
                run(app.coordinator_action(request["id"], action, "someone"))
            else:
                run(app.volunteer_act(f"{who}-demo", request["id"], THIS_COMPUTER, action, minutes))
        except HTTPException as refused:
            return self.say(f"{who} says {action} about {NAME[rid]}, too late: {refused.detail}")
        self.say(f"{who} says {action}{f' in {minutes} minutes' if action == 'going' else ''} about {NAME[rid]}")
        call = self.watching[rid]
        if action == "going":
            self.promise[rid] = self.minute + minutes
        elif action == "resolved":
            self.open_help.discard(rid)
            self.watching.pop(rid)
            self.boxes[rid].visited_at = self.minute
        elif who == call.newest or who != "coordinator":
            call.said_no.add(who)

    # ---- the rule -------------------------------------------------------------------
    def check(self, rid):
        """What's wrong with this person's call right now, going only by what the pages show."""
        box, alert = self.boxes[rid], app.alert_view(app.engine.current_alert(rid))
        help_open = bool(alert) and alert["rule"] == "help"
        if help_open:
            box.untold = None
            self.open_help.add(rid)
        elif rid in self.open_help:
            return f"the server has forgotten {NAME[rid]}'s call for help"
        if box.untold is not None:
            if box.online_for > 2:
                return f"{NAME[rid]} pressed Help {self.minute - box.untold} minutes ago and the server doesn't know"
            silent_since = max(box.heard_at, self.booted)
            if self.minute - silent_since > 21 and not alert and box.visited_at < silent_since:
                return f"{NAME[rid]} pressed Help, the box has been silent for {self.minute - silent_since} minutes and nobody is asked"
        if not alert:
            return self.watching.pop(rid, None) and None
        call = self.watching.get(rid)
        if not call or call.rule != alert["rule"]:
            call = self.watching[rid] = SimpleNamespace(rule=alert["rule"], newest=None, since=0, said_no=set())
        if (app.box(rid)["display"] == "visitor") != bool(alert["going"]):
            return f"{NAME[rid]}'s box and the page disagree about whether someone is coming"
        if alert["going"]:
            late = self.minute - self.promise[rid]
            return f"{alert['going']} is {late} minutes late for {NAME[rid]} and nobody else is asked" if late > 16 else None
        if alert["nobody"]:
            missed = [v for v in ("priya", "sam") if v not in call.said_no and not self.on_the_page_of(v, rid)]
            return f"the page says everyone was asked about {NAME[rid]}, but {missed[0]} can't see it" if missed and not self.lost_rows else None
        if alert["asking_id"] != call.newest:
            call.newest, call.since = alert["asking_id"], self.minute
        waited, limit = self.minute - call.since, 5 if help_open else 15
        if waited > limit + 1:
            return f"{alert['asking']} has been asked about {NAME[rid]} for {waited} minutes and nobody new has"
        if call.newest in call.said_no:
            return f"it's still asking {alert['asking']} about {NAME[rid]}, who said no"
        if call.newest != "coordinator" and not self.on_the_page_of(call.newest, rid):
            return f"{alert['asking']} is being asked about {NAME[rid]}, but it isn't on their page"

    def on_the_page_of(self, who, rid):
        return any(t["name"] == NAME[rid] for t in run(app.volunteer_home(f"{who}-demo", THIS_COMPUTER))["tasks"])


async def play(seeds, tell=None):
    """Play these nights. Returns how many calls for help there were and the nights where one got stuck."""
    board = {"arduino": ModuleType("arduino"), "arduino.app_utils": ModuleType("arduino.app_utils")}
    board["arduino.app_utils"].App = SimpleNamespace(run=lambda **_: None)
    board["arduino.app_utils"].__all__ = ["Bridge", "App"]
    # Everything the nights put into the server module goes back to what it was afterwards.
    server = {k: getattr(app, k) for k in ("engine", "store", "store_error", "clock", "last_poll", "_time")}
    calls, stuck = 0, []
    with (mock.patch.dict(sys.modules, board), mock.patch.multiple(app, PgStore=Database, **server),
          mock.patch.dict(app.live.last), mock.patch.dict(app.replay.hours, clear=True),
          mock.patch.object(app.settings, "get", lambda name, default=None: "here" if name == "DATABASE_URL" else default),
          tempfile.TemporaryDirectory() as folder):
        for seed in seeds:
            night = Night(seed, Path(folder), tell)
            wrong = night.play()
            calls += night.calls
            if wrong:
                stuck.append((seed, wrong))
            await asyncio.sleep(0)      # lets the server write its messages
    return calls, stuck


if __name__ == "__main__":
    args = argparse.ArgumentParser(description="Play made-up nights and look for a call for help that gets stuck.")
    args.add_argument("nights", nargs="?", type=int, default=4000, help="how many (default 4000)")
    args.add_argument("--night", type=int, help="play only this one, and say what happens")
    args = args.parse_args()
    started = time.time()
    if args.night is not None:
        calls, stuck = asyncio.run(play([args.night], print))
        sys.exit(1 if stuck else 0)
    calls, stuck = asyncio.run(play(range(args.nights)))
    print(f"{args.nights:,} made-up nights, {calls:,} calls for help, {len(stuck)} got stuck ({time.time() - started:.0f} s)")
    for seed, wrong in stuck[:5]:
        print(f"  night {seed}: {wrong}\n    python -m tests.nights --night {seed}")
    sys.exit(1 if stuck else 0)
