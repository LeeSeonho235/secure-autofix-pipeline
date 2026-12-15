import subject


def test_different_display_and_delivery_addresses():
    item = subject.NameEmail("alias@example.com", "user@example.com")
    assert str(item) == '"alias@example.com" <user@example.com>'


def test_handle_is_quoted_without_complete_address():
    item = subject.NameEmail("@team", "support@example.org")
    assert str(item) == '"@team" <support@example.org>'


def test_plain_name_matching_local_part_is_unquoted():
    item = subject.NameEmail("Editor", "Editor@example.org")
    assert str(item) == "Editor <Editor@example.org>"
