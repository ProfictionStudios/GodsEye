"""The vision model's part names become edits: same name -> merge where touching, plus names and materials."""
from app.jobs import naming_edits


def test_same_names_become_merge_groups_largest_first():
    parts = [{"name": "bottle_body"}, {"name": "red_liquid"}, {"name": "cork_stopper"}, {"name": "red_liquid_2"}, {"name": "cork_stopper_2"}]
    info = {"names": {"bottle_body": "bottle body", "red_liquid": "Liquid", "cork_stopper": "liquid", "red_liquid_2": "cork", "cork_stopper_2": "cork"},
            "materials": {"red_liquid_2": "cork stopper"}}
    e = naming_edits(parts, info)
    assert e["merge_touching"] == [["red_liquid", "cork_stopper"], ["red_liquid_2", "cork_stopper_2"]]
    assert e["rename"]["bottle_body"] == "bottle body" and e["materials"] == {"red_liquid_2": "cork stopper"}


def test_distinct_names_merge_nothing():
    e = naming_edits([{"name": "a"}, {"name": "b"}], {"names": {"a": "left leg", "b": "right leg"}})
    assert "merge_touching" not in e and e["rename"] == {"a": "left leg", "b": "right leg"}
