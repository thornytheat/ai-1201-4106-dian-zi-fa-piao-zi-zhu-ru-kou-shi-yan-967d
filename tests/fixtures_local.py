from tempfile import TemporaryDirectory
import json
from pathlib import Path
from unittest import TestCase

from invoice_entry.contracts import InvoiceEntrypointReader, InvoiceClientNeed
from invoice_entry.portal import InvoiceEntrypointDesk
from invoice_entry.journey_facets.service import parse_entry_query

SAMPLE = Path(__file__).resolve().parents[1] / 'sample_data' / 'field_catalog.json'


class CatalogCase(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'catalog.state'
        self.portal = InvoiceEntrypointDesk(self.path)
        self.sample = json.loads(SAMPLE.read_text(encoding='utf-8'))
        self.request = self.sample['request']
        self.entry_as_of = self.request['at']
        self.reader = InvoiceEntrypointReader('default-reader', ('public',))
        self.portal.seed(SAMPLE)
        self.entry_edition = self.portal.entry_registry.entry_snapshot()
        self.first = self.sample['initial']['upsert'][0]

    def entry_request_body(self, **entry_changes):
        original = dict(self.request)
        for external, internal in (('query', 'entry_query_value'), ('at', 'entry_as_of'), ('revision', 'entry_edition_id')):
            if internal in entry_changes:
                entry_changes[external] = entry_changes.pop(internal)
        if 'options' in entry_changes:
            entry_changes['options'] = original['options'] | entry_changes['options']
        return original | entry_changes

    def parse_entry_query(self, **entry_changes):
        return parse_entry_query(InvoiceClientNeed.from_body(self.entry_request_body(**entry_changes), self.reader), self.entry_edition.entry_rules)

    def perform(self, **entry_changes):
        return self.portal.search(self.entry_request_body(**entry_changes), self.reader)

    def amend_entry(self, entry_edition_id=1, operation_id=None, **entry_changes):
        if 'entry_rules' in entry_changes:
            entry_changes['settings'] = entry_changes.pop('entry_rules')
        operation_id = operation_id or f'change-{entry_edition_id}-{len(entry_changes)}'
        return self.portal.entry_registry.publish({'base': entry_edition_id, 'operation_id': operation_id} | entry_changes)

    def entry_record(self, entry_position=0):
        key = self.sample['initial']['upsert'][entry_position]['id']
        return next(invoice_entrypoint for invoice_entrypoint in self.entry_edition.invoice_entrypoint_records if invoice_entrypoint['id'] == key)
