"""Utilities for rendering and updating Galaxy server config in ansible.cfg."""

from __future__ import annotations

import re

from typing import TYPE_CHECKING, Literal

from ansible_creator.types import GalaxyServer


if TYPE_CHECKING:
    import argparse

    from collections.abc import Callable, Sequence


_SECTION_HEADER_RE = re.compile(r"^\[(.+)\]")
_INLINE_SEMICOLON_RE = re.compile(r"\s;")
_SERVER_LIST_RE = re.compile(r"^(\s*server_list\s*[=:])(.*)$", re.IGNORECASE)
_LINE_BREAK_RE = re.compile(r"\r\n|\n|\r")
_CONTROL_OR_LINEBREAK_RE = re.compile(r"[\x00-\x1f\x7f\x85\u2028\u2029]")

AUTOMATION_HUB_SERVER = GalaxyServer(
    id="automation_hub",
    url="https://console.redhat.com/api/automation-hub/content/published/",
    auth_url="https://sso.redhat.com/auth/realms/redhat-external/protocol/openid-connect/token",
    token_required=True,
)
COMMUNITY_GALAXY_SERVER = GalaxyServer(
    id="galaxy",
    url="https://galaxy.ansible.com/",
)

GALAXY_SERVER_PRESETS: dict[str, tuple[GalaxyServer, ...]] = {
    "automation-hub": (AUTOMATION_HUB_SERVER,),
    "automation-hub+galaxy": (AUTOMATION_HUB_SERVER, COMMUNITY_GALAXY_SERVER),
}


def has_control_or_linebreak(value: str) -> bool:
    """Return True if value contains ASCII control or Unicode line-break characters.

    Args:
        value: Input string to inspect.

    Returns:
        ``True`` if any control or line-break character is present.
    """
    return bool(_CONTROL_OR_LINEBREAK_RE.search(value))


def render_galaxy_server_section(server: GalaxyServer) -> list[str]:
    """Render a single ``[galaxy_server.<id>]`` INI section as lines.

    Tokens are never written to ``ansible.cfg``. When ``server.token_required``
    is ``True``, a comment is emitted describing the expected environment
    variable (``ANSIBLE_GALAXY_SERVER_<ID>_TOKEN``).

    Args:
        server: Galaxy server configuration entry.

    Returns:
        List of INI lines for the server section (without trailing blank line).
    """
    lines = [
        f"[galaxy_server.{server.id}]",
        f"url = {server.url}",
    ]
    if server.auth_url:
        lines.append(f"auth_url = {server.auth_url}")
    if not server.validate_certs:
        lines.append("validate_certs = false")
    if server.token_required:
        token_var = f"ANSIBLE_GALAXY_SERVER_{server.id.upper()}_TOKEN"
        lines.append(f"# Token: set {token_var} as a repository secret")
    return lines


def render_ansible_cfg(servers: Sequence[GalaxyServer]) -> str:
    """Render a complete ``ansible.cfg`` from Galaxy server entries.

    Args:
        servers: Ordered sequence of Galaxy server entries.

    Returns:
        The rendered ``ansible.cfg`` content ending with a trailing newline.
    """
    lines = [
        "[galaxy]",
        f"server_list = {', '.join(s.id for s in servers)}",
        "",
    ]
    for server in servers:
        lines.extend(render_galaxy_server_section(server))
        lines.append("")

    return "\n".join(lines)


def _split_ini_lines(content: str) -> list[str]:
    r"""Split INI text on ``\\r\\n``, ``\\n``, or ``\\r`` without splitting Unicode breaks.

    Args:
        content: Raw INI file text.

    Returns:
        List of lines without trailing line-ending characters.
    """
    parts = _LINE_BREAK_RE.split(content)
    if parts[-1] == "":
        parts.pop()
    return parts


