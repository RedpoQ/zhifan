"""Controlled Mermaid text DSL subset contract.

The contract is a pure, deterministic gate in front of the isolated Mermaid
renderer. It bounds source length, node/edge counts and nesting, accepts only
flowchart and sequence diagrams, rejects configuration directives, front
matter, links, external URLs, images, fonts and markup-like payloads, and
returns a canonical source plus the readable text alternative. It never writes
state, calls a model or opens a network connection.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

SCHEMA_REF = "mermaid_text_dsl_v1"

MAX_SOURCE_LENGTH = 4000
MAX_NODES = 40
MAX_EDGES = 80
MAX_DEPTH = 8
MAX_LABEL_LENGTH = 120
MAX_OUTPUT_LENGTH = 120000
MAX_LAYOUT_WORK = 200000

VALIDATION_ERROR_CODES = frozenset(
    {
        "invalid_source_type",
        "empty_source",
        "source_too_long",
        "control_character",
        "directive_not_allowed",
        "frontmatter_not_allowed",
        "external_url_not_allowed",
        "link_not_allowed",
        "markup_not_allowed",
        "external_resource_not_allowed",
        "dangerous_config_not_allowed",
        "unsupported_diagram_type",
        "unsupported_statement",
        "empty_diagram",
        "node_limit_exceeded",
        "edge_limit_exceeded",
        "depth_limit_exceeded",
        "label_too_long",
    }
)

FLOW_DIRECTIONS = ("TD", "TB", "LR", "RL", "BT")
FLOW_HEADER_RE = re.compile(r"^(?:flowchart|graph)\s+(TD|TB|LR|RL|BT)$")
FLOW_EDGE_RE = re.compile(
    r"<-->|-->|---|-\.->|==>|--o|--x|~~~"
)
FLOW_LABEL_RE = re.compile(
    r"\[([^\[\]]*)\]|\(([^()]*)\)|\{([^{}]*)\}|\|([^|]*)\|"
)
FLOW_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,79}$")
SEQUENCE_HEADER = "sequenceDiagram"
SEQUENCE_PARTICIPANT_RE = re.compile(
    r"^(?:participant|actor)\s+([A-Za-z_][A-Za-z0-9_]{0,79})(?:\s+as\s+(.+))?$"
)
SEQUENCE_MESSAGE_RE = re.compile(
    r"^([A-Za-z_][A-Za-z0-9_]{0,79})\s*(->>|-->>|->|-->|-x|--x)\s*"
    r"([A-Za-z_][A-Za-z0-9_]{0,79})\s*:\s*(.+)$"
)
SEQUENCE_NOTE_RE = re.compile(
    r"^Note\s+(?:over|left of|right of)\s+"
    r"([A-Za-z_][A-Za-z0-9_]{0,79})(?:\s*,\s*([A-Za-z_][A-Za-z0-9_]{0,79}))?"
    r"\s*:\s*(.+)$"
)
SEQUENCE_OPEN_RE = re.compile(r"^(loop|alt|opt|par|critical|break|rect)\b.*$")
SEQUENCE_BRANCH_RE = re.compile(r"^(else|and|option)\b.*$")
SEQUENCE_BRANCH_OWNER = {
    "else": "alt",
    "and": "par",
    "option": "critical",
}
FLOW_LABEL_UNQUOTED_FORBIDDEN_RE = re.compile(r'[|"(){}[\]]')
DIRECTIVE_RE = re.compile(r"%%\s*\{|\}%%")
FRONTMATTER_RE = re.compile(r"\A\s*---(?:\r?\n|$)")
URL_RE = re.compile(
    r"(?i)\b(?:https?|ftp|file|mailto|javascript|vbscript|data):(?://)?"
)
NETWORK_PATH_RE = re.compile(r"(?<![A-Za-z0-9:])//(?!>)")
CLICK_OR_LINK_RE = re.compile(r"(?i)\b(?:click|href|linkStyle|link)\b")
MARKUP_RE = re.compile(r"<\s*[A-Za-z/!]")
EVENT_HANDLER_RE = re.compile(r"(?i)\bon[a-z]+\s*=")
CSS_RESOURCE_RE = re.compile(
    r"(?i)(?:@import|@font-face|url\s*\(|expression\s*\()"
)
DANGEROUS_CONFIG_RE = re.compile(
    r"(?i)\b(?:securityLevel|htmlLabels|themeCSS|fontFamily|secure)\s*:"
)


class MermaidDiagramError(ValueError):
    """A source outside the controlled Mermaid text DSL contract."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def as_diagnostic(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


