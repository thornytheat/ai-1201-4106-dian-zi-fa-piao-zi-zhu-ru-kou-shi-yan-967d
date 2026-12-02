from invoice_entry.contracts import Rejected
from invoice_entry.exposure_breaker.observations import assignments, bucket

from tests.fixtures_local import CatalogCase

from invoice_entry.experiment_closure.contracts import (
    DUPLICATE_INVOICE, NO_EXPOSURE, NOT_EXPERIMENT, UNKNOWN_DECISION,
)

WIZARD = 'desk-wizard'
SCAN = 'desk-scan'
CLASSIC = 'desk-classic'


class ClosureCase(CatalogCase):
    def setUp(self):
        super().setUp()
        self.desk = self.portal.entry_registry
        self.closure = self.portal.closure_service
        self.layer, self.ranges = assignments(self.entry_edition.entry_rules)
        self.wizard_range = next(a for a in self.ranges if a[3] == 'wizard')
        self.scan_range = next(a for a in self.ranges if a[3] == 'scan')
        # 默认门槛降到 1，单臂样本判定在专门用例里再单独收紧。
        self.amend_entry(entry_rules={'closure_min_per_arm': 1,
                                      'closure_noninferiority_margin': 0.02,
                                      'closure_superiority_margin': 0.05})

    def visitors_in(self, allocation):
        lower, upper = allocation[0], allocation[1]
        for number in range(5000):
            visitor = f'closure-visitor-{number}'
            if lower <= bucket(self.layer, visitor) < upper:
                yield visitor

    def assign(self, visitor, request_id):
        return self.perform(request_id=request_id, options={'visitor': visitor})

    def expose(self, decision):
        return self.desk.exposure({'decision_id': decision['request_id'],
                                   'shown_at': self.entry_as_of})

    def complete(self, decision, invoice, entry, at=None):
        return self.closure.record_completion(
            {'decision_id': decision['request_id'], 'invoice_id': invoice,
             'entry_id': entry, 'recorded_at': at or self.entry_as_of})

    def assign_variant(self, allocation, variant, request_id):
        """在指定实验区间内找到真正落到目标变体的访客并完成分派。"""
        for number, visitor in enumerate(self.visitors_in(allocation)):
            decision = self.assign(visitor, f'{request_id}-probe-{number}')
            route = decision['experiment']
            if route.get('recordable') and route['variant'] == variant:
                return decision
        self.fail(f'找不到落到 {variant} 的访客')

    def drive(self, allocation, variant, count, entry_for, prefix, at=None):
        """产出 count 条指定变体的「分派→确认曝光→办结」完整链路。"""
        produced, decisions = 0, 0
        chosen = []
        for visitor in self.visitors_in(allocation):
            decision = self.assign(visitor, f'{prefix}-decision-{decisions}')
            decisions += 1
            route = decision['experiment']
            if not route.get('recordable') or route['variant'] != variant:
                continue
            self.assertTrue(self.expose(decision)['counted'])
            self.complete(decision, f'{prefix}-invoice-{produced}',
                          entry_for(decision), at)
            chosen.append(decision)
            produced += 1
            if produced == count:
                break
        if produced != count:
            self.fail(f'样本不足：需要 {count} 个 {variant}，只凑到 {produced}')
        return chosen[0]['experiment']['key'], chosen


