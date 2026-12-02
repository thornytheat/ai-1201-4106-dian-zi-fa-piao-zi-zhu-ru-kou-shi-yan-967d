from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import json

from tests.fixtures_local import CatalogCase
from invoice_entry.server import Credentials, make_server


class TestLiveWorkflow(CatalogCase):
    def setUp(self):
        super().setUp()
        authority = Credentials('runtime-proof-key', ())
        self.http = make_server(self.portal, credentials=authority)
        thread = Thread(target=self.http.serve_forever, kwargs={'poll_interval':.01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.origin = f'http://127.0.0.1:{self.http.server_port}'

    def call(self, path, data=None, credential=None):
        headers = {'Content-Type': 'application/json'} if data is not None else {}
        if credential:
            headers['Authorization'] = 'Bearer ' + credential
        entry_payload = None if data is None else json.dumps(data).encode()
        request = Request(self.origin + path, data=entry_payload, headers=headers)
        try:
            entry_result = urlopen(request, timeout=3)
        except HTTPError as error:
            entry_result = error
        with entry_result:
            return entry_result.status, json.load(entry_result)

    def test_route_catalog_matches_dispatcher(self):
        status, inventory = self.call('/routes')
        self.assertEqual(status, 200)
        self.assertIn('/api/invoice/entry', inventory['routes']['POST'])
        self.assertEqual(self.call('/healthz')[1]['release'], 1)

    def test_publications_require_authorization(self):
        update = self.sample['incident']
        status, denied = self.call('/api/releases', update)
        self.assertEqual((status, denied['error']), (403, 'operator-required'))
        status, entry_published_at = self.call('/api/releases', update, 'runtime-proof-key')
        self.assertEqual((status, entry_published_at['revision']), (200, 2))

    def test_live_workflow_uses_new_versions_and_recovers(self):
        normal = self.call('/api/invoice/entry', self.entry_request_body())[1]
        self.portal.entry_registry.publish(self.sample['incident'])
        stale = self.call('/api/invoice/entry', self.entry_request_body())[1]
        rollback = {'base': 2, 'to': 1, 'operation_id': 'restore-feed'}
        self.assertEqual(200, self.call('/api/rollbacks', rollback, 'runtime-proof-key')[0])
        restored = self.call('/api/invoice/entry', self.entry_request_body())[1]
        self.assertEqual([normal['state'], stale['state'], restored['state']],
                         [self.sample['expected'][key] for key in ('normal','degraded','recovered')])
        self.assertEqual([1,2,3], [receipt['release'] for receipt in (normal, stale, restored)])

    def test_malformed_json_and_unknown_auth_have_structured_errors(self):
        status, rejected = self.call('/api/invoice/entry', self.entry_request_body(), 'incorrect')
        self.assertEqual((status, rejected['error']), (401, 'invalid-token'))
        connection = HTTPConnection('127.0.0.1', self.http.server_port, timeout=3)
        self.addCleanup(connection.close)
        connection.request('POST', '/api/invoice/entry', body=b'{"at": 1, "at": 2}', headers={'Content-Type': 'application/json'})
        report = connection.getresponse()
        self.assertEqual(report.status, 400)
        self.assertEqual(json.load(report)['error'], 'duplicate-field')
        connection.request('POST', '/api/invoice/entry', body=b'{"at": 1e309}', headers={'Content-Type': 'application/json'})
        overflow = connection.getresponse()
        self.assertEqual(overflow.status, 400)
        self.assertEqual(json.load(overflow)['error'], 'invalid-number')

    def test_concurrent_search_retries_share_one_persisted_receipt(self):
        entry_payload = self.entry_request_body(request_id='concurrent-request')
        with ThreadPoolExecutor(max_workers=3) as workers:
            replies = list(workers.map(lambda _: self.call('/api/invoice/entry', entry_payload), range(3)))
        self.assertEqual([status for status, _ in replies], [200,200,200])
        self.assertEqual(replies[0][1], replies[1][1])
        self.assertEqual(replies[0][1], replies[2][1])

    def test_closure_endpoints_require_operator_and_freeze_documents(self):
        from invoice_entry.exposure_breaker.observations import assignments, bucket
        rules = self.entry_edition.entry_rules
        layer, ranges = assignments(rules)
        wizard_range = next(a for a in ranges if a[3] == 'wizard')

        def find_decision(variant):
            # 独立访客前缀，避免与熔断用例共享确定性访客名空间。
            for number in range(3000):
                visitor = f'zz-http-closure-{number}'
                if not (wizard_range[0] <= bucket(layer, visitor) < wizard_range[1]):
                    continue
                status, decision = self.call('/api/invoice/entry',
                                             self.entry_request_body(request_id=f'zz-http-d-{number}',
                                                                     options={'visitor': visitor}))
                self.assertEqual(status, 200)
                route = decision['experiment']
                if route.get('recordable') and route['variant'] == variant:
                    return decision
            self.fail('no suitable visitor')

        decision = find_decision('wizard')
        # 未确认曝光前报办结 → 422 no-confirmed-exposure。
        completion = {'decision_id': decision['request_id'], 'invoice_id': 'http-inv-1',
                      'entry_id': 'desk-wizard', 'recorded_at': self.entry_as_of}
        status, denied = self.call('/api/completions', completion, 'runtime-proof-key')
        self.assertEqual((status, denied['error']), (422, 'no-confirmed-exposure'))
        # 无操作员凭据 → 403。
        self.assertEqual(self.call('/api/completions', completion)[0], 403)

        status, exposed = self.call('/api/exposures',
                                    {'decision_id': decision['request_id'],
                                     'shown_at': self.entry_as_of}, 'runtime-proof-key')
        self.assertEqual((status, exposed['counted']), (200, True))
        status, accepted = self.call('/api/completions', completion, 'runtime-proof-key')
        self.assertEqual((status, accepted['counted']), (200, True))

        closure_request = {'experiment': decision['experiment']['key'], 'closure_id': 'http-close-1'}
        status, first = self.call('/api/closures', closure_request, 'runtime-proof-key')
        self.assertEqual(status, 200)
        self.assertTrue(first['frozen'])
        # 同一 closure_id 重放，结项单原样返回。
        status, again = self.call('/api/closures', closure_request, 'runtime-proof-key')
        self.assertEqual(status, 200)
        self.assertEqual(again, first)

    def test_actual_exposure_counts_trip_and_latch_breaker(self):
        from invoice_entry.exposure_breaker.observations import assignments, bucket

        desk = self.portal.entry_registry
        entry_rules = self.entry_edition.entry_rules
        layer, entry_ranges = assignments(entry_rules)
        first = entry_ranges[0]
        _, _, trial, challenger, _ = first
        visitors = (f'customer-{value}' for value in range(600))
        entry_chosen = [(n, visitor) for n, visitor in enumerate(visitors)
                  if first[0] <= bucket(layer, visitor) < first[1]]
        logged = 0
        for entry_number, visitor in entry_chosen:
            entry_decision = self.perform(request_id=f'experiment-{entry_number}', options={'visitor': visitor})
            route = entry_decision['experiment']
            if route['variant'] != challenger or not route['recordable']:
                continue
            details = {'decision_id': entry_decision['request_id'], 'shown_at': self.entry_as_of}
            self.assertTrue(desk.exposure(details)['counted'])
            self.assertFalse(desk.exposure(details)['counted'])
            logged += 1
            if logged == entry_rules['breaker_min_events']:
                break
        self.assertEqual(logged, entry_rules['breaker_min_events'])
        probe = entry_chosen[0][1]
        trip = self.perform(options={'visitor': probe})['experiment']
        self.assertEqual(trip['trial'], trial)
        self.assertEqual(trip['reason'], 'ratio-breaker')
        self.assertFalse(trip['recordable'])
        after_window = self.perform(entry_as_of=self.entry_as_of + entry_rules['exposure_window'] + 1, options={'visitor': probe})['experiment']
        self.assertEqual(after_window['reason'], 'ratio-breaker')
        current_entry = self.amend_entry(entry_rules={'experiment_epoch': entry_rules['experiment_epoch'] + 1})
        self.assertEqual(current_entry['revision'], 2)
        reopened = self.perform(options={'visitor': probe})['experiment']
        self.assertEqual(reopened['reason'], 'assigned')
        self.assertNotEqual(reopened['key'], trip['key'])
