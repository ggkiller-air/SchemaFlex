#!/usr/bin/env python
"""Offline analysis for strat90 (no simulation): THRU generalization + batch-2 repairs.

Inputs: state_log.jsonl / results.json from
  - user_strat90_hilo_thru_1t   (full stack, 1 trial)   -> primary Q1/Q2/Q3
  - user_strat90_hilo_thru_3t   (full stack, 3 trials)  -> event-level cross-check
  - user_strat90_hilo_only_1t   (THRU off, same commit) -> Q4 control
  - user_strat90_nohilo_3t      (HILO off, THRU on)     -> Q4 as requested

Output: $SCHEMAFLEX_OFFLINE_OUT (default: <repo>/runs/analysis/offline_thru_batch.json)
"""
from __future__ import annotations

import collections
import json
import os
import statistics
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SIM = Path(os.environ.get("SCHEMAFLEX_SIM_DIR", ROOT / "runs/simulations"))
OUT = Path(os.environ.get("SCHEMAFLEX_OFFLINE_OUT",
                          ROOT / "runs/analysis/offline_thru_batch.json"))

ARMS = {
    "full_1t": "user_strat90_hilo_thru_1t",
    "full_3t": "user_strat90_hilo_thru_3t",
    "thru_off_1t": "user_strat90_hilo_only_1t",
    "nohilo_3t": "user_strat90_nohilo_3t",
}
ARM_CONFIG = {
    "full_1t": "THRU=1(mms) HILO=1 REPLAN=1, commit 35df0b4",
    "full_3t": "THRU=1(mms) HILO=1 REPLAN=1, commit 35df0b4, 3 trials",
    "thru_off_1t": "THRU=0 HILO=1 REPLAN=1, commit 35df0b4, 1 trial",
    "nohilo_3t": "THRU=1 HILO=0, commit eb9d7e3 (different code!), 3 trials",
}

VERIFY_PREFIXES = ("VERIFY_", "RETEST_")
# same-category classes used for batch-2 merging
CLASS = {
    "FIX_STORAGE_PERM": "PERM", "FIX_SMS_PERM": "PERM",
    "FIX_AIRPLANE": "NETWORK", "FIX_MOBILE_DATA": "NETWORK",
    "FIX_NETWORK_MODE": "NETWORK", "FIX_NETWORK_MODE_MMS": "NETWORK",
    "FIX_DATA_SAVER": "NETWORK", "FIX_VPN": "NETWORK",
    "FIX_WIFI_CALLING": "NETWORK",
    "FIX_APN": "APN", "RESET_APN_MMS": "APN",
    "FIX_LINE_ROAMING": "ROAMING", "FIX_ROAMING_DEVICE": "ROAMING",
    "REBOOT_SERVICE": "REBOOT", "REBOOT_MMS": "REBOOT",
    "FIX_SIM": "OTHER", "FIX_DATA_USAGE": "OTHER", "RESUME_LINE": "OTHER",
}


def family(task_id: str) -> str:
    return task_id.split("]")[0].strip("[")


def load_records(arm: str) -> list[dict]:
    path = SIM / arm / "state_log.jsonl"
    out = []
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            out.append(json.loads(line))
    return out


def load_results(arm: str) -> dict:
    return json.loads((SIM / arm / "results.json").read_text())


def blocks(records: list[dict]) -> list[list[dict]]:
    """Consecutive same-task_id blocks (valid when trials do not interleave)."""
    out: list[list[dict]] = []
    cur = None
    for r in records:
        if r.get("task_id") != cur:
            out.append([])
            cur = r.get("task_id")
        out[-1].append(r)
    return out


def split_episodes_in_block(block: list[dict]) -> list[list[dict]]:
    """Split one task block at every replan-chosen IDENTIFY_CUSTOMER (sim start)."""
    eps: list[list[dict]] = []
    for r in block:
        if r.get("kind") == "replan" and r.get("chosen_type") == "IDENTIFY_CUSTOMER":
            eps.append([])
        elif not eps:
            eps.append([])
        eps[-1].append(r)
    return [e for e in eps if any(x.get("kind") == "replan" for x in e)]


