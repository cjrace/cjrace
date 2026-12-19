"""Checks run on generated files before they are published."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from pathlib import Path

from pydantic import ValidationError

from mystats.processing.history import History
from mystats.publishing.cards import CARD_FILES

SVG_NS = "{http://www.w3.org/2000/svg}"
MAX_SVG_BYTES = 50_000
MAX_HISTORY_BYTES = 2_000_000
FORBIDDEN_ELEMENTS = {"script", "foreignObject", "iframe", "image", "use"}
EXTERNAL_REFERENCE = re.compile(r"@import|url\(\s*['\"]?(?!#)", re.IGNORECASE)
HISTORY_PATH = Path("data/github-history.json")


def validate_svg(path: Path) -> list[str]:
    errors = []
    raw = path.read_bytes()
    if len(raw) > MAX_SVG_BYTES:
        errors.append(f"{path.name}: larger than {MAX_SVG_BYTES} bytes")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as error:
        return [f"{path.name}: not valid XML ({error})"]
    if root.tag != f"{SVG_NS}svg":
        errors.append(f"{path.name}: root element is not <svg>")
    for required in ("title", "desc"):
        element = root.find(f"{SVG_NS}{required}")
        if element is None or not (element.text or "").strip():
            errors.append(f"{path.name}: missing or empty <{required}>")
    for element in root.iter():
        name = element.tag.removeprefix(SVG_NS)
        if name in FORBIDDEN_ELEMENTS:
            errors.append(f"{path.name}: contains <{name}>")
        for attribute, value in element.attrib.items():
            if attribute.endswith("href") and not value.startswith("#"):
                errors.append(f"{path.name}: external reference {value!r}")
            if attribute.startswith("on"):
                errors.append(f"{path.name}: event handler attribute {attribute!r}")
    if EXTERNAL_REFERENCE.search(raw.decode("utf-8", errors="replace")):
        errors.append(f"{path.name}: stylesheet loads an external resource")
    return errors


def validate_history(path: Path) -> list[str]:
    raw = path.read_bytes()
    if len(raw) > MAX_HISTORY_BYTES:
        return [f"{path.name}: larger than {MAX_HISTORY_BYTES} bytes"]
    try:
        History.model_validate(json.loads(raw))
    except (ValueError, ValidationError) as error:
        return [f"{path.name}: does not match the history schema ({error})"]
    return []


def validate_directory(directory: Path, denylist: Iterable[str] = ()) -> list[str]:
    errors = []
    files = []
    for name in CARD_FILES:
        path = directory / name
        if not path.exists():
            errors.append(f"{name}: missing")
            continue
        files.append(path)
        errors.extend(validate_svg(path))
    history = directory / HISTORY_PATH
    if history.exists():
        files.append(history)
        errors.extend(validate_history(history))

    banned = [term.lower() for term in denylist if term.strip()]
    for path in files:
        text = path.read_text(encoding="utf-8").lower()
        for term in banned:
            if term in text:
                errors.append(f"{path.name}: contains a denylisted term")
    return errors
