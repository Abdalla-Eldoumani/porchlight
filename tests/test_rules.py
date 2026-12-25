from datetime import datetime, time, timedelta

from server import explain, grid
from server.rules import Engine, Resident

T0 = datetime(2024, 1, 13, 14, 45, tzinfo=grid.TZ)
COLD = {"temp_c": -30.0, "level": "alert"}
MILD = {"temp_c": -5.0, "level": "normal"}
VOLS = [{"id": "priya", "name": "Priya", "language": "en"}, {"id": "sam", "name": "Sam", "language": "en"}]


def engine(**kw):
    r = Resident("m", "Margaret", "Forest Lawn", "addr", time(10, 0), ["priya", "sam"], **kw)
    e = Engine([r], VOLS)
    e.state["m"].last_ok = T0.replace(hour=8)
    return e


def test_help_escalates_to_next_volunteer_then_coordinator_and_stops():
    e = engine()
    a = e.device_event("m", "help", T0, MILD)
    assert a.rule == "help" and a.responder == "priya"
    e.tick(T0 + timedelta(minutes=4), MILD)
    assert a.responder == "priya"
    e.tick(T0 + timedelta(minutes=5), MILD)
    assert a.responder == "sam"
    e.tick(T0 + timedelta(minutes=10), MILD)
    e.tick(T0 + timedelta(minutes=30), MILD)
    assert a.responder == "coordinator"


def test_pressing_help_again_does_not_hold_up_the_next_person():
    e = engine()
    a = e.device_event("m", "help", T0, MILD)
    for minute in range(1, 11):
        e.tick(T0 + timedelta(minutes=minute), MILD)
        if minute % 4 == 0:
            e.device_event("m", "help", T0 + timedelta(minutes=minute), MILD)
    assert a.responder == "coordinator"     # the same as when it's pressed once


def test_help_is_asked_again_when_someone_was_only_coming_for_a_missed_checkin():
    e = engine()
    e.state["m"].last_ok = None
    [a] = e.tick(T0, MILD)
    e.volunteer_action("priya", a.id, "going", T0 + timedelta(minutes=1), 30)
    e.device_event("m", "help", T0 + timedelta(minutes=2), MILD)
    assert a.rule == "help" and a.ack_by is None and a.responder == "priya"
    e.tick(T0 + timedelta(minutes=7), MILD)
    assert a.responder == "sam"


def restarted(e):
    """A new server, given what the old one stored."""
    new = engine()
    new.replay(e.unsaved)
    return new


def test_a_restart_picks_a_call_up_where_it_was():
    e = engine()
    a = e.device_event("m", "help", T0, MILD)
    e.tick(T0 + timedelta(minutes=5), MILD)
    b = restarted(e).current_alert("m")
    assert (b.id, b.rule, b.opened_at, b.responder, b.step_at) == (a.id, "help", T0, "sam", T0 + timedelta(minutes=5))
    e.volunteer_action("sam", a.id, "going", T0 + timedelta(minutes=6), 30)
    e = restarted(e)
    assert e.current_alert("m").eta == T0 + timedelta(minutes=36) and "Sam is coming" in e.state["m"].text
    e.tick(T0 + timedelta(minutes=51), MILD)
    assert e.current_alert("m").responder == "coordinator"


def test_a_server_that_keeps_restarting_still_gets_to_the_end_of_the_list():
    e = engine()
    e.device_event("m", "help", T0, MILD)
    stored = []
    for minute in range(1, 16):
        e.tick(T0 + timedelta(minutes=minute), MILD)
        if minute % 4 == 0:
            stored += e.unsaved
            e = engine()
            e.replay(stored)
    assert e.current_alert("m").nobody


def test_a_restart_remembers_a_question_and_a_checkin_nobody_answered():
    e = engine()
    e.device_event("m", "ok", T0 - timedelta(hours=2))
    e.request_checkin("m", T0 - timedelta(minutes=30), "nurse")
    e.tick(T0, COLD)
    e = restarted(e)
    assert e.state["m"].display == "ask" and e.state["m"].manual_check.requested_by == "nurse"
    [a] = e.tick(T0 + timedelta(minutes=30), COLD)      # not half an hour after the restart
    assert a.rule == "no_reply_cold" and e.state["m"].manual_check.status == "unanswered"


