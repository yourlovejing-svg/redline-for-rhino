"""Decision ledger: the project's design memory, kept next to the .3dm as ``<model>.udx.json``.

It records, append-only:
- every accept / reject the designer made, with an optional rationale and the rule state after it;
- stage approvals (who, when, metrics and open rule failures at that moment);
and it writes the **feedback the agent needs for its next attempt**: rejected changes with reasons, rules that are
still failing with the elements to fix, and downstream elements to regenerate. Paste it into RhinoAI or your agent, or let
an MCP tool read the JSON.

Std-lib only; the file is small, diff-friendly JSON.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
from typing import Any, Dict, List, Optional

LEDGER_FORMAT = 1


def _now() -> str:
    return _dt.datetime.now().replace(microsecond=0).isoformat()


def ledger_path_for(model_path: Optional[str]) -> Optional[str]:
    if not model_path:
        return None
    root, _ = os.path.splitext(model_path)
    return root + ".udx.json"


class Ledger(object):
    def __init__(self, data: Optional[Dict[str, Any]] = None, path: Optional[str] = None):
        self.path = path
        self.data: Dict[str, Any] = data or {"format": LEDGER_FORMAT, "preset": "", "stages": {},
                                             "decisions": [], "approvals": [], "reviews": []}

    # -- persistence -------------------------------------------------------------------------------------
    @classmethod
    def open(cls, path: Optional[str]) -> "Ledger":
        if path and os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return cls(json.load(f), path)
            except (OSError, ValueError):
                pass
        return cls(None, path)

    def save(self, path: Optional[str] = None) -> Optional[str]:
        p = path or self.path
        if not p:
            return None
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=1, ensure_ascii=False)
        os.replace(tmp, p)
        self.path = p
        return p

    # -- records -----------------------------------------------------------------------------------------
    def record_review(self, intent: Any, label: str = "") -> None:
        d = intent.to_dict() if hasattr(intent, "to_dict") else dict(intent)
        self.data["preset"] = d.get("preset_id", self.data.get("preset", ""))
        self.data["reviews"].append({"at": _now(), "label": label, "headline": d.get("headline", ""),
                                     "metrics": {k: round(v, 3) for k, v in (d.get("metrics_after") or {}).items()
                                                 if ":" not in k},
                                     "failing": [r["rule_id"] for r in d.get("rules_after") or []
                                                 if r.get("status") == "fail"]})

    def record_decisions(self, review: Any, intent: Any, decisions: Dict[str, str],
                         rationales: Optional[Dict[str, str]] = None, by: str = "designer") -> int:
        rationales = rationales or {}
        notes = intent.notes if hasattr(intent, "notes") else {}
        changes = {c.change_id if hasattr(c, "change_id") else c["change_id"]: c
                   for c in (review.changes if hasattr(review, "changes") else review.get("changes", []))}
        n = 0
        for cid, value in sorted(decisions.items()):
            ch = changes.get(cid)
            note = notes.get(cid)
            self.data["decisions"].append({
                "at": _now(), "by": by, "change_id": cid, "decision": value,
                "uid": note.uid if note else "", "stage": note.stage if note else "",
                "summary": (getattr(ch, "summary", None) if ch is not None and not isinstance(ch, dict)
                            else (ch or {}).get("summary", "")),
                "meaning": list(note.sentences) if note else [],
                "broke": [b["message"] for b in note.breaks] if note else [],
                "rationale": rationales.get(cid, ""),
            })
            n += 1
        return n

    def approve_stage(self, stage_id: str, intent: Any = None, by: str = "designer", note: str = "") -> Dict[str, Any]:
        failing = []
        metrics = {}
        if intent is not None:
            failing = [r.rule_id + " " + r.summary() for r in intent.rules_after if r.failed and r.stage == stage_id]
            metrics = {k: round(v, 3) for k, v in intent.metrics_after.items() if ":" not in k}
        rec = {"at": _now(), "by": by, "stage": stage_id, "open_failures": failing, "metrics": metrics, "note": note}
        self.data["approvals"].append(rec)
        self.data["stages"][stage_id] = {"status": "approved", "approved_at": rec["at"]}
        return rec

    def mark_stale(self, stage_ids: List[str], reason: str) -> None:
        for sid in stage_ids:
            st = self.data["stages"].get(sid)
            if st and st.get("status") == "approved":
                st["status"] = "stale"
                st["stale_reason"] = reason
                st["stale_at"] = _now()

    def stage_status(self, stage_id: str) -> str:
        return (self.data["stages"].get(stage_id) or {}).get("status", "open")

    def rejected(self) -> List[Dict[str, Any]]:
        return [d for d in self.data["decisions"] if d["decision"] == "reject"]


def agent_feedback(intent: Any, ledger: Optional[Ledger] = None, preset: Any = None,
                   max_items: int = 12) -> Dict[str, Any]:
    """Structured feedback for the agent's next attempt (also rendered as text by feedback_text)."""
    rej = (ledger.rejected() if ledger else [])[-max_items:]
    failing = []
    for r in intent.rules_after:
        if r.failed:
            failing.append({"rule_id": r.rule_id, "title": r.title, "severity": r.severity,
                            "target": r.threshold_text, "why": r.rationale,
                            "fix": [o.message for o in r.offences[:4]],
                            "elements": r.offender_uids()[:12]})
    regen = [i.to_dict() for i in intent.impacts if i.status == "invalid"][:max_items]
    recheck = [i.uid for i in intent.impacts if i.status == "recheck"]
    return {"preset": intent.preset_id, "headline": intent.headline(), "rejected": rej,
            "failing_rules": failing, "regenerate": regen, "recheck": recheck[:40]}


def feedback_text(fb: Dict[str, Any]) -> str:
    """A prompt-ready message the designer can paste into RhinoAI or another agent."""
    lines = ["Design review feedback (Redline, preset {}).".format(fb.get("preset", "")),
             "Status: {}.".format(fb.get("headline", "")), ""]
    if fb.get("rejected"):
        lines.append("I rejected these changes — do not repeat them:")
        for d in fb["rejected"]:
            why = (" Reason: " + d["rationale"]) if d.get("rationale") else ""
            broke = (" It broke: " + "; ".join(d["broke"][:2]) + ".") if d.get("broke") else ""
            what = "; ".join(d.get("meaning") or []) or d.get("summary", "")
            lines.append("- {} ({}): {}.{}{}".format(d.get("uid") or d["change_id"], d.get("stage", ""),
                                                     what, broke, why))
        lines.append("")
    if fb.get("failing_rules"):
        lines.append("These design rules must pass (do not change the thresholds):")
        for r in fb["failing_rules"]:
            lines.append("- {} {} [{}], target {}.".format(r["rule_id"], r["title"], r["severity"], r["target"]))
            for f in r["fix"]:
                lines.append("    · " + f)
        lines.append("")
    if fb.get("regenerate"):
        lines.append("Regenerate these downstream elements (keep their ud.id):")
        for i in fb["regenerate"]:
            lines.append("- {} {}: {}".format(i["role"], i["uid"], i["reason"]))
        lines.append("")
    if fb.get("recheck"):
        lines.append("Re-check (derived from changed elements): " + ", ".join(fb["recheck"][:20]) +
                     (" …" if len(fb["recheck"]) > 20 else ""))
        lines.append("")
    lines.append("Keep every object's ud.* user text. Work stage by stage and stop for my approval at each gate.")
    return "\n".join(lines)
