"""The prediction log: yes/no questions asked on Fridays, answered by the
reader on the page, and settled later from stored data, never by opinion."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlmodel import Session, select

from app.models import Event, MarketPoint, Prediction, Session_
from app.settings import ROOT

# The reader's answers live in this small file, not in the database: the Mac
# commits it and GitHub's build reads it, so the database stays GitHub's alone
# and the Mac's download never has local changes to trip over.
ANSWERS_FILE = ROOT / "data" / "answers.json"

RATE_SERIES = {"fed": ("FED_HI", "the Fed"), "boc": ("BOC_ON", "the Bank of Canada"), "ecb": ("ECB_DFR", "the ECB")}
LOOKAHEAD_DAYS = 45


def _points(s: Session, symbol: str) -> list[MarketPoint]:
    return list(s.exec(select(MarketPoint).where(MarketPoint.symbol == symbol, MarketPoint.session == Session_.close)
                       .order_by(MarketPoint.date)).all())


def _fmt(v: float) -> str:
    return f"{v:,.2f}"


# ---- settle ----------------------------------------------------------------

def resolve(s: Session, today: date) -> int:
    """Settle every open question whose data has arrived. Returns how many."""
    settled = 0
    for p in s.exec(select(Prediction).where(Prediction.outcome.is_(None))).all():
        if today < p.resolve_date:
            continue
        rows = _points(s, p.params["symbol"])
        base = p.params["base"]
        if p.kind == "rate":
            after = [r for r in rows if r.date > p.resolve_date]  # a new rate takes effect the next day
            if not after:
                continue
            value = after[0].close
            moved = value > base if p.params["direction"] == "hike" else value < base
            p.outcome = "yes" if moved else "no"
            p.detail = f"Rate was {base:.2f}% before the decision and {value:.2f}% on {after[0].date:%b %-d}."
        else:
            if not any(r.date >= p.resolve_date for r in rows):
                continue  # the close for that day isn't published yet
            final = [r for r in rows if r.date <= p.resolve_date][-1]
            p.outcome = "yes" if final.close > base else "no"
            p.detail = (f"Closed at {_fmt(final.close)} on {final.date:%b %-d}, against {_fmt(base)} "
                        f"on {date.fromisoformat(p.params['base_date']):%b %-d}.")
        p.resolved_on = today
        s.add(p)
        settled += 1
    s.commit()
    return settled


# ---- ask -----------------------------------------------------------------

def _rate_candidates(s: Session, today: date) -> list[Prediction]:
    out = []
    events = s.exec(select(Event).where(Event.category == "rates", Event.date > today,
                                        Event.date <= today + timedelta(days=LOOKAHEAD_DAYS)).order_by(Event.date)).all()
    for ev in events:
        if ev.source_id not in RATE_SERIES:
            continue
        symbol, name = RATE_SERIES[ev.source_id]
        rows = _points(s, symbol)
        if not rows:
            continue
        direction = "hike"
        for i in range(len(rows) - 1, 0, -1):  # ask about a move in the direction of the last one
            if rows[i].close != rows[i - 1].close:
                direction = "hike" if rows[i].close > rows[i - 1].close else "cut"
                break
        verb = "raise" if direction == "hike" else "cut"
        out.append(Prediction(created=today, kind="rate", resolve_date=ev.date,
                              question=f"Will {name} {verb} its policy rate at the {ev.date:%b %-d} decision?",
                              params={"symbol": symbol, "event": ev.date.isoformat(), "direction": direction,
                                      "base": rows[-1].close}))
    return out


def _level_candidates(s: Session, cfg: dict, today: date) -> list[Prediction]:
    out = []
    target = today + timedelta(days=7)
    for spec in cfg.get("predictions", {}).get("levels", []):
        rows = _points(s, spec["symbol"])
        if not rows or (today - rows[-1].date).days > 6:
            continue
        last = rows[-1]
        out.append(Prediction(created=today, kind="level", resolve_date=target,
                              question=(f"Will {spec['name']} close higher on {target:%a %b %-d} than its last close "
                                        f"({_fmt(last.close)} on {last.date:%b %-d})?"),
                              params={"symbol": spec["symbol"], "base": last.close, "base_date": last.date.isoformat()}))
    return out


def generate(s: Session, cfg: dict, today: date) -> int:
    """On the configured weekday, add this week's questions (once)."""
    pcfg = cfg.get("predictions", {})
    if today.weekday() != pcfg.get("weekday", 4):
        return 0
    if s.exec(select(Prediction).where(Prediction.created == today)).first():
        return 0
    open_keys = {(p.kind, p.params.get("symbol"), p.params.get("event"))
                 for p in s.exec(select(Prediction).where(Prediction.outcome.is_(None))).all()}
    rates = [p for p in _rate_candidates(s, today) if ("rate", p.params["symbol"], p.params["event"]) not in open_keys]
    levels = [p for p in _level_candidates(s, cfg, today) if ("level", p.params["symbol"], None) not in open_keys]
    picked = (rates[:1] + levels)[: pcfg.get("per_week", 3)]
    for p in picked:
        s.add(p)
    s.commit()
    return len(picked)


