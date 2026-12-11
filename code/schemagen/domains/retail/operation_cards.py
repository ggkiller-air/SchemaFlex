"""Compile generated business operations into paired proposal and execution actions."""
import argparse
import json
from pathlib import Path

def compile_cards(cards):
    facts = dict(cards['facts'])
    actions = dict(cards['actions'])
    writable = set()
    for name, operation in cards['mutations'].items():
        propose, execute, consent = 'propose_'+name, 'execute_'+name, 'consent_'+name
        if consent in facts or propose in actions or execute in actions:
            raise ValueError(f'Generated name collision in {name}')
        writable.add(operation['tool'])
        conditions = operation['when']
        if not conditions or not all(isinstance(c,dict) and c and consent not in c for c in conditions):
            raise ValueError(f'Missing prerequisites for {name}')
        facts[consent] = {
            'description': 'JSON boolean true only for a clear affirmative reply to the immediately preceding complete, specific proposal to '
                + operation['purpose'] + '. A question, changed terms, no, or an affirmative reply to a question for missing details does not give consent.',
            'scope': operation['scope'], 'from': ['reply:'+propose],
        }
        actions[propose] = {
            'kind':'ask', 'when':[{**c, consent:'$missing'} for c in conditions],
            'instruction':operation['prepare'] + ' Ask for any missing details first. When all details are supported, summarize the exact change and request explicit yes. Never imply execution.',
        }
        actions[execute] = {
            'kind':'call', 'tool':operation['tool'], 'when':[{**c,consent:True} for c in conditions],
            'bind':operation.get('bind',{}), 'clear':[consent],
            'instruction':operation['dispatch'] + ' Use precisely the confirmed values. Inspect the tool response before reporting success.',
        }
    if any(a.get('tool') in writable for a in cards['actions'].values()):
        raise ValueError('Mutation outside a proposal-execution pair')
    return {'facts':facts,'actions':actions}


def early_preparation(cards):
    ir=compile_cards(cards)
    for name, op in cards['mutations'].items():
        fact='consent_'+name
        proposal=ir['actions']['propose_'+name]
        alternatives=[]
        for clause in op['when']:
            trusted={k:v for k,v in clause.items() if v!='$missing' and
                     cards['facts'].get(k,{}).get('read') and
                     all(src in cards['facts'][k]['read'] for src in cards['facts'][k]['from'])}
            if not trusted:
                raise ValueError(f'No positive tool-supported condition for preparing {name}')
            condition={**trusted,fact:'$missing'}
            if condition not in alternatives:
                alternatives.append(condition)
        proposal['when']=alternatives
    return ir


def compile_m(cards):
    ir=early_preparation(cards)
    for name,card in cards['mutations'].items():
        consent='consent_'+name
        prepare=ir['actions']['propose_'+name]
        execute=ir['actions']['execute_'+name]
        # Separate collecting the information from requesting authorization for actual arguments.
        prepare['instruction']='Ask for the next missing detail for this operation. '+card['prepare']+' When all details are available, select its tool. The runtime presents the complete proposed change.'
        prepare['when']=[{k:v for k,v in c.items() if k!=consent} for c in prepare['when']]
        execute['when']=card['when']
        execute['confirm_before_call']=card['purpose']
        execute['instruction']=card['dispatch']+' Select this action when ready. The runtime first presents the complete typed arguments to the customer.'
        execute.pop('clear',None)
        if not any(consent in c for action in ir['actions'].values() for c in action['when']):
            ir['facts'].pop(consent)
    return ir


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cards", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--mode", choices=["paired", "early", "bound"], default="bound")
    args = parser.parse_args()
    compile_mode = {"paired": compile_cards, "early": early_preparation, "bound": compile_m}
    ir = compile_mode[args.mode](json.loads(args.cards.read_text()))
    args.destination.parent.mkdir(parents=True, exist_ok=True)
    args.destination.write_text(json.dumps(ir, ensure_ascii=False, indent=2) + "\n")