def test_a_stored_row_it_cannot_read_does_not_cost_the_calls_after_it():
    e = engine()
    e.request_checkin("m", T0, "nurse")
    e.device_event("m", "help", T0 + timedelta(minutes=1), MILD)
    e.unsaved[0]["minutes"] = float("nan")
    new = engine()
    new.replay(e.unsaved)
    assert new.current_alert("m").rule == "help"
    assert "couldn't be read back" in new.feed[0]["text"]


def test_a_restart_does_not_ask_twice_about_the_same_missed_checkin():
    e = engine()
    e.state["m"].last_ok = None
    [a] = e.tick(T0, MILD)
    e.volunteer_action("priya", a.id, "resolved", T0 + timedelta(minutes=5))
    assert restarted(e).tick(T0 + timedelta(minutes=6), MILD) == []


def test_ok_closes_a_missed_checkin_but_not_a_help_call():
    e = engine()
    e.state["m"].last_ok = None
    [a] = e.tick(T0, MILD)
    assert a.rule == "missed_checkin"
    e.device_event("m", "ok", T0 + timedelta(minutes=1))
    assert a.closed_at is not None
    h = e.device_event("m", "help", T0 + timedelta(minutes=2), MILD)
    e.device_event("m", "ok", T0 + timedelta(minutes=3))
    assert h.closed_at is None


def test_an_ok_from_before_the_call_does_not_close_it():
    e = engine()
    e.state["m"].last_ok = None
    [a] = e.tick(T0, MILD)
    e.device_event("m", "ok", T0 + timedelta(minutes=5), age=timedelta(minutes=30))     # held back by the Wi-Fi
    assert a.closed_at is None and e.state["m"].last_ok == T0 - timedelta(minutes=25)
    e.device_event("m", "ok", T0 + timedelta(minutes=6))
    assert a.closed_at is not None


def test_an_ok_from_before_the_cold_weather_question_does_not_answer_it():
    e = engine()
    e.tick(T0, COLD)
    e.device_event("m", "ok", T0 + timedelta(minutes=5), age=timedelta(minutes=20))
    assert e.state["m"].display == "ask"
    [a] = e.tick(T0 + timedelta(minutes=30), COLD)
    assert a.rule == "no_reply_cold"


def test_missed_checkin_fires_once_per_day():
    e = engine()
    e.state["m"].last_ok = None
    assert len(e.tick(T0, MILD)) == 1
    e.volunteer_action("priya", 1, "resolved", T0 + timedelta(minutes=5))
    e.state["m"].last_ok = None
    assert e.tick(T0 + timedelta(minutes=6), MILD) == []


def test_cold_wave_asks_and_opens_alert_after_30_minutes_without_reply():
    e = engine()
    e.tick(T0, COLD)
    s = e.state["m"]
    assert s.display == "ask" and s.buzz == 1
    assert e.tick(T0 + timedelta(minutes=29), COLD) == []
    [a] = e.tick(T0 + timedelta(minutes=30), COLD)
    assert a.rule == "no_reply_cold"


def test_reply_to_wave_in_time_opens_nothing():
    e = engine()
    e.tick(T0, COLD)
    e.device_event("m", "ok", T0 + timedelta(minutes=10))
    assert e.tick(T0 + timedelta(minutes=40), COLD) == []


def test_wave_needs_both_cold_and_grid_stress():
    e = engine()
    e.tick(T0, {"temp_c": -30.0, "level": "normal"})
    e.tick(T0, {"temp_c": -10.0, "level": "emergency"})
    assert e.state["m"].wave_at is None


def test_simulated_resident_answers_after_its_scripted_delay():
    e = engine(simulated=True, script={"wave_reply_min": 6})
    e.tick(T0, COLD)
    e.tick(T0 + timedelta(minutes=5), COLD)
    assert e.state["m"].wave_at is not None
    e.tick(T0 + timedelta(minutes=6), COLD)
    assert e.state["m"].wave_at is None and e.state["m"].display == "ok"