@dataclass(frozen=True, slots=True)
class MermaidDiagram:
    source: str
    diagram_type: str
    node_count: int
    edge_count: int
    text_alternative: str


def mermaid_text_alternative(source: object) -> str:
    """Readable fallback text for a rejected or failed diagram source."""

    if not isinstance(source, str):
        return ""
    trimmed = source.strip()
    if len(trimmed) > MAX_SOURCE_LENGTH:
        return trimmed[:MAX_SOURCE_LENGTH]
    return trimmed


def _fail(code: str, message: str) -> MermaidDiagramError:
    return MermaidDiagramError(code, message)


def _check_source_shape(source: object) -> str:
    if not isinstance(source, str):
        raise _fail("invalid_source_type", "Mermaid source must be a string")
    if not source.strip():
        raise _fail("empty_source", "Mermaid source must not be empty")
    if len(source) > MAX_SOURCE_LENGTH:
        raise _fail(
            "source_too_long",
            f"Mermaid source exceeds {MAX_SOURCE_LENGTH} characters",
        )
    for char in source:
        if ord(char) < 32 and char not in "\n\r\t":
            raise _fail(
                "control_character",
                "Mermaid source contains a control character",
            )
    return source


def _check_dangerous_source(source: str) -> None:
    if DIRECTIVE_RE.search(source):
        raise _fail(
            "directive_not_allowed",
            "Mermaid init/config directives are not allowed",
        )
    if FRONTMATTER_RE.search(source):
        raise _fail(
            "frontmatter_not_allowed",
            "Mermaid front matter configuration is not allowed",
        )
    checks = (
        (
            URL_RE,
            "external_url_not_allowed",
            "external URLs and schemes are not allowed",
        ),
        (
            NETWORK_PATH_RE,
            "external_url_not_allowed",
            "network paths are not allowed",
        ),
        (
            CLICK_OR_LINK_RE,
            "link_not_allowed",
            "click/link statements and links are not allowed",
        ),
        (
            MARKUP_RE,
            "markup_not_allowed",
            "HTML/XML-like markup is not allowed",
        ),
        (
            EVENT_HANDLER_RE,
            "markup_not_allowed",
            "event handler attributes are not allowed",
        ),
        (
            CSS_RESOURCE_RE,
            "external_resource_not_allowed",
            "CSS resources and fonts are not allowed",
        ),
        (
            DANGEROUS_CONFIG_RE,
            "dangerous_config_not_allowed",
            "configuration overrides are not allowed",
        ),
    )
    for pattern, code, message in checks:
        if pattern.search(source):
            raise _fail(code, message)


def _normalize_source(source: str) -> str:
    normalized = source.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in normalized.split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    text = "\n".join(lines) + "\n"
    if len(text) > MAX_SOURCE_LENGTH:
        raise _fail(
            "source_too_long",
            f"Mermaid source exceeds {MAX_SOURCE_LENGTH} characters",
        )
    return text


def _check_label(label: str) -> None:
    cleaned = label.strip().strip('"')
    if len(cleaned) > MAX_LABEL_LENGTH:
        raise _fail(
            "label_too_long",
            f"Mermaid label exceeds {MAX_LABEL_LENGTH} characters",
        )


