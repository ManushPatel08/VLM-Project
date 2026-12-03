"""scripts/make_code_zip.py on a tiny synthetic working tree with an injected file list (no git needed)."""

from __future__ import annotations

import importlib.util
import json
import sys
import zipfile
from pathlib import Path
from types import ModuleType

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


def test_select_files_rules() -> None:
    sizes = {".claude/settings.json": 10, "README.md": 5, "results/a/rows.csv": 3_000_000,
             "results/a/summary.csv": 100, "scripts/x.py": 7, "external/big.json": 9_000_000, "gone.py": None}
    included, excluded = mcz.select_files(list(sizes), sizes.get, max_result_bytes=2 * 1024 * 1024)
    assert included == [("README.md", 5), ("external/big.json", 9_000_000), ("results/a/summary.csv", 100),
                        ("scripts/x.py", 7)]  # only results/ files are size-limited
    assert [(e.path, e.bytes) for e in excluded] == [(".claude/settings.json", 10), ("gone.py", None),
                                                     ("results/a/rows.csv", 3_000_000)]
    assert "README.md" in excluded[2].reason and ".claude/" in excluded[0].reason


def test_select_files_excludes_old_harness_only() -> None:
    sizes = {"reference/lws_harness/README.md": 40, "reference/lws_harness/results/a/tiny.csv": 12,
             "reference/lws_harness/lws/models.py": 300, "reference/other.md": 8, "docs/SPEC.md": 13}
    included, excluded = mcz.select_files(list(sizes), sizes.get, max_result_bytes=2 * 1024 * 1024)
    assert [p for p, _ in included] == ["docs/SPEC.md", "reference/other.md"]  # only the old harness folder is dropped
    assert [(e.path, e.bytes) for e in excluded] == [("reference/lws_harness/README.md", 40),
                                                     ("reference/lws_harness/lws/models.py", 300),
                                                     ("reference/lws_harness/results/a/tiny.csv", 12)]
    assert all(e.reason == mcz.HARNESS_REASON for e in excluded)
    assert "teammate's Mac" in mcz.HARNESS_REASON and "(integrity rule I1)" in mcz.HARNESS_REASON


def test_select_files_excludes_claude_md_and_handoff() -> None:
    sizes = {"CLAUDE.md": 6, "HANDOFF.md": 9, "README.md": 5, "demo/README.md": 4}
    included, excluded = mcz.select_files(list(sizes), sizes.get, max_result_bytes=2 * 1024 * 1024)
    assert included == [("README.md", 5), ("demo/README.md", 4)]
    assert [(e.path, e.bytes, e.reason) for e in excluded] == [("CLAUDE.md", 6, mcz.WORKFLOW_REASON),
                                                               ("HANDOFF.md", 9, mcz.WORKFLOW_REASON)]


def test_select_files_excludes_docs_pipeline_but_keeps_results_registry() -> None:
    sizes = {"docs/pipeline/CONTEXT.md": 1, "docs/pipeline/RESULTS.md": 50, "docs/pipeline/RUNS.md": 2,
             "docs/pipeline/TASKS.md": 3, "docs/pipeline/logs/R9.log": 4, "docs/pipeline/archive/phase0_TASKS.md": 5,
             "docs/SPEC.md": 13, "docs/PLAN.md": 14, "docs/pipeline_notes.md": 7}
    included, excluded = mcz.select_files(list(sizes), sizes.get, max_result_bytes=2 * 1024 * 1024)
    assert [p for p, _ in included] == ["docs/PLAN.md", "docs/SPEC.md", "docs/pipeline/RESULTS.md",
                                        "docs/pipeline_notes.md"]  # the prefix rule is on the directory
    assert [e.path for e in excluded] == ["docs/pipeline/CONTEXT.md", "docs/pipeline/RUNS.md",
                                          "docs/pipeline/TASKS.md", "docs/pipeline/archive/phase0_TASKS.md",
                                          "docs/pipeline/logs/R9.log"]
    assert all(e.reason == mcz.WORKFLOW_REASON for e in excluded)
    assert "docs/pipeline/RESULTS.md" in mcz.PIPELINE_KEEP
    for word in ("development workflow notes", "kept in the repository", "not needed to run the code",
                 "check a reported number"):
        assert word in mcz.WORKFLOW_REASON


