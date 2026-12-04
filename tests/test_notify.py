import datetime as dt
import json

from bid_radar import notify

STATES = ["Colorado", "Wyoming", "Arizona"]


def row(uid, score=4, location="Colorado", closing="2026-12-17T14:00", **kw):
    r = {"uid": uid, "score": score, "location": location, "title": f"Bid {uid}", "agency": "Town",
         "closing": closing, "source": "bidnet", "url": f"https://x/{uid}", "score_note": "", "duplicates": [],
         "searches": []}
    r.update(kw)
    return r


def digest(new, as_of="2026-12-04T07:34", sources=None):
    return {"as_of": as_of, "since": "2026-12-03T07:30", "new": new, "open": [], "low_count": 0,
            "suspicious": 0, "sources": sources or {"bidnet": {"health": "ok"}}}


def test_pick_filters_score_state_and_already_drafted():
    d = digest([row("a"), row("b", score=3), row("c", location="California"), row("d", location="WY"),
                row("e"), row("f", location="")])
    got = [r["uid"] for r in notify.pick(d, STATES, 4, already={"e"})]
    assert got == ["a", "d"]


def test_pick_orders_best_score_then_soonest_close():
    d = digest([row("late", closing="2027-01-01T00:00"), row("top", score=5), row("soon", closing="2026-12-08T16:00")])
    assert [r["uid"] for r in notify.pick(d, STATES, 4, set())] == ["top", "soon", "late"]


def test_message_is_to_self_lists_rows_and_names_a_down_source():
    d = digest([row("a")], sources={"bidnet": {"health": "ok"}, "prop123": {"health": "down"}})
    msg = notify.build_message(notify.pick(d, STATES, 4, set()), d, "me@example.com",
                               dt.datetime(2026, 12, 4, 7, 34), "C:/digest/x.md")
    assert msg["To"] == msg["From"] == "me@example.com"
    assert msg["Subject"] == "Bid Radar: 1 new bid worth a look (Fri 12/4)"
    plain = msg.get_body(("plain",)).get_content()
    assert "Bid a" in plain and "https://x/a" in plain and "closes Thu 12/17 2:00 PM" in plain
    assert "prop123 (down)" in plain and "/bid-radar-triage" in plain
    assert "https://x/a" in msg.get_body(("html",)).get_content()


def _setup(tmp_path, d, enabled=True, account="me@example.com"):
    out = tmp_path / "digest"; out.mkdir()
    (out / "bid-radar-2026-12-04.json").write_text(json.dumps(d), encoding="utf-8")
    cfg = {"notify": {"draft": {"enabled": enabled, "account": account, "min_score": 4, "states": STATES,
                                "password_env": "TEST_APP_PW"}}}
    return cfg, tmp_path / "data", out


NOW = dt.datetime(2026, 12, 4, 7, 40)


def test_run_saves_once_then_skips_the_same_rows(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_APP_PW", "abcd efgh ijkl mnop")
    cfg, data, out = _setup(tmp_path, digest([row("a"), row("b")]))
    saved = []
    assert notify.run(cfg, data, out, NOW, saver=lambda m, a, p: saved.append((m, a, p))) == 0
    assert len(saved) == 1 and saved[0][1] == "me@example.com"
    assert notify.run(cfg, data, out, NOW, saver=lambda m, a, p: saved.append(m)) == 0
    assert len(saved) == 1  # a second run the same day does not repeat the rows


def test_quiet_day_saves_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_APP_PW", "x")
    cfg, data, out = _setup(tmp_path, digest([row("a", score=3)]))
    saved = []
    assert notify.run(cfg, data, out, NOW, saver=lambda *a: saved.append(a)) == 0
    assert saved == []


def test_failed_save_leaves_rows_for_next_run(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_APP_PW", "x")
    cfg, data, out = _setup(tmp_path, digest([row("a")]))

    def boom(*a):
        raise OSError("network down")
    assert notify.run(cfg, data, out, NOW, saver=boom) == 3
    assert not (data / "drafted.json").exists()


def test_missing_password_or_stale_digest_or_disabled(tmp_path, monkeypatch):
    monkeypatch.delenv("TEST_APP_PW", raising=False)
    cfg, data, out = _setup(tmp_path, digest([row("a")]))
    assert notify.run(cfg, data, out, NOW, saver=lambda *a: 1 / 0) == 4
    monkeypatch.setenv("TEST_APP_PW", "x")
    assert notify.run(cfg, data, out, dt.datetime(2026, 12, 5, 7, 40), saver=lambda *a: 1 / 0) == 0
    cfg["notify"]["draft"]["enabled"] = False
    assert notify.run(cfg, data, out, NOW, saver=lambda *a: 1 / 0) == 0
