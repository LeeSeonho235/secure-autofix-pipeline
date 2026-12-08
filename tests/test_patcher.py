import pytest

from secure_autofix.agent import Edit, PatchError, PatchPolicy, apply_edits, parse_response

RESP = """Some preamble.
## ANALYSIS
Off-by-one in add.

### FILE: pkg/math.py
<<<<<<< SEARCH
def add(a, b):
    return a + b + 1
=======
def add(a, b):
    return a + b
>>>>>>> REPLACE

### FILE: pkg/new.py
<<<<<<< SEARCH
=======
X = 1
>>>>>>> REPLACE
"""


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "math.py").write_text("def add(a, b):\n    return a + b + 1\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_math.py").write_text("def test(): pass\n")
    return tmp_path


def test_parse_response():
    p = parse_response(RESP)
    assert p.analysis == "Off-by-one in add."
    assert [e.path for e in p.edits] == ["pkg/math.py", "pkg/new.py"]


def test_apply_edits(repo):
    changes = apply_edits(repo, parse_response(RESP).edits, PatchPolicy(allow_new_files=True))
    assert (repo / "pkg/math.py").read_text() == "def add(a, b):\n    return a + b\n"
    assert (repo / "pkg/new.py").read_text() == "X = 1\n"
    assert set(changes) == {"pkg/math.py", "pkg/new.py"}


def test_fuzzy_whitespace_match(repo):
    e = Edit("pkg/math.py", "def add(a, b):   \n    return a + b + 1  ", "def add(a, b):\n    return a + b")
    apply_edits(repo, [e])
    assert "+ 1" not in (repo / "pkg/math.py").read_text()


def test_protected_test_files(repo):
    with pytest.raises(PatchError, match="보호된"):
        apply_edits(repo, [Edit("tests/test_math.py", "def test(): pass", "")])
    apply_edits(repo, [Edit("tests/test_math.py", "def test(): pass", "def test(): assert 1")],
                PatchPolicy(allow_test_edits=True))


@pytest.mark.parametrize("path", ["../evil.py", "/etc/passwd", ".git/config"])
def test_path_traversal_blocked(repo, path):
    with pytest.raises(PatchError):
        apply_edits(repo, [Edit(path, "", "x")])


def test_search_not_found_and_ambiguous(repo):
    with pytest.raises(PatchError, match="찾지 못"):
        apply_edits(repo, [Edit("pkg/math.py", "nope", "x")])
    (repo / "pkg/dup.py").write_text("x = 1\nx = 1\n")
    with pytest.raises(PatchError, match="여러 번"):
        apply_edits(repo, [Edit("pkg/dup.py", "x = 1", "x = 2")])


def test_no_edits():
    with pytest.raises(PatchError):
        apply_edits(None, [])


# ---------- 리뷰 4번: 테스트 보호 우회 ----------

@pytest.mark.parametrize("path", ["conftest.py", "pkg/conftest.py", "pytest.ini", "pyproject.toml", "setup.cfg",
                                  "tox.ini", "shop/test_x.py", "Tests/test_a.py", "shop\\test_x.py",
                                  "pkg/tests/helpers.py", "web/app.spec.js", "package.json"])
def test_protected_paths(repo, path):
    with pytest.raises(PatchError, match="보호된"):
        PatchPolicy().check(path)


@pytest.mark.parametrize("path", ["pkg/math.py", "src/contest.py", "shop/testing_utils.py"])
def test_normal_paths_allowed(path):
    PatchPolicy().check(path)


def test_fuzzy_match_ambiguous_is_rejected(repo):
    (repo / "pkg/dup2.py").write_text("x = 1  \ny = 2\nx = 1\ny = 2\n")
    with pytest.raises(PatchError, match="여러 번"):
        apply_edits(repo, [Edit("pkg/dup2.py", "x = 1 \ny = 2 ", "x = 3")])


# ---------- P1: 정책 빈틈 · 새 파일 · 심볼릭 링크 ----------

@pytest.mark.parametrize("path", [
    ".pytest.ini", "sub/pytest.ini", "a/b/.pytest.ini", "setup.py", "Makefile", "sub/Makefile",
    "sitecustomize.py", "lib/usercustomize.py", "evil.pth", "__tests__/a.js", "web/__tests__/b.ts",
    "spec/foo_spec.rb", "app/spec/x.rb", ".coveragerc", "requirements.txt", "requirements-dev.txt",
    ".github/workflows/x/y.yml", "Dockerfile", "docker/Dockerfile.sandbox", "docker-compose.override.yml",
])
def test_p1_protected_paths(path):
    with pytest.raises(PatchError, match="보호된"):
        PatchPolicy().check(path)


def test_new_file_blocked_by_default(repo):
    edit = Edit("pkg/new.py", "", "X = 1")
    with pytest.raises(PatchError, match="새 파일"):
        apply_edits(repo, [edit])
    apply_edits(repo, [edit], PatchPolicy(allow_new_files=True))
    assert (repo / "pkg/new.py").read_text() == "X = 1\n"


def test_new_protected_file_blocked_even_when_new_files_allowed(repo):
    with pytest.raises(PatchError, match="보호된"):
        apply_edits(repo, [Edit(".pytest.ini", "", "[pytest]\naddopts = -k 'not test'")],
                    PatchPolicy(allow_new_files=True))


def test_symlink_to_test_file_is_rejected(repo):
    import os
    os.symlink("../tests/test_math.py", repo / "pkg" / "link.py")
    with pytest.raises(PatchError, match="심볼릭"):
        apply_edits(repo, [Edit("pkg/link.py", "def test(): pass", "def test(): assert 1")])
    assert (repo / "tests/test_math.py").read_text() == "def test(): pass\n"


def test_symlinked_directory_is_rejected(repo):
    import os
    os.symlink("../tests", repo / "pkg" / "t")
    with pytest.raises(PatchError):
        apply_edits(repo, [Edit("pkg/t/test_math.py", "def test(): pass", "")])
