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
# D48: answers. Set answers_url to the path your reverse proxy serves
# `curated-digest edition answers serve` under; unset, asks render as plain text.
# answers_url: /morning/a
# back_url: ../../                 # where "Cancel" and "Back" go from a confirm page
# allowed_hosts: [tap.example.net]   # the host your proxy serves; others get 421
# allowed_logins: [reader-login]   # Tailscale-User-Login values; see REFERENCE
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

# D49: a model channel, written by `edition init` but deliberately NOT listed in
# EDITION_YAML, so building the sample never calls a model. List it under
# `channels:` and give `model` a real provider:model to use it.
MODEL_CHANNEL = {
    "channels/moss-notes.yaml": """\
id: moss-notes
title: Moss notes
accent: accent-2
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
                {"type": "link", "text": "Open the full list", "url": "https://example.com/list"},
                {"type": "ask", "id": "keep-moss-guide",
                 "text": "Keep the field guide on the list?",
                 "answers": [{"id": "keep", "label": "Keep", "tone": "good"},
                             {"id": "drop", "label": "Drop"}]}]},
        ],
    },
}


def card_json(channel: str) -> str:
    return json.dumps(CARDS[channel], indent=2) + "\n"
