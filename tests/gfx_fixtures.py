"""Fictional data for the dots, sets and days tests: invented rides, lifts and places."""


def pts(*pairs):
    """Points from (date, value) pairs: pts(("2026-10-08", 108), ...)."""
    return [{"date": d, "value": v} for d, v in pairs]


def dots(title="Interval ride", unit="W", points=(), **kw):
    return {"type": "dots", "title": title, "unit": unit, "points": list(points), **kw}


def sets_block(*items):
    return {"type": "sets", "items": [{"label": a, "count": b, "text": c} for a, b, c in items]}


def day(label, high, low=None, chance=None, sky="sunny"):
    d = {"label": label, "high": high, "sky": sky}
    if low is not None:
        d["low"] = low
    if chance is not None:
        d["chance"] = chance
    return d


def days(*items, mark=None):
    return {"type": "days", "items": list(items), **({"mark": mark} if mark else {})}


FREEZE = {"value": 32, "text": "32F freezing"}

# A rowing session: nine pieces over four months, the latest marked.
RIDE = dots("Rowing, 12 min piece", "m/m", pts(
    ("2026-08-06", 152), ("2026-08-20", 148), ("2026-09-03", 155), ("2026-09-17", 161),
    ("2026-09-30", 147), ("2026-10-08", 158), ("2026-10-22", 150), ("2026-11-05", 163),
    ("2026-11-19", 157)), sub="3rd best pace of 9 since Aug 6", now={"text": "157 m/m"})

# A longer series, a note, equal neighbours and an end date after the last point.
BIKE = dots("Easy row: 30 min", "m/m", pts(
    ("2026-08-04", 118), ("2026-08-09", 141), ("2026-08-15", 130), ("2026-08-22", 136),
    ("2026-08-29", 142), ("2026-09-02", 124), ("2026-09-10", 120), ("2026-09-18", 140),
    ("2026-09-27", 128), ("2026-10-06", 131), ("2026-10-06", 131), ("2026-10-14", 126)),
    sub="Lake loop 2 of 10", note="8 earlier rows, since Aug 20", end="2026-10-21")

LIFT_NEXT = dots("Next lift, Day 2: Sled push", "kg", pts(
    ("2026-05-06", 90), ("2026-05-20", 95), ("2026-06-10", 95), ("2026-07-08", 90),
    ("2026-08-12", 95), ("2026-08-12", 95)),
    shape="square", note="Heaviest set on 4 days, 2 to 4 reps each",
    sets=[{"label": "Next", "value": 75, "count": 1, "text": "2-3 reps, first"},
          {"label": "", "value": 65, "count": 3, "text": "4-5 reps, after"}])

LIFT_DONE = dots("Day 1: Kettle carry", "kg", pts(
    ("2026-03-04", 40), ("2026-04-01", 44), ("2026-04-15", 40), ("2026-04-29", 48),
    ("2026-05-13", 52), ("2026-05-27", 54), ("2026-06-10", 52), ("2026-07-08", 36)),
    sub="Restarted lighter after a break", shape="square",
    sets=[{"label": "Nov", "value": 56, "count": 4, "text": "56 kg, 5 steps a set", "done": True}])

ACCESSORIES = sets_block(("Goblet squat", 4, "8-10"), ("Cable row", 3, "10-12"),
                         ("Face pull", 3, "15-20"))

WEEK = [day("Today", 18, 4, 5, "cloudy"), day("Thu", 36, 22, 0, "sunny"),
        day("Fri", 44, 29, 9, "mostly-sunny"), day("Sat", 41, 25, 3, "sunny"),
        day("Sun", 39, 27, 7, "mostly-sunny"), day("Mon", 40, 24, 0, "sunny"),
        day("Tue", 43, None, 1, "partly-sunny")]
SNOW = [day("Today", 18, 4, 5, "cloudy"), day("Thu", 27, 11, 65, "snow"),
        day("Fri", 33, 17, 9, "mostly-sunny"), day("Sat", 41, 25, 3, "sunny"),
        day("Sun", 38, 28, 45, "rain"), day("Mon", 40, 24, 0, "sunny"),
        day("Tue", 43, None, 1, "partly-sunny")]
