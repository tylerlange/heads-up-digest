"""D47: the fictional sample `edition init` writes. Every value is invented;
the cards use the `file` writer so the sample builds with no scripts and no
network, and they exercise every block type."""
import json

EDITION_YAML = """\
# D47: an edition is a home screen of tiles, one per channel, in this order.
title: Sample Edition
channels:
  - almanac
  - reading
# theme: path/to/theme-dir        # default: the built-in theme
# site_dir: path/to/site          # default: <state dir>/edition/site
# limits: {max_blocks_per_screen: 12, max_chars_per_screen: 1400}
"""

CHANNELS = {
    "almanac": """\
id: almanac
title: Almanac
accent: accent-3
max_screens: 3
writer:
  type: file
  path: cards/almanac.json
""",
    "reading": """\
id: reading
title: Reading list
accent: accent-5
max_screens: 2
writer:
  type: file
  path: cards/reading.json
""",
}

CARDS = {
    "almanac": {
        "channel": "almanac",
        "generated_at": "2026-01-01T06:00:00+00:00",
        "tile": {"fact": "Sunrise 7:21, sunset 16:48", "detail": "Day length +1 min"},
        "screens": [
            {"title": "Today", "blocks": [
                {"type": "figures", "items": [
                    {"label": "Sunrise", "value": "7:21", "context": "yesterday 7:21"},
                    {"label": "Sunset", "value": "16:48", "context": "yesterday 16:47"}]},
                {"type": "text", "text": "Clear and cold. Frost likely before dawn."}]},
            {"title": "This week", "blocks": [
                {"type": "table", "columns": ["Day", "High", "Low"],
                 "rows": [["Mon", "4", "-3"], ["Tue", "6", "-1"], ["Wed", "5", "-2"]]},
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
                {"type": "link", "text": "Open the full list", "url": "https://example.com/list"}]},
        ],
    },
}


def card_json(channel: str) -> str:
    return json.dumps(CARDS[channel], indent=2) + "\n"
