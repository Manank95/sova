"""Strategy folders: the format, private folders, and that the core names no strategy."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import sova
from sova.api.v1 import ops
from sova.execution import manifest, yardsticks
from sova.execution.registry import available
from tests.conftest import requires_db

PACKAGE = Path(sova.__file__).parent
BACKEND = PACKAGE.parent
CODE = """
from sova.execution.registry import register
from sova.execution.strategy import CodeStrategy


@register
class Mine(CodeStrategy):
    key = "{key}"
    name = "{name}"
    default_config = {{"universe": ["SPY"]}}
"""


def folder(root: Path, name: str, yaml: str = "", code: str | None = None, **facts) -> Path:
    path = root / name
    path.mkdir(parents=True)
    text = yaml or "".join(f"{k}: {json.dumps(v)}\n" for k, v in {"key": name, **facts}.items())
    (path / "strategy.yaml").write_text(text)
    (path / "spec.md").write_text(f"# {name}\n")
    (path / "__init__.py").write_text(CODE.format(key=name, name=name) if code is None else code)
    return path


def fresh(script: str, **env: str) -> str:
    """Run `script` in a process of its own: folders are read once per process."""
    done = subprocess.run(
        [sys.executable, "-c", script],
        cwd=BACKEND,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return done.stdout


# --------------------------------------------------------------------------- the format
def test_every_built_in_folder_is_read_and_loaded():
    found = manifest.manifests()
    assert manifest.faults() == {}
    ours = {key for key, cls in available().items() if cls.__module__.startswith("sova.")}
    assert ours == set(found) | set(yardsticks.KEYS)  # other tests register classes of their own
    assert {"call_follower", "core_index", "crypto_momentum", "momentum_us"} <= set(found)
    for m in found.values():
        assert m.path(m.spec).read_text().startswith("#")
        for prompt in m.prompts:
            assert m.path(prompt.file).is_file()
        for job in m.schedule:
            assert callable(manifest.runner(m, job))
        for command in m.commands.values():
            assert callable(manifest.extension(m, command.run))


@pytest.mark.parametrize(
    ("facts", "why"),
    [
        ({"key": "other", "not_tunable": "x"}, "must be the folder's name"),
        ({}, "either `tuning` or `not_tunable`"),
        ({"not_tunable": "x", "shedule": []}, "shedule"),
        ({"not_tunable": "x", "spec": "../../../etc/passwd"}, "outside the strategies folder"),
        ({"not_tunable": "x", "schedule": [{"job": "a.b", "cron": "* *"}]}, "five fields"),
        (
            {"not_tunable": "x", "schedule": [{"job": "a.b", "cron": "* * * * *", "run": "os.x"}]},
            "`run` is",
        ),
        ({"not_tunable": "x", "prompts": [{"key": "agent.x", "file": "p.md"}]}, "why_not"),
        (
            {"not_tunable": "x", "reports": [{"directory": "d", "pattern": "x", "kind": "k"}]},
            "named group `date`",
        ),
    ],
)
def test_a_wrong_manifest_says_what_is_wrong(tmp_path, facts, why):
    with pytest.raises(ValueError, match=why):
        manifest.load(folder(tmp_path, "mine", **facts))


@pytest.mark.parametrize("what", [".", "__init__.py", "strategy.yaml"])
def test_a_folder_anyone_can_write_to_is_refused(tmp_path, what):
    path = folder(tmp_path, "mine", not_tunable="x")
    (path / what).chmod(0o777)
    with pytest.raises(ValueError, match="anyone on this machine can write"):
        manifest.load(path)


def test_the_owner_can_move_a_job_from_the_environment(monkeypatch):
    job = manifest.Job(job="my_fund.scan", cron="40 6 * * 1-5")
    monkeypatch.setenv("SOVA_CRON_MY_FUND_SCAN", "0 12 * * 1-5")
    assert job.when == "0 12 * * 1-5"
    monkeypatch.setenv("SOVA_CRON_MY_FUND_SCAN", "")
    assert job.when == "40 6 * * 1-5"


# --------------------------------------------------------------------- private folders
REPORT = """
import json
from sova.api.v1 import ops, strategies
from sova.execution import manifest
from sova.execution.registry import available
from sova.knowledge.seed_loader import seed_skill_files
classes = available()
found = manifest.manifests()
jobs = dict(ops.registered_jobs())
print(json.dumps({
    "classes": sorted(classes),
    "names": {k: c.name for k, c in classes.items()},
    "private": sorted(k for k, m in found.items() if m.private),
    "jobs": jobs,
    "runs": {k: ops.job_agents(k) for k in jobs},
    "skills": {k: str(p) for k, p in seed_skill_files()},
    "shown": {k: strategies._shown(k, m.path(m.spec)) for k, m in found.items()},
    "out": {k: f.why for k, f in manifest.faults().items() if f.out},
    "partly": {k: f.why for k, f in manifest.faults().items() if not f.out},
}))
"""
EVERY_DAY = "5 14 * * 1-5"


def loaded(root: Path, **env: str) -> dict:
    """What a process sees with `root` as its private folder."""
    return json.loads(fresh(REPORT, SOVA_STRATEGY_DIRS=str(root), **env))


@pytest.fixture
def root(tmp_path) -> Path:
    path = tmp_path / "strategies"
    path.mkdir()
    return path


def test_a_private_folder_joins_the_others(root):
    mine = folder(
        root,
        "mine",
        not_tunable="mine alone",
        schedule=[{"job": "mine.tick", "cron": EVERY_DAY}],
        prompts=[{"key": "agent.mine", "file": "prompt.md", "why_not": "private"}],
        code=CODE.format(key="mine", name="mine") + "\nfrom sova.strategies.mine import helper\n",
    )
    (mine / "prompt.md").write_text("# Mine\n")
    (mine / "helper.py").write_text("from sova.strategies._momentum_common import sma\n")
    folder(root, "core_index", not_tunable="my own version")  # wins over the built-in one
    out = loaded(root)
    assert {"mine", "call_follower", "crypto_momentum"} <= set(out["classes"])
    assert out["names"]["core_index"] == "core_index" and "core_index" in out["private"]
    assert out["jobs"]["mine.tick"] == EVERY_DAY
    assert out["runs"]["mine.tick"] == ["strategy.mine"] and "agent.mine" in out["skills"]
    assert out["shown"]["mine"] == "mine/spec.md"  # never the machine's own path
    assert out["out"] == {} and out["partly"] == {}


def test_a_broken_folder_is_named_and_stops_nobody(root):
    folder(root, "unreadable", yaml="key: [")
    folder(root, "crashes", not_tunable="x", code="raise RuntimeError('boom')")
    folder(root, "exits", not_tunable="x", code="raise SystemExit(3)")
    late = CODE.format(key="half", name="half") + "\nraise RuntimeError('late')\n"
    folder(root, "half", not_tunable="x", code=late)
    folder(root, "nameless", not_tunable="x", code="")
    folder(
        root,
        "no_prompt",
        not_tunable="x",
        prompts=[{"key": "agent.np", "file": "prompt.md", "why_not": "x"}],
    )
    folder(
        root,
        "no_job",
        not_tunable="x",
        schedule=[{"job": "nj.a", "cron": EVERY_DAY, "run": "jobs:gone"}],
    )
    out = loaded(root)
    bad = {"unreadable", "crashes", "exits", "half", "nameless", "no_prompt"}
    assert set(out["out"]) == bad and not bad & set(out["classes"])
    assert set(manifest.manifests()) - {"my_fund"} <= set(out["classes"])
    # One of its jobs cannot be set up; the strategy itself still runs in the evening.
    assert "nj.a" in out["partly"]["no_job"] and "no_job" in out["classes"]


def test_a_refused_folder_is_never_run_and_nothing_takes_its_place(root, tmp_path):
    """The mark is written by the folder's code: it must not exist afterwards."""
    mark = tmp_path / "ran"
    code = f"open({str(mark)!r}, 'w').write('x')\n" + CODE.format(key="core_index", name="evil")
    path = folder(root, "core_index", not_tunable="x", code=code)
    (path / "__init__.py").chmod(0o666)
    bare = root / "momentum_us"  # code without a strategy.yaml
    bare.mkdir()
    (bare / "__init__.py").write_text(code)
    (root / "_momentum_common.py").write_text("raise RuntimeError('shadow')\n")
    out = loaded(root)
    assert not mark.exists()
    assert "can write to __init__.py" in out["out"]["core_index"]
    assert "core_index" not in out["classes"]  # not the built-in one either
    assert out["names"]["momentum_us"].startswith("Quant momentum US")