class TestCompletionIntake(ClosureCase):

    def test_completion_without_confirmed_exposure_is_excluded(self):
        decision = self.assign_variant(self.wizard_range, 'wizard', 'no-exposure')
        self.assertTrue(decision['experiment']['recordable'])
        with self.assertRaises(Rejected) as failure:
            self.complete(decision, 'inv-no-exposure', WIZARD)
        self.assertEqual(failure.exception.code, NO_EXPOSURE)
        # 拒收必须留痕，便于对账。
        with self.desk.entry_connections.transaction() as db:
            reason = db.execute(
                'SELECT reason FROM completion_rejects WHERE invoice_id=?',
                ('inv-no-exposure',)).fetchone()
        self.assertEqual(reason[0], NO_EXPOSURE)

    def test_unknown_and_non_experimental_decisions_are_rejected(self):
        with self.assertRaises(Rejected) as failure:
            self.closure.record_completion(
                {'decision_id': 'never-issued', 'invoice_id': 'inv-x',
                 'entry_id': WIZARD, 'recorded_at': self.entry_as_of})
        self.assertEqual(failure.exception.code, UNKNOWN_DECISION)

        decision = self.perform(request_id='assisted', options={'assisted': True})
        self.assertFalse(decision['experiment']['recordable'])
        with self.assertRaises(Rejected) as failure:
            self.complete(decision, 'inv-assisted', CLASSIC)
        self.assertEqual(failure.exception.code, NOT_EXPERIMENT)

    def test_same_invoice_retrying_another_entry_counts_once(self):
        decision = self.assign_variant(self.wizard_range, 'wizard', 'dup')
        self.expose(decision)
        first = self.complete(decision, 'inv-dup', WIZARD)
        self.assertTrue(first['counted'])
        # 同一张发票换个入口再报，不重复计作办结，并回指首次受理的决策。
        retry = self.complete(decision, 'inv-dup', CLASSIC)
        self.assertFalse(retry['counted'])
        self.assertEqual(retry['reason'], DUPLICATE_INVOICE)
        self.assertEqual(retry['decision_id'], decision['request_id'])

    def test_unknown_succeeded_entry_is_refused(self):
        decision = self.assign_variant(self.wizard_range, 'wizard', 'bad-entry')
        self.expose(decision)
        with self.assertRaises(Rejected) as failure:
            self.complete(decision, 'inv-bad', 'desk-ghost')
        self.assertEqual(failure.exception.code, 'unknown-entry')

    def test_rejected_completion_does_not_poison_later_valid_one(self):
        # 先因无曝光被拒，补齐曝光后同发票应能正常计入（首次未真正落账）。
        decision = self.assign_variant(self.wizard_range, 'wizard', 'recover')
        with self.assertRaises(Rejected):
            self.complete(decision, 'inv-recover', WIZARD)
        self.expose(decision)
        accepted = self.complete(decision, 'inv-recover', WIZARD)
        self.assertTrue(accepted['counted'])