def replans(ep: list[dict]) -> list[dict]:
    return [r for r in ep if r.get("kind") == "replan"]


def side_of_chosen(ep: list[dict], idx: int) -> str | None:
    """Execution side ('agent'/'user') of the replan at position idx in ep."""
    t = ep[idx].get("chosen_type")
    for nxt in ep[idx + 1:]:
        if nxt.get("kind") == "replan":
            break
        if nxt.get("kind") == "exec" and nxt.get("subtask_type") == t:
            return nxt.get("side")
    return None


def verify_stats(ep: list[dict]) -> dict:
    n = broad = diag = 0
    types = collections.Counter()
    chosen_tiers = collections.Counter()
    verify_sides = collections.Counter()
    for i, r in enumerate(ep):
        if r.get("kind") != "replan":
            continue
        t = r["chosen_type"]
        if not t.startswith(VERIFY_PREFIXES):
            continue
        n += 1
        types[t] += 1
        verify_sides[side_of_chosen(ep, i)] += 1
        others = [c for c in r.get("candidates") or [] if c.get("name") != r.get("chosen")]
        t2 = [c for c in others if c.get("tier") == 2]
        t2diag = [c for c in t2 if not str(c.get("type")).startswith(VERIFY_PREFIXES)]
        if t2:
            broad += 1
        if t2diag:
            diag += 1
        chosen = [c for c in r.get("candidates") or [] if c.get("name") == r.get("chosen")]
        chosen_tiers[chosen[0]["tier"] if chosen else None] += 1
    return {"verify": n, "premature_any_tier2": broad, "premature_diag": diag,
            "verify_types": dict(types),
            "verify_sides": {str(k): v for k, v in verify_sides.items()},
            "chosen_tiers": {str(k): v for k, v in chosen_tiers.items()}}


def annotate_actions(ep: list[dict]) -> list[tuple[str, str | None]]:
    out = []
    for i, r in enumerate(ep):
        if r.get("kind") != "replan":
            continue
        out.append((r["chosen_type"], side_of_chosen(ep, i)))
    return out


def repair_stats(actions: list[tuple[str, str | None]]) -> dict:
    seq = [t for t, _ in actions]
    sides = {i: s for i, (t, s) in enumerate(actions) if t in CLASS}
    repairs = [t for t in seq if t in CLASS]

    def user_pair(i: int, j: int) -> bool:
        return (seq[i] in CLASS and seq[j] in CLASS and CLASS[seq[i]] == CLASS[seq[j]]
                and sides.get(i) == "user" and sides.get(j) == "user")

    consecutive = []
    for i in range(len(seq) - 1):
        if user_pair(i, i + 1):
            consecutive.append([seq[i], seq[i + 1], CLASS[seq[i]], "user"])
    consecutive_all = []
    for i in range(len(seq) - 1):
        if seq[i] in CLASS and seq[i + 1] in CLASS and CLASS[seq[i]] == CLASS[seq[i + 1]]:
            consecutive_all.append([seq[i], seq[i + 1], CLASS[seq[i]], sides.get(i),
                                    sides.get(i + 1)])
    repair_idx = [i for i, t in enumerate(seq) if t in CLASS]
    repair_seq_pairs = []
    for a, b in zip(repair_idx, repair_idx[1:]):
        if user_pair(a, b):
            repair_seq_pairs.append([seq[a], seq[b], CLASS[seq[a]], "user"])
    return {
        "repair_sequence": repairs,
        "repair_sides": [sides.get(i) for i in repair_idx],
        "n_repairs": len(repairs),
        "mergeable_pairs_consecutive": consecutive,
        "n_mergeable_consecutive": len(consecutive),
        "mergeable_pairs_consecutive_all_sides": consecutive_all,
        "n_mergeable_consecutive_all_sides": len(consecutive_all),
        "mergeable_pairs_repair_seq": repair_seq_pairs,
        "n_mergeable_repair_seq": len(repair_seq_pairs),
        "by_class_consecutive": dict(collections.Counter(p[2] for p in consecutive)),
    }


