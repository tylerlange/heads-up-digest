"""Fictional data for the dots, sets and days tests: invented rides, lifts and places."""


def row(label, *values):
    return {"label": label, "values": list(values)}


def dots(title="Interval ride", unit="W", rows=(), **kw):
    return {"type": "dots", "title": title, "unit": unit, "rows": list(rows), **kw}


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
RIDE = dots("Rowing, 12 min piece", "m/m", [
    row("Aug", 152, 148), row("Sep", 155, 161, 147), row("Oct", 158, 150, 163),
    row("Nov", 160, 154, 157)], sub="3rd best pace of 9 since Aug 6",
    now={"row": 3, "value": 157, "text": "157 m/m"})

# A longer series, a note and equal neighbours.
BIKE = dots("Easy row: 30 min", "m/m", [
    row("Aug", 118, 141, 130, 136, 142, 124), row("Sep", 120, 140, 128), row("Oct", 131, 131, 126)],
    sub="Lake loop 2 of 10", note="8 earlier rows, since Aug 20")

LIFT_NEXT = dots("Next lift, Day 2: Sled push", "kg", [
    row("May", 90, 95), row("Jun", 95), row("Jul", 90), row("Aug", 95, 95)],
    shape="square", note="Heaviest set on 4 days, 2 to 4 reps each",
    sets=[{"label": "Next", "value": 75, "count": 1, "text": "2-3 reps, first"},
          {"label": "", "value": 65, "count": 3, "text": "4-5 reps, after"}])

LIFT_DONE = dots("Day 1: Kettle carry", "kg", [
    row("Mar", 40), row("Apr", 44, 40, 48), row("May", 52, 54), row("Jun", 52),
    row("Jul", 36)], sub="Restarted lighter after a break", shape="square",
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
