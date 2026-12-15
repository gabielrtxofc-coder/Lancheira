"""Universal metadata standard for Personal Setup components.

Every component (agent, skill, tool, workflow, rule) is a Markdown file with a
fenced YAML metadata block::

    ```personal-setup:metadata
    spec_version: "1.0.0"
    id: agent.marketing.copywriter
    ...
    ```

The block is intentionally self-contained (no YAML anchors, no external refs)
so that it can be parsed by a minimal agent implementation and by the
zero-dependency runtime in this repository.

This module implements:
- extraction of the metadata block from a Markdown file;
- a strict JSON-Schema validator (draft 2020-12 subset, no third-party deps);
- semantic (cross-field) validation;
- canonical serialisation used for hashing and the registry index.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import MetadataValidationError
from .util import dumps_canonical, sha256_bytes

METADATA_FENCE = "personal-setup:metadata"
COMPONENT_TYPES = ("agent", "skill", "tool", "workflow", "rule")
SCHEMA_PATH = Path(__file__).resolve().parents[2] / "REGISTRY" / "schema" / "component.v1.schema.json"

# Regex building blocks written with escape sequences evaluated at import time.
# Keeping them as character classes avoids embedding literal backslashes in the
# source, which keeps the patterns readable and portable.
CR = chr(13)
NL = chr(10)
END = "$"
SPACE_CHARS = chr(32) + chr(9)
DOT = chr(46)

_FENCE_RE = re.compile(
    "^```" + re.escape(METADATA_FENCE) + "[ " + SPACE_CHARS + "]*" + CR + "?" + NL
    + "(.*?)^```[ " + SPACE_CHARS + "]*" + CR + "?" + END,
    re.DOTALL | re.MULTILINE,
)

DEFAULT_METADATA: dict[str, Any] = {
    "spec_version": "1.0.0",
    "version": "0.1.0",
    "status": "stable",
    "tags": [],
    "keywords": [],
    "skills": [],
    "agents": [],
    "workflows": [],
    "tools": [],
    "rules": [],
    "dependencies": [],
    "compatibility": {},
    "permissions": {"grants": [], "requires": []},
    "activation": {"mode": "agent", "load_policy": "on-demand"},
    "entrypoints": {},
}


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def extract_metadata_block(text: str) -> str | None:
    m = _FENCE_RE.search(text)
    return m.group(1) if m else None


def strip_metadata_block(text: str) -> str:
    return _FENCE_RE.sub("", text).strip()


def parse_simple_yaml(text: str) -> Any:
    """Parse the YAML subset accepted in metadata blocks.

    Supported: nested mappings, sequences of mappings, sequences of scalars,
    flow sequences ``[a, b]``, quoted/unquoted scalars, booleans, null, ints,
    floats, and ``|`` / ``>`` block scalars.  Comments (``#``) are stripped
    when they start a token.  Anything outside this subset raises ValueError.
    """
    raw_lines = text.replace("\t", "  ").split("\n")
    lines: list[tuple[int, str]] = []
    for raw in raw_lines:
        if not raw.strip():
            continue
        if raw.lstrip().startswith("#"):
            continue
        stripped = _strip_inline_comment(raw)
        if not stripped.strip():
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        lines.append((indent, stripped.strip()))
    if not lines:
        return {}

    def parse_block(index: int, indent: int) -> tuple[Any, int]:
        # Decide sequence vs mapping by looking at the first line at this indent.
        if lines[index][1].startswith("- "):
            return parse_seq(index, indent)
        return parse_map(index, indent)

    def parse_seq(index: int, indent: int) -> tuple[list[Any], int]:
        seq: list[Any] = []
        while index < len(lines):
            cur_indent, content = lines[index]
            if cur_indent < indent:
                break
            if cur_indent > indent:
                raise ValueError(f"Unexpected indentation in sequence: {content!r}")
            if not content.startswith("- "):
                break
            item = content[2:].strip()
            if item == "":
                # nested block starts on next line
                if index + 1 < len(lines) and lines[index + 1][0] > indent:
                    child, index = parse_block(index + 1, lines[index + 1][0])
                    seq.append(child)
                else:
                    seq.append(None)
                    index += 1
                continue
            if _looks_like_mapping_item(item):
                key, rest = _split_key(item)
                obj: dict[str, Any] = {}
                if rest == "":
                    if index + 1 < len(lines) and lines[index + 1][0] > indent:
                        child_indent = lines[index + 1][0]
                        child, index = parse_block(index + 1, child_indent)
                        obj[key] = child
                    else:
                        obj[key] = None
                        index += 1
                else:
                    obj[key] = _parse_scalar(rest)
                    index += 1
                # continuation keys of the same mapping item
                if index < len(lines) and lines[index][0] > indent:
                    cont_indent = lines[index][0]
                    extra, index = parse_map(index, cont_indent)
                    for k, v in extra.items():
                        obj[k] = v
                seq.append(obj)
                continue
            seq.append(_parse_scalar(item))
            index += 1
        return seq, index

    def parse_map(index: int, indent: int) -> tuple[dict[str, Any], int]:
        obj: dict[str, Any] = {}
        while index < len(lines):
            cur_indent, content = lines[index]
            if cur_indent < indent:
                break
            if cur_indent > indent:
                raise ValueError(f"Unexpected indentation in mapping: {content!r}")
            if content.startswith("- "):
                break
            key, rest = _split_key(content)
            if rest in ("|", ">"):
                style = rest
                index += 1
                block: list[str] = []
                while index < len(lines) and lines[index][0] >= indent:
                    block.append(lines[index][1])
                    index += 1
                obj[key] = ("\n" if style == "|" else " ").join(block)
                continue
            if rest == "":
                if index + 1 < len(lines) and lines[index + 1][0] > indent:
                    child, index = parse_block(index + 1, lines[index + 1][0])
                    obj[key] = child
                else:
                    obj[key] = None
                    index += 1
                continue
            obj[key] = _parse_scalar(rest)
            index += 1
        return obj, index

    value, final = parse_block(0, lines[0][0])
    if final != len(lines):
        raise ValueError(f"Could not parse metadata at line: {lines[final][1]!r}")
    return value


def _strip_inline_comment(line: str) -> str:
    out = []
    in_single = in_double = False
    for i, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if i == 0 or line[i - 1] in " \t":
                break
        out.append(ch)
    return "".join(out)


def _looks_like_mapping_item(item: str) -> bool:
    return bool(re.match("^[A-Za-z_][A-Za-z0-9_.-]*[" + SPACE_CHARS + "]*:", item))


def _split_key(content: str) -> tuple[str, str]:
    m = re.match("^([A-Za-z_][A-Za-z0-9_.-]*)[" + SPACE_CHARS + "]*:(?:[" + SPACE_CHARS + "]+(.*))?$", content)
    if not m:
        raise ValueError(f"Expected 'key: value', got {content!r}")
    key = m.group(1)
    rest = (m.group(2) or "").strip()
    return key, rest


def _parse_scalar(token: str) -> Any:
    token = token.strip()
    if token == "":
        return None
    if token.startswith("[") and token.endswith("]"):
        inner = token[1:-1].strip()
        if inner == "":
            return []
        return [_parse_scalar(part) for part in _split_flow(inner)]
    if token.startswith("{") and token.endswith("}"):
        inner = token[1:-1].strip()
        if inner == "":
            return {}
        obj = {}
        for part in _split_flow(inner):
            k, v = _split_key(part.strip())
            obj[k] = _parse_scalar(v)
        return obj
    if (token.startswith('"') and token.endswith('"')) or (
        token.startswith("'") and token.endswith("'")
    ):
        quote = token[0]
        inner = token[1:-1]
        if quote == '"':
            try:
                return json.loads(token)
            except json.JSONDecodeError:
                return inner.replace(chr(92) + chr(34), chr(34))
    lowered = token.lower()
    if lowered in ("true", "yes"):
        return True
    if lowered in ("false", "no"):
        return False
    if lowered in ("null", "~"):
        return None
    if re.fullmatch(r"-?[0-9]+", token):
        return int(token)
    if re.fullmatch("-?[0-9]+[" + DOT + "][0-9]+", token):
        return float(token)
    return token


def _split_flow(inner: str) -> list[str]:
    parts, buf, depth, in_single, in_double = [], [], 0, False, False
    for ch in inner:
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif not in_single and not in_double:
            if ch in "[{":
                depth += 1
            elif ch in "]}":
                depth -= 1
            elif ch == "," and depth == 0:
                parts.append("".join(buf))
                buf = []
                continue
        buf.append(ch)
    if "".join(buf).strip():
        parts.append("".join(buf))
    return [p.strip() for p in parts]


# ---------------------------------------------------------------------------
# Strict JSON-schema validator (subset)
# ---------------------------------------------------------------------------


class SchemaValidator:
    """Validates JSON instances against the subset of JSON Schema used here.

    Supported keywords: type, required, properties, additionalProperties,
    items, enum, pattern, minLength, maxLength, minItems, maxItems,
    uniqueItems, oneOf, anyOf, allOf, $ref (#/$defs/...), default.
    """

    def __init__(self, schema: dict[str, Any]):
        self.schema = schema

    def validate(self, instance: Any, path: str = "$") -> list[str]:
        return self._validate(instance, self.schema, path)

    def _resolve(self, ref: str) -> dict[str, Any]:
        if not ref.startswith("#/"):
            raise ValueError(f"Unsupported $ref: {ref}")
        node: Any = self.schema
        for part in ref[2:].split("/"):
            node = node[part]
        return node

    def _validate(self, inst: Any, sch: dict[str, Any], path: str) -> list[str]:
        if "$ref" in sch:
            sch = self._resolve(sch["$ref"])
        errors: list[str] = []
        for sub in sch.get("allOf", []):
            errors.extend(self._validate(inst, sub, path))
        if "anyOf" in sch:
            if not any(not self._validate(inst, sub, path) for sub in sch["anyOf"]):
                errors.append(f"{path}: does not match any allowed schema")
        if "oneOf" in sch:
            matches = sum(1 for sub in sch["oneOf"] if not self._validate(inst, sub, path))
            if matches != 1:
                errors.append(f"{path}: must match exactly one schema (matched {matches})")

        expected = sch.get("type")
        if expected is not None:
            types = expected if isinstance(expected, list) else [expected]
            if not any(_is_type(inst, t) for t in types):
                errors.append(f"{path}: expected type {'/'.join(types)}, got {type(inst).__name__}")
                return errors
        if "enum" in sch and inst not in sch["enum"]:
            errors.append(f"{path}: value {inst!r} not in {sch['enum']!r}")
        if isinstance(inst, str):
            if "pattern" in sch and not re.search(sch["pattern"], inst):
                errors.append(f"{path}: {inst!r} does not match pattern {sch['pattern']!r}")
            if "minLength" in sch and len(inst) < sch["minLength"]:
                errors.append(f"{path}: string shorter than {sch['minLength']}")
            if "maxLength" in sch and len(inst) > sch["maxLength"]:
                errors.append(f"{path}: string longer than {sch['maxLength']}")
        if isinstance(inst, list):
            if "minItems" in sch and len(inst) < sch["minItems"]:
                errors.append(f"{path}: fewer than {sch['minItems']} items")
            if "maxItems" in sch and len(inst) > sch["maxItems"]:
                errors.append(f"{path}: more than {sch['maxItems']} items")
            if sch.get("uniqueItems"):
                seen, dups = set(), []
                for item in inst:
                    marker = dumps_canonical(item) if isinstance(item, (dict, list)) else item
                    if marker in seen:
                        dups.append(item)
                    seen.add(marker)
                if dups:
                    errors.append(f"{path}: duplicate items {dups!r}")
            if "items" in sch:
                for i, item in enumerate(inst):
                    errors.extend(self._validate(item, sch["items"], f"{path}[{i}]"))
        if isinstance(inst, dict):
            for req in sch.get("required", []):
                if req not in inst:
                    errors.append(f"{path}: missing required property {req!r}")
            props = sch.get("properties", {})
            for key, val in inst.items():
                if key in props:
                    errors.extend(self._validate(val, props[key], f"{path}.{key}"))
                elif sch.get("additionalProperties") is False:
                    errors.append(f"{path}: unknown property {key!r}")
                elif isinstance(sch.get("additionalProperties"), dict):
                    errors.extend(
                        self._validate(val, sch["additionalProperties"], f"{path}.{key}")
                    )
        return errors


def _is_type(value: Any, t: str) -> bool:
    if t == "object":
        return isinstance(value, dict)
    if t == "array":
        return isinstance(value, list)
    if t == "string":
        return isinstance(value, str)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "boolean":
        return isinstance(value, bool)
    if t == "null":
        return value is None
    return False


_SCHEMA_CACHE: dict[str, Any] | None = None


def load_schema(path: Path | None = None) -> dict[str, Any]:
    global _SCHEMA_CACHE
    if path is None:
        if _SCHEMA_CACHE is None:
            _SCHEMA_CACHE = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        return _SCHEMA_CACHE
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Component metadata
# ---------------------------------------------------------------------------


@dataclass
class ComponentMetadata:
    data: dict[str, Any]
    source_path: str
    warnings: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return self.data["id"]

    @property
    def type(self) -> str:
        return self.data["type"]

    @property
    def category(self) -> str:
        return self.data["category"]

    @property
    def status(self) -> str:
        return self.data.get("status", "stable")

    def to_dict(self) -> dict[str, Any]:
        return dict(self.data)


def read_metadata_block(file_path: Path) -> str | None:
    return extract_metadata_block(file_path.read_text(encoding="utf-8"))


def validate_metadata(
    raw: dict[str, Any],
    *,
    schema: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Structural + semantic validation.  Returns (normalised, warnings).

    Raises MetadataValidationError on structural/semantic errors.
    """
    if not isinstance(raw, dict):
        raise MetadataValidationError("Metadata block must be a YAML mapping.")
    normalised = _apply_defaults(raw)
    structural = SchemaValidator(schema or load_schema()).validate(normalised)
    semantic = _semantic_errors(normalised)
    errors = structural + semantic
    if errors:
        cid = normalised.get("id") if isinstance(normalised.get("id"), str) else None
        raise MetadataValidationError(
            f"Metadata validation failed with {len(errors)} error(s).",
            component_id=cid,
            errors=errors,
        )
    return normalised, _semantic_warnings(normalised)


def _apply_defaults(raw: dict[str, Any]) -> dict[str, Any]:
    data = dict(raw)
    for key, value in DEFAULT_METADATA.items():
        if key not in data:
            data[key] = json.loads(json.dumps(value))
    perms = data.get("permissions")
    if isinstance(perms, dict):
        perms = dict(perms)
        perms.setdefault("grants", [])
        perms.setdefault("requires", [])
        data["permissions"] = perms
    deps = data.get("dependencies")
    if isinstance(deps, list):
        data["dependencies"] = [
            {**d, "kind": d.get("kind", "required")} if isinstance(d, dict) else d for d in deps
        ]
    return data


def _semantic_errors(data: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    cid = data.get("id", "")
    ctype = data.get("type")
    if isinstance(cid, str) and isinstance(ctype, str):
        if not cid.startswith(f"{ctype}."):
            errors.append(f"$.id: id prefix must match type {ctype!r}, got {cid!r}")
    for dep in data.get("dependencies", []):
        if not isinstance(dep, dict):
            continue
        if dep.get("kind") == "conditional" and not dep.get("when"):
            errors.append(f"$.dependencies: conditional dependency {dep.get('id')!r} requires 'when'")
        if dep.get("kind") != "conditional" and dep.get("when"):
            errors.append(f"$.dependencies: 'when' only allowed for conditional dependencies ({dep.get('id')!r})")
        if isinstance(cid, str) and dep.get("id") == cid:
            errors.append(f"$.dependencies: component cannot depend on itself ({cid!r})")
    for field_name in ("skills", "agents", "workflows", "tools", "rules"):
        for ref in data.get(field_name, []) or []:
            if not isinstance(ref, str):
                continue
            if field_name.rstrip("s") not in ("skill", "agent", "workflow", "tool", "rule"):
                continue
        # relationships must not point to the component itself
    for field_name in ("skills", "agents", "workflows", "tools", "rules"):
        singular = field_name.rstrip("s")
        if field_name == "skills":
            singular = "skill"
        for ref in data.get(field_name, []) or []:
            if isinstance(ref, str) and isinstance(cid, str) and ref == cid:
                errors.append(f"$.{field_name}: component lists itself")
            if isinstance(ref, str) and not ref.startswith(singular + "."):
                errors.append(f"$.{field_name}: {ref!r} must start with {singular + '.'!r}")
    grants = (data.get("permissions") or {}).get("grants", [])
    requires = (data.get("permissions") or {}).get("requires", [])
    conflicting = set(grants) & set(requires)
    if conflicting:
        errors.append(f"$.permissions: grant(s) {sorted(conflicting)!r} are also required")
    activation = data.get("activation") or {}
    if activation.get("mode") == "dependency" and not data.get("dependencies"):
        # a component that can only be pulled as a dependency is fine, but warn-worthy
        pass
    entrypoints = data.get("entrypoints") or {}
    names = [e.get("name") for e in entrypoints.get("tools", [])]
    if len(names) != len(set(names)):
        errors.append("$.entrypoints.tools: duplicate entrypoint names")
    return errors


def _semantic_warnings(data: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    if data.get("type") == "tool" and not (data.get("entrypoints") or {}).get("tools"):
        warnings.append(
            f"{data.get('id')}: tool declares no entrypoint; it will be advisory-only "
            "(no callable interface enforced by the runtime)."
        )
    if data.get("type") == "tool" and "tools:execute" not in data["permissions"]["grants"]:
        warnings.append(f"{data.get('id')}: tool does not grant 'tools:execute'.")
    for dep in data.get("dependencies", []):
        if dep.get("kind") == "optional" and not dep.get("reason"):
            warnings.append(f"{data.get('id')}: optional dependency {dep['id']} has no 'reason'.")
    return warnings


def metadata_hash(metadata: dict[str, Any]) -> str:
    """Hash of the canonical metadata (excluding the derived 'path')."""
    clean = {k: v for k, v in metadata.items() if k != "path"}
    return sha256_bytes(dumps_canonical(clean).encode("utf-8"))


def load_component_file(file_path: Path) -> ComponentMetadata:
    """Parse + validate a single component file.  Raises on failure."""
    text = file_path.read_text(encoding="utf-8")
    block = extract_metadata_block(text)
    if block is None:
        raise MetadataValidationError(
            f"No '```{METADATA_FENCE}' block found in {file_path.name}.",
        )
    try:
        raw = parse_simple_yaml(block)
    except ValueError as exc:
        raise MetadataValidationError(f"YAML parse error: {exc}") from exc
    normalised, warnings = validate_metadata(raw)
    return ComponentMetadata(normalised, file_path.as_posix(), warnings)


def requires_min(version: str, minimum: str) -> bool:
    def parts(v: str) -> tuple[int, ...]:
        return tuple(int(p) for p in re.findall("[0-9]+", v)[:3])

    return parts(version) >= parts(minimum)
