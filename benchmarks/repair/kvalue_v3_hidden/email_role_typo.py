import subject


def test_mixed_case_marketing():
    assert subject.normalize("mArKeTiNg@example.org") == "marketing@example.org"


def test_non_role_marking_stays_uppercase():
    assert subject.normalize("MARKING@example.org") == "MARKING@example.org"


def test_postmaster_is_also_reserved():
    assert subject.normalize("PostMaster@mx.example.org") == "postmaster@mx.example.org"


def test_role_prefix_does_not_match_whole_mailbox():
    assert subject.normalize("MarketingTeam@example.org") == "MarketingTeam@example.org"


def test_plus_tagged_mailbox_retains_case():
    assert subject.normalize("Marketing+West@example.org") == "Marketing+West@example.org"
