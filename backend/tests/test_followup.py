"""Chat: a short 'alternate' after a 3D request becomes a new take on that request, not a literal 'alternate' object."""
from app import main


def test_followup_reuses_the_earlier_3d_request(monkeypatch):
    msgs = [{"role": "user", "content": "a brown leather derby shoe", "meta": {}},
            {"role": "assistant", "content": "Built brown_derby_shoe", "meta": {"intent": "3d"}},
            {"role": "user", "content": "alternate", "meta": {}}]
    monkeypatch.setattr(main.db, "list_messages", lambda cid: msgs)
    out = main.followup_3d_prompt("c1", "alternate")
    assert out.startswith("a brown leather derby shoe") and "variation" in out
    assert main.followup_3d_prompt("c1", "a red apple") == "a red apple"                       # a real description is left alone
    assert main.followup_3d_prompt("c1", "another wooden chair with arms please") == "another wooden chair with arms please"   # long text: left alone