def test_volunteer_going_tells_the_box_and_only_the_asked_volunteer_can_act():
    e = engine()
    a = e.device_event("m", "help", T0, MILD)
    assert not e.volunteer_action("sam", a.id, "going", T0, 20)
    assert e.volunteer_action("priya", a.id, "going", T0, 20)
    s = e.state["m"]
    assert s.display == "visitor" and s.buzz == 2 and "3:05 PM" in s.text
    e.tick(T0 + timedelta(minutes=30), MILD)
    assert a.responder == "priya"           # acknowledged alerts don't escalate


def test_a_call_nobody_answers_says_so_until_someone_goes():
    e = engine()
    a = e.device_event("m", "help", T0, MILD)
    for minute in range(1, 15):
        e.tick(T0 + timedelta(minutes=minute), MILD)
    assert not a.nobody                     # the coordinator still has a minute to answer
    e.tick(T0 + timedelta(minutes=15), MILD)
    assert a.nobody and a.asked == ["priya", "sam", "coordinator"]
    e.volunteer_action("sam", a.id, "going", T0 + timedelta(minutes=20), 10)
    assert not a.nobody
    e.tick(T0 + timedelta(minutes=45), MILD)     # Sam is 15 minutes late and there's no one after the coordinator
    assert a.nobody


def test_a_call_everyone_turns_down_says_so_at_once():
    e = engine()
    a = e.device_event("m", "help", T0, MILD)
    for who in ("priya", "sam", "coordinator"):
        assert not a.nobody
        e.volunteer_action(who, a.id, "cant", T0 + timedelta(minutes=1))
    assert a.nobody


def test_setting_the_clock_back_does_not_hold_up_a_call():
    e = engine()
    a = e.device_event("m", "help", T0, MILD)
    e.tick(T0 + timedelta(minutes=3), MILD)
    back = T0 - timedelta(hours=1)               # three minutes into the call the computer corrects its clock
    e.tick(back + timedelta(minutes=3), MILD)
    e.tick(back + timedelta(minutes=5), MILD)
    assert a.responder == "sam"
    e.volunteer_action("sam", a.id, "going", back + timedelta(minutes=5), 10)
    e.tick(back - timedelta(hours=1), MILD)      # and again while Sam is on his way
    e.tick(back - timedelta(hours=1) + timedelta(minutes=25), MILD)
    assert a.ack_by is None


def test_a_restart_after_the_clock_was_set_back_keeps_the_call_moving():
    e = engine()
    e.device_event("m", "help", T0, MILD)
    e.tick(T0 + timedelta(minutes=5), MILD)
    back = T0 - timedelta(hours=1)
    e.tick(back + timedelta(minutes=5), MILD)
    e.tick(back + timedelta(minutes=9), MILD)
    e = restarted(e)
    assert e.current_alert("m").responder == "sam"
    e.tick(back + timedelta(minutes=10), MILD)
    assert e.current_alert("m").responder == "coordinator"


def test_a_clock_change_nobody_wrote_down_does_not_hold_up_a_call():
    e = engine()
    e.device_event("m", "help", T0, MILD)
    back = T0 - timedelta(hours=1)
    e.tick(back + timedelta(minutes=1), MILD)
    e.device_event("m", "help", back + timedelta(minutes=2), MILD)
    new = engine()
    new.replay([r for r in e.unsaved if r["what"] != "clock set back"])     # lost when the server crashed without its database
    new.tick(back + timedelta(minutes=7), MILD)
    assert new.current_alert("m").responder == "sam"


def test_a_press_right_after_the_clock_is_set_back_gets_its_five_minutes():
    e = engine()
    e.tick(T0, MILD)
    back = T0 - timedelta(hours=1)
    a = e.device_event("m", "help", back, MILD)
    e.tick(back + timedelta(minutes=4), MILD)
    assert a.responder == "priya"
    e.tick(back + timedelta(minutes=5), MILD)
    assert a.responder == "sam" and restarted(e).current_alert("m").step_at == a.step_at


