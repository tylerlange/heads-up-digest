"""The fictional sample `edition init` writes. Every value is invented;
the cards use the `file` writer so the sample builds with no scripts and no
network, and they exercise every block type."""
import base64
import json
import struct
import zlib


def picture(width=60, height=80, body=(236, 232, 224), line=(20, 20, 20)) -> str:
    """A tiny fictional PNG, drawn here: a round-headed figure with a body and two feet on a
    transparent ground, as base64 text for a `panels` or `hills` picture. No file is read."""
    rows = []
    for y in range(height):
        row = bytearray([0])                       # filter: none
        for x in range(width):
            dx, dy = (x - width / 2) / (width / 2), y / height
            head = ((dx / 0.45) ** 2 + ((dy - 0.2) / 0.16) ** 2) <= 1
            torso = abs(dx) <= 0.5 * (1 - (dy - 0.38) * 0.6) and 0.34 <= dy <= 0.8
            feet = 0.8 < dy <= 0.95 and 0.1 <= abs(dx) <= 0.45
            edge = ((dx / 0.45) ** 2 + ((dy - 0.2) / 0.16) ** 2) >= 0.8 if head else \
                (abs(abs(dx) - 0.5 * (1 - (dy - 0.38) * 0.6)) < 0.08 or dy < 0.37) if torso else True
            px = (line + (255,)) if (head or torso or feet) and (edge or feet) else \
                (body + (255,)) if head or torso else (0, 0, 0, 0)
            row += bytes(px)
        rows.append(bytes(row))

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))
    return base64.b64encode(png).decode("ascii")


EDITION_YAML = """\
# An edition is a home screen of tiles, one per channel, in this order.
title: Sample Edition
channels:
  - almanac
  - reading
  - numbers
  - trail
# theme: path/to/theme-dir        # default: the built-in theme
# site_dir: path/to/site          # default: <state dir>/edition/site
# limits: {max_blocks_per_screen: 12, max_chars_per_screen: 1400}
# Answers. Set answers_url to the path your reverse proxy serves
# `curated-digest edition answers serve` under; unset, asks render as plain text.
# answers_url: /morning/a
# end: {feedback: true}            # Not useful page, "Tap each one."; needs answers_url
# back_url: ../../                 # where "Cancel" and "Back" go from a confirm page
# views: false                   # With answers_url set, pages report loads (owner logins only, kept locally); false turns that off
# allowed_hosts: [tap.example.net]   # the host your proxy serves; others get 421
# allowed_logins: [reader-login]   # Tailscale-User-Login values; see REFERENCE
# external_asks: [rate-deck]       # Ids `edition answers mint-external` may mint asks under (not channels); needs answers_url
"""

CHANNELS = {
    "almanac": """\
id: almanac
title: Almanac
accent: orange
max_screens: 3
writer:
  type: file
  path: cards/almanac.json
""",
    "reading": """\
id: reading
title: Reading list
accent: teal
max_screens: 2
writer:
  type: file
  path: cards/reading.json
""",
}

CHANNELS["numbers"] = """\
id: numbers
title: Numbers
accent: purple
max_screens: 2
writer:
  type: file
  path: cards/numbers.json
"""

CHANNELS["trail"] = """\
id: trail
title: Trail log
accent: brown
max_screens: 2
writer:
  type: file
  path: cards/trail.json
"""

# A model channel, written by `edition init` but deliberately NOT listed in
# EDITION_YAML, so building the sample never calls a model. List it under
# `channels:` and give `model` a real provider:model to use it.
MODEL_CHANNEL = {
    "channels/moss-notes.yaml": """\
id: moss-notes
title: Moss notes
accent: green
max_screens: 1
writer:
  type: model
  model: provider:model-name       # R8: no default; set a real provider:model
  sources:
    - {type: rss, url: "https://example.com/moss-feed.xml"}
  prompt: prompts/moss-notes.md
  max_items: 40
  max_screens: 1
  budget_usd: 0.50
  label: "Analysis, not advice"    # the fixed line N4 asks of analysis channels
""",
    "prompts/moss-notes.md": """\
You write a one-screen card summarising today's items about moss gardening.
Lead with the single most useful item. Group the rest in a short list, one line
each, and link each line to its item. Plain text, no opinions beyond what the
items say, no more than six list lines.
""",
}

