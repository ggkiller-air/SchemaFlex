"""Bind write authorization to one presented tool call."""
import json
import re

def accepts_proposal(reply):
    if not isinstance(reply, str):
        return False
    # The confirmation prompt asks for this short protocol reply. A qualified yes can change terms.
    return bool(re.fullmatch(r'\s*yes[.!]?\s*', reply, flags=re.IGNORECASE))

def describe_proposal(title, args):
    fields = [key.replace('_', ' ') + ' = ' + json.dumps(value, ensure_ascii=False)
              for key, value in args.items()]
    return (f"Please confirm this change: {title}. " + ' | '.join(fields)
            + ". Reply YES to authorize exactly this change, or tell me what to correct.")