def summarize_counts(values: list[int]) -> dict:
    if not values:
        return {"n": 0}
    return {"n": len(values), "mean": round(statistics.fmean(values), 3),
            "median": statistics.median(values), "max": max(values),
            "total": sum(values),
            "distribution": dict(sorted(collections.Counter(values).items()))}


def analyze_episodic(arm: str) -> dict:
    records = load_records(arm)
    sims = load_results(arm)["simulations"]
    bl = blocks(records)
    interleaved = len(bl) > 1.5 * len(sims)
    episodes: list[tuple[str, list[dict]]] = []
    if not interleaved:
        for b in bl:
            for ep in split_episodes_in_block(b):
                episodes.append((b[0]["task_id"], ep))
    return {"arm": arm, "interleaved": interleaved, "episodes": episodes,
            "n_sims": len(sims), "n_blocks": len(bl), "records": len(records)}


def q1(arm: str) -> dict:
    data = analyze_episodic(arm)
    if data["interleaved"]:
        return {"arm": arm, "mode": "event-level only (concurrent trials interleaved)"}
    per = []
    for tid, ep in data["episodes"]:
        st = verify_stats(ep)
        per.append({"task_id": tid, "family": family(tid), **st})
    by_fam: dict[str, dict] = {}
    for f in ("mobile_data_issue", "service_issue", "mms_issue"):
        rows = [r for r in per if r["family"] == f]
        if not rows:
            continue
        by_fam[f] = {
            "episodes": len(rows),
            "verify_total": sum(r["verify"] for r in rows),
            "verify_mean": round(statistics.fmean([r["verify"] for r in rows]), 3),
            "premature_total": sum(r["premature_diag"] for r in rows),
            "premature_mean": round(statistics.fmean([r["premature_diag"] for r in rows]), 3),
            "premature_broad_total": sum(r["premature_any_tier2"] for r in rows),
            "premature_rate": round(sum(r["premature_diag"] for r in rows)
                                    / max(1, sum(r["verify"] for r in rows)), 3),
        }
    total_v = sum(r["verify"] for r in per)
    total_p = sum(r["premature_diag"] for r in per)
    total_b = sum(r["premature_any_tier2"] for r in per)
    sims = load_results(arm)["simulations"]
    ms_ids = [s["task_id"] for s in sims if s["termination_reason"] == "max_steps"]
    ms_rows = [r for r in per if r["task_id"] in ms_ids]
    return {
        "arm": arm,
        "mode": "episode-level",
        "n_episodes": len(per),
        "definition": {
            "verify": "chosen_type startswith VERIFY_ or RETEST_ at a replan",
            "premature_diag": "verify chosen while another candidate has tier==2 and is a "
                              "diagnostic (type not VERIFY_/RETEST_)",
            "premature_any_tier2": "verify chosen while any other candidate has tier==2",
        },
        "summary": {
            "verify_total": total_v,
            "verify_per_episode_mean": round(total_v / len(per), 3),
            "premature_diag_total": total_p,
            "premature_diag_per_episode_mean": round(total_p / len(per), 3),
            "premature_any_tier2_total": total_b,
            "premature_rate_diag": round(total_p / max(1, total_v), 3),
            "verify_count_distribution": dict(sorted(collections.Counter(r["verify"] for r in per).items())),
            "premature_count_distribution": dict(sorted(collections.Counter(r["premature_diag"] for r in per).items())),
        },
        "by_family": by_fam,
        "savings_estimate": {
            "assumption": "each premature retest avoided saves 1 step",
            "total_steps_saved": total_p,
            "steps_per_episode": round(total_p / len(per), 3),
        },
        "max_steps_tasks": ms_rows,
        "max_steps_summary": {
            "n_tasks": len(ms_rows),
            "verify_total": sum(r["verify"] for r in ms_rows),
            "premature_total": sum(r["premature_diag"] for r in ms_rows),
            "premature_per_task_mean": round(
                statistics.fmean([r["premature_diag"] for r in ms_rows]), 3) if ms_rows else None,
        },
        "per_episode": per,
    }