def test_select_files_excludes_team_progress_update_only() -> None:
    upd = "reports/team_updates/VLM_Team_Progress_Update_2026-10-19"
    sizes = {f"{upd}.md": 20, f"{upd}.pdf": 30, "reports/team_updates/Midterm_Video_Script.md": 8,
             "reports/final/script.md": 9}
    included, excluded = mcz.select_files(list(sizes), sizes.get, max_result_bytes=2 * 1024 * 1024)
    assert [p for p, _ in included] == ["reports/final/script.md", "reports/team_updates/Midterm_Video_Script.md"]
    assert [(e.path, e.bytes, e.reason) for e in excluded] == [(f"{upd}.md", 20, mcz.TEAM_UPDATE_REASON),
                                                               (f"{upd}.pdf", 30, mcz.TEAM_UPDATE_REASON)]
    assert "development workflow" in mcz.TEAM_UPDATE_REASON and "kept in the repository" in mcz.TEAM_UPDATE_REASON


def test_contents_markdown_lists_exclusions() -> None:
    exc = [mcz.Excluded("results/q/rows.csv", 3 * 1024 * 1024, "results file larger than 2 MB")]
    md = mcz.contents_markdown("top", [("README.md", 10), ("scripts/a.py", 20)], exc, 2.0,
                               {"git_commit": "abc123"}, True, [" M scripts/a.py"], "2026-11-30T00:00:00+00:00")
    assert md.startswith("# Contents of top/") and "`abc123`" in md and "dirty" in md and ": yes." in md
    assert "| `results/q/rows.csv` | 3.00 MB (3145728 bytes) | results file larger than 2 MB |" in md
    assert "regenerated by the experiment commands in README.md" in md
    assert "| (root files) | 1 |" in md and "| scripts | 1 |" in md and " M scripts/a.py" in md
    assert ("`CLAUDE.md`, `HANDOFF.md` and `docs/pipeline/` except `docs/pipeline/RESULTS.md` "
            f"({mcz.WORKFLOW_REASON})") in md
    assert ("`reports/team_updates/VLM_Team_Progress_Update_2026-10-19.md`, "
            f"`reports/team_updates/VLM_Team_Progress_Update_2026-10-19.pdf` ({mcz.TEAM_UPDATE_REASON})") in md
    assert "`docs/pipeline/RESULTS.md` (the results registry: the file and command behind every reported number) is " \
           "included" in md


def _tree(tmp_path: Path) -> tuple[Path, list[str]]:
    root = tmp_path / "repo"
    files = {"README.md": b"# readme\n", "scripts/run.py": b"print(1)\n", ".claude/settings.json": b"{}",
             "results/m/rows.csv": b"x" * 3000, "results/m/summary.csv": b"a,b\n1,2\n"}
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    (root / "untracked.txt").write_text("not listed", encoding="utf-8")
    return root, [*files, "deleted.py"]


def test_cli_writes_zip_under_top_folder(tmp_path: Path) -> None:
    root, tracked = _tree(tmp_path)
    out = tmp_path / "out" / "code.zip"
    rc = mcz.main(["--out", str(out), "--max-result-mb", "0.001"], root=root, list_files=lambda _: tracked,
                  status=lambda _: " M scripts/run.py\n?? untracked.txt\n", git_snapshot=lambda: dict(NO_GIT))
    assert rc == 0
    with zipfile.ZipFile(out) as zf:
        names = zf.namelist()
        contents = zf.read("looking_without_seeing/ZIP_CONTENTS.md").decode("utf-8")
        assert zf.read("looking_without_seeing/scripts/run.py") == b"print(1)\n"
    assert sorted(names) == ["looking_without_seeing/README.md", "looking_without_seeing/ZIP_CONTENTS.md",
                             "looking_without_seeing/results/m/summary.csv", "looking_without_seeing/scripts/run.py"]
    for path in (".claude/settings.json", "results/m/rows.csv", "deleted.py"):
        assert f"`{path}`" in contents
    meta = json.loads((tmp_path / "out" / "code.meta.json").read_text(encoding="utf-8"))
    assert meta["n_files"] == 4 and meta["n_excluded"] == 3 and meta["dirty"] is True
    assert meta["zip_bytes"] == out.stat().st_size and meta["total_bytes"] == 9 + 9 + 8
    assert {e["path"] for e in meta["excluded"]} == {".claude/settings.json", "results/m/rows.csv", "deleted.py"}
    assert meta["command"].startswith("scripts/make_code_zip.py") and not (tmp_path / "out" / "code.zip.tmp").exists()


def test_cli_clean_tree_and_limit(tmp_path: Path) -> None:
    root, tracked = _tree(tmp_path)
    out = tmp_path / "c.zip"
    rc = mcz.main(["--out", str(out), "--limit", "1", "--top", "proj"], root=root, list_files=lambda _: tracked,
                  status=lambda _: "", git_snapshot=lambda: dict(NO_GIT))
    assert rc == 0
    with zipfile.ZipFile(out) as zf:
        assert sorted(zf.namelist()) == ["proj/README.md", "proj/ZIP_CONTENTS.md"]
        assert "--limit 1" in zf.read("proj/ZIP_CONTENTS.md").decode("utf-8")
    meta = json.loads((tmp_path / "c.meta.json").read_text(encoding="utf-8"))
    assert meta["dirty"] is False and meta["limit"] == 1 and meta["n_excluded"] == 2  # .claude, deleted.py


