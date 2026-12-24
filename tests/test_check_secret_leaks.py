"""密钥泄露门禁单测：确保能抓真实凭据、不误伤测试夹具与占位符。"""

from __future__ import annotations

from pathlib import Path

from scripts.check_secret_leaks import (
    is_test_path,
    looks_like_placeholder,
    scan_repo,
    scan_text,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_detects_real_openai_sk_key() -> None:
    hits = scan_text("src/config.py", "OPENAI_API_KEY = 'sk-" + "Ab3dEf7gHj9kLm2nPq5rSt8vWx0yZ1aB" + "'")
    assert len(hits) == 1
    assert hits[0]["type"] == "openai_sk"
    assert hits[0]["line"] == 1
    assert hits[0]["redacted"] == "sk-Ab3***Z1aB"  # 仅回显前6后4，不泄露完整密钥


def test_detects_github_and_aws_keys() -> None:
    text = "token = ghp_" + "A" * 35 + "\naws = AKIA" + "B" * 16
    hits = scan_text("deploy/env.txt", text)
    types = {h["type"] for h in hits}
    assert "github_token" in types
    assert "aws_access_key" in types


def test_test_paths_excluded() -> None:
    assert is_test_path("tests/test_foo.py")
    assert is_test_path("apps/dsa-web/src/components/__tests__/Foo.test.tsx")
    assert is_test_path("src/foo.spec.ts")
    assert not is_test_path("src/config.py")
    assert not is_test_path("docs/architecture/api_spec.json")


def test_placeholders_ignored() -> None:
    assert looks_like_placeholder("sk-1234567890abcdef123456")
    assert looks_like_placeholder("sk-your-api-key-placeholder")
    assert not looks_like_placeholder("sk-" + "Ab3dEf7gHj9kLm2nPq5rSt8vWx0yZ1aB")


def test_tracked_repo_has_no_high_confidence_secrets() -> None:
    """门禁自身对当前仓库零误报，保证接入 CI 阻断不误伤正常 PR。"""
    assert scan_repo(REPO_ROOT) == []
