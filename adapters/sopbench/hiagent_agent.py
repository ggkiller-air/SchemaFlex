"""Original SOPBench HiAgent memory, segmentation prompts and retrieval window."""
import copy, re

_RETRIEVE_TOOL_NAME = "retrieve_subgoal_trajectory"
_MAX_RETRIEVE = 2
_MSG_TRUNC = 2000
_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)

CONTEXT_NOTE = """
Context note: To keep the context short, the conversation history for previously
completed subgoals has been hidden and replaced by the subgoal plus a one-line
summarized observation. The current subgoal and its full recent history are shown
in full. Current subgoal: {current_subgoal}.
""".strip()

RETRIEVE_NOTE = """
If the detailed hidden trajectory of a previously completed subgoal is crucial now,
call the tool `retrieve_subgoal_trajectory(subgoal_ids=[...])` to restore its full
detail before acting.
""".strip()

CONTROLLER_PROMPT = """
You manage the subgoals of a customer-service agent. A subgoal is a milestone goal that
the agent needs to complete in order to resolve the customer's issue according to policy.
You will see the working memory: summaries of previously satisfied subgoals, followed by
the full detail of the current subgoal. If there is no current subgoal, or you believe
the previous subgoal has been completed (based on past actions and observations), output
the next subgoal to be completed as a single line in the format `Subgoal: {subgoal}`.
Otherwise output exactly `CONTINUE`. A subgoal must be one line of text with no newline
characters. Do not output anything else.

Granularity: a subgoal is a MILESTONE spanning several actions, not a single step.
For example, for a customer reporting a malfunctioning device, appropriate subgoals are
milestones like "Identify the customer's account and the affected line", "Diagnose the
root cause of the malfunction", "Apply the fix and verify the issue is resolved" — each
covering multiple actions and observations. Do NOT declare a subgoal complete after every
single action; declare it complete only when its milestone outcome is clearly achieved,
and prefer `CONTINUE` when in doubt.
""".strip()

SUMMARIZER_PROMPT = """
You are an advanced AI system tasked with summarizing and analyzing a series of
action-observation pairs (trajectories) and determining whether a specific subgoal has
been met. Your goal is to create a summary that captures all essential information,
decisions, and outcomes from the given trajectories, and indicate whether the subgoal
has been met based on the summarized observations. If there are no valid actions taken,
you need to analyze the reason. Preserve exact literals that may be needed later (phone
numbers, IDs, tool argument values, error strings, settings names) — never paraphrase a
literal.

### Instructions:
1. Provide a summarized observation related to the subgoal in a concise manner.
2. Determine whether the subgoal has been met.
3. Do not output anything except the summary and whether the subgoal is met. Your output
   should be only one line. Do not output things like '##Summary'.
""".strip()

RETRIEVE_SCHEMA = {
    "type": "function",
    "function": {
        "name": _RETRIEVE_TOOL_NAME,
        "description": ("Restore the full hidden trajectory of previously completed "
                        "subgoals into your context. Use judiciously."),
        "parameters": {
            "type": "object",
            "properties": {
                "subgoal_ids": {
                    "type": "array", "items": {"type": "integer"},
                    "description": "Ids of previously completed subgoals to restore",
                },
            },
            "required": ["subgoal_ids"],
        },
    },
}


def _strip_think(text):
    return _THINK_RE.sub("", text or "")


def _render(msgs):
    lines = []
    for m in msgs:
        role = m.get("role", "?")
        if role == "tool":
            lines.append(f"[tool:{m.get('tool_name')}] {str(m.get('content'))[:_MSG_TRUNC]}")
        else:
            tc = m.get("tool_calls") or []
            call = f" CALL={tc[0]['function']['name']}({tc[0]['function']['arguments']})" if tc else ""
            lines.append(f"[{role}] {str(m.get('content') or '')[:_MSG_TRUNC]}{call}")
    return lines


class HiAgentMemory:
    def __init__(self):
        self.cursor = 0          # messages of the flipped view already assigned
        self.prefix = []         # verbatim messages before the first subgoal
        self.segments = []       # {id, subgoal, messages, summary}; last = current
        self.retrieved = set()
        self.retrieve_budget = _MAX_RETRIEVE

    def sync(self, flipped):
        new = flipped[self.cursor:]
        self.cursor = len(flipped)
        if self.segments:
            self.segments[-1]["messages"].extend(copy.deepcopy(new))
        else:
            self.prefix.extend(copy.deepcopy(new))

    def working_text(self):
        lines = []
        for seg in self.segments[:-1]:
            lines.append(f"{seg['id']} Subgoal: {seg['subgoal']}")
            lines.append(f"Observation: {seg['summary']}")
        if self.segments:
            cur = self.segments[-1]
            lines.append(f"Current subgoal: {cur['subgoal']}")
            lines.extend(_render(cur["messages"]))
        else:
            lines.extend(_render(self.prefix))
            lines.append("Current subgoal: NONE")
        return "\n".join(lines)

    def open_segment(self, subgoal, summarize_fn):
        if self.segments:
            closed = self.segments[-1]
            closed["summary"] = summarize_fn(closed)
        self.segments.append({"id": len(self.segments) + 1, "subgoal": subgoal,
                              "messages": [], "summary": ""})

    def window(self):
        out = list(self.prefix)
        for seg in self.segments[:-1]:
            if seg["id"] in self.retrieved:
                out.extend(seg["messages"])
            else:
                out.append({"role": "user", "sender": "user", "content":
                            f"[Hidden subgoal {seg['id']}] Subgoal: {seg['subgoal']}\n"
                            f"Observation (summary): {seg['summary']}"})
        if self.segments:
            out.extend(self.segments[-1]["messages"])
        return out