def test_cli_leaves_out_old_harness_and_lists_it(tmp_path: Path) -> None:
    root, tracked = _tree(tmp_path)
    extra = {"reference/lws_harness/analyze.py": b"x = 1\n", "reference/lws_harness/results/r.csv": b"a\n1\n",
             "docs/SPEC.md": b"# spec\n", "docs/pipeline/RESULTS.md": b"# registry\n"}
    for rel, data in extra.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    out = tmp_path / "h.zip"
    rc = mcz.main(["--out", str(out)], root=root, list_files=lambda _: [*tracked, *extra], status=lambda _: "",
                  git_snapshot=lambda: dict(NO_GIT))
    assert rc == 0
    with zipfile.ZipFile(out) as zf:
        names = zf.namelist()
        contents = zf.read("looking_without_seeing/ZIP_CONTENTS.md").decode("utf-8")
    assert not [n for n in names if n.startswith("looking_without_seeing/reference/")]
    for kept in ("docs/SPEC.md", "docs/pipeline/RESULTS.md"):
        assert f"looking_without_seeing/{kept}" in names
    assert f"| `reference/lws_harness/analyze.py` | 0.00 MB (6 bytes) | {mcz.HARNESS_REASON} |" in contents
    assert f"| `reference/lws_harness/results/r.csv` | 0.00 MB (4 bytes) | {mcz.HARNESS_REASON} |" in contents
    assert f"`reference/lws_harness/` ({mcz.HARNESS_REASON})" in contents
    meta = json.loads((tmp_path / "h.meta.json").read_text(encoding="utf-8"))
    harness = [e for e in meta["excluded"] if e["path"].startswith("reference/lws_harness/")]
    assert [(e["path"], e["bytes"]) for e in harness] == [("reference/lws_harness/analyze.py", 6),
                                                          ("reference/lws_harness/results/r.csv", 4)]


def test_cli_leaves_out_workflow_notes_and_lists_them(tmp_path: Path) -> None:
    root, tracked = _tree(tmp_path)
    upd = "reports/team_updates/VLM_Team_Progress_Update_2026-10-19"
    dropped = {"CLAUDE.md": b"# rules\n", "HANDOFF.md": b"# handoff\n", "docs/pipeline/CONTEXT.md": b"# ctx\n",
               "docs/pipeline/TASKS.md": b"# tasks\n", "docs/pipeline/logs/R1.log": b"log\n",
               f"{upd}.md": b"# update\n", f"{upd}.pdf": b"%PDF-1.4\n"}
    kept = {"docs/pipeline/RESULTS.md": b"# registry\n", "docs/SPEC.md": b"# spec\n",
            "reports/team_updates/Midterm_Video_Script.md": b"# script\n"}
    for rel, data in {**dropped, **kept}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    out = tmp_path / "w.zip"
    rc = mcz.main(["--out", str(out)], root=root, list_files=lambda _: [*tracked, *dropped, *kept],
                  status=lambda _: "", git_snapshot=lambda: dict(NO_GIT))
    assert rc == 0
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
        contents = zf.read("looking_without_seeing/ZIP_CONTENTS.md").decode("utf-8")
        assert zf.read("looking_without_seeing/docs/pipeline/RESULTS.md") == b"# registry\n"
    assert not {f"looking_without_seeing/{rel}" for rel in dropped} & names
    assert {f"looking_without_seeing/{rel}" for rel in kept} <= names
    for rel, data in dropped.items():
        reason = mcz.TEAM_UPDATE_REASON if rel.startswith(upd) else mcz.WORKFLOW_REASON
        assert f"| `{rel}` | 0.00 MB ({len(data)} bytes) | {reason} |" in contents
    assert "| `docs/pipeline/RESULTS.md` |" not in contents  # not in the excluded table
    meta = json.loads((tmp_path / "w.meta.json").read_text(encoding="utf-8"))
    assert set(dropped) <= {e["path"] for e in meta["excluded"]}
    assert "docs/pipeline/RESULTS.md" not in {e["path"] for e in meta["excluded"]}


def test_cli_git_failure_exits_2(tmp_path: Path) -> None:
    def boom(_: Path) -> list[str]:
        raise OSError("git not found")

    assert mcz.main(["--out", str(tmp_path / "x.zip")], root=tmp_path, list_files=boom, status=lambda _: "",
                    git_snapshot=lambda: dict(NO_GIT)) == 2
    assert not (tmp_path / "x.zip").exists()