# ---- answer and show ---------------------------------------------------------

def load_answers(path: Path | None = None) -> dict[int, dict]:
    path = path or ANSWERS_FILE
    try:
        raw = json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    return {int(k): v for k, v in raw.items() if isinstance(v, dict) and v.get("call") in ("yes", "no")}


def record_answer(s: Session, prediction_id: int, call: str, today: date, path: Path | None = None) -> bool:
    """The page's answer button: checks the question is still open, then writes the answers file."""
    path = path or ANSWERS_FILE
    p = s.get(Prediction, prediction_id)
    if p is None or call not in ("yes", "no") or p.outcome is not None or today > p.resolve_date:
        return False
    answers = load_answers(path)
    answers[prediction_id] = {"call": call, "answered_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({str(k): v for k, v in sorted(answers.items())}, indent=1) + "\n")
    return True


def apply_answers(s: Session, path: Path | None = None) -> int:
    """In the build: copy answers from the file onto questions not yet settled. Returns how many changed."""
    changed = 0
    for pid, a in load_answers(path).items():
        p = s.get(Prediction, pid)
        if p is None or p.outcome is not None or p.my_call == a["call"]:
            continue
        p.my_call = a["call"]
        p.answered_at = datetime.fromisoformat(a["answered_at"]) if a.get("answered_at") else datetime.now(timezone.utc)
        s.add(p)
        changed += 1
    s.commit()
    return changed


def answer(s: Session, prediction_id: int, call: str, today: date) -> Prediction | None:
    p = s.get(Prediction, prediction_id)
    if p is None or call not in ("yes", "no") or p.outcome is not None or today > p.resolve_date:
        return None
    p.my_call, p.answered_at = call, datetime.now(timezone.utc)
    s.add(p)
    s.commit()
    return p


def snapshot(s: Session, today: date, answers: dict[int, dict] | None = None) -> dict:
    """answers: the answers file, laid over the database (the page shows a call
    as soon as it is made; the database gets it at the next build)."""
    rows = s.exec(select(Prediction).order_by(Prediction.resolve_date, Prediction.id)).all()
    answers = answers or {}

    def view(p: Prediction) -> dict:
        call = p.my_call if p.outcome is not None or p.id not in answers else answers[p.id]["call"]
        return {"id": p.id, "question": p.question, "asked": f"{p.created:%b %-d}", "settles": f"{p.resolve_date:%a %b %-d}",
                "call": call, "outcome": p.outcome, "detail": p.detail,
                "correct": (call == p.outcome) if (p.outcome and call) else None,
                "locked": today > p.resolve_date}

    open_ = [view(p) for p in rows if p.outcome is None]
    done = [view(p) for p in sorted((p for p in rows if p.outcome), key=lambda p: p.resolved_on, reverse=True)]
    answered = [d for d in done if d["call"]]
    return {"open": open_, "resolved": done[:6],
            "score": {"correct": sum(d["correct"] for d in answered), "answered": len(answered),
                      "missed": len(done) - len(answered)},
            "is_question_day": bool(open_) and any(p.created == today for p in rows)}
