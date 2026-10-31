"""Settings loading: AWS_* keys in .env must reach boto3 via os.environ, because
pydantic-settings only reads SOVA_* keys (shell environment always wins)."""

import os

from sova import config


def test_export_aws_env_from_repo_root_env(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("AWS_PROFILE=sova-test-profile\nAWS_REGION=\nSOVA_LLM_PROVIDER=echo\n")
    monkeypatch.setattr(config, "REPO_ROOT", tmp_path)
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.delenv("AWS_REGION", raising=False)

    config._export_aws_env()

    assert os.environ["AWS_PROFILE"] == "sova-test-profile"
    assert "AWS_REGION" not in os.environ  # blank values are not exported
    assert "SOVA_LLM_PROVIDER" not in os.environ  # only AWS_* is exported


def test_export_aws_env_never_overrides_shell(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("AWS_PROFILE=from-dotenv\n")
    monkeypatch.setattr(config, "REPO_ROOT", tmp_path)
    monkeypatch.setenv("AWS_PROFILE", "from-shell")

    config._export_aws_env()

    assert os.environ["AWS_PROFILE"] == "from-shell"


def test_compose_aws_env_plumbing_resolves_the_profile_without_a_home_dir(tmp_path, monkeypatch):
    """The compose worker runs as a non-root uid with HOME=/tmp/home and ~/.aws mounted at
    /aws; it finds the headless profile through AWS_SHARED_CREDENTIALS_FILE / AWS_CONFIG_FILE
    (compose `environment:`) while AWS_PROFILE comes from .env via `_export_aws_env`. Shell
    (= container) values always win over .env values (compose `environment:` > `env_file`)."""
    import botocore.session

    aws = tmp_path / "aws"
    aws.mkdir()
    (aws / "credentials").write_text(
        "[sova-test-worker]\naws_access_key_id = AKIATESTPLUMBING\n"
        "aws_secret_access_key = not-a-real-secret\n"
    )
    (aws / "config").write_text("[profile sova-test-worker]\nregion = us-west-2\n")
    home = tmp_path / "home"
    home.mkdir()  # empty: no ~/.aws here, so only the env-var paths can work
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env").write_text(
        "AWS_PROFILE=sova-test-worker\n"
        "AWS_SHARED_CREDENTIALS_FILE=/root/.aws/credentials\n"  # a stale .env value...
    )
    monkeypatch.setattr(config, "REPO_ROOT", repo)
    monkeypatch.chdir(repo)
    for key in ("AWS_PROFILE", "AWS_REGION", "AWS_DEFAULT_REGION", "AWS_ACCESS_KEY_ID"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(aws / "credentials"))  # ...compose wins
    monkeypatch.setenv("AWS_CONFIG_FILE", str(aws / "config"))

    config._export_aws_env()

    assert os.environ["AWS_PROFILE"] == "sova-test-worker"
    assert os.environ["AWS_SHARED_CREDENTIALS_FILE"] == str(aws / "credentials")
    session = botocore.session.Session()
    creds = session.get_credentials()
    assert creds is not None and creds.access_key == "AKIATESTPLUMBING"
    assert session.get_scoped_config().get("region") == "us-west-2"


def test_compose_worker_runs_as_host_user_with_aws_files_pointed_at_the_mount():
    import yaml

    compose = yaml.safe_load((config.REPO_ROOT / "compose.yaml").read_text())
    worker = compose["services"]["worker"]
    assert worker["user"] == "${SOVA_UID:-1000}:${SOVA_GID:-1000}"
    env = worker["environment"]
    assert env["HOME"] == "/tmp/home"
    assert env["AWS_SHARED_CREDENTIALS_FILE"] == "/aws/credentials"
    assert env["AWS_CONFIG_FILE"] == "/aws/config"
    assert "${HOME}/.aws:/aws:ro" in worker["volumes"]
    assert not any("/root/.aws" in v for v in worker["volumes"])
    makefile = (config.REPO_ROOT / "Makefile").read_text()
    assert "export SOVA_UID ?= $(shell id -u)" in makefile
    assert "export SOVA_GID ?= $(shell id -g)" in makefile
    dockerfile = (config.REPO_ROOT / "backend" / "Dockerfile").read_text()
    assert "mkdir -p /tmp/home" in dockerfile
