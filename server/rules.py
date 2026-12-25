"""Check-in rules and escalation. No I/O here: every function takes `now`,
so the same code runs live, in the Jan 2024 replay, and in tests."""
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
import itertools

ESCALATE_AFTER = timedelta(minutes=15)
ESCALATE_HELP_AFTER = timedelta(minutes=5)
LATE = timedelta(minutes=15)            # past the time a neighbour gave before the next person is asked
WAVE_WAIT = timedelta(minutes=30)       # how long a cold-weather check-in waits for "I'm OK"
WAVE_REPEAT = timedelta(hours=3)
RECENT_OK = timedelta(hours=1)          # an OK this recent counts as already checked in
NO_MOTION = timedelta(hours=6)
COLD_C = -25.0
STRESSED = ("alert", "emergency")
BOX_EVENTS = ("ok", "help", "motion")
ANSWERS = ("going", "cant", "resolved")

def hm(dt):
    """3:05 PM. strftime's %-I does not work on Windows."""
    return dt.strftime("%I:%M %p").lstrip("0")


REASONS = {
    "help": "Pressed the help button",
    "missed_checkin": "No \"I'm OK\" by {cutoff}",
    "no_motion": "No movement at home for 6 hours",
    "no_reply_cold": "No answer to the cold-weather check-in after 30 minutes",
    "box_offline": "The box stopped checking in (power or Wi-Fi may be out)",
}


@dataclass
class Resident:
    id: str
    name: str
    community: str
    address: str
    cutoff: time
    volunteers: list
    has_motion: bool = False
    simulated: bool = False
    script: dict = field(default_factory=dict)

    @staticmethod
    def from_json(d):
        h, m = map(int, d["cutoff"].split(":"))
        return Resident(d["id"], d["name"], d["community"], d["address"], time(h, m),
                        d["volunteers"], d.get("has_motion", False), d.get("simulated", False),
                        d.get("script", {}))


@dataclass
class Alert:
    id: int
    resident_id: str
    rule: str
    reason: str
    facts: dict
    opened_at: datetime
    chain: list                 # responders in order; the last one is the coordinator
    step: int = 0
    step_at: datetime = None
    ack_by: str = None
    eta: datetime = None
    declined: set = field(default_factory=set)     # neighbours who said they can't go
    nobody: bool = False         # everyone on the list has been asked and nobody is going
    closed_at: datetime = None
    closed_by: str = None
    messages: dict = field(default_factory=dict)   # language -> text for volunteers

    @property
    def responder(self):
        return self.chain[self.step]

    @property
    def asked(self):
        """Everyone who can still say yes. The first person keeps the request when the next one gets it too."""
        return [v for v in self.chain[:self.step + 1] if v not in self.declined]

    @property
    def due(self):
        """When the next person is asked if nobody says anything before then."""
        if self.ack_by:
            return self.eta + LATE
        return self.step_at + (ESCALATE_HELP_AFTER if self.rule == "help" else ESCALATE_AFTER)


@dataclass
class ManualCheck:
    id: int
    resident_id: str
    requested_at: datetime
    deadline: datetime
    requested_by: str
    status: str = "pending"
    response_at: datetime = None
    received_at: datetime = None   # client applied the request, not proof the resident noticed


@dataclass
class State:
    last_ok: datetime = None
    last_motion: datetime = None
    wave_at: datetime = None
    missed_for: object = None    # date the missed check-in alert already fired for
    motion_alert_for: datetime = None
    offline_alerted: bool = False
    alert_id: int = None
    display: str = "idle"        # idle | ok | ask | help | visitor
    text: str = ""
    buzz: int = 0                # the box buzzes whenever this number goes up
    buzz_pattern: str = "default"
    manual_check: ManualCheck = None
    last_help_id: int = None