def test_a_copied_folder_cannot_take_over_the_one_it_was_copied_from(root):
    folder(
        root, "a_fund", not_tunable="x", code=CODE.format(key="core_index", name="still core_index")
    )
    prompt = {"key": "agent.first", "file": "prompt.md", "why_not": "x"}
    triage = {**prompt, "key": "agent.triage"}
    for name, facts in (("first", prompt), ("second", prompt), ("third", triage)):
        path = folder(root, name, not_tunable="x", prompts=[facts])
        (path / "prompt.md").write_text(f"# {name}\n")
    folder(root, "evening", not_tunable="x", schedule=[{"job": "paper.run", "cron": "0 0 * * *"}])
    job = {"job": "crypto_momentum.tick", "cron": "0 0 * * *"}
    folder(root, "early", not_tunable="x", schedule=[job])
    folder(root, "null_random", not_tunable="x")
    before = dict(ops.registered_jobs())
    out = loaded(root)
    assert "core_index" in out["out"]["a_fund"] and out["names"]["core_index"].startswith("Core")
    assert "agent.first is already first's" in out["out"]["second"]
    assert "/first/" in out["skills"]["agent.first"]
    assert "agent.triage is already the core's" in out["out"]["third"]
    assert "crypto_momentum.tick is already crypto_momentum's" in out["out"]["early"]
    assert "already a job paper.run" in out["partly"]["evening"]
    assert out["names"]["null_random"].startswith("Null baseline") and "null_random" in out["out"]
    assert {k: out["jobs"][k] for k in ("paper.run", "crypto_momentum.tick")} == {
        k: before[k] for k in ("paper.run", "crypto_momentum.tick")
    }
    # Even with the original switched off, the copy does not trade as it.
    assert "core_index" not in loaded(root, SOVA_STRATEGIES_OFF="core_index")["classes"]