def q1_event_level(arm: str) -> dict:
    """Interleaved 3-trial arm: counts per trial, normalised by #IDENTIFY."""
    recs = [r for r in load_records(arm) if r.get("kind") == "replan"]
    trials = collections.Counter(r["task_id"] for r in recs
                                 if r["chosen_type"] == "IDENTIFY_CUSTOMER")
    stats = collections.defaultdict(lambda: {"trials": 0, "verify": 0, "prem": 0, "prem_broad": 0})
    for r in recs:
        tid = r["task_id"]
        st = stats[tid]
        st["trials"] = trials.get(tid, 1)
        t = r["chosen_type"]
        if not t.startswith(VERIFY_PREFIXES):
            continue
        st["verify"] += 1
        others = [c for c in r.get("candidates") or [] if c.get("name") != r.get("chosen")]
        t2 = [c for c in others if c.get("tier") == 2]
        if t2:
            st["prem_broad"] += 1
        if [c for c in t2 if not str(c.get("type")).startswith(VERIFY_PREFIXES)]:
            st["prem"] += 1
    by_fam: dict[str, dict] = collections.defaultdict(lambda: {"trials": 0, "verify": 0, "prem": 0})
    for tid, st in stats.items():
        f = family(tid)
        by_fam[f]["trials"] += st["trials"]
        by_fam[f]["verify"] += st["verify"]
        by_fam[f]["prem"] += st["prem"]
    out = {}
    for f, d in by_fam.items():
        out[f] = {"logged_trials": d["trials"], "verify_total": d["verify"],
                  "verify_per_trial": round(d["verify"] / max(1, d["trials"]), 3),
                  "premature_total": d["prem"],
                  "premature_per_trial": round(d["prem"] / max(1, d["trials"]), 3)}
    return {"arm": arm, "mode": "event-level (trials normalised by #IDENTIFY)",
            "by_family": out}


def q2(arm: str) -> dict:
    data = analyze_episodic(arm)
    if data["interleaved"]:
        return {"arm": arm, "mode": "skipped: concurrent trials interleaved"}
    per = []
    for tid, ep in data["episodes"]:
        st = repair_stats(annotate_actions(ep))
        per.append({"task_id": tid, "family": family(tid), **st})
    sims = load_results(arm)["simulations"]
    ms_ids = [s["task_id"] for s in sims if s["termination_reason"] == "max_steps"]
    ms_rows = [r for r in per if r["task_id"] in ms_ids]
    by_fam = {}
    for f in ("mobile_data_issue", "service_issue", "mms_issue"):
        rows = [r for r in per if r["family"] == f]
        if rows:
            by_fam[f] = {
                "episodes": len(rows),
                "n_repairs_total": sum(r["n_repairs"] for r in rows),
                "mergeable_pairs_consecutive_total": sum(r["n_mergeable_consecutive"] for r in rows),
                "mergeable_pairs_consecutive_mean": round(
                    statistics.fmean([r["n_mergeable_consecutive"] for r in rows]), 3),
                "mergeable_pairs_consecutive_all_sides_total": sum(
                    r["n_mergeable_consecutive_all_sides"] for r in rows),
                "mergeable_pairs_repair_seq_total": sum(r["n_mergeable_repair_seq"] for r in rows),
            }
    total = sum(r["n_mergeable_consecutive"] for r in per)
    return {
        "arm": arm,
        "mode": "episode-level",
        "definition": {
            "repair": "chosen_type starts with FIX_/RESET_/REBOOT_/TOGGLE_",
            "class_map": CLASS,
            "pair": "two consecutive actions (no action in between), both repairs of the "
                    "same class, both executed by the USER -> one instruction + one reply",
            "alt_definition": "adjacent in the repair-only subsequence (diagnostics in "
                              "between are ignored, NOT directly mergeable)",
        },
        "n_episodes": len(per),
        "summary": {
            "mergeable_pairs_consecutive_total": total,
            "mergeable_pairs_consecutive_per_episode": round(total / len(per), 3),
            "mergeable_pairs_consecutive_all_sides_total": sum(
                r["n_mergeable_consecutive_all_sides"] for r in per),
            "mergeable_pairs_repair_seq_total": sum(r["n_mergeable_repair_seq"] for r in per),
            "episodes_with_pair": sum(1 for r in per if r["n_mergeable_consecutive"] > 0),
            "pattern_counts": dict(collections.Counter(
                p[2] + ":" + p[0] + "+" + p[1]
                for r in per for p in r["mergeable_pairs_consecutive"])),
            "pattern_counts_all_sides": dict(collections.Counter(
                p[2] + ":" + p[0] + "+" + p[1]
                for r in per for p in r["mergeable_pairs_consecutive_all_sides"])),
        },
        "by_family": by_fam,
        "savings_estimate": {
            "assumption": "each merged pair saves 1 step (one instruction + one reply)",
            "total_steps_saved": total,
            "steps_per_episode": round(total / len(per), 3),
        },
        "max_steps_tasks": ms_rows,
        "max_steps_summary": {
            "n_tasks": len(ms_rows),
            "pairs_total": sum(r["n_mergeable_consecutive"] for r in ms_rows),
            "pairs_all_sides_total": sum(r["n_mergeable_consecutive_all_sides"] for r in ms_rows),
            "pairs_per_task_mean": round(
                statistics.fmean([r["n_mergeable_consecutive"] for r in ms_rows]), 3) if ms_rows else None,
            "tasks_with_pair": sum(1 for r in ms_rows if r["n_mergeable_consecutive"] > 0),
        },
        "per_episode": per,
    }


