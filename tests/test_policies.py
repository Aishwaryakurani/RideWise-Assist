"""Tests for dynamic policy PDF loading and scanned-annexure retrieval."""

from ridewise_assist.policies import PolicyIndex


def test_policy_index_loads_all_five_documents():
    idx = PolicyIndex()
    assert len(idx.documents) == 5
    assert len(idx.chunks) > 10


def test_policy_search_retrieves_scanned_annexure_content():
    idx = PolicyIndex()

    v2_hits = idx.search("Annexure 1 cancellation refund 48 hours 75% 25% Version 2")
    assert any("03_Cancellation_and_Refund_Policy_v2.pdf" == h["filename"] and h["page"] == 2 for h in v2_hits)

    gold_hits = idx.search("GOLD tier grace period 30 minutes late return")
    assert any("04_Late_Return_and_Damage_Penalty_Schedule.pdf" == h["filename"] and h["page"] == 3 for h in gold_hits)

    ev_hits = idx.search("battery level 10% AMBER RED low battery charging fee")
    assert any("05_EV_User_Guide_and_FAQ.pdf" == h["filename"] for h in ev_hits)