def test_a_neighbour_who_never_arrives_does_not_hold_the_call():
    e = engine()
    a = e.device_event("m", "help", T0, MILD)
    e.volunteer_action("priya", a.id, "going", T0, 20)
    e.tick(T0 + timedelta(minutes=34), MILD)
    assert a.ack_by == "priya"
    e.tick(T0 + timedelta(minutes=35), MILD)     # 15 minutes past the time she gave
    assert a.ack_by is None and a.responder == "sam"
    assert e.state["m"].display == "help"


def test_cant_go_moves_to_next_person():
    e = engine()
    a = e.device_event("m", "help", T0, MILD)
    e.volunteer_action("priya", a.id, "cant", T0)
    assert a.responder == "sam"


def test_box_stops_promising_a_visit_when_the_neighbour_backs_out():
    e = engine()
    e.tick(T0, COLD)
    [a] = e.tick(T0 + timedelta(minutes=30), COLD)
    e.volunteer_action("priya", a.id, "going", T0 + timedelta(minutes=31), 20)
    assert "Priya is coming" in e.state["m"].text
    e.volunteer_action("priya", a.id, "cant", T0 + timedelta(minutes=33))
    assert a.responder == "sam"
    assert e.state["m"].display == "ask" and "Priya" not in e.state["m"].text


def test_the_first_person_can_still_say_yes_after_the_next_one_is_asked():
    e = engine()
    a = e.device_event("m", "help", T0, MILD)
    e.tick(T0 + timedelta(minutes=5), MILD)
    assert a.asked == ["priya", "sam"]
    assert e.volunteer_action("priya", a.id, "going", T0 + timedelta(minutes=6), 10)
    assert not e.volunteer_action("sam", a.id, "going", T0 + timedelta(minutes=6), 10)
    assert a.ack_by == "priya"


def test_a_neighbour_who_backs_out_late_leaves_it_with_people_who_have_not_said_no():
    e = engine()
    a = e.device_event("m", "help", T0, MILD)
    e.tick(T0 + timedelta(minutes=5), MILD)
    e.volunteer_action("priya", a.id, "going", T0 + timedelta(minutes=6), 10)
    e.volunteer_action("sam", a.id, "cant", T0 + timedelta(minutes=7))      # his page hadn't caught up yet
    assert a.ack_by == "priya"
    e.volunteer_action("priya", a.id, "cant", T0 + timedelta(minutes=8))
    assert a.asked == ["coordinator"]


def test_no_motion_for_six_hours_in_the_daytime():
    e = engine(has_motion=True)
    morning = T0.replace(hour=8)
    e.state["m"].last_motion = morning
    assert e.tick(morning + timedelta(hours=5, minutes=59), MILD) == []
    [a] = e.tick(morning + timedelta(hours=6), MILD)
    assert a.rule == "no_motion"


def test_replay_uses_the_real_jan_13_record():
    r = grid.Replay()
    at = lambda h, m: r.conditions(T0.replace(hour=h, minute=m))
    assert at(15, 29)["level"] in ("normal", "watch")
    assert at(15, 30)["level"] == "alert"
    assert at(18, 44)["level"] == "emergency"
    assert at(16, 30)["price"] == 999.99          # hour ending 17
    assert at(15, 0)["temp_c"] == -27.5


def test_help_template_always_mentions_911():
    text = explain.template("help", "Pressed the help button",
                            {"name": "M", "community": "X", "time": "3:00 PM", "outdoor_c": -30, "grid": "alert"})
    assert "911" in text and "-30 °C" in text


def test_quiet_box_raises_one_alert_until_it_checks_in_again():
    e = engine()
    [a] = e.tick(T0, MILD, quiet={"m"})
    assert a.rule == "box_offline"
    e.close(a, T0 + timedelta(minutes=1), "priya", "checked")
    assert e.tick(T0 + timedelta(minutes=2), MILD, quiet={"m"}) == []
    e.box_seen("m")
    [b] = e.tick(T0 + timedelta(minutes=3), MILD, quiet={"m"})
    assert b.rule == "box_offline"