def q3(arm: str) -> dict:
    records = load_records(arm)
    sims = load_results(arm)["simulations"]
    ms = [s for s in sims if s["termination_reason"] == "max_steps"]
    by_task: dict[str, list[dict]] = collections.OrderedDict()
    for r in records:
        if r.get("kind") == "replan":
            by_task.setdefault(r["task_id"], []).append(r)
    rows = []
    for s in ms:
        tid = s["task_id"]
        rs = by_task.get(tid) or []
        last = rs[-1] if rs else {}
        cands = last.get("candidates") or []
        onchain = [c for c in cands if c.get("on_chain")]
        state = last.get("task_state") or {}
        key_state = {k: v for k, v in state.items() if v not in (None, "", [], {})}
        rows.append({
            "task_id": tid, "family": family(tid),
            "reward": (s.get("reward_info") or {}).get("reward"),
            "assistant_msgs": sum(1 for m in s.get("messages") or [] if m.get("role") == "assistant"),
            "n_replans": len(rs),
            "last_chosen_type": last.get("chosen_type"),
            "last_goal_fields": last.get("goal_fields"),
            "n_candidates_last": len(cands),
            "n_on_chain_remaining": len(onchain),
            "n_on_chain_distinct": len({c.get("name") for c in onchain}),
            "on_chain_remaining": [{"name": c.get("name"), "type": c.get("type"),
                                    "tier": c.get("tier"), "pos": c.get("pos")} for c in onchain],
            "last_task_state": key_state,
        })
    return {
        "arm": arm, "n_max_steps": len(rows),
        "definition": "last replan of each max_steps task; the eligible candidate list "
                      "contains only not-done subtasks, so on_chain==true is the remaining "
                      "on-chain action frontier",
        "tasks": rows,
        "summary": {
            "remaining_on_chain_mean": round(
                statistics.fmean([r["n_on_chain_remaining"] for r in rows]), 2) if rows else None,
            "remaining_on_chain_total": sum(r["n_on_chain_remaining"] for r in rows),
            "remaining_on_chain_distinct_mean": round(
                statistics.fmean([r["n_on_chain_distinct"] for r in rows]), 2) if rows else None,
            "remaining_on_chain_distinct_total": sum(r["n_on_chain_distinct"] for r in rows),
            "distribution": dict(sorted(collections.Counter(
                r["n_on_chain_remaining"] for r in rows).items())),
            "distribution_distinct": dict(sorted(collections.Counter(
                r["n_on_chain_distinct"] for r in rows).items())),
        },
    }