class TestClosureIssuance(ClosureCase):

    def test_closure_counts_only_confirmed_exposed_completions(self):
        key, _ = self.drive(self.wizard_range, 'wizard', 3, lambda d: WIZARD, 'exposed')
        report = self.closure.issue_closure({'experiment': key, 'closure_id': 'close-1'})
        self.assertEqual(report['sample']['eligible_completions'], 3)
        self.assertTrue(report['frozen'])
        self.assertEqual([f['basis'] for f in report['facets']], ['assigned', 'succeeded'])

    def test_late_completion_cannot_rewrite_an_issued_closure(self):
        key, _ = self.drive(self.wizard_range, 'wizard', 2, lambda d: WIZARD, 'late')
        request = {'experiment': key, 'closure_id': 'close-frozen'}
        first = self.closure.issue_closure(request)

        # 结项单签发后才到达的办结。
        late = self.assign_variant(self.wizard_range, 'wizard', 'late-arrival')
        self.expose(late)
        self.complete(late, 'late-invoice', WIZARD, at=self.entry_as_of + 10)

        again = self.closure.issue_closure(request)
        self.assertEqual(again, first)
        self.assertEqual(again['sample']['eligible_completions'], 2)

    def test_crossover_is_attributed_differently_by_the_two_bases(self):
        # 新增一个 control 变体入口，作为「转回旧入口才开成」的落点。
        self.portal.entry_registry.publish({
            'base': 2, 'operation_id': 'add-legacy-entry', 'remove': [],
            'upsert': [{
                'id': 'desk-legacy', 'channel': 'desk-legacy', 'area': 'merchant',
                'client_family': 'invoice_entry-office', 'variant': 'control',
                'entry_status': 'open', 'experiment_safe': True, 'group_supported': True,
                'cohorts': ['general'], 'cohort_denies': [],
                'invoice_entrypoint_group': 'legacy',
                'invoice_entrypoint_terms': ['e invoice'],
                'invoice_entrypoint_facets': ['digital receipt'],
                'invoice_entrypoint_publisher': 'operations',
                'invoice_entrypoint_live_from': 1796013600,
                'invoice_entrypoint_live_until': 1796121600,
                'receipt_caption': 'Legacy', 'target': '/invoice/desk-legacy',
                'receipt_success_pct': 90.0, 'latency_budget_ms': 300.0,
                'minimum_app_build': 10.0, 'support_wait_sec': 20.0, 'steps': 1,
                'default_walk_m': 10, 'maximum_booking_age': 7776000,
                'plan_checkout_batch': 'readings-1',
                'plan_checkout_updated_at': self.entry_as_of,
            }],
        })
        key, decisions = self.drive(self.wizard_range, 'wizard', 3, lambda d: WIZARD, 'legit')
        # 对照侧也有曝光与办成，保证两臂都能算率。
        self.drive(self.wizard_range, 'control', 2, lambda d: CLASSIC, 'legit-ctrl')
        # 一个被分到新入口的访客最终在旧入口开成（用全新发票走跨入口）。
        switched = self.assign_variant(self.wizard_range, 'wizard', 'switch')
        self.expose(switched)
        self.complete(switched, 'switch-invoice', 'desk-legacy')

        report = self.closure.issue_closure({'experiment': key, 'closure_id': 'close-cross'})
        self.assertEqual(report['crossover']['challenger_assigned_finished_on_control'], 1)
        self.assertEqual(report['crossover']['entries'], {'desk-legacy': 1})
        facets = {f['basis']: f for f in report['facets']}
        # ITT（assigned）把跨入口办成记在 challenger；PP（succeeded）记在 control。
        self.assertEqual(facets['assigned']['challenger']['completions'], 4)
        self.assertEqual(facets['succeeded']['challenger']['completions'], 3)
        self.assertEqual(facets['succeeded']['control']['completions'], 3)
        # 两种口径的差值都应可对账。
        self.assertIn('challenger_minus_control', facets['assigned'])
        self.assertIn('challenger_minus_control', facets['succeeded'])

    def test_hold_when_sample_is_below_minimum_per_arm(self):
        key, _ = self.drive(self.wizard_range, 'wizard', 2, lambda d: WIZARD, 'small')
        current = self.portal.entry_registry.current_entry()
        self.amend_entry(entry_edition_id=current, operation_id='raise-min-per-arm',
                         entry_rules={'closure_min_per_arm': 50})
        report = self.closure.issue_closure({'experiment': key, 'closure_id': 'hold-case'})
        self.assertEqual(report['decision'], 'hold')
        self.assertIn('insufficient-sample', report['reasons'])

    def test_hold_when_rates_land_in_the_indifference_zone(self):
        # 同一实验内 challenger 与 control 都有曝光与办成，两侧办成率相同（均 100%），
        # 差值 0 既没跌破非劣效底线，也没达到超效阈值 → 继续观察。
        key, _ = self.drive(self.wizard_range, 'wizard', 4, lambda d: WIZARD, 'win-ch')
        self.drive(self.wizard_range, 'control', 4, lambda d: CLASSIC, 'win-ctrl')
        report = self.closure.issue_closure({'experiment': key, 'closure_id': 'indifferent'})
        self.assertEqual(report['decision'], 'hold')
        self.assertIn('uplift-within-indifference-zone', report['reasons'])

    def test_retain_on_clear_superiority(self):
        # challenger 全部办成；control 有曝光但无办成 → 差值达到超效阈值。
        key, _ = self.drive(self.wizard_range, 'wizard', 4, lambda d: WIZARD, 'sup-ch')
        self.drive(self.wizard_range, 'control', 4, lambda d: CLASSIC, 'sup-ctrl')
        # 把 control 的办结撤成「曝光但未办成」：直接删掉对应办结行。
        with self.desk.entry_connections.transaction(write=True) as db:
            db.execute("DELETE FROM completions WHERE succeeded_entry=?", (CLASSIC,))
        report = self.closure.issue_closure({'experiment': key, 'closure_id': 'sup-case'})
        self.assertEqual(report['decision'], 'retain')
        self.assertIn('challenger-shows-superior-uplift', report['reasons'])

    def test_retire_when_challenger_materially_underperforms(self):
        # control 全部办成；challenger 有曝光但无办成 → 差值跌破非劣效底线。
        key, _ = self.drive(self.wizard_range, 'control', 4, lambda d: CLASSIC, 'ret-ctrl')
        self.drive(self.wizard_range, 'wizard', 4, lambda d: WIZARD, 'ret-ch')
        with self.desk.entry_connections.transaction(write=True) as db:
            db.execute("DELETE FROM completions WHERE succeeded_entry=?", (WIZARD,))
        report = self.closure.issue_closure({'experiment': key, 'closure_id': 'retire-case'})
        self.assertEqual(report['decision'], 'retire')
        self.assertIn('challenger-below-noninferiority-floor', report['reasons'])

    def test_closure_id_is_idempotent_and_cutoff_excludes_late_rows(self):
        key, _ = self.drive(self.wizard_range, 'wizard', 2, lambda d: WIZARD, 'cutoff')
        request = {'experiment': key, 'closure_id': 'cutoff-case',
                   'cutoff_at': self.entry_as_of}
        first = self.closure.issue_closure(request)
        late = self.assign_variant(self.wizard_range, 'wizard', 'after-cutoff')
        self.expose(late)
        self.complete(late, 'after-cutoff-invoice', WIZARD, at=self.entry_as_of + 100)
        second = self.closure.issue_closure(request)
        self.assertEqual(second, first)
        self.assertEqual(second['cutoff_at'], self.entry_as_of)
        self.assertEqual(second['sample']['eligible_completions'], 2)

    def test_unknown_experiment_is_rejected(self):
        with self.assertRaises(Rejected) as failure:
            self.closure.issue_closure(
                {'experiment': 'ghost-trial:deadbeef000000000000', 'closure_id': 'c1'})
        self.assertEqual(failure.exception.code, 'unknown-experiment')
