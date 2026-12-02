from dataclasses import dataclass

from ..contracts import Rejected, decode, encode, identifier, integer, object_value
from .contracts import InvoiceEntrypointAmendment, entry_fingerprint
from .index_storage import Connections, drop_record, copy_entry_index, open_entry_release, replace_record, entry_policy_at, tip


@dataclass(frozen=True)
class InvoiceEntrypointTraffic:
    db: object

    def entry_counts(self, experiment, since, until):
        entry_result = self.db.execute(
            'SELECT variant,COUNT(*) FROM exposures WHERE experiment=? AND shown_at>=? AND shown_at<=? GROUP BY variant',
            (experiment, since, until),
        )
        return dict(entry_result)

    def frozen(self, experiment, entry_as_of):
        invoice_entrypoint = self.db.execute('SELECT tripped_at FROM experiment_latches WHERE experiment=?', (experiment,)).fetchone()
        return invoice_entrypoint is not None and invoice_entrypoint[0] <= entry_as_of

    def freeze(self, experiment, entry_as_of):
        self.db.execute('INSERT INTO experiment_latches VALUES (?,?) '
                        'ON CONFLICT(experiment) DO UPDATE SET tripped_at=MIN(tripped_at,excluded.tripped_at)',
                        (experiment, entry_as_of))


def check_entry_base(expected_entry_version, current_entry):
    if expected_entry_version != current_entry:
        raise Rejected('stale-base', f'amendment based on {expected_entry_version}; current revision is {current_entry}', 409)


def previous_operation(db, entry_token, digest):
    invoice_entrypoint = db.execute('SELECT fingerprint,response FROM operations WHERE token=?', (entry_token,)).fetchone()
    if invoice_entrypoint is not None and invoice_entrypoint[0] != digest:
        raise Rejected('operation-id-in-use', 'operation_id was used for a different change', 409)
    return decode(invoice_entrypoint[1]) if invoice_entrypoint else None