def q4() -> dict:
    out = {}
    for key in ("full_1t", "thru_off_1t", "nohilo_3t"):
        arm = ARMS[key]
        data = analyze_episodic(arm)
        if data["interleaved"]:
            out[key] = {"arm": arm, "mode": "interleaved; skipped"}
            continue
        per = []
        for tid, ep in data["episodes"]:
            if family(tid) != "mms_issue":
                continue
            rs = replans(ep)
            v_all = sum(1 for r in rs if r["chosen_type"].startswith(VERIFY_PREFIXES))
            v_mms = sum(1 for r in rs if r["chosen_type"] in ("VERIFY_MMS", "RETEST_MMS"))
            per.append((v_all, v_mms))
        out[key] = {
            "arm": arm, "config": ARM_CONFIG[key], "mms_episodes": len(per),
            "verify_all_total": sum(p[0] for p in per),
            "verify_all_per_episode": round(statistics.fmean([p[0] for p in per]), 3) if per else None,
            "verify_mms_retest_total": sum(p[1] for p in per),
            "verify_mms_retest_per_episode": round(statistics.fmean([p[1] for p in per]), 3) if per else None,
            "verify_mms_distribution": dict(sorted(collections.Counter(p[1] for p in per).items())),
        }
    a, b = out.get("full_1t"), out.get("thru_off_1t")
    if a and b and a.get("mms_episodes") and b.get("mms_episodes"):
        out["thru_effect_matched_same_commit"] = {
            "compare": "full_1t (THRU on) vs thru_off_1t (THRU off), both commit 35df0b4, 1 trial",
            "verify_all_per_episode_delta": round(
                a["verify_all_per_episode"] - b["verify_all_per_episode"], 3),
            "verify_mms_retest_per_episode_delta": round(
                a["verify_mms_retest_per_episode"] - b["verify_mms_retest_per_episode"], 3),
            "verify_mms_reduction_pct": round(
                100 * (1 - a["verify_mms_retest_per_episode"] / b["verify_mms_retest_per_episode"]), 1)
            if b["verify_mms_retest_per_episode"] else None,
        }
    return out


def main() -> int:
    payload = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "repo": str(ROOT),
        "inputs": {k: str(SIM / v) for k, v in ARMS.items()},
        "arm_configs": ARM_CONFIG,
        "q1_thru_generalization": {
            "full_1t": q1(ARMS["full_1t"]),
            "full_3t_crosscheck": q1_event_level(ARMS["full_3t"]),
        },
        "q2_batch2_repairs": {"full_1t": q2(ARMS["full_1t"])},
        "q3_max_steps_gap": q3(ARMS["full_1t"]),
        "q4_thru_mms_control": q4(),
        "notes": [
            "Q1/Q2/Q3 use the 1-trial arm (sequential writes -> clean episodes).",
            "The 3-trial arm interleaves the three trials in state_log (6625 task_id blocks "
            "for 270 sims), so only event-level counts are reported for it.",
            "nohilo_3t is NOT a THRU-off control (THRU=1 there); it also runs commit eb9d7e3. "
            "The proper THRU-off control is hilo_only_1t (same commit 35df0b4).",
            "Batch-2 pairs require BOTH repairs to be user-side (exec side==user); "
            "e.g. FIX_ROAMING_DEVICE(user toggle) + FIX_LINE_ROAMING(agent enable) is NOT mergeable.",
            "Step savings are mechanical estimates (1 step per avoided action); they are not "
            "pass-rate gains.",
        ],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[ok] wrote {OUT}")
    print("[q1]", json.dumps(payload["q1_thru_generalization"]["full_1t"]["summary"], ensure_ascii=False))
    print("[q1 by family]", json.dumps(payload["q1_thru_generalization"]["full_1t"]["by_family"], ensure_ascii=False))
    print("[q1 3t]", json.dumps(payload["q1_thru_generalization"]["full_3t_crosscheck"]["by_family"], ensure_ascii=False))
    print("[q2]", json.dumps(payload["q2_batch2_repairs"]["full_1t"]["summary"], ensure_ascii=False))
    print("[q2 max_steps]", json.dumps(payload["q2_batch2_repairs"]["full_1t"]["max_steps_summary"], ensure_ascii=False))
    print("[q3]", json.dumps(payload["q3_max_steps_gap"]["summary"], ensure_ascii=False))
    print("[q4]", json.dumps(payload["q4_thru_mms_control"].get("thru_effect_matched_same_commit"), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