CARDS = {
    "almanac": {
        "channel": "almanac",
        "generated_at": "2026-01-01T06:00:00+00:00",
        "tile": {"fact": "Sunrise 7:21, sunset 16:48", "detail": "Day length +1 min",
                 "trend": [8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8],   # The front-page mini trend
                 "fyi": True},   # Nothing here needs the reader; it goes on the In brief page
        "screens": [
            {"title": "Today", "blocks": [
                {"type": "figures", "items": [
                    {"label": "Sunrise", "value": "7:21", "context": "yesterday 7:21"},
                    {"label": "Sunset", "value": "16:48", "context": "yesterday 16:47"}]},
                {"type": "text", "text": "Clear and cold. Frost likely before dawn."}]},
            {"title": "This week", "blocks": [
                {"type": "table", "columns": ["Day", "High", "Low"],
                 "rows": [["Mon", "4", "-3"], ["Tue", "6", "-1"], ["Wed", "5", "-2"]]},
                {"type": "days", "items": [
                    {"label": "Mon", "high": 4, "low": -3, "chance": 10, "sky": "sunny"},
                    {"label": "Tue", "high": 6, "low": -1, "chance": 40, "sky": "snow"},
                    {"label": "Wed", "high": 5, "low": -2, "chance": None, "sky": "cloudy"}],
                 "mark": {"value": 0, "text": "0C freezing"}}]},
            {"title": "Sessions", "blocks": [
                {"type": "dots", "title": "Rowing, 12 min piece", "unit": "m/m",
                 "points": [{"date": "2026-10-08", "value": 152}, {"date": "2026-10-22", "value": 148},
                            {"date": "2026-11-05", "value": 155}, {"date": "2026-11-19", "value": 161},
                            {"date": "2026-12-03", "value": 147}],
                 "sets": [{"label": "Next", "value": 165, "count": 2, "text": "same pace"}]},
                {"type": "sets", "items": [{"label": "Goblet squat", "count": 4, "text": "8-10"}]},
                {"type": "quote", "text": "The best time to plant a tree was twenty years ago.",
                 "source": "Proverb"}]},
        ],
    },
    "reading": {
        "channel": "reading",
        "generated_at": "2026-01-01T06:00:00+00:00",
        "tile": {"fact": "3 items saved overnight"},
        "screens": [
            {"title": "Saved overnight", "blocks": [
                {"type": "heading", "text": "To read"},
                {"type": "list", "items": [
                    {"text": "A short history of lighthouses", "url": "https://example.com/lighthouses"},
                    "Notes on bread, no link",
                    {"text": "Field guide to local moss", "url": "https://example.com/moss"}]},
                {"type": "link", "text": "Open the full list", "url": "https://example.com/list"},
                {"type": "ask", "id": "keep-moss-guide",
                 "text": "Keep the field guide on the list?",
                 "answers": [{"id": "keep", "label": "Keep", "tone": "good"},
                             {"id": "drop", "label": "Drop"}]}]},
        ],
    },
}


