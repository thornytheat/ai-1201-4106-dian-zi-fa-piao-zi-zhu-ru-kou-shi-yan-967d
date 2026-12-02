from tests.fixtures_local import CatalogCase
from invoice_entry.contracts import InvoiceEntrypointMatch
from invoice_entry.channel_register.service import retrieve_invoice_entrypoints
from invoice_entry.billing_cohorts.service import screen_invoice_entrypoints, visible_invoice_entrypoints
from invoice_entry.exposure_breaker.service import context_for_invoice_entrypoints
from invoice_entry.entry_selection.service import order_entry_matches
from invoice_entry.exposure_breaker.contracts import InvoiceEntrypointContext
from invoice_entry.invoice_rollouts.service import InvoiceEntrypointTraffic


class TestLiveSelection(CatalogCase):

    def ordered(self, **entry_changes):
        instructions = self.parse_entry_query(**entry_changes)
        entry_visible = visible_invoice_entrypoints(self.entry_edition, instructions)[0]
        entry_matches = retrieve_invoice_entrypoints(instructions, self.entry_edition, entry_visible)
        entry_eligible = screen_invoice_entrypoints(entry_matches.entry_matches, instructions, self.entry_edition.entry_rules)
        with self.portal.entry_registry.entry_connections.transaction(write=True) as database:
            quoted = context_for_invoice_entrypoints(entry_eligible.entry_eligible, instructions, self.entry_edition, InvoiceEntrypointTraffic(database))
        return order_entry_matches(quoted, instructions, self.entry_edition.entry_rules)

    def test_default_order_is_nonempty_and_unique(self):
        selected = self.ordered()
        self.assertTrue(selected.found)
        self.assertEqual(len(selected.found), len({entry_match.key for entry_match in selected.found}))

    def test_irrelevant_numeric_outlier_does_not_propagate(self):
        # TRAP-32: Invalid floating-point scores cannot enter ordering or JSON.
        entry_matches = InvoiceEntrypointContext((InvoiceEntrypointMatch(self.entry_record(), float('nan')),), {})
        entry_outcome = order_entry_matches(entry_matches, self.parse_entry_query(), self.entry_edition.entry_rules)
        self.assertFalse(entry_outcome.found)
        self.assertEqual(entry_outcome.holds['invalid-relevance'], 1)

    def test_empty_candidates_preserve_route_metadata(self):
        state = InvoiceEntrypointContext((), {}, {'variant': 'control'})
        entry_result = order_entry_matches(state, self.parse_entry_query(), self.entry_edition.entry_rules)
        self.assertEqual(entry_result.route, {'variant': 'control'})
        self.assertFalse(entry_result.found)

    def test_request_floor_can_disqualify_results(self):
        state = self.ordered(options={'minimum_relevance': 100_000})
        self.assertFalse(state.found)
        self.assertIn('insufficient-relevance', state.holds)

    def test_output_order_is_stable_across_identical_requests(self):
        original = self.ordered()
        another = self.ordered()
        self.assertEqual([entry_match.key for entry_match in original.found], [entry_match.key for entry_match in another.found])

    def test_selected_items_are_traceable_to_scored_candidates(self):
        selected = self.ordered()
        for entry_result in selected.found:
            self.assertIsInstance(entry_result.entry_signals['route_priority_score'], float)
            self.assertGreater(entry_result.invoice_entrypoint['_revision'], 0)

    def test_preference_changes_actual_business_selection(self):
        entry_changes = {'client_build': 0}
        self.assertFalse(self.ordered(options=entry_changes).found)
