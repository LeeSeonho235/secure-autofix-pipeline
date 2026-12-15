import subject


def test_64_ascii_octets_with_long_domain():
    assert subject.email("a" * 60 + "+tag@relay.example.org")


def test_66_ascii_octets_with_short_domain():
    assert not subject.email("a" * 66 + "@x.test")


def test_multibyte_local_at_limit():
    # U+017F matches [A-Z] with the original re.IGNORECASE and needs two UTF-8 bytes.
    assert subject.email("a" * 62 + "\u017f@example.org")


def test_64_code_points_but_65_octets():
    assert not subject.email("a" * 63 + "\u017f@example.org")


def test_short_but_malformed_dot_atom():
    assert not subject.email("first..last@example.org")