def _detect_newline(content: str) -> str:
    r"""Detect the dominant line ending in existing INI text.

    Args:
        content: Raw INI file text.

    Returns:
        ``"\\r\\n"``, ``"\\r"``, or ``"\\n"``.
    """
    crlf = content.count("\r\n")
    without_crlf = content.replace("\r\n", "")
    lf = without_crlf.count("\n")
    cr = without_crlf.count("\r")
    if crlf > lf and crlf >= cr:
        return "\r\n"
    if cr > lf:
        return "\r"
    return "\n"


def _iter_section_bounds(lines: list[str]) -> list[tuple[str, int, int]]:
    """Return ``(section_name, start, end)`` bounds using ``configparser`` indent rules.

    Args:
        lines: Lines of the INI file.

    Returns:
        Ordered list of ``(section_name, start_idx, end_idx)`` tuples.
    """
    headers: list[tuple[str, int]] = []
    indent_level: int | None = None
    for idx, line in enumerate(lines):
        stripped = line.lstrip()
        if not stripped or stripped.startswith(("#", ";")):
            continue
        cur_indent = len(line) - len(stripped)
        if indent_level is not None and cur_indent > indent_level:
            continue
        header_line = _INLINE_SEMICOLON_RE.split(stripped, maxsplit=1)[0].rstrip()
        match = _SECTION_HEADER_RE.match(header_line)
        if match:
            headers.append((match.group(1), idx))
            indent_level = None
        else:
            indent_level = cur_indent
    return [
        (name, start, headers[i + 1][1] if i + 1 < len(headers) else len(lines))
        for i, (name, start) in enumerate(headers)
    ]


def _find_section_bounds(
    lines: list[str],
    target_section: str,
    *,
    start_from: int = 0,
) -> tuple[int, int] | None:
    """Locate the start and exclusive end line indices of an INI section.

    Args:
        lines: Lines of the INI file.
        target_section: Section name without surrounding brackets.
        start_from: Line index to begin searching from.

    Returns:
        ``(start, end)`` slice bounds if found, otherwise ``None``.
    """
    for name, start, end in _iter_section_bounds(lines):
        if start >= start_from and name == target_section:
            return start, end
    return None


def _split_inline_comment(value: str) -> tuple[str, str]:
    """Split an INI value from an optional trailing ``#`` or ``;`` comment.

    Args:
        value: Raw value portion after ``=`` or ``:``.

    Returns:
        Tuple of ``(value_without_comment, comment_suffix)``.
    """
    for idx, ch in enumerate(value):
        if ch in {"#", ";"} and (idx == 0 or value[idx - 1].isspace()):
            return value[:idx].rstrip(), value[idx:]
    return value, ""


def _trim_leading_comments_for_next_section(
    lines: list[str],
    sec_start: int,
    sec_end: int,
    server_id: str,
) -> int:
    """Exclude trailing comment lines that belong to the following section header.

    Preserves contiguous comment lines immediately above the next section header
    while still replacing any generated token reminder comment belonging to the
    section being overwritten.

    Args:
        lines: All lines of the INI file.
        sec_start: Start index of the current section.
        sec_end: Index of the next section header.
        server_id: Server identifier for the section being replaced.

    Returns:
        Adjusted exclusive end index for replacing the current section.
    """
    token_prefix = f"# Token: set ANSIBLE_GALAXY_SERVER_{server_id.upper()}_TOKEN"
    idx = sec_end
    while (
        idx > sec_start + 1
        and lines[idx - 1].lstrip().startswith(("#", ";"))
        and not lines[idx - 1].lstrip().startswith(token_prefix)
    ):
        idx -= 1
    return idx


