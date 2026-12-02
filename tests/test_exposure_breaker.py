from tests.fixtures_local import CatalogCase
from dataclasses import replace
from invoice_entry.contracts import InvoiceEntrypointMatch, Rejected
from invoice_entry.exposure_breaker.observations import route_feature, verify_entry_provenance, bind_route_observation, assignments


class TestOperationalSignals(CatalogCase):

    def run_feature(self, invoice_entrypoint=None, entry_signals=None, **options):
        original = self.entry_record() if invoice_entrypoint is None else invoice_entrypoint
        return route_feature(InvoiceEntrypointMatch(original, 1.0, ('text',), entry_signals or {}), self.parse_entry_query(**options), self.entry_edition,
                       {'variant': original.get('variant', 'control'), 'reason': 'assigned'})

    def test_invalid_source_clock_is_excluded(self):
        # TRAP-42: An arrival or observation after the request cannot affect serving.
        entry_stamp = {'publisher': 'local-steward', 'recorded_at': self.entry_as_of+1, 'batch': 2}
        item = InvoiceEntrypointMatch(self.entry_record() | {'route_published_signal': entry_stamp}, 1.0)
        entry_record, entry_blocked = verify_entry_provenance(item, self.entry_edition, self.parse_entry_query())
        self.assertIsNone(entry_record)
        self.assertEqual(entry_blocked, 'signal-provenance-from-future')

    def test_future_business_reading_cannot_inflate_current_measurement(self):
        raw = self.entry_record() | {'plan_checkout_updated_at': self.entry_as_of + 50}
        entry_selection = bind_route_observation(InvoiceEntrypointMatch(raw, 1.0), self.parse_entry_query(), self.entry_edition)
        self.assertIsNone(entry_selection.entry_signals['estimated_latency_ms'])

    def test_operational_observation_binds_row_and_rule_versions(self):
        measured = bind_route_observation(InvoiceEntrypointMatch(self.entry_record(), 1.0), self.parse_entry_query(), self.entry_edition)
        self.assertEqual(measured.entry_signals['invoice_entrypoint_evidence'][0]['release'], 1)
        self.assertEqual(measured.entry_signals['invoice_entrypoint_evidence'][0]['batch'], 'readings-1')
        self.assertIsNotNone(measured.entry_signals['estimated_latency_ms'])

    def test_optional_publisher_policy_fails_closed(self):
        policy = replace(self.entry_edition, entry_rules=self.entry_edition.entry_rules | {'require_provenance': True})
        _, entry_reason = verify_entry_provenance(InvoiceEntrypointMatch(self.entry_record(), 1.0), policy, self.parse_entry_query())
        self.assertEqual(entry_reason, 'signal-provenance-missing')

    def test_invalid_numeric_observation_is_rejected(self):
        malformed = self.entry_record() | {'receipt_success_pct': 'broken units'}
        with self.assertRaises(Rejected):
            bind_route_observation(InvoiceEntrypointMatch(malformed, 1.0), self.parse_entry_query(), self.entry_edition)

    def test_ranges_with_one_shared_bucket_fail_configuration(self):
        plan = dict(self.entry_edition.entry_rules['experiments'])
        left, right = plan['ranges']
        plan['ranges'] = [left, right | {'start': left['end']-1}]
        with self.assertRaises(Rejected) as failure:
            assignments(self.entry_edition.entry_rules | {'experiments': plan})
        self.assertEqual(failure.exception.code, 'experiment-overlap')
