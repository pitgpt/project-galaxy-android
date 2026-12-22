from desktop.lila_windows.conversation_timeline import merge_conversation_timeline

def test_timeline_merges_images_and_text_without_altering_dialogue():
    user={"role":"user","content":"hello","created_at_epoch_millis":10}
    reply={"role":"assistant","content":"reply","created_at_epoch_millis":30}
    first={"job_id":"image-a","created_at_epoch_millis":20,"state":"queued"}
    second={"job_id":"image-b","created_at_epoch_millis":30,"state":"completed"}
    assert merge_conversation_timeline([user,reply],[second,first])==[
        ("text",user),("image",first),("text",reply),("image",second)]
    assert [user,reply]==[row[1] for row in merge_conversation_timeline([user,reply],[first]) if row[0]=="text"]

def test_legacy_or_out_of_order_history_keeps_authoritative_text_order():
    first={"content":"first","created_at_epoch_millis":30}
    second={"content":"second","created_at_epoch_millis":10}
    image={"created_at_epoch_millis":20}
    assert merge_conversation_timeline([first,second],[image])==[("text",first),("text",second),("image",image)]
    assert merge_conversation_timeline([{"content":"older"}],[image])[0]==("text",{"content":"older"})


def test_inline_preview_uses_only_completed_bounded_png():
    from desktop.lila_windows.conversation_timeline import can_preview_image
    job={"state":"completed","asset":{"mime_type":"image/png","width":1024,"height":1536}}
    assert can_preview_image(job)
    assert not can_preview_image({**job,"state":"prepared"})
    assert not can_preview_image({**job,"asset":{"mime_type":"image/png","width":8192,"height":8192}})
    assert not can_preview_image({**job,"asset":{"mime_type":"image/jpeg","width":100,"height":100}})
