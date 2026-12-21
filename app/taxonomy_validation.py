"""Strict annotation payload validation against extracted taxonomy rules."""

from __future__ import annotations

from typing import Any

UNCLEAR_SUBTYPES = frozenset({"type_unclear", "role_unclear"})
BOOLEAN_PAYLOAD_FLAGS = (
    "dominant_tie",
    "flagged_uncertain",
    "unmapped_feature",
    "historic_or_archival_photo",
)


def _fmt_code(code: str, rules: dict[str, Any]) -> str:
    label = (rules.get("code_labels") or {}).get(code)
    return f"{label} ({code})" if label else code


def _clean_layer1_labels(
    raw_labels: dict[str, Any],
    usability: str,
    rules: dict[str, Any],
    *,
    is_draft: bool = False,
) -> tuple[dict[str, dict[str, Any]], str | None]:
    allowed_subset = rules["restricted_gates"].get(usability)
    exclusive_fallbacks = rules.get("exclusive_fallback_codes") or set()
    cleaned: dict[str, dict[str, Any]] = {}
    for raw_code, val in raw_labels.items():
        code = str(raw_code).strip()
        if code not in rules["valid_codes"]:
            return {}, f"Unknown taxonomy code: {code}"
        name = _fmt_code(code, rules)
        if allowed_subset is not None and code not in allowed_subset:
            return {}, f"{name} is locked for this Stage 0 scene gate."
        if not isinstance(val, dict):
            return {}, f"Invalid label entry for {name}."
        raw_cert = val.get("certainty", "clear")
        if not isinstance(raw_cert, str):
            return {}, f"Invalid certainty value for {name}."
        cert = raw_cert.strip()
        if cert not in ("clear", "probable"):
            return {}, f"Invalid certainty '{cert}' for {name}."
        raw_subs = val.get("subtypes")
        if raw_subs is None:
            raw_subs = []
        if not isinstance(raw_subs, list) or any(
            not isinstance(s, str) or not s.strip() for s in raw_subs
        ):
            return {}, f"Invalid subtypes list for {name}."
        allowed_subs = rules["valid_codes"][code]
        normalized_subs = {s.strip() for s in raw_subs}
        unknown_subs = sorted(normalized_subs - allowed_subs)
        if unknown_subs:
            return (
                {},
                f"Unknown subtype(s) for {name}: {', '.join(unknown_subs)}.",
            )
        subtypes = sorted(normalized_subs)
        if not is_draft and code in rules["required_subtypes"] and not subtypes:
            return {}, f"{name} requires selecting at least one subtype."
        if not is_draft and (UNCLEAR_SUBTYPES & normalized_subs) and len(subtypes) > 1:
            return (
                {},
                f"{name}: select the unclear subtype alone or choose specific subtypes.",
            )
        if (
            not is_draft
            and code in (rules.get("exclusive_subtypes_parents") or set())
            and len(subtypes) > 1
        ):
            return {}, f"{name}: select at most one subtype."
        cleaned[code] = {"certainty": cert, "subtypes": subtypes}
    if not is_draft:
        for grp_name, grp_codes in (rules.get("exclusive_groups") or {}).items():
            chosen = sorted(c for c in grp_codes if c in cleaned)
            if len(chosen) > 1:
                names = ", ".join(_fmt_code(c, rules) for c in chosen)
                return (
                    {},
                    f"Mutually exclusive group '{grp_name}': select only one of {names}.",
                )
    if not is_draft and len(cleaned) > 1:
        for fb in exclusive_fallbacks:
            if fb in cleaned:
                fb_name = _fmt_code(fb, rules)
                return (
                    {},
                    f"{fb_name} must be selected alone (use Unmapped notable rural feature for extra landmarks).",
                )
    return cleaned, None


def validate_payload_against_rules(
    payload: dict[str, Any], rules: dict[str, Any]
) -> tuple[dict[str, Any] | None, str | None]:
    status = str(payload.get("status", "submitted") or "submitted").strip().lower()
    if status not in ("draft", "submitted"):
        return None, "Annotation status must be 'draft' or 'submitted'."
    is_draft = status == "draft"

    usability = str(payload.get("stage0_usability") or "").strip()
    if usability and usability not in rules["valid_gates"]:
        return None, "Select a valid Stage 0 usability gate."
    if not is_draft and not usability:
        return None, "Select a valid Stage 0 usability gate."

    viewpoint_raw = payload.get("stage0_viewpoint")
    viewpoint = str(viewpoint_raw).strip() if viewpoint_raw else None
    if viewpoint and viewpoint not in rules["valid_vps"]:
        return None, "Select a valid Stage 0 camera viewpoint."
    raw_labels = payload.get("labels")
    if raw_labels is None:
        raw_labels = {}
    if not isinstance(raw_labels, dict):
        return None, "Labels must be a JSON object."

    for flag_name in BOOLEAN_PAYLOAD_FLAGS:
        if flag_name in payload and not isinstance(payload[flag_name], bool):
            return None, f"Field '{flag_name}' must be a boolean."

    dominant_raw = payload.get("dominant_code")
    dominant_code = str(dominant_raw).strip() if dominant_raw else None

    if usability in rules["non_outdoor_gates"]:
        if not is_draft and raw_labels:
            return None, "Layer 1 features cannot be submitted for non-outdoor frames."
        if not is_draft and dominant_code:
            return None, "Dominant feature is not allowed for non-outdoor frames."
        viewpoint = None
        cleaned_labels: dict[str, dict[str, Any]] = {}
        dominant_code = None
    else:
        if (
            not is_draft
            and usability not in rules["viewpoint_optional_gates"]
            and viewpoint not in rules["valid_vps"]
        ):
            return None, "Select a Stage 0 camera viewpoint for usable outdoor scenes."
        cleaned_labels, label_err = _clean_layer1_labels(
            raw_labels, usability, rules, is_draft=is_draft
        )
        if label_err is not None:
            return None, label_err
        if (
            not is_draft
            and usability in rules["requires_layer1_gates"]
            and not cleaned_labels
        ):
            return (
                None,
                "For Outdoor scene, select at least one visible Layer 1 feature.",
            )
        if dominant_code:
            if dominant_code in rules["exclusive_fallback_codes"]:
                dominant_code = None
            elif dominant_code not in cleaned_labels:
                if not is_draft:
                    dom_lbl = _fmt_code(dominant_code, rules)
                    return (
                        None,
                        f"Dominant feature {dom_lbl} must be one of the selected Layer 1 features.",
                    )
                dominant_code = None

    tie = bool(payload.get("dominant_tie")) and len(cleaned_labels) >= 2
    if tie and dominant_code:
        return None, "A tie cannot also have a dominant feature."
    if not is_draft and len(cleaned_labels) >= 2 and not (dominant_code or tie):
        return None, "Select a dominant feature or explicitly indicate a tie."

    try:
        elapsed_ms = max(0, min(int(payload.get("elapsed_ms", 0) or 0), 3_600_000))
    except (TypeError, ValueError):
        elapsed_ms = 0

    return {
        "status": status,
        "stage0_usability": usability,
        "stage0_viewpoint": viewpoint,
        "labels": cleaned_labels,
        "dominant_code": dominant_code,
        "dominant_tie": tie,
        "flagged_uncertain": bool(payload.get("flagged_uncertain", False)),
        "unmapped_feature": bool(payload.get("unmapped_feature", False)),
        "historic_or_archival_photo": bool(
            payload.get("historic_or_archival_photo", False)
        ),
        "notes": str(payload.get("notes") or "").strip()[:600],
        "elapsed_ms": elapsed_ms,
    }, None