def _check_flowchart_label(label: str) -> None:
    _check_label(label)
    if label == "":
        raise _fail("unsupported_statement", "flowchart label must not be empty")
    trimmed = label.strip()
    if len(trimmed) >= 2 and trimmed.startswith('"') and trimmed.endswith('"'):
        inner = trimmed[1:-1]
        if inner == "" or '"' in inner:
            raise _fail(
                "unsupported_statement",
                "quoted flowchart label is empty or contains a quote",
            )
        return
    if '"' in trimmed:
        raise _fail(
            "unsupported_statement",
            "flowchart label contains an unquoted quote",
        )
    if FLOW_LABEL_UNQUOTED_FORBIDDEN_RE.search(label) is not None:
        raise _fail(
            "unsupported_statement",
            "flowchart label contains unquoted special characters",
        )


def _flowchart_labels(statement: str) -> list[str]:
    labels: list[str] = []
    for match in FLOW_LABEL_RE.finditer(statement):
        labels.append(next(group for group in match.groups() if group is not None))
    return labels


def _strip_flowchart_labels(statement: str) -> str:
    text = statement
    previous = None
    while text != previous:
        previous = text
        text = re.sub(r"\[[^\[\]]*\]", "", text)
        text = re.sub(r"\([^()]*\)", "", text)
        text = re.sub(r"\{[^{}]*\}", "", text)
    return re.sub(r"\|[^|]*\|", "", text)


def _validate_flowchart_lines(lines: list[str]) -> tuple[int, int]:
    header = lines[0].strip()
    if FLOW_HEADER_RE.match(header) is None:
        raise _fail(
            "unsupported_statement",
            "flowchart header must be flowchart/graph with a valid direction",
        )
    nodes: set[str] = set()
    edges = 0
    for line in lines[1:]:
        for statement in line.split(";"):
            stripped = statement.strip()
            if not stripped or stripped.startswith("%%"):
                continue
            first_token = re.split(r"[\s\[\(\{<]", stripped, maxsplit=1)[0]
            if first_token in {
                "subgraph",
                "end",
                "classDef",
                "class",
                "style",
                "click",
                "linkStyle",
            }:
                raise _fail(
                    "unsupported_statement",
                    f"statement '{first_token}' is outside the controlled subset",
                )
            for label in _flowchart_labels(stripped):
                _check_flowchart_label(label)
            content = _strip_flowchart_labels(stripped)
            if not content.strip():
                raise _fail("unsupported_statement", "empty flowchart statement")
            edge_matches = FLOW_EDGE_RE.findall(content)
            edges += len(edge_matches)
            parts = FLOW_EDGE_RE.split(content)
            for part in parts:
                for endpoint in part.split("&"):
                    candidate = endpoint.strip()
                    if not candidate:
                        raise _fail(
                            "unsupported_statement",
                            "flowchart statement has an empty node reference",
                        )
                    if FLOW_ID_RE.match(candidate) is None:
                        raise _fail(
                            "unsupported_statement",
                            f"flowchart node reference '{candidate[:80]}' is invalid",
                        )
                    nodes.add(candidate)
    if not nodes:
        raise _fail("empty_diagram", "flowchart must declare at least one node")
    if len(nodes) > MAX_NODES:
        raise _fail(
            "node_limit_exceeded",
            f"diagram has {len(nodes)} nodes, over limit {MAX_NODES}",
        )
    if edges > MAX_EDGES:
        raise _fail(
            "edge_limit_exceeded",
            f"diagram has {edges} edges, over limit {MAX_EDGES}",
        )
    return len(nodes), edges


