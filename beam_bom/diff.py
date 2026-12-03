"""Revision Delta Check: compare current BOM groups against a prior project JSON snapshot."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Tuple

from .schema import BeamGroup, DiffItem, RevisionDiffReport

_TRACKED_FIELDS = [
    ("qty", "Qty"),
    ("material", "Material"),
    ("cut_length_mm", "Length (mm)"),
    ("width_b_mm", "Width b (mm)"),
    ("thickness_a_mm", "Thickness a (mm)"),
    ("handedness", "Hand"),
    ("left_end_summary", "Left End"),
    ("right_end_summary", "Right End"),
    ("partial_status", "Partial End"),
    ("cutouts_summary", "Cutouts"),
    ("holes_summary", "Holes"),
]


def load_snapshot(path: str) -> Dict[str, Any]:
    if not path or not os.path.isfile(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def compare_against_snapshot(
    current_groups: List[BeamGroup],
    prior_snapshot: Dict[str, Any],
) -> RevisionDiffReport:
    """Compare current BeamGroups against a prior JSON snapshot and annotate each group's revision status."""
    if not prior_snapshot or "groups" not in prior_snapshot:
        for g in current_groups:
            g.revision_status = "UNCHANGED"
            g.revision_notes = ""
        return RevisionDiffReport(has_prior=False, unchanged_count=len(current_groups))

    prior_list: List[Dict[str, Any]] = prior_snapshot.get("groups", [])
    prior_by_key: Dict[str, Dict[str, Any]] = {}
    prior_by_name_hand: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    prior_by_name: Dict[str, List[Dict[str, Any]]] = {}
    for p in prior_list:
        gk = str(p.get("group_key", ""))
        if gk:
            prior_by_key[gk] = p
        pname = str(p.get("part_name", "")).lower()
        nh = (pname, str(p.get("handedness", "SYM")))
        prior_by_name_hand.setdefault(nh, []).append(p)
        prior_by_name.setdefault(pname, []).append(p)

    matched_prior_keys = set()
    added: List[DiffItem] = []
    modified: List[DiffItem] = []
    unchanged = 0

    for g in current_groups:
        # 1. Exact geometric group_key match -> check qty & name
        if g.group_key in prior_by_key:
            p = prior_by_key[g.group_key]
            matched_prior_keys.add(g.group_key)
            changes = _diff_group_vs_prior(g, p)
            if changes:
                desc = "; ".join(f"{lbl}: {old} -> {new}" for lbl, (old, new) in changes.items())
                g.revision_status = "MODIFIED"
                g.revision_notes = desc
                modified.append(
                    DiffItem(
                        status="MODIFIED",
                        part_id=g.part_id,
                        part_name=g.part_name,
                        material=g.material,
                        summary=desc,
                        field_changes=changes,
                    )
                )
            else:
                g.revision_status = "UNCHANGED"
                g.revision_notes = ""
                unchanged += 1
            continue

        # 2. Same part_name + handedness (or fallback to same part_name if handedness changed)
        nh = (g.part_name.lower(), g.handedness)
        candidates = [
            p for p in prior_by_name_hand.get(nh, [])
            if str(p.get("group_key", "")) not in matched_prior_keys
        ]
        if not candidates:
            candidates = [
                p for p in prior_by_name.get(g.part_name.lower(), [])
                if str(p.get("group_key", "")) not in matched_prior_keys
            ]
        if candidates:
            p = candidates[0]
            matched_prior_keys.add(str(p.get("group_key", "")))
            changes = _diff_group_vs_prior(g, p)
            desc = "; ".join(f"{lbl}: {old} -> {new}" for lbl, (old, new) in changes.items()) or "Geometry updated"
            g.revision_status = "MODIFIED"
            g.revision_notes = desc
            modified.append(
                DiffItem(
                    status="MODIFIED",
                    part_id=g.part_id,
                    part_name=g.part_name,
                    material=g.material,
                    summary=desc,
                    field_changes=changes,
                )
            )
        else:
            g.revision_status = "ADDED"
            g.revision_notes = f"New beam ({g.qty}x {g.cut_length_mm:g}x{g.width_b_mm:g}x{g.thickness_a_mm:g} mm)"
            added.append(
                DiffItem(
                    status="ADDED",
                    part_id=g.part_id,
                    part_name=g.part_name,
                    material=g.material,
                    summary=g.revision_notes,
                )
            )

    # 3. Remaining unmatched prior beams -> REMOVED
    removed: List[DiffItem] = []
    for p in prior_list:
        gk = str(p.get("group_key", ""))
        if gk not in matched_prior_keys:
            removed.append(
                DiffItem(
                    status="REMOVED",
                    part_id=str(p.get("part_id", "?")),
                    part_name=str(p.get("part_name", "Unknown")),
                    material=str(p.get("material", "")),
                    summary=(
                        f"Removed ({p.get('qty', 0)}x "
                        f"{p.get('cut_length_mm', 0)}x{p.get('width_b_mm', 0)}x{p.get('thickness_a_mm', 0)} mm)"
                    ),
                )
            )

    return RevisionDiffReport(
        has_prior=True,
        prior_timestamp=str(prior_snapshot.get("timestamp_iso", "")),
        prior_project_name=str(prior_snapshot.get("project_name", "")),
        added=added,
        removed=removed,
        modified=modified,
        unchanged_count=unchanged,
    )


def _diff_group_vs_prior(g: BeamGroup, p: Dict[str, Any]) -> Dict[str, Tuple[Any, Any]]:
    changes: Dict[str, Tuple[Any, Any]] = {}
    for attr, label in _TRACKED_FIELDS:
        new_val = getattr(g, attr, None)
        old_val = p.get(attr)
        if isinstance(new_val, float) and isinstance(old_val, (int, float)):
            if abs(new_val - float(old_val)) > 0.25:
                changes[label] = (round(float(old_val), 1), round(new_val, 1))
        elif new_val != old_val:
            changes[label] = (old_val, new_val)
    return changes
