from collections import defaultdict
from contextlib import contextmanager, closing
from pathlib import Path
import sqlite3

from ..contracts import Rejected, InvoiceEntrypointEdition, decode, encode


SCHEMA = """
CREATE TABLE IF NOT EXISTS revisions (
  number INTEGER PRIMARY KEY, parent INTEGER, settings TEXT NOT NULL, action TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS index_rows (
  revision INTEGER NOT NULL, item TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(revision,item)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS postings (
  revision INTEGER NOT NULL, term TEXT NOT NULL, item TEXT NOT NULL, occurrences INTEGER NOT NULL,
  PRIMARY KEY(revision,term,item)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS postings_by_item ON postings(revision,item);
CREATE TABLE IF NOT EXISTS revoked (item TEXT PRIMARY KEY, revision INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS authority (item TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS operations (
  token TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, response TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decisions (
  token TEXT PRIMARY KEY, owner TEXT NOT NULL, fingerprint TEXT NOT NULL,
  revision INTEGER NOT NULL, head INTEGER NOT NULL, response TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS exposures (
  decision TEXT PRIMARY KEY, experiment TEXT NOT NULL, variant TEXT NOT NULL, shown_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS exposure_clock ON exposures(experiment,shown_at);
CREATE TABLE IF NOT EXISTS experiment_latches (experiment TEXT PRIMARY KEY, tripped_at INTEGER NOT NULL);
-- 开票办结：一张发票只保留第一条有效办结（invoice_id 唯一）。
CREATE TABLE IF NOT EXISTS completions (
  invoice_id TEXT PRIMARY KEY, decision TEXT NOT NULL, experiment TEXT NOT NULL,
  assigned_variant TEXT NOT NULL, succeeded_entry TEXT NOT NULL, recorded_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS completion_clock ON completions(experiment,recorded_at);
-- 被拒收的办结留痕，便于对账（确认曝光缺失、重复发票等）。
CREATE TABLE IF NOT EXISTS completion_rejects (
  invoice_id TEXT NOT NULL, decision TEXT, reason TEXT NOT NULL, recorded_at INTEGER NOT NULL
);
-- 结项单：签发即冻结，迟到数据不得改写；快照与判定原因一并落盘。
CREATE TABLE IF NOT EXISTS closure_documents (
  closure_id TEXT PRIMARY KEY, experiment TEXT NOT NULL,
  cutoff_at INTEGER NOT NULL, issued_at INTEGER NOT NULL, document TEXT NOT NULL
);
INSERT OR IGNORE INTO revisions VALUES (0, NULL, '{}', 'initial');
"""


class Connections:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript(SCHEMA)

    def connect(self):
        return sqlite3.connect(self.path, timeout=5, isolation_level=None)

    @contextmanager
    def transaction(self, write=False):
        with closing(self.connect()) as db:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise


def tip(db):
    return db.execute('SELECT MAX(number) FROM revisions').fetchone()[0]


def entry_policy_at(db, entry_number):
    invoice_entrypoint = db.execute('SELECT settings FROM revisions WHERE number=?', (entry_number,)).fetchone()
    if invoice_entrypoint is None:
        raise Rejected('unknown-revision', 'The requested revision does not exist', 404)
    return decode(invoice_entrypoint[0])


def copy_entry_index(db, source, entry_target):
    db.execute('INSERT INTO index_rows SELECT ?,item,payload FROM index_rows WHERE revision=?', (entry_target, source))
    db.execute('INSERT INTO postings SELECT ?,term,item,occurrences FROM postings WHERE revision=?', (entry_target, source))


def replace_record(db, entry_version, entry_record, entry_tokenizer):
    key = entry_record['id']
    drop_record(db, entry_version, key)
    entry_request_body = entry_record | {'_revision': entry_version}
    db.execute('INSERT INTO index_rows VALUES (?,?,?)', (entry_version, key, encode(entry_request_body)))
    db.execute('INSERT OR REPLACE INTO authority VALUES (?,?)', (key, encode(entry_request_body)))
    db.executemany('INSERT INTO postings VALUES (?,?,?,?)',
                   ((entry_version, word, key, count) for word, count in entry_tokenizer(entry_request_body).items()))


def drop_record(db, entry_version, key):
    db.execute('DELETE FROM index_rows WHERE revision=? AND item=?', (entry_version, key))
    db.execute('DELETE FROM postings WHERE revision=? AND item=?', (entry_version, key))


def open_entry_release(db, entry_requested=None):
    entry_head_version = tip(db)
    entry_number = entry_head_version if entry_requested is None else entry_requested
    entry_rules = entry_policy_at(db, entry_number)
    records = db.execute("""
        SELECT item,payload FROM index_rows
        WHERE revision=? AND item NOT IN (SELECT item FROM revoked)
        ORDER BY item
    """, (entry_number,))
    invoice_entrypoint_records = tuple(decode(entry_request_body) for _, entry_request_body in records)
    entry_terms = defaultdict(dict)
    for word, key, count in db.execute("""
        SELECT term,item,occurrences FROM postings
        WHERE revision=? AND item NOT IN (SELECT item FROM revoked)
        ORDER BY term,item
    """, (entry_number,)):
        entry_terms[word][key] = count
    owners = {key: decode(entry_request_body) for key, entry_request_body in db.execute('SELECT item,payload FROM authority')}
    return InvoiceEntrypointEdition(entry_number, entry_head_version, entry_rules, invoice_entrypoint_records, dict(entry_terms), owners, entry_rules if entry_number == entry_head_version else entry_policy_at(db, entry_head_version))
