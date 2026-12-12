from rrn_gender import is_male


def test_male_from_member_table():
    assert is_male("900101-1000000")


def test_female_from_legacy_export():
    assert not is_male("8805152100000")
