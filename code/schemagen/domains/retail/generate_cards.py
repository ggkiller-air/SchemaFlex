"""Generate a public-material-only structured schema and persist all intermediate artifacts."""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
SCHEMAGEN = HERE.parents[1]
sys.path.insert(0, str(SCHEMAGEN))
from direct import compile_eca,decode_output
from compile_dialogue import inputs,write
from operation_cards import compile_cards
from openai import OpenAI

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--out", required=True, type=Path)
args = parser.parse_args()
d = args.out
d.mkdir(parents=True, exist_ok=False)
data=inputs('retail')
contract="""Generate an executable Retail protocol for a small customer-service model. You design the business logic
using only the supplied public tool signatures, models and policy. Model each database-changing tool as an operation
card. The generic compiler creates one proposal action and one tool action from each card. A matching explicit yes
to that proposal, scoped to its current trusted target, is automatically required for execution. The actor reads
current tool output, recent turns, known facts and text instructions on eligible actions. Optimize for reaching
the customer's actual goal with this limited context. Respond only with a JSON object with three members:
- facts: normal ECA facts including trusted return bindings (contract below).
- actions: normal ECA actions for authentication, account/order/product discovery, appropriate enquiries,
  dialogue, handling results, unsupported requests and corrections. Do not put any database-changing tool here.
- mutations: mapping of unique operation names to {purpose,tool,when,scope,bind,prepare,dispatch}. Each
  'when' is a nonempty list of clauses with the same semantics as ECA; each clause must contain at least one
  positive trustworthy policy precondition. It governs BOTH proposing and eventually executing the operation.
  'scope' is a list of trusted fact names that invalidate an old confirmation when the target changes.
  'bind' maps only extremely reliable values (e.g. order ID read directly out of the current order response) to
  tool parameters. 'prepare' explains how to collect any missing details incrementally and exactly what the
  customer must confirm for this kind of change. 'dispatch' explains how to obtain each remaining
  typed argument for the tool from the verified order/product/profile and specific confirmed proposal.
  Include ALL the database mutation capabilities defined by the public benchmark, one card per tool.
  The compiler adds the confirmation guard, so do not add any consent/proposal/ready/ticket fact or guard yourself.
Design 'when' so a proposal can actually be selected using observations that already exist: authenticated customer,
trusted target, status and authority. Do not require the actor to extract every parameter into an independent
fact before it may ask the customer for those very parameters. Use your instructions to preserve operation-specific
policy, status, ownership, selection, completeness and confirmation. Never let a customer statement verify ownership.
Use read selectors for stable fields from actual authenticated results. Scope current order data to the authenticated
customer; in particular, a lookup must be possible before any current-order data exists. The lookup can use a
properly formatted candidate from the authenticated profile, even when the customer provided only an item description.
Read the exact order ID from the returned order for later bindings. Preserve required punctuation. Make it possible
to look at another listed order if the first one is a mismatch. Allow the policy's two credential routes.
Make the general customer interaction and read tools usable for multi-item/compound requests. Use a positive
unsupported-request precondition for human transfers and scope any outcome report to actual success.
Be economical: keep hard guards and state fields sparse. Do not require a second representation of evidence that
already exists. Treat the rules on legitimate eligibility and arguments as binding even when the user asks to waive them.
"""
prompt=contract+'\n'+((SCHEMAGEN / 'eca-format.md').read_text() + '\n' + (SCHEMAGEN / 'eca-format-receipts.md').read_text())+'\n'+json.dumps({k:data[k] for k in ['policy','tools','types']},ensure_ascii=False)
(d/'prompt.txt').write_text(prompt)
client=OpenAI(base_url=os.environ['SCHEMAGEN_BASE_URL'],api_key=os.environ['SCHEMAGEN_API_KEY'],timeout=600,max_retries=2)
for i in range(3):
    with client.responses.stream(model='gpt-6.2-astra',input=prompt,reasoning={'effort':'medium'},max_output_tokens=65536,store=False) as stream:
        r=stream.get_final_response()
    (d/f'response-{i+1}.txt').write_text(r.output_text)
    write(d/f'call-{i+1}.json',{'model':r.model,'status':r.status,'prompt_sha256':hashlib.sha256(prompt.encode()).hexdigest(),'usage':r.usage.model_dump()})
    if r.status!='completed':raise RuntimeError(r.status)
    try:
        cards=decode_output(r.output_text)
        ir=compile_cards(cards)
        if set(c['tool'] for c in cards['mutations'].values())!={n for n in data['tools'] if n.startswith(('modify_','cancel_','exchange_','return_'))}:
            raise ValueError('Mutation coverage differs from the set of public mutating tools.')
        write(d/'operation_cards.json',cards);write(d/'workflow_ir.json',ir)
        compile_eca(ir,data,'retail',d)
        break
    except (ValueError,KeyError,TypeError) as exc:
        if i==2:raise
        prompt=contract+'\n'+((SCHEMAGEN / 'eca-format.md').read_text() + '\n' + (SCHEMAGEN / 'eca-format-receipts.md').read_text())+'\n'+json.dumps({k:data[k] for k in ['policy','tools','types']},ensure_ascii=False)+'\nPrevious draft:\n'+r.output_text+'\nCorrect this structural diagnostic and return the complete revised cards JSON: '+str(exc)
        (d/f'repair-{i+2}-prompt.txt').write_text(prompt)
