import sys
import unittest
from pathlib import Path

here = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(here/'code'))
sys.path.insert(0, str(here/'code/schemagen/domains/retail'))
from schemaflex.eca import Workflow
from operation_cards import compile_cards

class OperationConsent(unittest.TestCase):
    def test_consent_belongs_to_operation_and_target(self):
        operation = {'purpose':'change an asset', 'tool':'change', 'when':[{'target':'$known'}],
                     'scope':['target'], 'bind':{'id':'target'}, 'prepare':'List the change.', 'dispatch':'Apply it.'}
        cards={'facts':{'target':{'description':'verified target','from':['ok:lookup'],
                                 'read':{'ok:lookup':{'path':['id']}}}},
               'actions':{'lookup':{'kind':'call','tool':'lookup','instruction':'Look up an asset','when':[{}]}},
               'mutations':{'change':operation,'remove':{**operation, 'tool':'remove','purpose':'remove an asset'}}}
        flow=Workflow(compile_cards(cards),{'change':['id'],'remove':['id'],'lookup':[]})
        state={}
        def target(name):
            flow.ingest(state,{'ok:lookup'},name,{},1,tool_result={'id':name})
        def reply(action):
            flow.ingest(state,{'user','reply:'+action},'yes',{'consent_change':{'value':True,'quote':'yes'},
                      'consent_remove':{'value':True,'quote':'yes'}},2)
        target('asset 1')
        reply('unrelated')
        self.assertNotIn('execute_change', flow.eligible(state))
        reply('propose_change')
        self.assertIn('execute_change', flow.eligible(state))
        self.assertNotIn('execute_remove', flow.eligible(state))
        self.assertEqual(flow.arguments(flow.eligible(state)['execute_change'],state,{'id':'asset 2'}),{'id':'asset 1'})
        target('asset 2')
        self.assertNotIn('execute_change', flow.eligible(state))
        reply('propose_remove')
        flow.clear(state, flow.eligible(state)['execute_remove']['clear'])
        self.assertNotIn('execute_remove',flow.eligible(state))

if __name__=='__main__': unittest.main()