CARDS["numbers"] = {
    "channel": "numbers",
    "generated_at": "2026-01-01T06:00:00+00:00",
    "tile": {"fact": "Northwind 100 +0.4%, Harbor Bond 10y 3.82%",
             "trend": [4210, 4195, 4188, 4170, 4182, 4150, 4131, 4140, 4120.55],
             "fyi": True},
    "screens": [
        {"title": "Northwind slips again as crude and bonds slide", "blocks": [
            {"type": "quotes", "items": [
                {"name": "Northwind 100", "value": "4,120.55",
                 "changes": [{"label": "day", "text": "+0.4%", "dir": "up"},
                             {"label": "month", "text": "-2.1%", "dir": "down"}],
                 "spark": [4210, 4195, 4188, 4170, 4182, 4150, 4131, 4140, 4120.55]},
                {"name": "Harbor Bond 10y", "value": "3.82%",
                 "changes": [{"label": "day", "text": "+2 bp", "dir": "up"},
                             {"label": "month", "text": "-10 bp", "dir": "down"}],
                 "spark": [3.92, 3.9, 3.88, 3.9, 3.85, 3.83, 3.84, 3.82]},
                {"name": "Lantern Gold", "value": "1,984",
                 "changes": [{"label": "day", "text": "0.0%", "dir": "flat"},
                             {"label": "month", "text": "+3.4%", "dir": "up"}],
                 "spark": [1920, 1930, 1948, 1960, 1975, 1980, 1984, 1984]},
                {"name": "Tidewater Crude", "value": "71.40",
                 "changes": [{"label": "day", "text": "-1.2%", "dir": "down"},
                             {"label": "month", "text": "-6.8%", "dir": "down"}],
                 "spark": [76.6, 75.9, 74.2, 74.8, 73.1, 72.6, 72.2, 71.4]},
                {"name": "Fernlight Coin", "value": "9,310",
                 "changes": [{"label": "day", "text": "+2.9%", "dir": "up"},
                             {"label": "month", "text": "+11%", "dir": "up"}],
                 "spark": [8300, 8350, 8280, 8600, 8700, 8650, 9050, 9310]}]},
            {"type": "text", "text": "The index gave back 0.4% on the day and is down 2.1% on the month, "
             "while crude fell for a fourth session. Yields edged up but sit below where the "
             "month began, so this reads as a pause, not a turn. Gold is the one to watch."},
            {"type": "link", "text": "Source: Harbor Wire", "url": "https://example.com/wire"},
            {"type": "link", "text": "Source: Fern Desk", "url": "https://example.com/desk"}]},
        {"title": "Training week", "blocks": [
            {"type": "figures", "items": [
                {"label": "Sessions", "value": "4",
                 "delta": {"text": "+1 vs usual", "dir": "up", "tone": "good"}},
                {"label": "Volume, kg", "value": "18.2k", "delta": {"text": "-6%", "dir": "down"}}]},
            {"type": "bars", "title": "Change vs last week", "unit": "%", "baseline": 0, "items": [
                {"label": "Squat", "value": 8, "text": "+8%", "tone": "good"},
                {"label": "Bench", "value": 2.5, "text": "+2.5%"},
                {"label": "Row", "value": -4, "text": "-4%", "tone": "warn"},
                {"label": "Press", "value": -9.5, "text": "-9.5%", "tone": "bad"}]},
            {"type": "spark", "label": "Weekly volume, 12 weeks", "text": "-6%", "dir": "down",
             "usual": 17, "x_start": "12 wk ago", "x_end": "this wk",
             "x_ticks": [{"at": 6, "label": "wk 7"}],
             "band": {"from": 1, "to": 4, "label": "deload"},
             "mark": {"at": 9, "label": "new plan"},
             "values": [14, 15.2, 15.8, 17, 16.4, 18.1, 19.5, 18.8, 20.1, 19.4, 19.4, 18.2]}]},
    ],
}


CARDS["trail"] = {
    "channel": "trail",
    "generated_at": "2026-01-01T06:00:00+00:00",
    "tile": {"fact": "Hill repeats today, then a long walk"},
    "screens": [
        {"title": "Hills first. Then walk.", "blocks": [
            {"type": "panels", "items": [
                {"picture": picture(), "alt": "A walker climbing", "ground": "sky",
                 "figure": "45", "caption": "min, steady", "lines": ["Pine Ridge", "loop"]},
                {"picture": picture(70, 80, body=(250, 240, 200)), "alt": "A walker resting",
                 "ground": "sand", "figure": "12", "caption": "min, easy",
                 "lines": ["then stretch"]}]},
            {"type": "text", "text": "Yesterday: 6 km, 80 m up"}]},
        {"title": "Three hills left.", "blocks": [
            {"type": "hills", "items": [
                {"label": "Pace", "figure": "20", "figure_text": "s to go",
                 "points": [{"date": "2025-07-31", "value": 114}, {"date": "2025-09-10", "value": 128},
                            {"date": "2025-10-20", "value": 136}, {"date": "2025-12-21", "value": 145}],
                 "goal": 165, "picture": picture(60, 80), "alt": "A walker looking out"},
                {"label": "Load", "figure": "160", "figure_text": "next",
                 "points": [{"date": "2025-09-22", "value": 180}, {"date": "2025-10-30", "value": 180},
                            {"date": "2025-12-18", "value": 145}],
                 "goal": 180, "picture": picture(60, 80), "alt": "A walker climbing"},
                {"label": "Reach", "figure": "0", "figure_text": "to go",
                 "points": [{"date": "2025-09-15", "value": 90}, {"date": "2025-12-16", "value": 100}],
                 "goal": 95}]}]},
    ],
}


def card_json(channel: str) -> str:
    return json.dumps(CARDS[channel], indent=2) + "\n"
