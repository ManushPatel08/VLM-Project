"""scripts/make_code_zip.py on a tiny synthetic working tree with an injected file list and a tmp rules file
(no git needed)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import zipfile
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"scripts_{name}", ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses resolve their module through sys.modules
    spec.loader.exec_module(mod)
    return mod


mcz = _load("make_code_zip")

NO_GIT = {"git_commit": None, "git_dirty": None, "git_dirty_paths": None}
MB2 = 2 * 1024 * 1024
LABEL = "workflow notes and tool settings"
RULES_TEXT = (
    "# test rules\n"
    "\n"
    f"exclude\t.tool/\t{LABEL}\n"
    f"exclude\tNOTES.md\t{LABEL}\n"
    f"exclude\tnotes/\t{LABEL}\n"
    "keep\tnotes/REGISTRY.md\n"
    "exclude\tdrafts/old.md\told drafts\n"
    "replace\t/home/someone/\t/home/user/\n"
)


def _rules() -> object:
    return mcz.parse_rules(RULES_TEXT)


# --- rules file -------------------------------------------------------------------------------------------------

def test_parse_rules_reads_every_kind() -> None:
    rules = mcz.parse_rules(RULES_TEXT + "replace\tA\tB\n")
    assert rules.excludes == ((".tool/", LABEL), ("NOTES.md", LABEL), ("notes/", LABEL),
                              ("drafts/old.md", "old drafts"))
    assert rules.keeps == frozenset({"notes/REGISTRY.md"})
    assert rules.replaces == (("/home/someone/", "/home/user/"), ("A", "B"))
    assert rules.labels() == [LABEL, "old drafts"]
    assert mcz.parse_rules("# only a comment\n\n") == mcz.Rules()


@pytest.mark.parametrize("line", ["exclude\tonly-a-path", "exclude\tp\t", "keep", "keep\ta\tb", "replace\t\tnew",
                                  "replace\told", "remove\tx\ty", "exclude x label"])
def test_parse_rules_rejects_malformed_lines(line: str) -> None:
    with pytest.raises(mcz.RulesError, match="line 2"):
        mcz.parse_rules(f"# header\n{line}\n")


def test_exclude_label_prefix_exact_and_keep() -> None:
    rules = _rules()
    assert rules.exclude_label(".tool/settings.json") == LABEL and rules.exclude_label(".tool/a/b.md") == LABEL
    assert rules.exclude_label("NOTES.md") == LABEL and rules.exclude_label("docs/NOTES.md") is None
    assert rules.exclude_label("notes/TASKS.md") == LABEL and rules.exclude_label("notes/REGISTRY.md") is None
    assert rules.exclude_label("notes_extra.md") is None  # a prefix rule is on the folder
    assert rules.exclude_label("drafts/old.md") == "old drafts" and rules.exclude_label("drafts/new.md") is None
    assert mcz.Rules().exclude_label(".tool/settings.json") is None


def test_load_rules_missing_file_is_none(tmp_path: Path) -> None:
    assert mcz.load_rules(tmp_path / "absent.txt") is None
    p = tmp_path / "r.txt"
    p.write_text(RULES_TEXT, encoding="utf-8")
    assert mcz.load_rules(p) == _rules()


# --- file selection -------------------------------------------------------------------------------------------------

def test_select_files_builtin_rules() -> None:
    sizes = {"README.md": 5, "results/a/rows.csv": 3_000_000, "results/a/summary.csv": 100, "scripts/x.py": 7,
             "external/big.json": 9_000_000, "gone.py": None}
    included, excluded = mcz.select_files(list(sizes), sizes.get, max_result_bytes=MB2)
    assert included == [("README.md", 5), ("external/big.json", 9_000_000), ("results/a/summary.csv", 100),
                        ("scripts/x.py", 7)]  # only results/ files are size-limited
    assert [(e.path, e.bytes, e.from_rules) for e in excluded] == [("gone.py", None, False),
                                                                   ("results/a/rows.csv", 3_000_000, False)]
    assert "README.md" in excluded[1].reason


def test_select_files_excludes_old_harness_only() -> None:
    sizes = {"reference/lws_harness/README.md": 40, "reference/lws_harness/results/a/tiny.csv": 12,
             "reference/lws_harness/lws/models.py": 300, "reference/other.md": 8, "docs/SPEC.md": 13}
    included, excluded = mcz.select_files(list(sizes), sizes.get, max_result_bytes=MB2)
    assert [p for p, _ in included] == ["docs/SPEC.md", "reference/other.md"]  # only the old harness folder is dropped
    assert [(e.path, e.bytes) for e in excluded] == [("reference/lws_harness/README.md", 40),
                                                     ("reference/lws_harness/lws/models.py", 300),
                                                     ("reference/lws_harness/results/a/tiny.csv", 12)]
    assert all(e.reason == mcz.HARNESS_REASON and not e.from_rules for e in excluded)
    assert "teammate's Mac" in mcz.HARNESS_REASON and "(integrity rule I1)" in mcz.HARNESS_REASON


def test_select_files_rule_file_groups_and_keep() -> None:
    sizes = {".tool/settings.json": 10, ".tool/agents/a.md": 11, "NOTES.md": 6, "README.md": 5, "notes/TASKS.md": 3,
             "notes/logs/R1.log": 4, "notes/REGISTRY.md": 50, "notes_extra.md": 7, "drafts/old.md": 2,
             "drafts/new.md": 1, "notes/gone.md": None, "results/big.csv": 3_000_000}
    included, excluded = mcz.select_files(list(sizes), sizes.get, max_result_bytes=MB2, rules=_rules())
    assert [p for p, _ in included] == ["README.md", "drafts/new.md", "notes/REGISTRY.md", "notes_extra.md"]
    by_rule = {e.path: e.reason for e in excluded if e.from_rules}
    assert by_rule == {".tool/agents/a.md": LABEL, ".tool/settings.json": LABEL, "NOTES.md": LABEL,
                       "drafts/old.md": "old drafts", "notes/TASKS.md": LABEL, "notes/gone.md": LABEL,
                       "notes/logs/R1.log": LABEL}  # a rule-file match wins over "missing"
    assert [(e.path, e.from_rules) for e in excluded if not e.from_rules] == [("results/big.csv", False)]


# --- text rewrites -------------------------------------------------------------------------------------------------

REPL = (("/home/someone/", "/home/user/"),)


def test_is_text() -> None:
    assert mcz.is_text("a/run.log", b"path /home/someone/x\n") and mcz.is_text("noext", b"plain")
    assert mcz.is_text("r.csv", "café,1\n".encode())
    assert not mcz.is_text("fig.pdf", b"%PDF-1.4 /home/someone/")  # binary suffix, even when decodable
    assert not mcz.is_text("fig.png", b"/home/someone/") and not mcz.is_text("deck.pptx", b"/home/someone/")
    assert not mcz.is_text("x.dat", b"/home/someone/\x00\x01")  # NUL byte
    assert not mcz.is_text("x.csv", b"/home/someone/\xff\xfe")  # not utf-8


def test_apply_replaces_text_only_and_keeps_bytes() -> None:
    data = b'{"executable": "/home/someone/venv/bin/python",\r\n "out": "/home/someone/r.csv", "n": 3}\r\n'
    new, hits = mcz.apply_replaces("results/m/a.meta.json", data, REPL)
    assert new == data.replace(b"/home/someone/", b"/home/user/") and hits == [True]
    assert json.loads(new)["out"] == "/home/user/r.csv" and b"\r\n" in new  # line endings kept
    for rel, blob in (("f.pdf", b"%PDF /home/someone/"), ("f.png", b"\x89PNG/home/someone/"),
                      ("f.bin2", b"\x00/home/someone/"), ("ok.md", b"nothing here\n")):
        assert mcz.apply_replaces(rel, blob, REPL) == (blob, [False])
    assert mcz.apply_replaces("a.md", b"/home/someone/", ()) == (b"/home/someone/", [])


def test_apply_replaces_runs_rules_in_order() -> None:
    rules = (("/home/someone/", "/home/user/"), ("/home/user/x", "/data/x"), ("absent", "z"))
    new, hits = mcz.apply_replaces("a.txt", b"/home/someone/x and /home/someone/y\n", rules)
    assert new == b"/data/x and /home/user/y\n" and hits == [True, True, False]


def test_apply_replaces_rejects_broken_json() -> None:
    with pytest.raises(mcz.RulesError, match="bad.json"):
        mcz.apply_replaces("bad.json", b'{"p": "/home/someone/"}', (("/home/someone/", 'x"y'),))
    new, _ = mcz.apply_replaces("notes.txt", b'{"p": "/home/someone/"}', (("/home/someone/", 'x"y'),))
    assert new == b'{"p": "x"y"}'  # only .json copies must parse


def test_rewrite_files_records_hashes(tmp_path: Path) -> None:
    files = {"a.log": b"run in /home/someone/proj\n", "b.md": b"# none\n", "c.png": b"\x89PNG /home/someone/"}
    for rel, data in files.items():
        (tmp_path / rel).write_bytes(data)
    new, records, per_rule = mcz.rewrite_files(tmp_path, list(files), REPL)
    assert new == {"a.log": b"run in /home/user/proj\n"} and per_rule == [1]
    (r,) = records
    assert (r.path, r.bytes_repo, r.bytes_zip) == ("a.log", 26, 23)
    assert r.sha256_repo == hashlib.sha256(files["a.log"]).hexdigest()
    assert r.sha256_zip == hashlib.sha256(new["a.log"]).hexdigest()
    assert (tmp_path / "a.log").read_bytes() == files["a.log"]  # the repository file is unchanged
    assert mcz.rewrite_files(tmp_path, list(files), ()) == ({}, [], [])


# --- ZIP_CONTENTS.md -------------------------------------------------------------------------------------------------

def test_porcelain_paths() -> None:
    assert mcz.porcelain_paths(" M scripts/a.py") == ["scripts/a.py"]
    assert mcz.porcelain_paths("R  old.md -> notes/new.md") == ["old.md", "notes/new.md"]
    assert mcz.porcelain_paths('?? "with space.txt"') == ["with space.txt"]


def test_contents_markdown_groups_rule_exclusions_without_names() -> None:
    rules = _rules()
    exc = [mcz.Excluded(".tool/settings.json", 10, LABEL, True), mcz.Excluded("NOTES.md", 6, LABEL, True),
           mcz.Excluded("notes/gone.md", None, LABEL, True), mcz.Excluded("drafts/old.md", 2, "old drafts", True),
           mcz.Excluded("results/q/rows.csv", 3 * 1024 * 1024, "results file larger than 2 MB")]
    md = mcz.contents_markdown("top", [("README.md", 10), ("scripts/a.py", 20), ("notes/REGISTRY.md", 5)], exc, 2.0,
                               {"git_commit": "abc123"}, True,
                               [" M scripts/a.py", " M notes/TASKS.md", "?? .tool/new.json"],
                               "2026-11-30T00:00:00+00:00", rules=rules, rules_file="cfg/rules.txt", replaced=[4])
    assert md.startswith("# Contents of top/") and "`abc123`" in md and ": yes." in md
    assert "## Excluded (5 files)" in md and "`cfg/rules.txt`" in md and mcz.IN_REPO_ONLY in md
    assert f"\n- {LABEL}: 3 files, 0.00 MB (16 bytes)\n- old drafts: 1 files, 0.00 MB (2 bytes)\n" in md
    assert "Kept although an exclude rule covers the folder: `notes/REGISTRY.md`." in md
    for name in (".tool", "NOTES.md", "notes/gone.md", "drafts/old.md", "notes/TASKS.md", "/home/someone/"):
        assert name not in md  # rule-file groups and the old text are never named
    assert "| `results/q/rows.csv` | 3.00 MB (3145728 bytes) | results file larger than 2 MB |" in md
    assert f"`reference/lws_harness/` ({mcz.HARNESS_REASON})" in md
    assert "regenerated by the experiment commands in README.md" in md
    assert ("- 4 files: a machine-specific home directory in recorded paths is shown as /home/user/ "
            "(zip copies only; the repository files are unchanged)") in md
    assert "| (root files) | 1 |" in md and "| scripts | 1 |" in md and " M scripts/a.py" in md
    assert "(2 more lines name files left out by the rules file; not shown.)" in md


def test_contents_markdown_without_rules_file() -> None:
    md = mcz.contents_markdown("top", [("README.md", 10)], [], 2.0, {}, False, [], "t", rules_file="r.txt",
                               rules_found=False)
    assert "No rules file (`r.txt` not found): no rule-file exclusions or text rewrites." in md
    assert "## Rewritten text" not in md and "(none)" in md and ": no." in md


# --- command line -------------------------------------------------------------------------------------------------

def _tree(tmp_path: Path) -> tuple[Path, list[str]]:
    root = tmp_path / "repo"
    files = {"README.md": b"# readme\n", "scripts/run.py": b"print(1)\n", ".tool/settings.json": b"{}",
             "results/m/rows.csv": b"x" * 3000, "results/m/summary.csv": b"a,b\n1,2\n"}
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    (root / "untracked.txt").write_text("not listed", encoding="utf-8")
    return root, [*files, "deleted.py"]


def _rules_file(tmp_path: Path, text: str = RULES_TEXT) -> Path:
    p = tmp_path / "rules.txt"
    p.write_text(text, encoding="utf-8")
    return p


def test_cli_writes_zip_under_top_folder(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root, tracked = _tree(tmp_path)
    out = tmp_path / "out" / "code.zip"
    rc = mcz.main(["--out", str(out), "--max-result-mb", "0.001"], root=root, list_files=lambda _: tracked,
                  status=lambda _: " M scripts/run.py\n?? untracked.txt\n", git_snapshot=lambda: dict(NO_GIT))
    assert rc == 0
    assert capsys.readouterr().out.count("WARNING: rules file") == 1  # default rules file absent from this tree
    with zipfile.ZipFile(out) as zf:
        names = zf.namelist()
        contents = zf.read("looking_without_seeing/ZIP_CONTENTS.md").decode("utf-8")
        assert zf.read("looking_without_seeing/scripts/run.py") == b"print(1)\n"
    assert sorted(names) == ["looking_without_seeing/.tool/settings.json", "looking_without_seeing/README.md",
                             "looking_without_seeing/ZIP_CONTENTS.md", "looking_without_seeing/results/m/summary.csv",
                             "looking_without_seeing/scripts/run.py"]  # no rules: nothing but built-in exclusions
    for path in ("results/m/rows.csv", "deleted.py"):
        assert f"`{path}`" in contents
    assert "No rules file" in contents and "?? untracked.txt" in contents
    meta = json.loads((tmp_path / "out" / "code.meta.json").read_text(encoding="utf-8"))
    assert meta["n_files"] == 5 and meta["n_excluded"] == 2 and meta["dirty"] is True
    assert meta["rules_found"] is False and meta["rules_sha256"] is None and meta["n_rewritten"] == 0
    assert meta["zip_bytes"] == out.stat().st_size and meta["total_bytes"] == 9 + 9 + 8 + 2
    assert {e["path"] for e in meta["excluded"]} == {"results/m/rows.csv", "deleted.py"}
    assert meta["command"].startswith("scripts/make_code_zip.py") and not (tmp_path / "out" / "code.zip.tmp").exists()


def test_cli_clean_tree_and_limit(tmp_path: Path) -> None:
    root, tracked = _tree(tmp_path)
    out = tmp_path / "c.zip"
    rc = mcz.main(["--out", str(out), "--limit", "1", "--top", "proj", "--rules", str(_rules_file(tmp_path))],
                  root=root, list_files=lambda _: tracked, status=lambda _: "", git_snapshot=lambda: dict(NO_GIT))
    assert rc == 0
    with zipfile.ZipFile(out) as zf:
        assert sorted(zf.namelist()) == ["proj/README.md", "proj/ZIP_CONTENTS.md"]
        assert "--limit 1" in zf.read("proj/ZIP_CONTENTS.md").decode("utf-8")
    meta = json.loads((tmp_path / "c.meta.json").read_text(encoding="utf-8"))
    assert meta["dirty"] is False and meta["limit"] == 1 and meta["n_excluded"] == 2  # .tool/ by rule, deleted.py


def test_cli_rules_file_excludes_groups_and_rewrites_copies(tmp_path: Path) -> None:
    root, tracked = _tree(tmp_path)
    meta_json = b'{\n  "executable": "/home/someone/venv/bin/python",\n  "against": "/home/someone/r/a.csv"\n}\n'
    extra = {"NOTES.md": b"# notes\n", "notes/TASKS.md": b"# tasks\n", "notes/REGISTRY.md": b"# registry\n",
             "reference/lws_harness/analyze.py": b"x = 1\n", "docs/SPEC.md": b"# spec\n",
             "results/m/a.meta.json": meta_json, "results/m/run.log": b"wrote /home/someone/r/a.csv\r\n",
             "figures/f.png": b"\x89PNG\r\n\x1a\n/home/someone/", "figures/f.pdf": b"%PDF-1.4 /home/someone/\n"}
    for rel, data in extra.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    rules = _rules_file(tmp_path)
    out = tmp_path / "z.zip"
    porcelain = " M results/m/run.log\n M notes/TASKS.md\n?? notes/new.md\n"
    rc = mcz.main(["--out", str(out), "--rules", str(rules)], root=root, list_files=lambda _: [*tracked, *extra],
                  status=lambda _: porcelain, git_snapshot=lambda: dict(NO_GIT))
    assert rc == 0
    top = "looking_without_seeing"
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
        contents = zf.read(f"{top}/ZIP_CONTENTS.md").decode("utf-8")
        copies = {rel: zf.read(f"{top}/{rel}") for rel in extra if f"{top}/{rel}" in names}
    for rel in (".tool/settings.json", "NOTES.md", "notes/TASKS.md", "reference/lws_harness/analyze.py"):
        assert f"{top}/{rel}" not in names
    assert copies["notes/REGISTRY.md"] == b"# registry\n" and copies["docs/SPEC.md"] == b"# spec\n"
    for rel in ("results/m/a.meta.json", "results/m/run.log"):  # text: rewritten in the zip copy only
        assert copies[rel] == extra[rel].replace(b"/home/someone/", b"/home/user/")
        assert (root / rel).read_bytes() == extra[rel]
    assert json.loads(copies["results/m/a.meta.json"])["executable"] == "/home/user/venv/bin/python"
    for rel in ("figures/f.png", "figures/f.pdf"):  # binary: never changed
        assert copies[rel] == extra[rel]
    assert f"- {LABEL}: 3 files, 0.00 MB (18 bytes)" in contents  # 2 + 8 + 8 bytes
    assert "- 2 files: a machine-specific home directory in recorded paths is shown as /home/user/ " in contents
    assert f"| `reference/lws_harness/analyze.py` | 0.00 MB (6 bytes) | {mcz.HARNESS_REASON} |" in contents
    for name in (".tool", "NOTES.md", "notes/TASKS.md", "notes/new.md", "/home/someone/"):
        assert name not in contents
    assert " M results/m/run.log" in contents and "(2 more lines name files left out" in contents
    meta = json.loads((tmp_path / "z.meta.json").read_text(encoding="utf-8"))
    assert meta["rules_found"] is True and meta["rules_sha256"] == hashlib.sha256(rules.read_bytes()).hexdigest()
    assert meta["n_rules"] == {"exclude": 4, "keep": 1, "replace": 1} and meta["rewritten_per_rule"] == [2]
    rewritten = {r["path"]: r for r in meta["rewritten"]}
    assert set(rewritten) == {"results/m/a.meta.json", "results/m/run.log"} and meta["n_rewritten"] == 2
    for rel, r in rewritten.items():
        assert r["sha256_repo"] == hashlib.sha256(extra[rel]).hexdigest()
        assert r["sha256_zip"] == hashlib.sha256(copies[rel]).hexdigest()
        assert (r["bytes_repo"], r["bytes_zip"]) == (len(extra[rel]), len(copies[rel]))
    assert meta["total_bytes"] == sum(len(c) for c in copies.values()) + 9 + 9 + 3000 + 8  # zip-copy sizes
    by_path = {e["path"]: e for e in meta["excluded"]}
    assert by_path["NOTES.md"]["from_rules"] is True and by_path["deleted.py"]["from_rules"] is False
    assert "notes/REGISTRY.md" not in by_path and len(meta["porcelain"]) == 3  # the meta keeps every line


def test_cli_default_rules_file_is_read_from_the_tree(tmp_path: Path) -> None:
    root, tracked = _tree(tmp_path)
    (root / mcz.DEFAULT_RULES).parent.mkdir(parents=True, exist_ok=True)
    (root / mcz.DEFAULT_RULES).write_text(f"exclude\t.tool/\t{LABEL}\n", encoding="utf-8")
    out = tmp_path / "d.zip"
    rc = mcz.main(["--out", str(out)], root=root, list_files=lambda _: tracked, status=lambda _: "",
                  git_snapshot=lambda: dict(NO_GIT))
    assert rc == 0
    with zipfile.ZipFile(out) as zf:
        assert "looking_without_seeing/.tool/settings.json" not in zf.namelist()
        assert f"`{mcz.DEFAULT_RULES}`" in zf.read("looking_without_seeing/ZIP_CONTENTS.md").decode("utf-8")


def test_cli_malformed_rules_or_broken_json_exit_2(tmp_path: Path) -> None:
    root, tracked = _tree(tmp_path)
    (root / "results/m/x.json").write_bytes(b'{"p": "/home/someone/"}')
    bad = _rules_file(tmp_path, "exclude\tonly-a-path\n")
    kw = {"root": root, "status": lambda _: "", "git_snapshot": lambda: dict(NO_GIT)}
    assert mcz.main(["--out", str(tmp_path / "a.zip"), "--rules", str(bad)], list_files=lambda _: tracked, **kw) == 2
    breaking = _rules_file(tmp_path, 'replace\t/home/someone/\tx"y\n')
    assert mcz.main(["--out", str(tmp_path / "b.zip"), "--rules", str(breaking)],
                    list_files=lambda _: [*tracked, "results/m/x.json"], **kw) == 2
    assert not (tmp_path / "a.zip").exists() and not (tmp_path / "b.zip").exists()


def test_cli_git_failure_exits_2(tmp_path: Path) -> None:
    def boom(_: Path) -> list[str]:
        raise OSError("git not found")

    assert mcz.main(["--out", str(tmp_path / "x.zip")], root=tmp_path, list_files=boom, status=lambda _: "",
                    git_snapshot=lambda: dict(NO_GIT)) == 2
    assert not (tmp_path / "x.zip").exists()