def _collect_server_list_continuations(
    lines: list[str],
    start_idx: int,
    end: int,
    opt_indent: int,
) -> tuple[list[str], int | None]:
    """Collect indented continuation lines for a multi-line ``server_list``.

    Args:
        lines: All lines of the INI file.
        start_idx: First line index after the ``server_list`` line.
        end: Exclusive end index of the ``[galaxy]`` section.
        opt_indent: Leading whitespace length of the ``server_list`` option line.

    Returns:
        Tuple of ``(value_parts, last_value_line_idx)``.
    """
    value_parts: list[str] = []
    last_val_idx: int | None = None
    cont_end = start_idx
    while cont_end < end:
        line = lines[cont_end]
        stripped = line.lstrip()
        if not stripped or stripped.startswith(("#", ";")):
            lookahead = cont_end + 1
            while lookahead < end and (
                not lines[lookahead].strip() or lines[lookahead].lstrip().startswith(("#", ";"))
            ):
                lookahead += 1
            if (
                lookahead < end
                and len(lines[lookahead]) - len(lines[lookahead].lstrip()) > opt_indent
            ):
                cont_end = lookahead
                continue
            break
        if len(line) - len(stripped) > opt_indent:
            val_part, _ = _split_inline_comment(line)
            value_parts.append(val_part)
            last_val_idx = cont_end
            cont_end += 1
            continue
        break
    return value_parts, last_val_idx


def _append_to_server_list(
    lines: list[str],
    idx: int,
    end: int,
    match: re.Match[str],
    server_id: str,
) -> list[str]:
    """Append ``server_id`` to an existing ``server_list`` option in place.

    Args:
        lines: All lines of the INI file.
        idx: Line index of the ``server_list`` option.
        end: Exclusive end index of the ``[galaxy]`` section.
        match: Regex match for ``_SERVER_LIST_RE``.
        server_id: Server identifier to append if absent.

    Returns:
        Updated list of lines.
    """
    first_val, inline_comment = _split_inline_comment(match.group(2))
    opt_indent = len(lines[idx]) - len(lines[idx].lstrip())
    cont_parts, last_val_idx = _collect_server_list_continuations(
        lines,
        idx + 1,
        end,
        opt_indent,
    )
    existing_ids = [
        item.strip()
        for part in [first_val, *cont_parts]
        for item in part.split(",")
        if item.strip()
    ]
    if server_id in existing_ids:
        return lines
    if last_val_idx is not None:
        last_line = lines[last_val_idx]
        indent = last_line[: len(last_line) - len(last_line.lstrip())]
        val_part, comment_part = _split_inline_comment(last_line)
        val_trimmed = val_part.rstrip()
        if not val_trimmed.endswith(","):
            lines[last_val_idx] = (
                f"{val_trimmed}, {comment_part}" if comment_part else f"{val_trimmed},"
            )
        lines.insert(last_val_idx + 1, f"{indent}{server_id}")
        return lines
    existing_ids.append(server_id)
    prefix = match.group(1).rstrip()
    suffix = f" {inline_comment}" if inline_comment else ""
    lines[idx] = f"{prefix} {', '.join(existing_ids)}{suffix}"
    return lines


def _find_last_server_list(
    lines: list[str],
    galaxy_sections: list[tuple[int, int]],
) -> tuple[int, int, re.Match[str]] | None:
    """Find the last effective ``server_list`` option across ``[galaxy]`` sections.

    Matches column-0 options as well as an indented first option in a section
    (matching Python's ``configparser``), while ignoring indented continuation
    lines of preceding options.

    Args:
        lines: All lines of the INI file.
        galaxy_sections: Ordered ``(start, end)`` bounds of ``[galaxy]`` sections.

    Returns:
        ``(line_idx, section_end, regex_match)`` for the last effective
        ``server_list`` option, or ``None`` if absent.
    """
    last_match: tuple[int, int, re.Match[str]] | None = None
    for start, end in galaxy_sections:
        indent_level: int | None = None
        for idx in range(start + 1, end):
            line = lines[idx]
            stripped = line.lstrip()
            if not stripped or stripped.startswith(("#", ";")):
                continue
            cur_indent = len(line) - len(stripped)
            if indent_level is not None and cur_indent > indent_level:
                continue
            indent_level = cur_indent
            match = _SERVER_LIST_RE.match(line)
            if match:
                last_match = (idx, end, match)
    return last_match


