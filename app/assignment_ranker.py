"""Candidate ranking, pair-balanced IRR selection, and deterministic slot interleaving."""

from __future__ import annotations

import hashlib
from collections import Counter
from typing import Any


def slot_digest(labeler_key: str, image_id: str) -> str:
    return hashlib.md5(
        f"{labeler_key}:{image_id}:slot".encode("utf-8"), usedforsecurity=False
    ).hexdigest()


def compute_pair_overlap(state: dict[str, Any], labeler_key: str) -> Counter[str]:
    """Count existing and active pairwise IRR co-assignments (excluding universal anchors)."""
    done_raters = state["done_raters"]
    fresh_claims = state["fresh_claims"]
    counts: Counter[str] = Counter()
    for im in state["images"]:
        if im["is_anchor"]:
            continue
        iid = im["id"]
        participants = set(done_raters.get(iid, set())) | set(
            fresh_claims.get(iid, {}).keys()
        )
        if labeler_key in participants and len(participants) > 1:
            for other in participants:
                if other != labeler_key:
                    counts[other] += 1
    return counts


def rank_candidates(
    state: dict[str, Any],
    labeler_key: str,
    excluded_ids: set[str],
) -> dict[str, list[tuple[Any, ...]]]:
    done_raters = state["done_raters"]
    fresh_claims = state["fresh_claims"]
    stale_claims = state["stale_claims"]
    pair_counts = compute_pair_overlap(state, labeler_key)

    buckets: dict[str, list[tuple[Any, ...]]] = {
        "anchors": [],
        "irr_ready": [],
        "untouched_single": [],
        "untouched_irr": [],
        "irr_other": [],
        "in_progress": [],
        "extra": [],
    }

    for im in state["images"]:
        iid = im["id"]
        if iid in excluded_ids:
            continue
        seq = int(im["seq"])
        neg_prio = -float(im["priority"] or 0.0)
        is_anchor = bool(im["is_anchor"])
        target = max(
            2 if im["requires_double_annotation"] else 1,
            int(im["target_raters"] or 1),
        )
        raters = done_raters.get(iid, set())
        done_n = len(raters)
        me_prev = 1 if labeler_key in raters else 0
        other_fresh_map = {
            k: v for k, v in fresh_claims.get(iid, {}).items() if k != labeler_key
        }
        fresh_other = len(other_fresh_map)
        stale_other = len(stale_claims.get(iid, set()) - {labeler_key})
        irr_select_hash = slot_digest(labeler_key, f"irr_select:{iid}")

        if me_prev == 1:
            buckets["extra"].append((me_prev, done_n, fresh_other, neg_prio, seq, iid))
        elif is_anchor and (done_n + fresh_other) < target:
            select_hash = slot_digest(labeler_key, f"anchor_select:{iid}")
            buckets["anchors"].append((neg_prio, select_hash, seq, iid))
        elif target >= 2 and (done_n + fresh_other) == 1:
            peers = raters | set(other_fresh_map.keys())
            peer = next(iter(peers), "")
            buckets["irr_ready"].append(
                (
                    0 if done_n == 1 else 1,
                    pair_counts.get(peer, 0),
                    1 if stale_other > 0 else 0,
                    neg_prio,
                    irr_select_hash,
                    seq,
                    peer,
                    iid,
                )
            )
        elif done_n == 0 and fresh_other == 0:
            key = (1 if stale_other > 0 else 0, neg_prio, seq, iid)
            if target >= 2:
                buckets["untouched_irr"].append(key)
            else:
                buckets["untouched_single"].append(key)
        elif target >= 2 and 0 < (done_n + fresh_other) < target:
            buckets["irr_other"].append((me_prev, done_n, neg_prio, seq, iid))
        elif done_n < target:
            oldest = min(other_fresh_map.values()) if other_fresh_map else ""
            buckets["in_progress"].append(
                (me_prev, done_n, fresh_other, neg_prio, oldest, seq, iid)
            )
        else:
            buckets["extra"].append((me_prev, done_n, fresh_other, neg_prio, seq, iid))

    for items in buckets.values():
        items.sort()
    return buckets


def pick_pair_balanced_irr(
    candidates: list[tuple[Any, ...]],
    limit: int,
    *,
    max_per_peer: int | None = None,
) -> list[str]:
    """Greedily pick up to limit IRR items while balancing pairwise peer co-assignments."""
    if limit <= 0 or not candidates:
        return []
    remaining = list(candidates)
    picked: list[str] = []
    added_per_peer: Counter[str] = Counter()
    while remaining and len(picked) < limit:
        eligible = (
            [i for i, r in enumerate(remaining) if added_per_peer[r[6]] < max_per_peer]
            if max_per_peer is not None
            else list(range(len(remaining)))
        )
        if not eligible:
            break
        best_idx = min(
            eligible,
            key=lambda i: (
                remaining[i][1] + added_per_peer[remaining[i][6]],
                remaining[i][0],
                remaining[i][2],
                remaining[i][3],
                remaining[i][4],
                remaining[i][5],
            ),
        )
        row = remaining.pop(best_idx)
        added_per_peer[row[6]] += 1
        picked.append(str(row[-1]))
    return picked