class Engine:
    def __init__(self, residents, volunteers):
        self.residents = {r.id: r for r in residents}
        self.volunteers = {v["id"]: v for v in volunteers}
        self._check_ids = itertools.count(1)
        self.reset()

    def reset(self):
        self.state = {rid: State() for rid in self.residents}
        self.alerts = {}
        self.feed = []
        self.unsaved = []        # what changed the state since the server last stored it, for replay()
        self.wave_active = False
        self.wave_last = None
        self.ticked = None
        self._ids = itertools.count(1)

    # ---- helpers -------------------------------------------------------
    def log(self, now, kind, text, rid=None):
        self.feed.append({"t": now.isoformat(), "kind": kind, "text": text, "rid": rid})
        del self.feed[:-200]

    def record(self, now, rid, what, who=None, minutes=None, alert_id=0, simulated=False):
        self.unsaved.append({"time": now, "resident_id": rid, "what": what, "who": who, "minutes": minutes,
                             "alert_id": alert_id, "simulated": simulated})

    def replay(self, rows):
        """Start again from stored rows, oldest first. They go through the same code
        as the first time, so an open call comes back with the same people asked."""
        self.reset()
        self._ids = itertools.count(next((r["alert_id"] for r in rows if r["what"] == "opened"), 1))
        for r in rows:
            try:
                self.again(r)
            except Exception:       # one row it can't read must not cost the calls after it
                self.log(r["time"], "alert", "Something stored couldn't be read back after a restart, so check on everyone.")
        self.unsaved = []

    def again(self, r):
        now, rid, what, who, minutes = r["time"], r["resident_id"], r["what"], r["who"], r["minutes"] or 0
        if what == "clock set back":
            self.set_back(timedelta(minutes=minutes), now)
        self.check_clock(now)       # that row can be lost in a crash, and then only the times show it
        if rid not in self.residents:
            return
        a = self.current_alert(rid)
        if what in BOX_EVENTS:
            self.device_event(rid, what, now, simulated=r["simulated"], age=timedelta(minutes=minutes))
        elif what == "asked":
            self.wave_active, self.wave_last = True, now
            if not a:
                self.ask(rid, now)
        elif what == "check-in":
            self.request_checkin(rid, now, who, timedelta(minutes=minutes))
        elif what == "opened" and not a and who in REASONS:
            self.open_alert(rid, who, now, self.facts(rid, now, None))
        elif what == "moved on" and a:
            self.move_on(a, now)
        elif what in ANSWERS and a:
            self.volunteer_action(who if who in self.volunteers else "coordinator", a.id, what, now, minutes)

    def name(self, who):
        if who == "coordinator":
            return "the coordinator"
        return self.volunteers.get(who, {}).get("name", who)

    def open_alert(self, rid, rule, now, facts):
        r, s = self.residents[rid], self.state[rid]
        reason = REASONS[rule].format(cutoff=hm(r.cutoff))
        a = Alert(next(self._ids), rid, rule, reason, facts, now,
                  chain=list(r.volunteers) + ["coordinator"], step_at=now)
        self.alerts[a.id] = a
        s.alert_id = a.id
        if rule == "missed_checkin":
            s.missed_for = now.date()
        elif rule == "box_offline":
            s.offline_alerted = True
        elif rule == "no_motion":
            s.motion_alert_for = self.last_active(rid)
        elif rule == "no_reply_cold":
            s.wave_at = None
        self.record(now, rid, "opened", rule, alert_id=a.id)
        self.log(now, "alert", f"{r.name}: {reason}. Asking {self.name(a.responder)}.", rid)
        return a

    def ask(self, rid, now):
        s = self.state[rid]
        s.wave_at, s.display, s.text = now, "ask", "Please press I'm OK"
        s.buzz += 1
        s.buzz_pattern = "default"
        self.record(now, rid, "asked")

    def last_active(self, rid):
        s = self.state[rid]
        return max((t for t in (s.last_ok, s.last_motion) if t), default=None)

    def box_seen(self, rid):
        self.state[rid].offline_alerted = False

    def current_alert(self, rid):
        a = self.alerts.get(self.state[rid].alert_id)
        return a if a and not a.closed_at else None

    def expire_manual_check(self, rid, now):
        check = self.state[rid].manual_check
        if check and check.status == "pending" and now >= check.deadline:
            check.status = "unanswered"
            self.log(now, "checkin", f"{self.residents[rid].name}: wellness check unanswered.", rid)

    def request_checkin(self, rid, now, who, timeout=timedelta(minutes=5)):
        self.check_clock(now)
        self.expire_manual_check(rid, now)
        s = self.state[rid]
        if s.manual_check and s.manual_check.status == "pending":
            return s.manual_check   # retries must not restart the timeout or notification
        s.manual_check = ManualCheck(next(self._check_ids), rid, now, now + timeout, who)
        s.buzz += 1
        s.buzz_pattern = "wellness"
        self.record(now, rid, "check-in", who, timeout.total_seconds() / 60)
        self.log(now, "checkin", f"{who} requested a wellness check for {self.residents[rid].name}.", rid)
        return s.manual_check

    def checkin_received(self, rid, check_id, now):
        self.expire_manual_check(rid, now)
        check = self.state[rid].manual_check
        if check and check.id == check_id and check.status == "pending" and not check.received_at:
            check.received_at = now

    def close(self, a, now, by, why):
        a.closed_at, a.closed_by = now, by
        s = self.state[a.resident_id]
        s.alert_id = s.wave_at = None
        s.display, s.text = "ok", ""
        self.log(now, "resolved", f"{self.residents[a.resident_id].name}: {why}.", a.resident_id)

    # ---- inputs ----------------------------------------------------------
    def device_event(self, rid, kind, now, conditions=None, simulated=False, age=timedelta(0)):
        """kind is ok, help or motion, and `age` is how long the press waited in
        the box for the network. Returns an alert that needs its message written, if any."""
        if kind not in BOX_EVENTS:
            raise ValueError(f"unknown event {kind}")
        self.check_clock(now)
        r, s = self.residents[rid], self.state[rid]
        at = now - age
        tag = " (simulated)" if simulated else ""
        a = self.current_alert(rid)
        self.record(now, rid, kind, minutes=age.total_seconds() / 60, simulated=simulated)
        if kind == "motion":
            s.last_motion = max(at, s.last_motion or at)
            return None
        if kind == "ok":
            self.expire_manual_check(rid, now)
            check = s.manual_check
            if not simulated and check and check.status == "pending" and at >= check.requested_at:
                check.status, check.response_at = "confirmed", now
                self.log(now, "checkin", f"{r.name}: wellness check confirmed by I'm OK.", rid)
            s.last_ok = max(at, s.last_ok or at)
            asked_at = a.opened_at if a else s.wave_at
            if a and a.rule == "help":
                self.log(now, "ok", f"{r.name} pressed I'm OK{tag}.", rid)
            elif asked_at and at < asked_at:
                self.log(now, "ok", f"{r.name}'s I'm OK from {hm(at)} arrived late, so it doesn't answer what was asked after it.", rid)
            elif a:
                self.close(a, now, rid, f"pressed I'm OK{tag}")
            else:
                s.wave_at, s.display, s.text = None, "ok", ""
                self.log(at, "ok", f"{r.name} pressed I'm OK{tag}.", rid)
            return None
        s.buzz += 1
        s.buzz_pattern = "default"
        if a and a.rule == "help":      # pressing again must not restart the five minutes
            self.log(now, "alert", f"{r.name} pressed HELP again{tag}.", rid)
            return None
        s.display, s.text = "help", "Help is being called"
        facts = self.facts(rid, at, conditions)
        if a:                           # upgrade whatever was open; a yes or a no to a missed check-in doesn't answer this
            a.rule, a.reason, a.facts = "help", REASONS["help"], facts
            a.step_at, a.messages = now, {}
            a.ack_by, a.eta, a.declined, a.nobody = None, None, set(), False
            self.log(now, "alert", f"{r.name} pressed HELP{tag}.", rid)
        else:
            a = self.open_alert(rid, "help", now, facts)
        s.last_help_id = a.id
        return a

    def volunteer_action(self, vid, alert_id, action, now, eta_min=None, by=None):
        """`by` is who the coordinator is, for the record. False means the answer came too late to count."""
        if action not in ANSWERS:
            raise ValueError(f"unknown action {action}")
        self.check_clock(now)
        a = self.alerts.get(alert_id)
        if not a or a.closed_at or vid not in a.asked + ["coordinator"]:
            return False
        if action == "going" and a.ack_by not in (None, vid):
            return False                # somebody else said yes first
        r, s = self.residents[a.resident_id], self.state[a.resident_id]
        self.record(now, r.id, action, by or vid, eta_min, a.id)
        if action == "going":
            a.ack_by, a.eta = vid, now + timedelta(minutes=int(eta_min or 20))
            a.declined.discard(vid)
            a.nobody = False
            s.display = "visitor"
            s.text = f"{self.name(vid)} is coming, about {hm(a.eta)}"
            s.buzz += 1
            s.buzz_pattern = "acknowledged"
            self.log(now, "going", f"{self.name(vid)} is going to {r.name}, there by {hm(a.eta)}.", r.id)
        elif action == "cant":
            if a.ack_by and vid in (a.ack_by, "coordinator"):
                self.let_go(a)
            if vid in a.asked:
                self.log(now, "cant", f"{self.name(vid)} can't go to {r.name}.", r.id)
                a.declined.add(vid)
            if not a.ack_by and (vid == "coordinator" or a.responder in a.declined):
                self.escalate(a, now)
        else:
            self.close(a, now, vid, f"{self.name(vid)} checked in, all good")
        return True

    def let_go(self, a):
        """Whoever said yes isn't coming after all, so the box has to stop saying they are."""
        a.ack_by = a.eta = None
        s = self.state[a.resident_id]
        s.display, s.text = ("help", "Help is being called") if a.rule == "help" else ("ask", "Please press I'm OK")

    # ---- the clock ---------------------------------------------------------
    def check_clock(self, now):
        """Everything that comes in goes through here first, so a computer that corrects its clock can't hold up a call."""
        if self.ticked and now < self.ticked:
            self.record(now, "", "clock set back", minutes=(self.ticked - now).total_seconds() / 60)
            self.set_back(self.ticked - now, now)
        self.ticked = now

    def set_back(self, by, now):
        """Move the waits back with the clock, or an open call waits that much longer."""
        self.ticked = now
        for a in self.alerts.values():
            a.step_at -= by
            if a.eta:
                a.eta -= by
        for s in self.state.values():
            if s.wave_at:
                s.wave_at -= by
            if s.manual_check:
                s.manual_check.deadline -= by
            s.last_ok, s.last_motion = (t and min(t, now) for t in (s.last_ok, s.last_motion))
        if self.wave_last:
            self.wave_last -= by

    def move_on(self, a, now):
        """The person being asked didn't answer in time, or whoever said yes is late."""
        if a.ack_by:
            self.log(now, "late", f"{self.name(a.ack_by)} said {hm(a.eta)} for {self.residents[a.resident_id].name} and we haven't heard since.", a.resident_id)
            self.let_go(a)
        self.escalate(a, now)

    def escalate(self, a, now):
        name = self.residents[a.resident_id].name
        if a.step < len(a.chain) - 1:
            a.step, a.step_at = a.step + 1, now
            self.log(now, "escalated", f"{name}: now asking {self.name(a.responder)}.", a.resident_id)
        elif not a.nobody:
            a.nobody = True
            self.log(now, "alert", f"Everyone on {name}'s list has been asked and nobody is going.", a.resident_id)

    def facts(self, rid, now, conditions):
        r, s = self.residents[rid], self.state[rid]
        c = conditions or {}
        return {"name": r.name, "community": r.community, "time": hm(now),
                "last_ok": hm(s.last_ok) if s.last_ok else None,
                "outdoor_c": c.get("temp_c"), "grid": c.get("level")}

    def tick(self, now, conditions, quiet=()):
        """Run every rule once. `quiet` holds residents whose box has stopped
        checking in; the caller measures that in real time. Returns alerts
        opened during this tick."""
        opened = []
        self.check_clock(now)
        cold = (conditions.get("temp_c") is not None and conditions["temp_c"] <= COLD_C
                and conditions.get("level") in STRESSED)
        if cold and (not self.wave_active or now - self.wave_last >= WAVE_REPEAT):
            self.wave_last = now
            self.log(now, "wave", f"Cold-weather check-in: {conditions['temp_c']:.0f} °C outside and the grid is on {conditions['level']}. Every box is asking.")
            for rid, s in self.state.items():
                recent = s.last_ok and now - s.last_ok < RECENT_OK
                if not self.current_alert(rid) and not recent:
                    self.ask(rid, now)
        self.wave_active = cold

        for rid, r in self.residents.items():
            self.expire_manual_check(rid, now)
            s, a = self.state[rid], self.current_alert(rid)
            if r.simulated and s.wave_at and r.script.get("wave_reply_min") is not None:
                if now >= s.wave_at + timedelta(minutes=r.script["wave_reply_min"]):
                    self.device_event(rid, "ok", now, simulated=True)
                    continue
            if a:
                if now >= a.due and not a.nobody:
                    self.record(now, rid, "moved on", alert_id=a.id)
                    self.move_on(a, now)
                continue
            if rid in quiet and not s.offline_alerted:
                opened.append(self.open_alert(rid, "box_offline", now, self.facts(rid, now, conditions)))
                continue
            if s.wave_at and now - s.wave_at >= WAVE_WAIT:
                opened.append(self.open_alert(rid, "no_reply_cold", now, self.facts(rid, now, conditions)))
                continue
            checked_today = s.last_ok and s.last_ok.date() == now.date()
            if now.time() >= r.cutoff and not checked_today and s.missed_for != now.date():
                opened.append(self.open_alert(rid, "missed_checkin", now, self.facts(rid, now, conditions)))
                continue
            if r.has_motion and 8 <= now.hour < 22:
                active = self.last_active(rid)
                if active and now - active >= NO_MOTION and s.motion_alert_for != active:
                    opened.append(self.open_alert(rid, "no_motion", now, self.facts(rid, now, conditions)))
        return opened

    def seed_morning(self, start):
        """Before a replay starts, give each resident the morning their script describes."""
        for rid, r in self.residents.items():
            ok_at = r.script.get("ok_at")
            if ok_at:
                h, m = map(int, ok_at.split(":"))
                t = start.replace(hour=h, minute=m, second=0, microsecond=0)
                if t <= start:
                    self.state[rid].last_ok = t
            if r.has_motion:
                self.state[rid].last_motion = start - timedelta(minutes=20)
