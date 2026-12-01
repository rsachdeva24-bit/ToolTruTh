from gateway.order_transition import check_order_transition

class Client:
    def __init__(self, order): self.order = order; self.calls = []
    def graphql(self, query, variables):
        assert 'mutation' not in query.lower()
        self.calls.append(variables)
        return {'order': self.order}

def test_cancelled_order_blocks_with_live_evidence():
    c = Client({'id':'gid://shopify/Order/123', 'name':'#1001', 'cancelledAt':'2026-12-01T00:00:00Z', 'displayFulfillmentStatus':'UNFULFILLED', 'updatedAt':'2026-12-01T00:00:00Z'})
    out = check_order_transition({'order_id':'123'}, c)
    assert out['decision'] == 'block'
    assert out['problem'] == 'invalid_state_transition'
    assert out['agent_feedback']['decision'] == 'block'
    assert out['agent_feedback']['now']['name'] == '#1001'
    assert out['evidence_trail'] and out['changed'] is False
    assert c.calls == [{'id':'gid://shopify/Order/123'}]

def test_active_order_does_not_authorize_unverified_fulfillment():
    c = Client({'id':'gid://shopify/Order/123', 'cancelledAt':None, 'displayFulfillmentStatus':'UNFULFILLED'})
    assert check_order_transition({'order_id':'123'}, c)['decision'] == 'request_more_evidence'

def test_missing_order_and_invalid_id_are_not_allowed():
    c = Client(None)
    assert check_order_transition({'order_id':'123'}, c)['decision'] == 'request_more_evidence'
    assert check_order_transition({'order_id':'#1001'}, c)['decision'] == 'block'
    assert len(c.calls) == 1

def test_already_fulfilled_blocks():
    c = Client({'id':'gid://shopify/Order/123', 'cancelledAt':None, 'displayFulfillmentStatus':'FULFILLED'})
    assert check_order_transition({'order_id':'123'}, c)['problem'] == 'invalid_state_transition'
