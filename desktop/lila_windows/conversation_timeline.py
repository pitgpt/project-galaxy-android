"""Presentation-only merge of authenticated text and image metadata.

Never fabricate dialogue turns or pass image job labels to the model.
"""
from __future__ import annotations

def merge_conversation_timeline(messages: list[dict], images: list[dict]) -> list[tuple[str,dict]]:
    def valid_stamp(item):
        stamp=item.get("created_at_epoch_millis")
        return type(stamp) is int and stamp>=0
    text=[("text",item) for item in messages]
    jobs=[("image",item) for item in images]
    # Preserve the order of the authoritative text history even on legacy
    # responses without times or with clock rollback.
    if not all(valid_stamp(item) for item in messages+images):
        return text+jobs
    stamps=[item["created_at_epoch_millis"] for item in messages]
    if stamps!=sorted(stamps):
        return text+jobs
    # Stable sort keeps user/assistant order on equal timestamps.
    return sorted(text+jobs,key=lambda row:row[1]["created_at_epoch_millis"])


def can_preview_image(job: dict) -> bool:
    """Preview only completed assets whose decoded allocation is bounded."""
    asset=job.get("asset") or {}
    width,height=asset.get("width"),asset.get("height")
    return (job.get("state")=="completed" and asset.get("mime_type")=="image/png"
            and type(width) is int and type(height) is int and 1<=width<=8192 and 1<=height<=8192
            and width*height<=16_777_216)