def _merge_untouched_with_tail_guard(
    count: int,
    chosen: list[str],
    buckets: dict[str, list[tuple[Any, ...]]],
    irr_taken_already: int,
    add_ids,
) -> int:
    unt_single = buckets["untouched_single"]
    unt_irr = buckets["untouched_irr"]
    rem = count - len(chosen)
    if rem <= 0 or not (unt_single or unt_irr):
        return 0
    open_irr_left = max(0, len(buckets["irr_ready"]) - irr_taken_already)
    tail_buffer = (
        40 if len(unt_single) >= 120 else (len(unt_single) // 3 if unt_single else 0)
    )
    max_safe_irr = max(0, len(unt_single) - open_irr_left - tail_buffer)
    irr_share = len(unt_irr) / max(1, len(unt_single) + len(unt_irr))
    irr_rate = 0.22 if len(unt_single) <= 20 else min(0.45, max(0.22, irr_share * 1.65))
    irr_batch_cap = (
        min(len(unt_irr), max_safe_irr, max(1, round(rem * irr_rate)))
        if unt_irr and max_safe_irr > 0
        else 0
    )
    if not unt_single and open_irr_left == 0:
        irr_batch_cap = min(len(unt_irr), rem)
    s_idx = 0
    i_idx = 0
    while len(chosen) < count and (s_idx < len(unt_single) or i_idx < irr_batch_cap):
        take_i = False
        if i_idx < irr_batch_cap and s_idx < len(unt_single):
            higher_prio = unt_irr[i_idx][:2] < unt_single[s_idx][:2]
            equal_prio = unt_irr[i_idx][:2] == unt_single[s_idx][:2]
            pace_large = len(unt_single) >= 20 and (
                (i_idx + 1) * rem <= (i_idx + s_idx + 1) * irr_batch_cap
            )
            take_i = higher_prio or pace_large or (equal_prio and i_idx * 5 <= s_idx)
        elif i_idx < irr_batch_cap:
            take_i = True
        if take_i:
            add_ids([str(unt_irr[i_idx][-1])], "untouched")
            i_idx += 1
        else:
            add_ids([str(unt_single[s_idx][-1])], "untouched")
            s_idx += 1
    return max_safe_irr - i_idx


def select_prioritized_ids(
    count: int,
    buckets: dict[str, list[tuple[Any, ...]]],
) -> tuple[list[str], dict[str, str]]:
    chosen: list[str] = []
    chosen_set: set[str] = set()
    kinds: dict[str, str] = {}

    def add_ids(ids: list[str], bucket: str) -> int:
        taken = 0
        for iid in ids:
            if len(chosen) >= count:
                break
            if iid in chosen_set:
                continue
            chosen.append(iid)
            chosen_set.add(iid)
            kinds[iid] = bucket
            taken += 1
        return taken

    def take_rows(rows: list[tuple[Any, ...]], limit: int, bucket: str) -> int:
        return add_ids([str(r[-1]) for r in rows[: max(0, limit)]], bucket)

    anchors = buckets["anchors"]
    if anchors:
        take_rows(anchors, min(len(anchors), max(1, round(count * 0.10))), "anchor")

    irr_ready = buckets["irr_ready"]
    has_untouched = bool(buckets["untouched_single"] or buckets["untouched_irr"])
    irr_used = 0
    if irr_ready and len(chosen) < count:
        irr_first_cap = (
            min(len(irr_ready), max(1, count // 5)) if has_untouched else len(irr_ready)
        )
        # Cap grabs from a single peer during early waves so open IRR pairs fan out across all peers;
        # relax automatically when untouched singles run low so zero IRR pairs are ever stranded!
        peer_cap = (
            1 if (has_untouched and len(buckets["untouched_single"]) >= 120) else None
        )
        irr_used = add_ids(
            pick_pair_balanced_irr(
                irr_ready,
                min(count - len(chosen), irr_first_cap),
                max_per_peer=peer_cap,
            ),
            "irr_overlap",
        )

    safe_irr_headroom = _merge_untouched_with_tail_guard(
        count, chosen, buckets, irr_used, add_ids
    )

    if len(chosen) < count and irr_ready:
        leftover_irr = [r for r in irr_ready if str(r[-1]) not in chosen_set]
        add_ids(
            pick_pair_balanced_irr(leftover_irr, count - len(chosen)), "irr_overlap"
        )
    if len(chosen) < count and buckets["untouched_irr"]:
        leftover = [r for r in buckets["untouched_irr"] if str(r[-1]) not in chosen_set]
        open_irr_still_left = any(str(r[-1]) not in chosen_set for r in irr_ready)
        tiny_pool = (
            len(buckets["untouched_single"]) + len(buckets["untouched_irr"])
        ) <= 10
        if (not buckets["untouched_single"] or tiny_pool) and not open_irr_still_left:
            take_rows(leftover, count - len(chosen), "untouched")
        elif safe_irr_headroom > 0:
            take_rows(
                leftover, min(count - len(chosen), safe_irr_headroom), "untouched"
            )
    if len(chosen) < count:
        take_rows(buckets["irr_other"], count - len(chosen), "irr_overlap")
    if len(chosen) < count and anchors:
        leftover_a = [r for r in anchors if str(r[-1]) not in chosen_set]
        take_rows(leftover_a, count - len(chosen), "anchor")
    if len(chosen) < count:
        take_rows(buckets["in_progress"], count - len(chosen), "shared_in_progress")
    if len(chosen) < count:
        take_rows(buckets["extra"], count - len(chosen), "extra_overlap")

    return chosen, kinds