class InvoiceEntrypointRegister:
    def __init__(self, path, entry_tokenizer, *, retire_invoice_entrypoint_withdrawals=False, validate=None):
        self.entry_connections = Connections(path)
        self.entry_tokenizer = entry_tokenizer
        self.retire_invoice_entrypoint_withdrawals = retire_invoice_entrypoint_withdrawals
        self.validate = validate

    def current_entry(self):
        with self.entry_connections.transaction() as db:
            return tip(db)

    def entry_snapshot(self, entry_edition_id=None):
        with self.entry_connections.transaction() as db:
            return open_entry_release(db, entry_edition_id)

    def publish(self, entry_request_body):
        change = InvoiceEntrypointAmendment.from_body(entry_request_body)
        digest = entry_fingerprint(['publish', entry_request_body])
        with self.entry_connections.transaction(write=True) as db:
            repeated = previous_operation(db, change.operation_id, digest)
            if repeated is not None:
                return repeated
            current_entry = tip(db)
            check_entry_base(change.entry_version, current_entry)
            entry_number = current_entry + 1
            for invoice_entrypoint in change.upserts:
                if db.execute('SELECT 1 FROM revoked WHERE item=?', (invoice_entrypoint['id'],)).fetchone():
                    raise Rejected('record-revoked', 'a permanently withdrawn identifier cannot be reused', 409)
            entry_rules = entry_policy_at(db, current_entry) | change.entry_rules
            if self.validate is not None:
                self.validate(entry_rules)
            copy_entry_index(db, current_entry, entry_number)
            for invoice_entrypoint in change.upserts:
                replace_record(db, entry_number, invoice_entrypoint, self.entry_tokenizer)
            for key in (*change.withdrawals, *change.revocations):
                drop_record(db, entry_number, key)
            retire = (*change.revocations, *change.withdrawals) if self.retire_invoice_entrypoint_withdrawals else change.revocations
            db.executemany('INSERT OR IGNORE INTO revoked VALUES (?,?)', ((key, entry_number) for key in retire))
            entry_counts = {'upserted': len(change.upserts), 'withdrawn': len(change.withdrawals), 'retired': len(retire)}
            db.execute('INSERT INTO revisions VALUES (?,?,?,?)', (entry_number, current_entry, encode(entry_rules), 'publish'))
            return self._operation(db, change.operation_id, digest, entry_number, current_entry, entry_counts)

    def rollback(self, entry_request_body):
        entry_request_body = object_value(entry_request_body, 'rollback')
        if set(entry_request_body) != {'base', 'operation_id', 'to'}:
            raise Rejected('invalid-rollback', 'rollback requires base, operation_id and to')
        entry_operation = identifier(entry_request_body['operation_id'], 'operation_id')
        base = integer(entry_request_body['base'], 'base')
        entry_target = integer(entry_request_body['to'], 'to', 1)
        digest = entry_fingerprint(['rollback', entry_request_body])
        with self.entry_connections.transaction(write=True) as db:
            repeated = previous_operation(db, entry_operation, digest)
            if repeated is not None:
                return repeated
            open_entry_transaction = tip(db)
            check_entry_base(base, open_entry_transaction)
            entry_rules = entry_policy_at(db, entry_target)
            if entry_target >= open_entry_transaction:
                raise Rejected('invalid-rollback', 'rollback requires an earlier revision')
            next_entry_version = open_entry_transaction + 1
            copy_entry_index(db, entry_target, next_entry_version)
            db.execute('INSERT INTO revisions VALUES (?,?,?,?)', (next_entry_version, entry_target, encode(entry_rules), 'rollback'))
            return self._operation(db, entry_operation, digest, next_entry_version, entry_target, {'rollback_from': open_entry_transaction})

    @staticmethod
    def _operation(db, entry_token, digest, entry_number, parent, details):
        entry_response = {'revision': entry_number, 'parent': parent} | details
        db.execute('INSERT INTO operations VALUES (?,?,?)', (entry_token, digest, encode(entry_response)))
        return entry_response

    def decide(self, invoice_client_need, entry_request_body, evaluate_entry):
        owner = invoice_client_need.actor.owner_key
        entry_payload = entry_fingerprint(entry_request_body)
        with self.entry_connections.transaction(write=True) as db:
            entry_edition = open_entry_release(db, invoice_client_need.entry_edition_id)
            if not entry_edition.entry_edition_id:
                raise Rejected('catalog-empty', 'load a publication first', 503)
            prior_entry_entry = db.execute('SELECT owner,fingerprint,head,response FROM decisions WHERE token=?',
                                  (invoice_client_need.entry_token,)).fetchone()
            if prior_entry_entry:
                if prior_entry_entry[:3] != (owner, entry_payload, entry_edition.entry_head_version):
                    raise Rejected('decision-id-in-use', 'choose a new request_id', 409)
                return decode(prior_entry_entry[3])
            prior_entry_receipt = None
            if invoice_client_need.previous:
                invoice_entrypoint = db.execute('SELECT response FROM decisions WHERE token=? AND owner=?',
                                 (invoice_client_need.previous, owner)).fetchone()
                prior_entry_receipt = decode(invoice_entrypoint[0]) if invoice_entrypoint else None
            entry_reply = evaluate_entry(entry_edition, InvoiceEntrypointTraffic(db), prior_entry_receipt)
            db.execute('INSERT INTO decisions VALUES (?,?,?,?,?,?)',
                       (invoice_client_need.entry_token, owner, entry_payload, entry_edition.entry_edition_id, entry_edition.entry_head_version, encode(entry_reply)))
        return entry_reply

    def exposure(self, entry_request_body):
        entry_entry = object_value(entry_request_body, 'exposure')
        if set(entry_entry) != {'decision_id', 'shown_at'}:
            raise Rejected('invalid-exposure', 'exposure requires decision_id and shown_at')
        entry_token = identifier(entry_entry['decision_id'], 'decision_id')
        time = integer(entry_entry['shown_at'], 'shown_at')
        with self.entry_connections.transaction(write=True) as db:
            invoice_entrypoint = db.execute('SELECT response,head FROM decisions WHERE token=?', (entry_token,)).fetchone()
            if not invoice_entrypoint:
                raise Rejected('unknown-decision', 'no matching assignment exists', 404)
            saved = db.execute('SELECT shown_at FROM exposures WHERE decision=?', (entry_token,)).fetchone()
            if saved is not None:
                if saved[0] != time:
                    raise Rejected('exposure-time-conflict', 'timestamp differs from acknowledged exposure', 409)
                return {'decision_id': entry_token, 'counted': False}
            entry_response = decode(invoice_entrypoint[0])
            assignment = entry_response.get('experiment', {})
            if invoice_entrypoint[1] != tip(db) or not assignment.get('recordable'):
                raise Rejected('assignment-inactive', 'the assignment cannot accept exposures', 409)
            if not entry_response['at'] <= time <= entry_response['at'] + 1800:
                raise Rejected('exposure-time-conflict', 'exposure is outside the assignment window')
            db.execute('INSERT INTO exposures VALUES (?,?,?,?)', (entry_token, assignment['key'], assignment['variant'], time))
        return {'decision_id': entry_token, 'counted': True}
