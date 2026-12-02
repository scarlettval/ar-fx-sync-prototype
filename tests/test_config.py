"""Configuration: .env loading and precedence (see .env.example)."""
import config


def _isolate(monkeypatch, *names):
    """Unset `names` and guarantee pytest restores them, even if load_dotenv sets them."""
    for name in names:
        monkeypatch.setenv(name, "placeholder")
        monkeypatch.delenv(name)


def _write_env(tmp_path, text):
    env_file = tmp_path / ".env"
    env_file.write_text(text, encoding="utf-8")
    return env_file


def test_env_file_values_are_loaded(tmp_path, monkeypatch):
    monkeypatch.delenv("AR_FX_SKIP_DOTENV")
    _isolate(monkeypatch, "PO_CONFIDENCE_THRESHOLD", "CORS_ORIGINS")
    env_file = _write_env(tmp_path, "PO_CONFIDENCE_THRESHOLD=0.65\nCORS_ORIGINS=http://example.test\n")

    assert config.load_env_file(env_file) == env_file
    settings = config.Settings()
    assert settings.po_confidence_threshold == 0.65
    assert settings.cors_origins == ["http://example.test"]


def test_real_environment_variables_win_over_env_file(tmp_path, monkeypatch):
    monkeypatch.delenv("AR_FX_SKIP_DOTENV")
    monkeypatch.setenv("SESSION_HOURS", "2")
    env_file = _write_env(tmp_path, "SESSION_HOURS=99\n")

    config.load_env_file(env_file)
    assert config.Settings().session_hours == 2


def test_skip_flag_and_missing_file_load_nothing(tmp_path, monkeypatch):
    _isolate(monkeypatch, "FX_PROVIDER")
    env_file = _write_env(tmp_path, "FX_PROVIDER=realtime\n")

    # The test suite sets AR_FX_SKIP_DOTENV=1, so nothing is read.
    assert config.load_env_file(env_file) is None
    assert config.Settings().fx_provider == "mock"

    monkeypatch.delenv("AR_FX_SKIP_DOTENV")
    assert config.load_env_file(tmp_path / "missing.env") is None


def test_env_example_lists_every_setting():
    """Keeps .env.example honest: every variable the app reads is documented there."""
    example = (config.REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    documented = {line.split("=", 1)[0].strip() for line in example.splitlines() if "=" in line and not line.lstrip().startswith("#")}
    expected = {
        "DATABASE_URL", "FX_PROVIDER", "COPILOT_PROVIDER", "DISPATCH_PROVIDER", "PO_EXTRACTION_PROVIDER",
        "PO_CONFIDENCE_THRESHOLD", "CORS_ORIGINS", "ENABLE_DEMO_ENDPOINTS", "DEMO_USER_PASSWORD", "SESSION_HOURS",
    }
    assert expected <= documented, expected - documented
