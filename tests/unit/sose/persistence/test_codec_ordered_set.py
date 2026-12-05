"""#808: a hierarchical StateChart configuration round-trips through the codec."""
from statemachine.orderedset import OrderedSet

from sose.persistence.codec import dumps, loads


def test_an_ordered_set_is_encoded_as_a_sorted_set_and_decodes_to_a_set():
    first = OrderedSet(["idle", "active"])
    second = OrderedSet(["active", "idle"])

    assert dumps(first) == dumps(second) == dumps({"active", "idle"})
    assert loads(dumps(first)) == {"active", "idle"}
    assert type(loads(dumps(first))) is set