def _validate_sequence_lines(lines: list[str]) -> tuple[int, int]:
    if lines[0].strip() != SEQUENCE_HEADER:
        raise _fail("unsupported_statement", "sequence header must be sequenceDiagram")
    nodes: set[str] = set()
    edges = 0
    blocks: list[str] = []
    for line in lines[1:]:
        stripped = line.strip()
        if not stripped or stripped.startswith("%%"):
            continue
        participant = SEQUENCE_PARTICIPANT_RE.match(stripped)
        if participant is not None:
            nodes.add(participant.group(1))
            if participant.group(2) is not None:
                _check_label(participant.group(2))
            continue
        message = SEQUENCE_MESSAGE_RE.match(stripped)
        if message is not None:
            nodes.add(message.group(1))
            nodes.add(message.group(3))
            _check_label(message.group(4))
            edges += 1
            continue
        note = SEQUENCE_NOTE_RE.match(stripped)
        if note is not None:
            nodes.add(note.group(1))
            if note.group(2) is not None:
                nodes.add(note.group(2))
            _check_label(note.group(3))
            continue
        opening = SEQUENCE_OPEN_RE.match(stripped)
        if opening is not None:
            blocks.append(opening.group(1))
            if len(blocks) > MAX_DEPTH:
                raise _fail(
                    "depth_limit_exceeded",
                    f"diagram nesting exceeds limit {MAX_DEPTH}",
                )
            continue
        branch = SEQUENCE_BRANCH_RE.match(stripped)
        if branch is not None:
            if not blocks:
                raise _fail("unsupported_statement", "branch without opening block")
            keyword = branch.group(1)
            if blocks[-1] != SEQUENCE_BRANCH_OWNER[keyword]:
                raise _fail(
                    "unsupported_statement",
                    f"'{keyword}' does not match opening block '{blocks[-1]}'",
                )
            continue
        if stripped == "end":
            if not blocks:
                raise _fail("unsupported_statement", "end without opening block")
            blocks.pop()
            continue
        raise _fail(
            "unsupported_statement",
            f"sequence statement is outside the controlled subset: {stripped[:80]}",
        )
    if blocks:
        raise _fail("unsupported_statement", "unclosed sequence block")
    if not nodes:
        raise _fail(
            "empty_diagram",
            "sequence diagram must declare a participant or message",
        )
    if len(nodes) > MAX_NODES:
        raise _fail(
            "node_limit_exceeded",
            f"diagram has {len(nodes)} participants, over limit {MAX_NODES}",
        )
    if edges > MAX_EDGES:
        raise _fail(
            "edge_limit_exceeded",
            f"diagram has {edges} messages, over limit {MAX_EDGES}",
        )
    return len(nodes), edges


def validate_mermaid_diagram(source: object) -> MermaidDiagram:
    """Validate one source and return its canonical contract projection."""

    raw = _check_source_shape(source)
    _check_dangerous_source(raw)
    canonical = _normalize_source(raw)
    lines = [line.strip() for line in canonical.split("\n") if line.strip()]
    content_lines = [line for line in lines if not line.startswith("%%")]
    if not content_lines:
        raise _fail("empty_source", "Mermaid source must not be empty")
    header = content_lines[0]
    if header == SEQUENCE_HEADER:
        node_count, edge_count = _validate_sequence_lines(content_lines)
        diagram_type = "sequence"
    elif header.startswith(("flowchart", "graph")):
        node_count, edge_count = _validate_flowchart_lines(content_lines)
        diagram_type = "flowchart"
    else:
        raise _fail(
            "unsupported_diagram_type",
            "only flowchart and sequenceDiagram sources are supported",
        )
    return MermaidDiagram(
        source=canonical,
        diagram_type=diagram_type,
        node_count=node_count,
        edge_count=edge_count,
        text_alternative=canonical.strip(),
    )


__all__ = [
    "FLOW_DIRECTIONS",
    "MAX_DEPTH",
    "MAX_EDGES",
    "MAX_LABEL_LENGTH",
    "MAX_LAYOUT_WORK",
    "MAX_NODES",
    "MAX_OUTPUT_LENGTH",
    "MAX_SOURCE_LENGTH",
    "SCHEMA_REF",
    "VALIDATION_ERROR_CODES",
    "MermaidDiagram",
    "MermaidDiagramError",
    "mermaid_text_alternative",
    "validate_mermaid_diagram",
]
