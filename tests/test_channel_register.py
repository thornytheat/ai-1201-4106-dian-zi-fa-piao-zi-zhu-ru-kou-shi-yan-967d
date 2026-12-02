from tests.fixtures_local import CatalogCase
from dataclasses import replace
from invoice_entry.contracts import Rejected
from invoice_entry.channel_register.service import index_invoice_entrypoint, retrieve_invoice_entrypoints
from invoice_entry.billing_cohorts.service import visible_invoice_entrypoints


class TestRetrieval(CatalogCase):

    def gathered(self, **entry_changes):
        plan = self.parse_entry_query(**entry_changes)
        return retrieve_invoice_entrypoints(plan, self.entry_edition, visible_invoice_entrypoints(self.entry_edition, plan)[0]).entry_matches

    def test_query_returns_candidates_with_recall_channels(self):
        entry_matches = self.gathered()
        self.assertTrue(entry_matches)
        self.assertTrue(all(entry_option.entry_channels for entry_option in entry_matches))

    def test_permuting_visible_records_keeps_same_order(self):
        # TRAP-53: Result order must be invariant to source batch order.
        plan = self.parse_entry_query()
        entry_visible = visible_invoice_entrypoints(self.entry_edition, plan)[0]
        normal = retrieve_invoice_entrypoints(plan, self.entry_edition, entry_visible)
        permuted = retrieve_invoice_entrypoints(plan, self.entry_edition, entry_visible[::-1])
        self.assertEqual([(entry_match.key, entry_match.entry_score) for entry_match in normal.entry_matches], [(entry_match.key, entry_match.entry_score) for entry_match in permuted.entry_matches])

    def test_index_drops_invalid_index_fields_but_keeps_other_terms(self):
        source = self.first | {'invoice_entrypoint_terms': ['Abert', None, 13], 'text': 'Abert'}
        self.assertEqual(index_invoice_entrypoint(source)['abert'], 2)

    def test_out_of_catalog_supply_source_is_rejected(self):
        with self.assertRaises(Rejected) as fault:
            self.gathered(options={'client_family_filter': ['not-on-register']})
        self.assertEqual(fault.exception.code, 'unregistered-entry-origin')

    def test_invalid_recall_capacity_cannot_silently_hide_candidates(self):
        instructions = self.parse_entry_query()
        invalid = replace(self.entry_edition, entry_rules=self.entry_edition.entry_rules | {'recall_limit': 0})
        with self.assertRaises(Rejected):
            retrieve_invoice_entrypoints(instructions, invalid, visible_invoice_entrypoints(self.entry_edition, instructions)[0])

    def test_query_with_no_hits_has_no_arbitrary_fallback_candidate(self):
        self.assertFalse(self.gathered(entry_query_value='cobaltbramble'))

    def test_model_codes_cannot_be_replaced_by_overlapping_keywords(self):
        self.assertFalse(self.gathered(entry_query_value='digital receipt' + ' 9000abc'))
