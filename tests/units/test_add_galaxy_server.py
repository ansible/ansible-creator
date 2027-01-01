"""Unit tests for ``ansible-creator add resource galaxy-server``."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from ansible_creator.api import V1
from ansible_creator.arg_parser import Parser
from ansible_creator.config import Config
from ansible_creator.exceptions import CreatorError
from ansible_creator.galaxy_cfg import (
    AUTOMATION_HUB_SERVER,
    COMMUNITY_GALAXY_SERVER,
    GALAXY_SERVER_PRESETS,
    render_ansible_cfg,
    update_ansible_cfg,
)
from ansible_creator.output import Output
from ansible_creator.subcommands.add import Add
from ansible_creator.types import GalaxyServer
from ansible_creator.utils import TermFeatures


if TYPE_CHECKING:
    from pathlib import Path


AUTOMATION_HUB_URL = AUTOMATION_HUB_SERVER.url
AUTOMATION_HUB_AUTH_URL = AUTOMATION_HUB_SERVER.auth_url
COMMUNITY_GALAXY_URL = COMMUNITY_GALAXY_SERVER.url
PRIVATE_HUB_URL = "https://hub.corp.example.com/api/galaxy/content/published/"


@pytest.fixture(name="output")
def fixture_output() -> Output:
    """Create an Output fixture with colors disabled.

    Returns:
        Configured ``Output`` instance.
    """
    return Output(
        display="text",
        log_file="/dev/null",
        log_level="notset",
        log_append="false",
        term_features=TermFeatures(color=False, links=False),
        verbosity=0,
    )


def _make_config(
    output: Output,
    path: Path,
    **kwargs: object,
) -> Config:
    """Build a ``Config`` for ``add resource galaxy-server``.

    Args:
        output: Output logger fixture.
        path: Target project directory.
        **kwargs: Additional ``Config`` keyword overrides.

    Returns:
        Populated ``Config`` object.
    """
    defaults: dict[str, object] = {
        "creator_version": "0.0.1",
        "output": output,
        "subcommand": "add",
        "type": "resource",
        "resource_type": "galaxy-server",
        "path": str(path),
    }
    defaults.update(kwargs)
    return Config(**defaults)  # type: ignore[arg-type]


def test_render_ansible_cfg_multiple_servers() -> None:
    """Test rendering complete ansible.cfg with multiple Galaxy servers."""
    servers = [
        GalaxyServer(
            id="private_hub",
            url=PRIVATE_HUB_URL,
            auth_url=AUTOMATION_HUB_AUTH_URL,
            token_required=True,
            validate_certs=False,
        ),
        COMMUNITY_GALAXY_SERVER,
    ]
    rendered = render_ansible_cfg(servers)
    expected = (
        "[galaxy]\n"
        "server_list = private_hub, galaxy\n"
        "\n"
        "[galaxy_server.private_hub]\n"
        f"url = {PRIVATE_HUB_URL}\n"
        f"auth_url = {AUTOMATION_HUB_AUTH_URL}\n"
        "validate_certs = false\n"
        "# Token: set ANSIBLE_GALAXY_SERVER_PRIVATE_HUB_TOKEN as a repository secret\n"
        "\n"
        "[galaxy_server.galaxy]\n"
        f"url = {COMMUNITY_GALAXY_URL}\n"
    )
    assert rendered == expected
    assert "token =" not in rendered


def test_update_ansible_cfg_empty_and_whitespace() -> None:
    """Test updating empty or whitespace-only ansible.cfg creates a fresh file."""
    content, status = update_ansible_cfg("   \n\n", COMMUNITY_GALAXY_SERVER)
    assert status == "added"
    assert content == render_ansible_cfg([COMMUNITY_GALAXY_SERVER])


def test_update_ansible_cfg_appends_galaxy_section_when_missing() -> None:
    """Test appending [galaxy] and [galaxy_server.<id>] when [galaxy] is absent."""
    existing = "[defaults]\ninventory = inventory\n# keep this comment\n\n"
    content, status = update_ansible_cfg(existing, COMMUNITY_GALAXY_SERVER)
    assert status == "added"
    assert "[defaults]\ninventory = inventory\n# keep this comment\n" in content
    assert "\n[galaxy]\nserver_list = galaxy\n\n[galaxy_server.galaxy]\n" in content


def test_update_ansible_cfg_appends_to_existing_server_list() -> None:
    """Test appending a new server to an existing [galaxy] server_list."""
    existing = (
        "[defaults]\n"
        "roles_path = roles\n"
        "\n"
        "[galaxy]\n"
        "server_list = automation_hub\n"
        "\n"
        "[galaxy_server.automation_hub]\n"
        f"url = {AUTOMATION_HUB_URL}\n"
    )
    content, status = update_ansible_cfg(existing, COMMUNITY_GALAXY_SERVER)
    assert status == "added"
    assert "[defaults]\nroles_path = roles\n" in content
    assert "server_list = automation_hub, galaxy\n" in content
    assert f"[galaxy_server.galaxy]\nurl = {COMMUNITY_GALAXY_URL}\n" in content


def test_update_ansible_cfg_existing_galaxy_without_server_list() -> None:
    """Test inserting server_list when [galaxy] exists without one (mid-file and EOF)."""
    existing_mid = "[galaxy]\nignore_certs = true\n\n[defaults]\ninventory = hosts\n"
    content_mid, status_mid = update_ansible_cfg(existing_mid, COMMUNITY_GALAXY_SERVER)
    assert status_mid == "added"
    assert "[galaxy]\nignore_certs = true\nserver_list = galaxy\n\n[defaults]\n" in content_mid

    existing_eof = "[galaxy]\n# existing comment\n"
    content_eof, status_eof = update_ansible_cfg(existing_eof, COMMUNITY_GALAXY_SERVER)
    assert status_eof == "added"
    assert "[galaxy]\n# existing comment\nserver_list = galaxy\n" in content_eof


def test_update_ansible_cfg_server_already_in_server_list_missing_section() -> None:
    """Test adding section without duplicating server_id already in server_list."""
    existing = "[galaxy]\nserver_list = galaxy\n\n\n"
    content, status = update_ansible_cfg(existing, COMMUNITY_GALAXY_SERVER)
    assert status == "added"
    assert "server_list = galaxy\n" in content
    assert "galaxy, galaxy" not in content
    assert "[galaxy_server.galaxy]\n" in content


def test_update_ansible_cfg_multiline_server_list() -> None:
    """Test appending to a multi-line indented server_list in [galaxy]."""
    existing = (
        "[galaxy]\n"
        "server_list =\n"
        "    automation_hub,\n"
        "    private_hub\n"
        "\n"
        "[galaxy_server.automation_hub]\n"
        f"url = {AUTOMATION_HUB_URL}\n"
    )
    content, status = update_ansible_cfg(existing, COMMUNITY_GALAXY_SERVER)
    assert status == "added"
    assert "server_list =\n    automation_hub,\n    private_hub,\n    galaxy\n" in content


def test_update_ansible_cfg_skip_and_overwrite_middle_and_lone_section() -> None:
    """Test skipping duplicates by default and replacing sections with overwrite=True."""
    existing = (
        "[galaxy]\n"
        "server_list = private_hub, galaxy\n"
        "\n"
        "[galaxy_server.private_hub]\n"
        f"url = {PRIVATE_HUB_URL}\n"
        "\n"
        "[galaxy_server.galaxy]\n"
        f"url = {COMMUNITY_GALAXY_URL}\n"
    )
    updated_hub = GalaxyServer(
        id="private_hub",
        url="https://new-hub.corp.example.com/api/galaxy/",
        token_required=True,
    )
    skipped_content, skip_status = update_ansible_cfg(existing, updated_hub, overwrite=False)
    assert skip_status == "skipped"
    assert skipped_content == existing

    updated_content, update_status = update_ansible_cfg(existing, updated_hub, overwrite=True)
    assert update_status == "updated"
    assert "url = https://new-hub.corp.example.com/api/galaxy/\n" in updated_content
    assert "ANSIBLE_GALAXY_SERVER_PRIVATE_HUB_TOKEN" in updated_content
    assert "[galaxy_server.galaxy]\n" in updated_content

    lone = f"[galaxy_server.private_hub]\nurl = {PRIVATE_HUB_URL}\n"
    lone_out, lone_status = update_ansible_cfg(lone, updated_hub, overwrite=True)
    assert lone_status == "updated"
    assert "[galaxy]\nserver_list = private_hub\n" in lone_out
    assert "url = https://new-hub.corp.example.com/api/galaxy/\n" in lone_out


def test_add_galaxy_server_creates_new_file_and_never_writes_token(
    capsys: pytest.CaptureFixture[str],
    output: Output,
    tmp_path: Path,
) -> None:
    """Test creating ansible.cfg from scratch with all individual server flags.

    Args:
        capsys: Pytest stdout/stderr capture fixture.
        output: Output logger fixture.
        tmp_path: Temporary directory path.
    """
    Add(
        _make_config(
            output,
            tmp_path,
            galaxy_server_id="private_hub",
            galaxy_server_url=PRIVATE_HUB_URL,
            galaxy_server_auth_url=AUTOMATION_HUB_AUTH_URL,
            galaxy_server_token_required=True,
            galaxy_server_no_validate_certs=True,
        ),
    ).run()

    ansible_cfg = tmp_path / "ansible.cfg"
    assert ansible_cfg.is_file()
    content = ansible_cfg.read_text(encoding="utf-8")
    assert "server_list = private_hub\n" in content
    assert f"url = {PRIVATE_HUB_URL}\n" in content
    assert f"auth_url = {AUTOMATION_HUB_AUTH_URL}\n" in content
    assert "validate_certs = false\n" in content
    assert (
        "# Token: set ANSIBLE_GALAXY_SERVER_PRIVATE_HUB_TOKEN as a repository secret\n" in content
    )
    assert "token =" not in content
    assert "Note:" in capsys.readouterr().out


def test_add_galaxy_server_presets_and_partial_overlap(
    capsys: pytest.CaptureFixture[str],
    output: Output,
    tmp_path: Path,
) -> None:
    """Test automation-hub and automation-hub+galaxy presets including partial overlap.

    Args:
        capsys: Pytest stdout/stderr capture fixture.
        output: Output logger fixture.
        tmp_path: Temporary directory path.
    """
    assert sorted(GALAXY_SERVER_PRESETS) == ["automation-hub", "automation-hub+galaxy"]
    Add(_make_config(output, tmp_path, galaxy_server_preset="automation-hub")).run()
    content1 = (tmp_path / "ansible.cfg").read_text(encoding="utf-8")
    assert "server_list = automation_hub\n" in content1
    assert "[galaxy_server.galaxy]" not in content1
    capsys.readouterr()

    # Running automation-hub+galaxy warns on automation_hub and adds galaxy
    Add(_make_config(output, tmp_path, galaxy_server_preset="automation-hub+galaxy")).run()
    out = capsys.readouterr().out
    assert "Warning:" in out
    assert "automation_hub" in out
    assert "Note:" in out
    content2 = (tmp_path / "ansible.cfg").read_text(encoding="utf-8")
    assert "server_list = automation_hub, galaxy\n" in content2
    assert "[galaxy_server.galaxy]\n" in content2


@pytest.mark.parametrize(
    ("kwargs", "match"),
    (
        pytest.param({}, "Missing required argument '--id'", id="missing-id"),
        pytest.param(
            {"galaxy_server_id": "hub\n[defaults]"},
            "must not contain control or line-break",
            id="id-newline-injection",
        ),
        pytest.param(
            {"galaxy_server_id": "hub"},
            "Missing required argument '--url'",
            id="missing-url",
        ),
        pytest.param(
            {"galaxy_server_id": "hub", "galaxy_server_url": "   "},
            "Missing required argument '--url'",
            id="blank-url",
        ),
        pytest.param(
            {"galaxy_server_id": "hub", "galaxy_server_url": "https://a.example/\r\ntoken=x"},
            "must not contain control or line-break",
            id="url-crlf-injection",
        ),
        pytest.param(
            {"galaxy_server_id": "hub", "galaxy_server_url": "https://a.example/\u2028x"},
            "must not contain control or line-break",
            id="url-unicode-linebreak",
        ),
        pytest.param(
            {
                "galaxy_server_id": "hub",
                "galaxy_server_url": PRIVATE_HUB_URL,
                "galaxy_server_auth_url": "https://sso.example/\x0bx",
            },
            "must not contain control or line-break",
            id="auth-url-vtab-injection",
        ),
        pytest.param(
            {"galaxy_server_id": "bad id!", "galaxy_server_url": PRIVATE_HUB_URL},
            "Invalid galaxy server id",
            id="invalid-id-chars",
        ),
        pytest.param(
            {"galaxy_server_preset": "automation-hub", "galaxy_server_id": "hub"},
            "Cannot combine --preset",
            id="preset-with-id",
        ),
        pytest.param(
            {"galaxy_server_preset": "automation-hub", "galaxy_server_url": PRIVATE_HUB_URL},
            "Cannot combine --preset",
            id="preset-with-url",
        ),
        pytest.param(
            {
                "galaxy_server_preset": "automation-hub",
                "galaxy_server_auth_url": AUTOMATION_HUB_AUTH_URL,
            },
            "Cannot combine --preset",
            id="preset-with-auth-url",
        ),
        pytest.param(
            {"galaxy_server_preset": "automation-hub", "galaxy_server_token_required": True},
            "Cannot combine --preset",
            id="preset-with-token-required",
        ),
        pytest.param(
            {
                "galaxy_server_preset": "automation-hub",
                "galaxy_server_no_validate_certs": True,
            },
            "Cannot combine --preset",
            id="preset-with-no-validate-certs",
        ),
        pytest.param(
            {"galaxy_server_preset": "unknown-preset"},
            "Unknown galaxy server preset",
            id="unknown-preset",
        ),
    ),
)
def test_add_galaxy_server_validation_errors(
    output: Output,
    tmp_path: Path,
    kwargs: dict[str, object],
    match: str,
) -> None:
    """Test validation errors raise CreatorError.

    Args:
        output: Output logger fixture.
        tmp_path: Temporary directory path.
        kwargs: Config overrides.
        match: Expected error message regex.
    """
    with pytest.raises(CreatorError, match=match):
        Add(_make_config(output, tmp_path, **kwargs)).run()


def test_arg_parser_add_resource_galaxy_server(tmp_path: Path) -> None:
    """Test CLI argument parsing for add resource galaxy-server.

    Args:
        tmp_path: Temporary directory path.
    """
    project_dir = str(tmp_path / "project")
    parser = Parser().build_parser()
    args = parser.parse_args(
        [
            "add",
            "resource",
            "galaxy-server",
            "--id",
            "private_hub",
            "--url",
            PRIVATE_HUB_URL,
            "--auth-url",
            AUTOMATION_HUB_AUTH_URL,
            "--token-required",
            "--no-validate-certs",
            "--path",
            project_dir,
            "--overwrite",
        ],
    )
    assert args.subcommand == "add"
    assert args.type == "resource"
    assert args.resource_type == "galaxy-server"
    assert args.galaxy_server_id == "private_hub"
    assert args.galaxy_server_url == PRIVATE_HUB_URL
    assert args.galaxy_server_auth_url == AUTOMATION_HUB_AUTH_URL
    assert args.galaxy_server_token_required is True
    assert args.galaxy_server_no_validate_certs is True
    assert args.path == project_dir
    assert args.overwrite is True


def test_api_v1_add_resource_galaxy_server(tmp_path: Path) -> None:
    """Test V1 API schema and execution for add resource galaxy-server.

    Args:
        tmp_path: Temporary directory path.
    """
    api = V1()
    node = api.schema_for("add", "resource", "galaxy-server")
    assert node["name"] == "galaxy-server"
    assert "galaxy_server_id" in node["parameters"]["properties"]
    preset_prop = node["parameters"]["properties"]["galaxy_server_preset"]
    assert preset_prop["enum"] == ["automation-hub", "automation-hub+galaxy"]
    assert preset_prop.get("default") is None

    result = api.run(
        "add",
        "resource",
        "galaxy-server",
        path=str(tmp_path),
        galaxy_server_preset="automation-hub+galaxy",
    )
    assert result.status == "success"
    assert result.path == tmp_path
    content = (tmp_path / "ansible.cfg").read_text(encoding="utf-8")
    assert "server_list = automation_hub, galaxy" in content
    assert "[galaxy_server.automation_hub]" in content
    assert "[galaxy_server.galaxy]" in content


def test_update_ansible_cfg_inline_comment_on_server_list() -> None:
    """Test inline comments on server_list are preserved and not merged into IDs."""
    existing = (
        "[galaxy]\n"
        "server_list = automation_hub # primary hub\n"
        "\n"
        "[galaxy_server.automation_hub]\n"
        f"url = {AUTOMATION_HUB_URL}\n"
    )
    content, status = update_ansible_cfg(existing, COMMUNITY_GALAXY_SERVER)
    assert status == "added"
    assert "server_list = automation_hub, galaxy # primary hub" in content
    unspaced, status2 = update_ansible_cfg(
        "[galaxy]\nserver_list = a#notcomment\n",
        COMMUNITY_GALAXY_SERVER,
    )
    assert status2 == "added"
    assert "server_list = a#notcomment, galaxy\n" in unspaced


def test_update_ansible_cfg_multiline_server_list_with_comments() -> None:
    """Test multi-line server_list preserves blank lines, inline, and interleaved comments."""
    existing = (
        "[galaxy]\n"
        "server_list =\n"
        "    automation_hub, # primary hub\n"
        "\n"
        "    # private server\n"
        "    private_hub # corp hub\n"
        "# trailing comment after server_list\n"
        "\n"
        "[galaxy_server.automation_hub]\n"
        f"url = {AUTOMATION_HUB_URL}\n"
    )
    content, status = update_ansible_cfg(existing, COMMUNITY_GALAXY_SERVER)
    assert status == "added"
    expected_block = (
        "[galaxy]\n"
        "server_list =\n"
        "    automation_hub, # primary hub\n"
        "\n"
        "    # private server\n"
        "    private_hub, # corp hub\n"
        "    galaxy\n"
        "# trailing comment after server_list\n"
    )
    assert expected_block in content


def test_update_ansible_cfg_multiline_server_list_trailing_comma_and_following_key() -> None:
    """Test multi-line server_list handles trailing comma, plain lines, and following keys."""
    existing_with_comma = (
        "[galaxy]\n"
        "server_list =\n"
        "    automation_hub,\n"
        "\n"
        "[galaxy_server.automation_hub]\n"
        f"url = {AUTOMATION_HUB_URL}\n"
    )
    content, status = update_ansible_cfg(existing_with_comma, COMMUNITY_GALAXY_SERVER)
    assert status == "added"
    assert "server_list =\n    automation_hub,\n    galaxy\n" in content

    existing_followed_by_key = (
        "[galaxy]\n"
        "server_list =\n"
        "    automation_hub\n"
        "ignore_certs = true\n"
        "\n"
        "[galaxy_server.automation_hub]\n"
        f"url = {AUTOMATION_HUB_URL}\n"
    )
    content2, status2 = update_ansible_cfg(existing_followed_by_key, COMMUNITY_GALAXY_SERVER)
    assert status2 == "added"
    assert "server_list =\n    automation_hub,\n    galaxy\nignore_certs = true\n" in content2


def test_update_ansible_cfg_preserves_comments_above_next_section_on_overwrite() -> None:
    """Test --overwrite preserves blank-separated and adjacent comments above next section."""
    existing_blank = (
        "[galaxy]\n"
        "server_list = private_hub, galaxy\n"
        "\n"
        "[galaxy_server.private_hub]\n"
        f"url = {PRIVATE_HUB_URL}\n"
        "\n"
        "# Production community galaxy\n"
        "[galaxy_server.galaxy]\n"
        f"url = {COMMUNITY_GALAXY_URL}\n"
    )
    updated_hub = GalaxyServer(
        id="private_hub",
        url="https://new-hub.corp.example.com/api/galaxy/",
        token_required=True,
    )
    content1, status1 = update_ansible_cfg(existing_blank, updated_hub, overwrite=True)
    assert status1 == "updated"
    assert "# Production community galaxy\n[galaxy_server.galaxy]" in content1

    existing_adjacent = (
        "[galaxy]\n"
        "server_list = private_hub, galaxy\n"
        "\n"
        "[galaxy_server.private_hub]\n"
        f"url = {PRIVATE_HUB_URL}\n"
        "# Token: set ANSIBLE_GALAXY_SERVER_PRIVATE_HUB_TOKEN as a repository secret\n"
        "# Comment directly above galaxy\n"
        "[galaxy_server.galaxy]\n"
        f"url = {COMMUNITY_GALAXY_URL}\n"
    )
    content2, status2 = update_ansible_cfg(existing_adjacent, updated_hub, overwrite=True)
    assert status2 == "updated"
    assert content2.count("ANSIBLE_GALAXY_SERVER_PRIVATE_HUB_TOKEN") == 1
    assert "# Comment directly above galaxy\n[galaxy_server.galaxy]" in content2


def test_update_ansible_cfg_removes_duplicate_sections_on_overwrite() -> None:
    """Test --overwrite removes duplicate middle and trailing [galaxy_server.<id>] sections."""
    existing_mid = (
        "[galaxy]\n"
        "server_list = private_hub, galaxy\n"
        "\n"
        "[galaxy_server.private_hub]\n"
        "url = https://first.example.com/\n"
        "\n"
        "[galaxy_server.private_hub]\n"
        "url = https://second.example.com/\n"
        "\n"
        "[galaxy_server.galaxy]\n"
        f"url = {COMMUNITY_GALAXY_URL}\n"
    )
    updated = GalaxyServer(id="private_hub", url="https://canonical.example.com/")
    content1, status1 = update_ansible_cfg(existing_mid, updated, overwrite=True)
    assert status1 == "updated"
    assert content1.count("[galaxy_server.private_hub]") == 1
    assert "url = https://canonical.example.com/" in content1
    assert "[galaxy_server.galaxy]" in content1

    existing_tail = (
        "[galaxy]\n"
        "server_list = private_hub\n"
        "\n"
        "[galaxy_server.private_hub]\n"
        "url = https://first.example.com/\n"
        "\n"
        "[galaxy_server.private_hub]\n"
        "url = https://second.example.com/\n"
    )
    content2, status2 = update_ansible_cfg(existing_tail, updated, overwrite=True)
    assert status2 == "updated"
    assert content2.count("[galaxy_server.private_hub]") == 1


def test_add_galaxy_server_preserves_crlf_line_endings(
    output: Output,
    tmp_path: Path,
) -> None:
    """Test existing CRLF ansible.cfg preserves CRLF line endings on update.

    Args:
        output: Output logger fixture.
        tmp_path: Temporary directory path.
    """
    ansible_cfg = tmp_path / "ansible.cfg"
    with ansible_cfg.open("w", encoding="utf-8", newline="") as file_handle:
        file_handle.write("[defaults]\r\ninventory = inventory\r\n")

    Add(
        _make_config(
            output,
            tmp_path,
            galaxy_server_id="galaxy",
            galaxy_server_url=COMMUNITY_GALAXY_URL,
        ),
    ).run()

    raw = ansible_cfg.read_bytes()
    assert b"\r\n[galaxy]\r\nserver_list = galaxy\r\n" in raw


def test_add_galaxy_server_force_and_no_overwrite_precedence(
    capsys: pytest.CaptureFixture[str],
    output: Output,
    tmp_path: Path,
) -> None:
    """Test --force overwrites while --no-overwrite blocks overwriting.

    Args:
        capsys: Pytest stdout/stderr capture fixture.
        output: Output logger fixture.
        tmp_path: Temporary directory path.
    """
    Add(
        _make_config(
            output,
            tmp_path,
            galaxy_server_id="galaxy",
            galaxy_server_url=COMMUNITY_GALAXY_URL,
        ),
    ).run()
    capsys.readouterr()

    Add(
        _make_config(
            output,
            tmp_path,
            galaxy_server_id="galaxy",
            galaxy_server_url="https://blocked.example.com/",
            overwrite=True,
            no_overwrite=True,
        ),
    ).run()
    assert "Warning:" in capsys.readouterr().out
    assert COMMUNITY_GALAXY_URL in (tmp_path / "ansible.cfg").read_text(encoding="utf-8")

    Add(
        _make_config(
            output,
            tmp_path,
            galaxy_server_id="galaxy",
            galaxy_server_url="https://forced.example.com/",
            force=True,
        ),
    ).run()
    assert "url = https://forced.example.com/" in (tmp_path / "ansible.cfg").read_text(
        encoding="utf-8",
    )


def test_add_galaxy_server_preset_idempotent_all_skipped(
    capsys: pytest.CaptureFixture[str],
    output: Output,
    tmp_path: Path,
) -> None:
    """Test re-running a preset when all servers exist skips without rewriting.

    Args:
        capsys: Pytest stdout/stderr capture fixture.
        output: Output logger fixture.
        tmp_path: Temporary directory path.
    """
    Add(_make_config(output, tmp_path, galaxy_server_preset="automation-hub+galaxy")).run()
    before = (tmp_path / "ansible.cfg").read_text(encoding="utf-8")
    capsys.readouterr()

    Add(_make_config(output, tmp_path, galaxy_server_preset="automation-hub+galaxy")).run()
    out = capsys.readouterr().out
    assert "automation_hub" in out
    assert "galaxy" in out
    assert "Note:" not in out
    assert (tmp_path / "ansible.cfg").read_text(encoding="utf-8") == before


def test_add_galaxy_server_nonexistent_path_raises_creator_error(
    output: Output,
    tmp_path: Path,
) -> None:
    """Test passing a non-existent directory raises CreatorError.

    Args:
        output: Output logger fixture.
        tmp_path: Temporary directory path.
    """
    missing = tmp_path / "does_not_exist"
    with pytest.raises(CreatorError, match="does not exist"):
        Add(_make_config(output, missing, galaxy_server_preset="automation-hub")).run()


def test_update_ansible_cfg_case_insensitive_and_no_eof_newline() -> None:
    """Test SERVER_LIST is matched case-insensitively with or without trailing newline."""
    content, status = update_ansible_cfg("[galaxy]\nSERVER_LIST = hub_a\n", COMMUNITY_GALAXY_SERVER)
    assert status == "added"
    assert "SERVER_LIST = hub_a, galaxy\n" in content
    assert "server_list =" not in content

    no_eof, no_eof_status = update_ansible_cfg(
        "[galaxy]\nSERVER_LIST = hub_a",
        COMMUNITY_GALAXY_SERVER,
    )
    assert no_eof_status == "added"
    assert "SERVER_LIST = hub_a, galaxy\n" in no_eof


def test_update_ansible_cfg_ignores_indented_continuations_and_unicode_indent() -> None:
    """Test ASCII and Unicode indented continuations are not mistaken for options or sections."""
    existing = (
        "[galaxy]\n"
        "description = first line\n"
        "    server_list = fake_val\n"
        "    [galaxy_server.galaxy]\n"
        "    url = https://fake.example.com/\n"
        "\u00a0server_list = nbsp_fake\n"
    )
    content, status = update_ansible_cfg(existing, COMMUNITY_GALAXY_SERVER, overwrite=True)
    assert status == "added"
    assert "    server_list = fake_val\n" in content
    assert "\u00a0server_list = nbsp_fake\n" in content
    assert "    [galaxy_server.galaxy]\n" in content
    assert "\nserver_list = galaxy\n" in content
    assert "\n[galaxy_server.galaxy]\nurl = https://galaxy.ansible.com/\n" in content


def test_update_ansible_cfg_preserves_unicode_breaks_and_dominant_line_endings() -> None:
    """Test Unicode breaks are not split and CRLF/CR/LF dominance is respected."""
    existing = "[galaxy]\n# comment with\u2028LS inside\nserver_list = hub_a\n"
    content, status = update_ansible_cfg(existing, COMMUNITY_GALAXY_SERVER)
    assert status == "added"
    assert "# comment with\u2028LS inside\n" in content

    cr_content, cr_status = update_ansible_cfg(
        "[galaxy]\rserver_list = hub_a\r",
        COMMUNITY_GALAXY_SERVER,
    )
    assert cr_status == "added"
    assert "\r" in cr_content
    assert "\n" not in cr_content

    ws_crlf, ws_status = update_ansible_cfg("\r\n   \r\n", COMMUNITY_GALAXY_SERVER)
    assert ws_status == "added"
    assert "\r\n" in ws_crlf
    assert "\n" not in ws_crlf.replace("\r\n", "")

    mixed = "[defaults]\na = 1\nb = 2\n[galaxy]\nserver_list = hub_a\r\n"
    mixed_out, mixed_status = update_ansible_cfg(mixed, COMMUNITY_GALAXY_SERVER)
    assert mixed_status == "added"
    assert "\r\n" not in mixed_out


def test_update_ansible_cfg_configparser_section_headers_and_duplicates() -> None:
    """Test greedy SECTCRE headers, exact bracket names, indented first option, and duplicates."""
    # Trailing non-comment text without brackets still matches [galaxy]
    out1, status1 = update_ansible_cfg(
        "[galaxy] extra\nserver_list = hub_a\n",
        COMMUNITY_GALAXY_SERVER,
    )
    assert status1 == "added"
    assert out1.count("[galaxy]") == 1
    assert "server_list = hub_a, galaxy\n" in out1

    # Greedy SECTCRE: [galaxy] # [note] is section 'galaxy] # [note', not 'galaxy'
    out2, status2 = update_ansible_cfg(
        "[galaxy] # [note]\nserver_list = a\n",
        COMMUNITY_GALAXY_SERVER,
    )
    assert status2 == "added"
    assert "[galaxy] # [note]\nserver_list = a\n" in out2
    assert "\n[galaxy]\nserver_list = galaxy\n" in out2

    # Whitespace inside brackets is a distinct section name in configparser
    out3, status3 = update_ansible_cfg(
        "[ galaxy ]\nserver_list = hub_a\n",
        COMMUNITY_GALAXY_SERVER,
    )
    assert status3 == "added"
    assert "\n[galaxy]\nserver_list = galaxy\n" in out3

    # Indented first option in [galaxy] is recognized as server_list
    out4, status4 = update_ansible_cfg(
        "[galaxy]\n  server_list = hub_a\n",
        COMMUNITY_GALAXY_SERVER,
    )
    assert status4 == "added"
    assert "  server_list = hub_a, galaxy\n" in out4

    # Duplicate [galaxy] sections update the last effective server_list and trim spaces before comma
    dup_galaxy = "[galaxy]\nserver_list = hub_a\n\n[galaxy]\nserver_list =\n    hub_b   \n"
    out5, status5 = update_ansible_cfg(dup_galaxy, COMMUNITY_GALAXY_SERVER)
    assert status5 == "added"
    assert "[galaxy]\nserver_list = hub_a\n" in out5
    assert "server_list =\n    hub_b,\n    galaxy\n" in out5


def test_update_ansible_cfg_indented_sections_and_sibling_options() -> None:
    """Test configparser indent-level rules for indented headers and sibling options."""
    # Indented [galaxy] at top of file is recognized as [galaxy]
    out1, status1 = update_ansible_cfg("  [galaxy]\nserver_list = hub_a\n", COMMUNITY_GALAXY_SERVER)
    assert status1 == "added"
    assert out1.count("[galaxy]") == 1
    assert "server_list = hub_a, galaxy\n" in out1

    # Indented server_list followed by equally-indented sibling option does not swallow sibling
    out2, status2 = update_ansible_cfg(
        "[galaxy]\n  server_list = hub_a\n  roles_path = ./roles\n",
        COMMUNITY_GALAXY_SERVER,
    )
    assert status2 == "added"
    assert "  server_list = hub_a, galaxy\n  roles_path = ./roles\n" in out2

    # Indented server_list after equally-indented sibling option is matched without duplicating
    out3, status3 = update_ansible_cfg(
        "[galaxy]\n  roles_path = ./roles\n  server_list = hub_a\n",
        COMMUNITY_GALAXY_SERVER,
    )
    assert status3 == "added"
    assert "  roles_path = ./roles\n  server_list = hub_a, galaxy\n" in out3
    assert out3.count("server_list") == 1


def test_update_ansible_cfg_section_header_inline_semicolon_comment_with_brackets() -> None:
    """Test inline semicolon comments containing brackets do not break section matching."""
    existing = (
        "[galaxy] ; [cluster]\n"
        "server_list = galaxy\n\n"
        "[galaxy_server.galaxy] ; [production]\n"
        "url = https://old.example.com/\n"
    )
    out_skip, status_skip = update_ansible_cfg(
        existing,
        COMMUNITY_GALAXY_SERVER,
        overwrite=False,
    )
    assert status_skip == "skipped"
    assert out_skip == existing

    out_upd, status_upd = update_ansible_cfg(
        existing,
        COMMUNITY_GALAXY_SERVER,
        overwrite=True,
    )
    assert status_upd == "updated"
    assert out_upd.count("[galaxy_server.galaxy]") == 1
    assert "url = https://galaxy.ansible.com/\n" in out_upd
    assert out_upd.count("[galaxy]") == 1


def test_update_ansible_cfg_preserves_default_section_server_list() -> None:
    """Test [DEFAULT] server_list entries are preserved when creating or filling [galaxy]."""
    # No [galaxy] section yet, [DEFAULT] has server_list with inline comment
    cfg_no_galaxy = "[DEFAULT] ; [global]\nserver_list = private_hub ; corp\n"
    out1, status1 = update_ansible_cfg(cfg_no_galaxy, COMMUNITY_GALAXY_SERVER)
    assert status1 == "added"
    assert "\n[galaxy]\nserver_list = private_hub, galaxy\n" in out1

    # Existing [galaxy] without server_list inherits multi-line [DEFAULT] server_list
    cfg_empty_galaxy = (
        "[DEFAULT]\nserver_list =\n    hub_a\n    hub_b\n\n[galaxy]\nignore_certs = true\n"
    )
    out2, status2 = update_ansible_cfg(cfg_empty_galaxy, COMMUNITY_GALAXY_SERVER)
    assert status2 == "added"
    assert "[galaxy]\nignore_certs = true\nserver_list = hub_a, hub_b, galaxy\n" in out2

    # [DEFAULT] already contains the target server ID (no duplication)
    cfg_already_listed = "[DEFAULT]\nserver_list = private_hub, galaxy\n"
    out3, status3 = update_ansible_cfg(cfg_already_listed, COMMUNITY_GALAXY_SERVER)
    assert status3 == "added"
    assert "\n[galaxy]\nserver_list = private_hub, galaxy\n" in out3

    # [DEFAULT] without server_list does not add spurious entries
    cfg_default_other = "[DEFAULT]\nfoo = bar\n"
    out4, status4 = update_ansible_cfg(cfg_default_other, COMMUNITY_GALAXY_SERVER)
    assert status4 == "added"
    assert "\n[galaxy]\nserver_list = galaxy\n" in out4

    # Existing [galaxy] with its own server_list keeps its override over [DEFAULT]
    cfg_override = "[DEFAULT]\nserver_list = private_hub\n\n[galaxy]\nserver_list = explicit_hub\n"
    out5, status5 = update_ansible_cfg(cfg_override, COMMUNITY_GALAXY_SERVER)
    assert status5 == "added"
    assert "[galaxy]\nserver_list = explicit_hub, galaxy\n" in out5
