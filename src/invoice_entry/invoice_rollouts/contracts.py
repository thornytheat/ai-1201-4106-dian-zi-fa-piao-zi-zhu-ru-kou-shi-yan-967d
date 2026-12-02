from dataclasses import dataclass
from hashlib import sha256

from ..contracts import Rejected, encode, identifier, integer, object_value, words


@dataclass(frozen=True)
class InvoiceEntrypointAmendment:
    entry_version: int
    operation_id: str
    upserts: tuple[dict, ...]
    withdrawals: tuple[str, ...]
    revocations: tuple[str, ...]
    entry_rules: dict

    @classmethod
    def from_body(cls, entry_request_body):
        entry_request_body = object_value(entry_request_body, 'publication')
        unknown = entry_request_body.keys() - {'base', 'operation_id', 'upsert', 'remove', 'ban', 'settings'}
        if unknown:
            raise Rejected('unknown-fields', 'unsupported publication fields: ' + ', '.join(sorted(unknown)))
        invoice_entrypoint_records = entry_request_body.get('upsert', [])
        if not isinstance(invoice_entrypoint_records, list) or len(invoice_entrypoint_records) > 3000:
            raise Rejected('invalid-rows', 'upsert must be a list of at most 3000 records')
        if any(not isinstance(invoice_entrypoint, dict) for invoice_entrypoint in invoice_entrypoint_records):
            raise Rejected('invalid-rows', 'each row must be an object')
        entry_options = tuple(identifier(invoice_entrypoint.get('id'), 'id') for invoice_entrypoint in invoice_entrypoint_records)
        withdrawn = tuple(identifier(key, 'remove') for key in words(entry_request_body.get('remove', []), 'remove'))
        banned = tuple(identifier(key, 'ban') for key in words(entry_request_body.get('ban', []), 'ban'))
        all_ids = (*entry_options, *withdrawn, *banned)
        if len(all_ids) != len(set(all_ids)):
            raise Rejected('overlapping-publication', 'an identifier may appear only once in an amendment')
        entry_rules = object_value(entry_request_body.get('settings', {}), 'settings')
        if not all_ids and not entry_rules:
            raise Rejected('empty-publication', 'an amendment requires at least one change')
        if any(key.startswith('_') for key in entry_rules):
            raise Rejected('invalid-settings', 'internal settings are reserved')
        for invoice_entrypoint in invoice_entrypoint_records:
            if any(key.startswith('_') for key in invoice_entrypoint):
                raise Rejected('invalid-rows', 'internal row fields are reserved')
        return cls(integer(entry_request_body.get('base'), 'base'), identifier(entry_request_body.get('operation_id'), 'operation_id'),
                   tuple(invoice_entrypoint_records), withdrawn, banned, entry_rules)


def entry_fingerprint(value):
    return sha256(encode(value).encode()).hexdigest()
