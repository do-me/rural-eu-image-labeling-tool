"""Taxonomy loading, schema validation, and dynamic annotation payload validation."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from app.config import DEFAULT_TAXONOMY_PATH
from app.taxonomy_validation import validate_payload_against_rules

DEFAULT_REQUIRED_SUBTYPE_PARENTS = frozenset(
    {"LC04", "LC05", "BF09", "BF14", "BF15", "BF18", "CM05", "CM08"}
)
DEFAULT_NON_OUTDOOR_GATES = frozenset(
    {
        "PG_INDOOR",
        "PG_PORTRAIT_SELFIE",
        "PG_NON_PHOTO_GRAPHIC",
        "PG_UNUSABLE_TECHNICAL",
    }
)
DEFAULT_CLOSEUP_CODES = frozenset(
    {
        "LC05",
        "LC06",
        "LC07",
        "LC14",
        "LC15",
        "BF03",
        "BF04",
        "BF05",
        "BF06",
        "BF07",
        "BF08",
        "BF09",
        "BF10",
        "BF11a",
        "BF11b",
        "BF12",
        "BF14",
        "BF15",
        "BF16",
        "BF17",
        "BF18",
        "BF19",
        "BF20",
        "BF21",
        "CM01",
        "CM02",
        "CM03",
        "CM04",
        "CM05",
        "CM06",
        "CM07",
        "CM08",
        "CM09",
        "CM10",
        "CM11",
        "OR01",
        "OR02",
        "OR03a",
        "OR03b",
    }
)


@lru_cache(maxsize=1)
def load_default_taxonomy() -> dict[str, Any]:
    return json.loads(DEFAULT_TAXONOMY_PATH.read_text(encoding="utf-8"))


def blind_taxonomy_for_rater(taxonomy: dict[str, Any]) -> dict[str, Any]:
    """Strip hidden research metadata, migration notes, and Compass links before serving to raters."""
    cleaned = {
        k: v for k, v in taxonomy.items() if k not in ("research_metadata", "migration")
    }
    blind_axes = []
    for ax in taxonomy.get("axes") or []:
        blind_labels = [
            {
                k: v
                for k, v in lbl.items()
                if k not in ("compass_components", "compass_functions")
            }
            for lbl in (ax.get("labels") or [])
        ]
        blind_axes.append({**ax, "labels": blind_labels})
    cleaned["axes"] = blind_axes
    return cleaned


def serialize_taxonomy_rules(rules: dict[str, Any]) -> dict[str, Any]:
    return {
        "non_outdoor_gates": sorted(rules["non_outdoor_gates"]),
        "restricted_gates": {
            k: sorted(v) for k, v in rules["restricted_gates"].items()
        },
        "requires_layer1_gates": sorted(rules["requires_layer1_gates"]),
        "viewpoint_optional_gates": sorted(rules["viewpoint_optional_gates"]),
        "required_subtype_parents": sorted(rules["required_subtypes"]),
        "exclusive_subtypes_parents": sorted(
            rules.get("exclusive_subtypes_parents") or set()
        ),
        "exclusive_groups": {
            k: sorted(v) for k, v in (rules.get("exclusive_groups") or {}).items()
        },
        "exclusive_fallback_codes": sorted(rules["exclusive_fallback_codes"]),
    }


def _validate_stage0_options(options: Any, field_name: str) -> None:
    if not isinstance(options, list) or not options:
        raise ValueError(f"Taxonomy missing {field_name}.")
    seen: set[str] = set()
    for opt in options:
        if not isinstance(opt, dict):
            raise ValueError(f"Each entry in {field_name} must be an object.")
        code = opt.get("code")
        if not isinstance(code, str) or not code.strip():
            raise ValueError(
                f"Each entry in {field_name} must define a non-empty string code."
            )
        if code in seen:
            raise ValueError(f"Duplicate code '{code}' in {field_name}.")
        seen.add(code)


def validate_taxonomy_structure(taxonomy: Any) -> dict[str, Any]:
    if not isinstance(taxonomy, dict):
        raise ValueError("Taxonomy must be a JSON object.")
    gate = taxonomy.get("stage_0_photo_gate")
    if not isinstance(gate, dict):
        raise ValueError("Taxonomy missing stage_0_photo_gate.")
    _validate_stage0_options(
        (gate.get("scene_usability") or {}).get("options"),
        "stage_0_photo_gate.scene_usability.options",
    )
    _validate_stage0_options(
        (gate.get("viewpoint") or {}).get("options"),
        "stage_0_photo_gate.viewpoint.options",
    )

    axes = taxonomy.get("axes")
    if not isinstance(axes, list) or not axes:
        raise ValueError("Taxonomy missing axes list.")
    seen_codes: set[str] = set()
    for axis in axes:
        if (
            not isinstance(axis, dict)
            or not isinstance(axis.get("label"), str)
            or not axis["label"].strip()
        ):
            raise ValueError("Each taxonomy axis must define a non-empty string label.")
        labels = axis.get("labels")
        if not isinstance(labels, list) or not labels:
            raise ValueError("Each taxonomy axis must contain a non-empty labels list.")
        for lbl in labels:
            if not isinstance(lbl, dict):
                raise ValueError("Each taxonomy label must be an object.")
            code = lbl.get("code")
            label = lbl.get("label")
            if (
                not isinstance(code, str)
                or not code.strip()
                or not isinstance(label, str)
                or not label.strip()
            ):
                raise ValueError(
                    "Each taxonomy label must define non-empty string code and label."
                )
            if code in seen_codes:
                raise ValueError(f"Duplicate taxonomy label code: {code}")
            seen_codes.add(code)
            subtypes = lbl.get("subtypes")
            if subtypes is not None and (
                not isinstance(subtypes, list)
                or not all(isinstance(s, str) and s.strip() for s in subtypes)
            ):
                raise ValueError(
                    f"Label {code} subtypes must be a list of non-empty strings."
                )
    return taxonomy


def feature_exclusions(taxonomy: dict[str, Any]) -> set[str]:
    metadata = taxonomy.get("research_metadata")
    if not isinstance(metadata, dict):
        return set()
    codes = metadata.get("excluded_from_feature_counts")
    return {str(code) for code in codes} if isinstance(codes, list) else set()


def extract_taxonomy_rules(taxonomy: dict[str, Any]) -> dict[str, Any]:
    usability_opts = taxonomy["stage_0_photo_gate"]["scene_usability"]["options"]
    vp_opts = taxonomy["stage_0_photo_gate"]["viewpoint"]["options"]

    valid_gates: set[str] = set()
    non_outdoor_gates: set[str] = set()
    restricted_gates: dict[str, set[str]] = {}
    requires_layer1_gates: set[str] = set()
    viewpoint_optional_gates: set[str] = set()

    for opt in usability_opts:
        code = str(opt["code"])
        valid_gates.add(code)
        proceed = opt.get("proceed_to_layer_1")
        if proceed is False or (proceed is None and code in DEFAULT_NON_OUTDOOR_GATES):
            non_outdoor_gates.add(code)
            viewpoint_optional_gates.add(code)
        elif (
            proceed in ("organisms_and_foreground_only", "restricted_foreground_only")
            or isinstance(opt.get("allowed_foreground_codes"), list)
            or code == "PG_OUTDOOR_CLOSEUP"
        ):
            allowed = opt.get("allowed_foreground_codes")
            restricted_gates[code] = (
                {str(c) for c in allowed}
                if isinstance(allowed, list)
                else set(DEFAULT_CLOSEUP_CODES)
            )
            if opt.get("viewpoint_optional") is True or code == "PG_OUTDOOR_CLOSEUP":
                viewpoint_optional_gates.add(code)
        elif proceed is True or code == "PG_OUTDOOR_SCENE":
            requires_layer1_gates.add(code)

    valid_vps = {str(opt["code"]) for opt in vp_opts}
    valid_codes: dict[str, set[str]] = {}
    code_labels: dict[str, str] = {}
    required_subtypes: set[str] = set()
    exclusive_subtypes_parents: set[str] = set()
    exclusive_groups: dict[str, set[str]] = {}
    has_explicit_req = any(
        "require_subtype" in lbl
        for axis in taxonomy.get("axes", [])
        for lbl in axis.get("labels", [])
    )
    for axis in taxonomy.get("axes", []):
        for lbl in axis.get("labels", []):
            code = str(lbl["code"])
            code_labels[code] = str(lbl.get("label") or code).strip()
            subs = {str(s) for s in (lbl.get("subtypes") or [])}
            valid_codes[code] = subs
            is_req = (
                lbl.get("require_subtype") is True
                if has_explicit_req
                else code in DEFAULT_REQUIRED_SUBTYPE_PARENTS
            )
            if is_req and subs:
                required_subtypes.add(code)
            if lbl.get("exclusive_subtypes") is True and subs:
                exclusive_subtypes_parents.add(code)
            ex_grp = lbl.get("exclusive_group")
            if isinstance(ex_grp, str) and ex_grp.strip():
                exclusive_groups.setdefault(ex_grp.strip(), set()).add(code)

    excluded_codes = feature_exclusions(taxonomy)

    return {
        "valid_gates": valid_gates,
        "non_outdoor_gates": non_outdoor_gates,
        "restricted_gates": restricted_gates,
        "requires_layer1_gates": requires_layer1_gates,
        "viewpoint_optional_gates": viewpoint_optional_gates,
        "valid_vps": valid_vps,
        "valid_codes": valid_codes,
        "code_labels": code_labels,
        "required_subtypes": required_subtypes,
        "exclusive_subtypes_parents": exclusive_subtypes_parents,
        "exclusive_groups": exclusive_groups,
        "exclusive_fallback_codes": excluded_codes or {"QA00"},
    }


def validate_annotation_payload(
    payload: dict[str, Any],
    taxonomy: dict[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    return validate_payload_against_rules(payload, extract_taxonomy_rules(taxonomy))
