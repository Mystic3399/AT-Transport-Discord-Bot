"""Explicit ordering for the combined live Discord calendar message."""
from urllib.parse import urlsplit, unquote

CALENDAR_FILENAME = "live-calendar.jpg"
AVAILABILITY_TITLE = "A&T EVENT AVAILABILITY | Next 12 Months"

def calendar_embeds(roadbook, board_name=None, availability_text=None):
    """Each image is consumed by its own embed, not the attachment mosaic."""
    embeds = [
        {"color": 0x26BAFF, "image": {"url": "attachment://" + CALENDAR_FILENAME}},
        roadbook,
    ]
    if board_name:
        embeds.append({
            "title": AVAILABILITY_TITLE,
            "description": availability_text or "Last verified availability board.",
            "color": 0x26BAFF,
            "image": {"url": "attachment://" + board_name},
        })
    return embeds

def _image_name(embed):
    url = (embed.get("image") or {}).get("url", "")
    parsed = urlsplit(url)
    if parsed.scheme == "attachment":
        return unquote(parsed.netloc + parsed.path)
    return unquote(parsed.path.rsplit("/", 1)[-1])

def verify_layout(actual, expected):
    if len(actual) != len(expected):
        raise RuntimeError("Calendar embed count does not match ordered layout")
    for received, sent in zip(actual, expected):
        if received.get("title") != sent.get("title") or received.get("description") != sent.get("description"):
            raise RuntimeError("Calendar embed order or text mismatch")
        if sent.get("image") and _image_name(received) != _image_name(sent):
            raise RuntimeError("Calendar embed image reference mismatch")
        if sent.get("fields") is not None:
            fields = received.get("fields") or []
            if len(fields) != len(sent["fields"]) or any(
                a.get("name") != b.get("name") or a.get("value") != b.get("value")
                for a, b in zip(fields, sent["fields"])
            ):
                raise RuntimeError("Roadbook embed readback mismatch")
