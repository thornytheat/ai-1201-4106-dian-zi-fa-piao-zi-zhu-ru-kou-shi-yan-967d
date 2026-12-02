from tests.fixtures_local import CatalogCase
from invoice_entry.billing_cohorts.conditions import check_entry_eligibility


class TestEligibility(CatalogCase):

    def evaluate_entry(self, entry_record=None, **entry_changes):
        return check_entry_eligibility(self.entry_record() if entry_record is None else entry_record, self.parse_entry_query(**entry_changes), self.entry_edition.entry_rules)

    def test_effective_window_uses_exclusive_end(self):
        end = self.entry_record()['invoice_entrypoint_live_until']
        self.assertEqual(self.evaluate_entry(entry_as_of=end).code, 'outside-effective-window')

    def test_missing_operational_state_never_defaults_open(self):
        broken = dict(self.entry_record())
        del broken['entry_status']
        self.assertEqual(self.evaluate_entry(broken).code, 'malformed-state')

    def test_malformed_dates_are_masked_independently(self):
        # TRAP-44: The broken record cannot poison or pass the eligible set.
        entry_match = self.entry_record() | {'invoice_entrypoint_live_from': 'late'}
        self.assertEqual(self.evaluate_entry(entry_match).code, 'malformed-integer')
        self.assertTrue(self.evaluate_entry().usable)

    def test_unexpected_area_does_not_pass(self):
        notice = self.entry_record() | {'area': 'unserved'}
        self.assertEqual(self.evaluate_entry(notice).code, 'out-of-area')

    def test_operator_hold_expires_at_upper_boundary(self):
        entry_active = {'code': 'close-for-review', 'from': self.entry_as_of-1, 'until': self.entry_as_of+50}
        item = self.entry_record() | {'invoice_entrypoint_holds': [entry_active]}
        self.assertEqual(self.evaluate_entry(item).code, 'operator-hold')
        self.assertTrue(self.evaluate_entry(item, entry_as_of=self.entry_as_of+50).usable)

    def test_missing_required_clearance_is_visible_as_a_hold(self):
        entry_query_value = self.parse_entry_query()
        rule = self.entry_edition.entry_rules | {'clearance_version': 8}
        self.assertEqual(check_entry_eligibility(self.entry_record(), entry_query_value, rule).code, 'clearance-version-unavailable')

    def test_domain_operational_rule(self):
        self.assertEqual(self.evaluate_entry(self.entry_record(1), options={'assisted': True}).code, 'protected-customer-path')
