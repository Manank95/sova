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
