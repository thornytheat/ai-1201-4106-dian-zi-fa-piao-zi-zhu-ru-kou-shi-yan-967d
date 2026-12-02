from tests.fixtures_local import CatalogCase
from invoice_entry.contracts import Rejected
from invoice_entry.portal import InvoiceEntrypointDesk


class TestReleaseLedger(CatalogCase):

    def test_publications_advance_and_retry_is_idempotent(self):
        options = {'settings': {'review_note': 'verified by steward'}}
        once = self.amend_entry(**options)
        repeated = self.amend_entry(**options)
        self.assertEqual(once, repeated)
        self.assertEqual(self.portal.entry_registry.current_entry(), 2)

    def test_operation_key_cannot_describe_two_amendments(self):
        self.amend_entry(entry_rules={'review_note': 'first'})
        with self.assertRaisesRegex(Rejected, r'[Oo]peration|identifier|token'):
            self.amend_entry(entry_rules={'review_note': 'changed'})

    def test_release_restores_previous_postings(self):
        # TRAP-54: A historical edition must pair records with its own index.
        key = self.first['id']
        cue = 'backdated-phrase'
        self.amend_entry(upsert=[self.first | {'invoice_entrypoint_terms': [cue]}])
        self.assertIn(key, self.portal.entry_registry.entry_snapshot().postings[cue])
        self.assertNotIn(cue, self.portal.entry_registry.entry_snapshot(1).postings)
        restore = self.portal.entry_registry.rollback({'base': 2, 'to': 1, 'operation_id': 'restore-postings'})
        self.assertEqual(restore['revision'], 3)
        self.assertNotIn(cue, self.portal.entry_registry.entry_snapshot().postings)

    def test_permanent_withdrawal_survives_rollback(self):
        key = self.first['id']
        self.amend_entry(ban=[key])
        self.portal.entry_registry.rollback({'base': 2, 'to': 1, 'operation_id': 'restore-others'})
        self.assertNotIn(key, {invoice_entrypoint['id'] for invoice_entrypoint in self.portal.entry_registry.entry_snapshot().invoice_entrypoint_records})
        self.assertNotIn(key, {invoice_entrypoint['id'] for invoice_entrypoint in self.portal.entry_registry.entry_snapshot(1).invoice_entrypoint_records})

    def test_two_writers_cannot_both_advance_same_base(self):
        from concurrent.futures import ThreadPoolExecutor

        def write(name):
            try:
                return self.amend_entry(operation_id=name, entry_rules={'revision_writer': name})['revision']
            except Rejected as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            entry_observed = set(pool.map(write, ('publisher-a', 'publisher-b')))
        self.assertEqual(entry_observed, {2, 'stale-base'})

    def test_new_process_recovers_same_release_data(self):
        self.amend_entry(entry_rules={'verified': True})
        entry_window = InvoiceEntrypointDesk(self.path).entry_registry.entry_snapshot()
        self.assertEqual(entry_window.entry_edition_id, 2)
        self.assertIs(entry_window.entry_rules['verified'], True)

    def test_bad_amendment_rolls_back_atomically(self):
        item = self.first | {'invoice_entrypoint_terms': ['removed marker']}
        with self.assertRaises(Rejected):
            self.amend_entry(upsert=[item], entry_rules={'invoice_client_need_aliases': {'part 420': 'no-model'}})
        self.assertEqual(self.portal.entry_registry.current_entry(), 1)
        self.assertNotIn('removed', self.portal.entry_registry.entry_snapshot().postings)