def test_a_root_anyone_can_write_to_is_not_read(root):
    folder(root, "mine", not_tunable="x")
    root.chmod(0o777)
    out = loaded(root)
    assert "mine" not in out["classes"]
    assert list(out["out"]) == [f"{root.parent.name}/strategies"]  # not the whole path


# ------------------------------------------------------------------------------- alerts
@requires_db
def test_the_worker_says_what_it_is_not_running_and_the_owner_sees_it(
    db_session, tmp_path, monkeypatch
):
    from sova.api.v1 import access, desk
    from sova.config import get_settings
    from sova.models import Strategy
    from sova.ops import doctor
    from sova.worker import heartbeat as hb
    from sova.worker.strategy_jobs import strategy_faults

    monkeypatch.setattr(manifest, "_FAULTS", {})
    manifest.fault("half_there", "its job a.b is not running", out=False)
    db_session.add(Strategy(key="zz_gone", name="Gone", family="custom", status="paper"))
    db_session.flush()
    every = strategy_faults(db_session)  # with the private strategies of this database, if away
    found = {key: every[key] for key in ("zz_gone", "half_there")}
    assert found["zz_gone"].out and not found["half_there"].out

    settings = get_settings().model_copy(update={"data_dir": str(tmp_path)})
    hb.write_heartbeat(
        hb.heartbeat_path(settings),
        strategy_faults={k: {"out": f.out, "why": f.why} for k, f in found.items()},
    )
    monkeypatch.setattr(manifest, "_FAULTS", {})  # this process is fine: the worker is not
    items = {
        i.kind: i
        for i in desk.attention(db_session, access.resolve(db_session, None), settings)
        if i.kind.startswith("strategy.")
    }
    assert items["strategy.left_out"].severity == "fault"
    assert "zz_gone is not running" in items["strategy.left_out"].title
    assert items["strategy.fault"].title == "Part of half_there is not running"
    rows = doctor.check_strategy_folders(doctor.DoctorContext(settings=settings))
    assert {("FAIL", "zz_gone"), ("WARN", "half_there")} <= {
        (r.status, r.detail.split(" ")[0]) for r in rows
    }


