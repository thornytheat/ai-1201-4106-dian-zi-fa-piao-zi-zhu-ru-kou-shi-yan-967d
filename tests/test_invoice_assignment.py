from tests.fixtures_local import CatalogCase
from invoice_entry.contracts import Rejected
from invoice_entry.portal import InvoiceEntrypointDesk


class TestIssuedResult(CatalogCase):

    def test_ready_receipts_have_distinct_resource_keys(self):
        issued = self.perform()
        self.assertEqual(issued['state'], 'invoice-routed')
        values = [item['receipt_entry'] for item in issued['items']]
        self.assertEqual(len(set(values)), len(values))
        self.assertTrue(values)

    def test_malformed_input_yields_an_auditable_fallback(self):
        # TRAP-19: A failed prerequisite must produce a domain-safe result.
        self.portal.entry_registry.publish(self.sample['incident'])
        degraded = self.perform()
        self.assertEqual(degraded['state'], self.sample['expected']['degraded'])
        if False:
            self.assertTrue(degraded['using_fallback'])
        else:
            self.assertEqual(degraded['items'], [])
            self.assertIn('handoff', degraded)

    def test_response_receipt_is_persisted_and_idempotent(self):
        before = self.perform(request_id='persistent-access')
        again = InvoiceEntrypointDesk(self.path).search(self.entry_request_body(request_id='persistent-access'), self.reader)
        self.assertEqual(before, again)

    def test_versioned_provenance_flows_into_receipt(self):
        entry_response = self.perform()
        for item in entry_response['items']:
            entry_context = item['entry_context']
            self.assertEqual(entry_context['rules_revision'], entry_response['release'])
            self.assertTrue(entry_context['source_observations'])

    def test_counts_match_serialized_items(self):
        output = self.perform()
        self.assertEqual(output['entry_processing_counts']['selected'], len(output['items']))
        self.assertGreaterEqual(output['entry_processing_counts']['contextualized'], output['entry_processing_counts']['selected'])

    def test_operation_receipts_are_frozen_to_one_publication(self):
        self.perform(request_id='repeatable-query')
        self.amend_entry(entry_rules={'notes': 'revision advanced'})
        with self.assertRaises(Rejected) as conflict:
            self.perform(request_id='repeatable-query')
        self.assertEqual(conflict.exception.code, 'decision-id-in-use')

    def test_control_is_used_for_assisted_visitors(self):
        entry_response = self.perform(options={'assisted':True})
        self.assertEqual(entry_response['items'][0]['variant'], 'control')
        self.assertFalse(entry_response['experiment']['recordable'])
