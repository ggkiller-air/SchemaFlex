import unittest
from pathlib import Path
import sys
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'code'))
from schemaflex.tau2.eca_agent import ECAAgent,Dialogue
from tau2.data_model.message import UserMessage
from schemaflex.eca import Workflow

class BoundProposal(unittest.TestCase):
    def setUp(self):
        self.agent=object.__new__(ECAAgent)
        self.agent.params={'change':{'type':'object','properties':{'order':{'type':'string'},'amount':{'type':'integer'}},'required':['order','amount']}}
        self.agent.flow=Workflow({'facts':{'target':{'description':'verified','from':['ok:change']}},
            'actions':{'update':{'kind':'call','tool':'change','when':[{'target':'$known'}],
             'instruction':'update','bind':{'order':'target'},'confirm_before_call':'change the amount'}}},
             {'change':['order','amount']})
        self.state=Dialogue(facts={'target':{'value':'target A'}})
        self.agent.ask_json=lambda *a,**k:{'action':'update','arguments':{'amount':3}}
    def step(self,text):
        return self.agent.generate_next_message(UserMessage(role='user',content=text),self.state)[0]
    def test_exact_arguments_and_qualified_yes(self):
        proposal=self.step('please change the amount')
        self.assertFalse(proposal.tool_calls)
        self.assertIn('target A',proposal.content)
        self.assertIn('amount = 3',proposal.content)
        self.agent.ask_json=lambda *a,**k:{'action':'update','arguments':{'amount':15}}
        result=self.step('YES.')
        self.assertEqual(result.tool_calls[0].arguments,{'order':'target A','amount':3})
        self.assertIsNone(self.state.pending_proposal)
        self.assertFalse(self.step('Yes').tool_calls)
        self.assertFalse(self.step('Yes, but change a different order instead').tool_calls)
    def test_customer_reply_from_wrong_order_episode(self):
        yes = "Yes, that’s the order. Please change its address and cancel a different order."
        self.assertFalse(self.step(yes).tool_calls)
        self.assertFalse(self.step(yes).tool_calls)
    def test_wrong_type_cannot_be_confirmed(self):
        self.agent.ask_json=lambda *a,**k:{'action':'update','arguments':{'amount':'unknown'}}
        self.assertFalse(self.step('Please make the change').tool_calls)
        self.assertIsNone(self.state.pending_proposal)
        self.assertFalse(self.step('yes').tool_calls)

if __name__=='__main__': unittest.main()