def _get_default_server_ids(lines: list[str]) -> list[str]:
    """Return effective ``server_list`` IDs inherited from ``[DEFAULT]``.

    Args:
        lines: All lines of the INI file.

    Returns:
        Ordered list of server IDs from the effective ``[DEFAULT]``
        ``server_list``, or an empty list if none is defined.
    """
    default_sections: list[tuple[int, int]] = []
    search_from = 0
    while (bounds := _find_section_bounds(lines, "DEFAULT", start_from=search_from)) is not None:
        default_sections.append(bounds)
        search_from = bounds[1]
    if not default_sections:
        return []
    last_match = _find_last_server_list(lines, default_sections)
    if last_match is None:
        return []
    idx, end, match = last_match
    first_val, _ = _split_inline_comment(match.group(2))
    opt_indent = len(lines[idx]) - len(lines[idx].lstrip())
    cont_parts, _ = _collect_server_list_continuations(lines, idx + 1, end, opt_indent)
    return [
        item.strip()
        for part in [first_val, *cont_parts]
        for item in part.split(",")
        if item.strip()
    ]


def _ensure_server_in_galaxy_section(lines: list[str], server_id: str) -> list[str]:
    """Ensure ``[galaxy]`` exists and includes ``server_id`` in ``server_list``.

    Preserves all existing comments, multi-line formatting, and unrelated
    sections verbatim. When duplicate ``[galaxy]`` sections exist, updates the
    effective (last) ``server_list`` entry. When ``[galaxy]`` has no
    ``server_list``, preserves any entries inherited from ``[DEFAULT]``.

    Args:
        lines: Existing ``ansible.cfg`` lines.
        server_id: The server ID to ensure is listed.

    Returns:
        Updated list of lines.
    """
    galaxy_sections: list[tuple[int, int]] = []
    search_from = 0
    while (bounds := _find_section_bounds(lines, "galaxy", start_from=search_from)) is not None:
        galaxy_sections.append(bounds)
        search_from = bounds[1]

    if galaxy_sections:
        last_match = _find_last_server_list(lines, galaxy_sections)
        if last_match is not None:
            return _append_to_server_list(
                lines,
                last_match[0],
                last_match[1],
                last_match[2],
                server_id,
            )

    merged_ids = _get_default_server_ids(lines)
    if server_id not in merged_ids:
        merged_ids.append(server_id)
    server_list_line = f"server_list = {', '.join(merged_ids)}"

    if not galaxy_sections:
        while lines and not lines[-1].strip():
            lines.pop()
        lines.extend(["", "[galaxy]", server_list_line])
        return lines

    last_start, last_end = galaxy_sections[-1]
    insert_idx = last_end
    while insert_idx > last_start + 1 and not lines[insert_idx - 1].strip():
        insert_idx -= 1
    lines.insert(insert_idx, server_list_line)
    return lines