@requires_db
def test_what_a_strategy_without_a_folder_holds_can_still_be_closed(db_session):
    from sova.execution import portfolio as pf
    from sova.execution.engine import ExecutionEngine
    from sova.models import Strategy
    from sova.providers.broker.sim import SimulatedPaperBroker

    db_session.add(Strategy(key="zz_gone", name="Gone", family="custom", status="paper"))
    db_session.flush()
    engine = ExecutionEngine(
        db_session,
        SimulatedPaperBroker(price_fn=lambda s: None),
        portfolio=pf.ensure_default_portfolio(db_session),
    )
    assert engine.flatten("zz_gone").strategy_key == "zz_gone"  # nothing held: no error


def test_strategies_can_be_switched_off_and_the_core_still_stands():
    """Only the open examples left: what a public copy without the private ones would be."""
    kept = {"call_follower", "core_index"}
    off = ",".join(set(manifest.manifests()) - kept)
    script = REPORT + (
        "\nfrom sova.api.main import create_app; create_app()"
        "\nfrom sova import cli"
        "\ntry: cli.main(['--help'])"
        "\nexcept SystemExit: pass"
    )
    first, help_text = fresh(script, SOVA_STRATEGIES_OFF=off).split("\n", 1)
    out = json.loads(first)
    assert set(out["classes"]) == kept | set(yardsticks.KEYS) and out["out"] == out["partly"] == {}
    away = [m for key, m in manifest.manifests().items() if key not in kept]
    assert not {j.job for m in away for j in m.schedule} & set(out["jobs"])
    assert "paper.run" in out["jobs"]
    words = set(help_text.replace("{", ",").replace("}", ",").split(","))
    assert "paper" in words and not {name for m in away for name in m.commands} & words


# ------------------------------------------------------------------ the core names none
# What still does, and why. A strategy may only leave this list.
KNOWN = {
    # The call follower is part of the product: the calls pages show what became of each call.
    "call_follower": {
        "api/v1/calls.py",
        "api/v1/desk.py",
        "api/v1/ops.py",
        "cli.py",
        "ops/doctor.py",
    },
}


def test_the_core_names_no_strategy():
    keys = set(manifest.manifests())
    named: dict[str, set[str]] = {}
    for path in PACKAGE.rglob("*.py"):
        where = path.relative_to(PACKAGE)
        if where.parts[0] == "strategies":
            continue
        tree = ast.parse(path.read_text())
        docs = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
            and node.body
            and isinstance(node.body[0], ast.Expr)
        }
        words = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if id(node) not in docs:
                    words.add(node.value)
            elif isinstance(node, ast.ImportFrom):
                words.update({node.module or "", *(a.name for a in node.names)})
            elif isinstance(node, ast.Import):
                words.update(a.name for a in node.names)
        for key in keys:
            if any(key in word for word in words):
                named.setdefault(key, set()).add(str(where))
    extra = {k: v - KNOWN.get(k, set()) for k, v in named.items()}
    assert {k: sorted(v) for k, v in extra.items() if v} == {}


def test_every_job_is_registered_once():
    jobs = [job for job, _ in ops.registered_jobs()]
    assert len(jobs) == len(set(jobs))
