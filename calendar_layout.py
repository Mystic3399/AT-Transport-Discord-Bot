"""Explicit ordering for the combined live Discord calendar message."""
from urllib.parse import urlsplit, unquote
import re

CALENDAR_FILENAME = "live-calendar.jpg"
AVAILABILITY_TITLE = "A&T EVENT AVAILABILITY | Next 12 Months"

def calendar_embeds(roadbook, board_name=None, availability_text=None):
    """Keep the live calendar as a full-width single attachment, annual board below text."""
    embeds = [roadbook]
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

def embedded_attachment_data(embeds, channel_id):
    """Identify the embedded availability attachment on this known channel.

    Discord excludes embedded images from the ordinary attachment array.
    Reconstruct only the exact server-provided attachment identifier so the
    next edit can keep it without uploading the same board every minute.
    """
    for embed in embeds:
        image=embed.get("image") or {}
        url=image.get("url") or ""
        parsed=urlsplit(url)
        match=re.fullmatch(r"/attachments/(\d+)/(\d+)/(at-availability-[a-f0-9]+\.jpg)",parsed.path)
        if parsed.scheme=="https" and parsed.hostname=="cdn.discordapp.com" and match and match[1]==str(channel_id):
            return {"id":match[2], "filename":match[3], "url":url,
                    "proxy_url":image.get("proxy_url") or url, "size":0,
                    "width":image.get("width"), "height":image.get("height"),
                    "content_type":"image/jpeg"}
    return None
