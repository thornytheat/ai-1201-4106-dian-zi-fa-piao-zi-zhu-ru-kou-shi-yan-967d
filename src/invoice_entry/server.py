from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import sqlite3
from urllib.parse import urlparse
from secrets import compare_digest

from .contracts import InvoiceEntrypointReader, Rejected, decode, encode, identifier, words
from .portal import ENTRY_LOOKUP, ENTRY_EXPOSURE_ENABLED
from .experiment_closure.contracts import CLOSURE_PATH, COMPLETION_PATH

ENTRY_PUBLISH, ENTRY_REVERT, EXPOSURE_PATH = '/api/releases', '/api/rollbacks', '/api/exposures'


class Credentials:
    def __init__(self, operator, readers):
        self.key = operator
        self.staff = readers

    @classmethod
    def from_environment(cls):
        key = os.environ.get('SERVICE_ADMIN_KEY', '')
        entries = decode(os.environ.get('SERVICE_ACCOUNTS') or '{}')
        if not isinstance(entries, dict):
            raise ValueError('SERVICE_ACCOUNTS must hold a credential map')
        staff = []
        for entry_token, account in entries.items():
            if not entry_token or not entry_token.isascii() or entry_token == key or not isinstance(account, dict):
                raise ValueError('invalid reader credentials')
            staff.append((entry_token, InvoiceEntrypointReader(identifier(account.get('subject'), 'subject'), words(account.get('roles', []), 'roles'))))
        if not key.isascii():
            raise ValueError('operator credentials must be ASCII')
        return cls(key, tuple(staff))

    def user(self, headers):
        entries = headers.get_all('Authorization', [])
        if not entries:
            return InvoiceEntrypointReader()
        scheme, _, entry_token = entries[0].partition(' ')
        if len(entries) == 1 and scheme.casefold() == 'bearer' and entry_token and entry_token.isascii():
            if self.key and compare_digest(self.key, entry_token):
                return InvoiceEntrypointReader('catalog-publisher', ('public',), True)
            for key, person in self.staff:
                if compare_digest(entry_token, key):
                    return person
        raise Rejected('invalid-token', 'Bearer credentials did not match', HTTPStatus.UNAUTHORIZED)


def routes():
    writer = [ENTRY_PUBLISH, ENTRY_REVERT]
    if ENTRY_EXPOSURE_ENABLED:
        writer += [EXPOSURE_PATH]
    writer += [COMPLETION_PATH, CLOSURE_PATH]
    return {'GET': ['/healthz', '/routes'], 'POST': [ENTRY_LOOKUP, *writer]}


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, engine, access, **kwargs):
        self.engine, self.access = engine, access
        super().__init__(*args, **kwargs)

    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def entry_request_body(self):
        lengths = self.headers.get_all('Content-Length', [])
        if len(lengths) != 1 or self.headers.get('Transfer-Encoding'):
            raise Rejected('body-length-required', 'Provide one explicit message length', 411)
        entry_number = lengths[0]
        if not entry_number.isascii() or not entry_number.isdecimal():
            raise Rejected('invalid-body-length', 'Use an unsigned byte count', 400)
        size = int(entry_number)
        if not 0 < size <= 2_097_152:
            raise Rejected('body-too-large', 'Catalog requests are limited to 2 MiB', 413)
        if self.headers.get_content_type() != 'application/json':
            raise Rejected('json-required', 'Only application/json is supported', 415)
        data = self.rfile.read(size)
        try:
            if len(data) != size:
                raise ValueError('short message')
            return decode(data.decode())
        except Rejected:
            raise
        except (ValueError, RecursionError) as invalid:
            raise Rejected('invalid-json', 'Request must be one complete UTF-8 JSON value', 400) from invalid

    def render(self, document, status):
        entry_response = encode(document).encode()
        self.send_response_only(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(entry_response)))
        self.end_headers()
        self.wfile.write(entry_response)

    def entry_response(self, actions):
        uri = urlparse(self.path).path
        try:
            action = actions.get(uri)
            if action is None:
                raise Rejected('unknown-route', 'No handler is registered for this path', 404)
            actor = self.access.user(self.headers)
            self.render(action(actor), 200)
        except Rejected as denied:
            self.render(dict(error=denied.code, message=str(denied)), denied.status)
        except TimeoutError:
            self.render(dict(error='request-timeout', message='The request took too long'), 408)
        except sqlite3.OperationalError as failure:
            if failure.sqlite_errorcode not in {sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_BUSY}:
                raise
            self.render(dict(error='database-busy', message='Retry with the previous operation identifier'), 503)

    def do_GET(self):
        self.entry_response({'/healthz': lambda _: self.engine.health(), '/routes': lambda _: {'routes': routes()}})

    def do_POST(self):
        actions = {ENTRY_LOOKUP: lambda reader: self.engine.search(self.entry_request_body(), reader)}
        mutations = {ENTRY_PUBLISH: self.engine.entry_registry.publish, ENTRY_REVERT: self.engine.entry_registry.rollback}
        if ENTRY_EXPOSURE_ENABLED:
            mutations[EXPOSURE_PATH] = self.engine.entry_registry.exposure
        mutations[COMPLETION_PATH] = self.engine.closure_service.record_completion
        mutations[CLOSURE_PATH] = self.engine.closure_service.issue_closure
        for resource, command in mutations.items():
            actions[resource] = partial(self.mutate, command)
        self.entry_response(actions)

    def mutate(self, command, entry_principal):
        if not entry_principal.administrator:
            raise Rejected('operator-required', 'Operator access is needed to change the ledger', 403)
        return command(self.entry_request_body())


def make_server(portal, host='127.0.0.1', port=0, credentials=None):
    access = Credentials.from_environment() if credentials is None else credentials
    transport = partial(Handler, engine=portal, access=access)
    return ThreadingHTTPServer((host, port), transport)