def update_ansible_cfg(
    existing_content: str,
    server: GalaxyServer,
    *,
    overwrite: bool = False,
) -> tuple[str, Literal["added", "updated", "skipped"]]:
    """Add or update a Galaxy server entry in ``ansible.cfg`` content.

    Preserves existing sections, comments, and CRLF/CR/LF line endings verbatim.

    Args:
        existing_content: Current text content of ``ansible.cfg``.
        server: Galaxy server entry to add or update.
        overwrite: When ``True``, replace an existing ``[galaxy_server.<id>]``
            section. When ``False``, skip without modifying the file.

    Returns:
        Tuple of ``(new_content, status)`` where ``status`` is ``"added"``,
        ``"updated"``, or ``"skipped"``.
    """
    newline = _detect_newline(existing_content)
    if not existing_content.strip():
        return render_ansible_cfg([server]).replace("\n", newline), "added"

    lines = _split_ini_lines(existing_content)
    section_name = f"galaxy_server.{server.id}"
    existing_bounds = _find_section_bounds(lines, section_name)

    if existing_bounds is not None:
        if not overwrite:
            return existing_content, "skipped"
        sec_start, sec_end = existing_bounds
        if sec_end < len(lines):
            sec_end = _trim_leading_comments_for_next_section(
                lines,
                sec_start,
                sec_end,
                server.id,
            )
        replacement = render_galaxy_server_section(server)
        if sec_end < len(lines):
            replacement = [*replacement, ""]
        lines[sec_start:sec_end] = replacement

        # Remove any additional duplicate [galaxy_server.<id>] sections
        dup_bounds = _find_section_bounds(
            lines,
            section_name,
            start_from=sec_start + len(replacement),
        )
        while dup_bounds is not None:
            dup_start, dup_end = dup_bounds
            if dup_end < len(lines):
                dup_end = _trim_leading_comments_for_next_section(
                    lines,
                    dup_start,
                    dup_end,
                    server.id,
                )
            del lines[dup_start:dup_end]
            dup_bounds = _find_section_bounds(lines, section_name, start_from=dup_start)

        lines = _ensure_server_in_galaxy_section(lines, server.id)
        while lines and not lines[-1].strip():
            lines.pop()
        return newline.join(lines) + newline, "updated"

    lines = _ensure_server_in_galaxy_section(lines, server.id)
    while lines and not lines[-1].strip():
        lines.pop()
    lines.append("")
    lines.extend(render_galaxy_server_section(server))
    return newline.join(lines) + newline, "added"


def register_galaxy_server_subparser(
    subparser: argparse._SubParsersAction[argparse.ArgumentParser],
    add_overwrite: Callable[[argparse.ArgumentParser], None],
    add_common: Callable[[argparse.ArgumentParser], None],
) -> None:
    """Register the ``add resource galaxy-server`` subparser and arguments.

    Args:
        subparser: Parent ``add resource`` subparsers action.
        add_overwrite: Callback registering ``--overwrite`` / ``--no-overwrite``.
        add_common: Callback registering common CLI arguments.
    """
    parser = subparser.add_parser(
        "galaxy-server",
        help="Create or update ansible.cfg with Galaxy/Hub server configuration.",
    )
    parser.add_argument(
        "--id",
        dest="galaxy_server_id",
        default="",
        help=(
            "Server identifier used in [galaxy_server.<id>] and ANSIBLE_GALAXY_SERVER_<ID>_TOKEN."
        ),
    )
    parser.add_argument(
        "--url",
        dest="galaxy_server_url",
        default="",
        help="Galaxy server content URL.",
    )
    parser.add_argument(
        "--auth-url",
        dest="galaxy_server_auth_url",
        default="",
        help="SSO/OAuth token endpoint (e.g. Red Hat SSO).",
    )
    parser.add_argument(
        "--token-required",
        dest="galaxy_server_token_required",
        action="store_true",
        default=False,
        help="Emit a comment noting the required ANSIBLE_GALAXY_SERVER_<ID>_TOKEN env var.",
    )
    parser.add_argument(
        "--no-validate-certs",
        dest="galaxy_server_no_validate_certs",
        action="store_true",
        default=False,
        help="Write validate_certs = false for this server.",
    )
    parser.add_argument(
        "--preset",
        dest="galaxy_server_preset",
        default=None,
        choices=sorted(GALAXY_SERVER_PRESETS),
        help="Use a predefined Galaxy server configuration preset.",
    )
    path_action = parser.add_argument(
        "--path",
        dest="path",
        default="./",
        help="Path to the project directory. The default is the current working directory.",
    )
    path_action.schema_metadata = {"format": "path"}  # type: ignore[attr-defined]
    add_overwrite(parser)
    add_common(parser)
