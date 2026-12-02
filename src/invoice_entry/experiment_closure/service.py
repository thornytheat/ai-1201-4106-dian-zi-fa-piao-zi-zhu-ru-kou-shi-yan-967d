"""实验结项服务。

负责三件事：

1. 受理开票办结，并执行「确认曝光」闸口与发票去重；
2. 按首次分派（ITT）与实际开成入口（PP）两套口径计算办成率；
3. 签发不可变的结项单，迟到办结不能改写已签发的结论。
"""

from collections import Counter

from ..contracts import Rejected, decode, encode
from ..invoice_rollouts.index_storage import Connections, entry_policy_at, tip
from .contracts import (
    ArmRate, ClosureFacet, ClosureRequest, ClosureThresholds, CompletionClaim,
    DUPLICATE_INVOICE, NO_EXPOSURE, NOT_EXPERIMENT, RETAIN, RETIRE, HOLD,
    UNKNOWN_DECISION, quantize_rate,
)

CONTROL = 'control'


class ExperimentClosureService:
    def __init__(self, path):
        self.connections = Connections(path)

    # ------------------------------------------------------------------ 办结

    def record_completion(self, body):
        claim = CompletionClaim.from_body(body)
        digest = encode(['completion', body])
        rejection = None
        with self.connections.transaction(write=True) as db:
            # 同一张发票只认第一次有效办结；换入口重试不重复计作办结。
            existing = db.execute(
                'SELECT decision FROM completions WHERE invoice_id=?', (claim.invoice_id,)
            ).fetchone()
            if existing is not None:
                return {'invoice_id': claim.invoice_id, 'counted': False,
                        'reason': DUPLICATE_INVOICE, 'decision_id': existing[0]}

            row = db.execute(
                'SELECT response,head FROM decisions WHERE token=?', (claim.decision_id,)
            ).fetchone()
            if row is None:
                rejection = (UNKNOWN_DECISION, 'no matching assignment exists', 404)
            else:
                response = decode(row[0])
                experiment = response.get('experiment', {})
                if not experiment.get('recordable') or not experiment.get('key'):
                    rejection = (NOT_EXPERIMENT, 'the assignment is not a recordable experiment lane', 409)
                elif db.execute('SELECT 1 FROM exposures WHERE decision=?',
                                (claim.decision_id,)).fetchone() is None:
                    # 找不到确认过的实验曝光，本次办结不计入结项。
                    rejection = (NO_EXPOSURE, 'the assignment has no confirmed exposure', 422)
                else:
                    self._assert_known_entry(db, claim.succeeded_entry)
                    db.execute(
                        'INSERT INTO completions VALUES (?,?,?,?,?,?)',
                        (claim.invoice_id, claim.decision_id, experiment['key'],
                         experiment['variant'], claim.succeeded_entry, claim.recorded_at),
                    )
                    return {'invoice_id': claim.invoice_id, 'counted': True,
                            'experiment': experiment['key'],
                            'decision_id': claim.decision_id, 'digest': digest}
        # 走到这里事务已回滚、连接已释放，再独立提交拒收留痕，保证可对账。
        self._log_rejection(claim, rejection[0])
        raise Rejected(rejection[0], rejection[1], rejection[2])

    def _log_rejection(self, claim, reason):
        with self.connections.transaction(write=True) as audit:
            audit.execute('INSERT INTO completion_rejects VALUES (?,?,?,?)',
                          (claim.invoice_id, claim.decision_id, reason, claim.recorded_at))

    @staticmethod
    def _assert_known_entry(db, entry_id):
        # 实际开成入口必须是发布簿登记过的入口，避免脏数据污染按入口口径。
        row = db.execute('SELECT payload FROM authority WHERE item=?', (entry_id,)).fetchone()
        if row is None:
            raise Rejected('unknown-entry', 'the succeeded entry is not registered', 422)
        record = decode(row[0])
        variant = record.get('variant')
        if not isinstance(variant, str) or not variant:
            raise Rejected('invalid-entry-variant', 'the succeeded entry has no usable variant', 500)
        return variant

    # ------------------------------------------------------------------ 结项

    def issue_closure(self, body):
        request = ClosureRequest.from_body(body)
        with self.connections.transaction(write=True) as db:
            # 结项单签发后即冻结：任何重发都原样返回，迟到数据不重算。
            frozen = db.execute(
                'SELECT document FROM closure_documents WHERE closure_id=?', (request.closure_id,)
            ).fetchone()
            if frozen is not None:
                return decode(frozen[0])

            current = tip(db)
            rules = entry_policy_at(db, current)
            thresholds = ClosureThresholds.from_rules(rules)
            challenger = self._challenger_for(rules, request.experiment)

            cutoff = request.cutoff_at
            if cutoff is None:
                latest = db.execute(
                    'SELECT MAX(recorded_at) FROM completions WHERE experiment=?',
                    (request.experiment,),
                ).fetchone()[0]
                if latest is None:
                    raise Rejected('empty-experiment', 'no completion exists for that experiment', 422)
                cutoff = latest

            exposed = dict(db.execute(
                'SELECT variant,COUNT(*) FROM exposures WHERE experiment=? GROUP BY variant',
                (request.experiment,),
            ).fetchall())

            rows = db.execute(
                'SELECT assigned_variant,succeeded_entry FROM completions '
                'WHERE experiment=? AND recorded_at<=?',
                (request.experiment, cutoff),
            ).fetchall()

            report = self._build_report(db, request, cutoff, current, thresholds,
                                        challenger, exposed, rows)
            issued_at = request.issued_at if request.issued_at is not None else cutoff
            db.execute('INSERT INTO closure_documents VALUES (?,?,?,?,?)',
                       (request.closure_id, request.experiment, cutoff, issued_at, encode(report)))
        return report

    @staticmethod
    def _challenger_for(rules, experiment_key):
        trial = experiment_key.partition(':')[0]
        for allocation in rules.get('experiments', {}).get('ranges', []):
            if allocation.get('key') == trial:
                return allocation['challenger']
        raise Rejected('unknown-experiment', 'the experiment is not declared in the live rules', 404)

    def _build_report(self, db, request, cutoff, release, thresholds, challenger, exposed, rows):
        entry_variant = {
            entry_id: decode(payload).get('variant')
            for entry_id, payload in db.execute('SELECT item,payload FROM authority').fetchall()
        }

        assigned_counts = Counter()
        succeeded_counts = Counter()
        entry_breakdown = Counter()
        crossover_to_control = 0
        crossover_entries = Counter()
        for assigned_variant, succeeded_entry in rows:
            assigned_counts[assigned_variant] += 1
            succeeded_variant = entry_variant.get(succeeded_entry)
            succeeded_counts[succeeded_variant] += 1
            entry_breakdown[succeeded_entry] += 1
            if assigned_variant == challenger and succeeded_variant == CONTROL:
                crossover_to_control += 1
                crossover_entries[succeeded_entry] += 1

        control_exposed = exposed.get(CONTROL, 0)
        challenger_exposed = exposed.get(challenger, 0)

        itt = ClosureFacet(
            'assigned',
            ArmRate(assigned_counts.get(CONTROL, 0), control_exposed,
                    quantize_rate(assigned_counts.get(CONTROL, 0), control_exposed)),
            ArmRate(assigned_counts.get(challenger, 0), challenger_exposed,
                    quantize_rate(assigned_counts.get(challenger, 0), challenger_exposed)),
        )
        pp = ClosureFacet(
            'succeeded',
            ArmRate(succeeded_counts.get(CONTROL, 0), control_exposed,
                    quantize_rate(succeeded_counts.get(CONTROL, 0), control_exposed)),
            ArmRate(succeeded_counts.get(challenger, 0), challenger_exposed,
                    quantize_rate(succeeded_counts.get(challenger, 0), challenger_exposed)),
        )
        facets = (self._with_difference(itt), self._with_difference(pp))

        decision, reasons = self._decide(itt, thresholds)
        return {
            'closure_id': request.closure_id,
            'experiment': request.experiment,
            'challenger': challenger,
            'release': release,
            'cutoff_at': cutoff,
            'issued_at': request.issued_at if request.issued_at is not None else cutoff,
            'frozen': True,
            'sample': {'control_exposed': control_exposed, 'challenger_exposed': challenger_exposed,
                       'eligible_completions': len(rows)},
            'facets': [facet.as_dict() for facet in facets],
            'by_succeeded_entry': dict(sorted(entry_breakdown.items())),
            'crossover': {
                'challenger_assigned_finished_on_control': crossover_to_control,
                'entries': dict(sorted(crossover_entries.items())),
                'note': 'assigned 口径把这些跨入口办成计入新入口；succeeded 口径计入旧入口',
            },
            'thresholds': {
                'min_per_arm': thresholds.min_per_arm,
                'noninferiority_margin': str(thresholds.noninferiority_margin),
                'superiority_margin': str(thresholds.superiority_margin),
            },
            'decision': decision,
            'reasons': list(reasons),
        }

    @staticmethod
    def _with_difference(facet):
        if facet.control.rate is None or facet.challenger.rate is None:
            return facet
        difference = (facet.challenger.rate - facet.control.rate).quantize(facet.control.rate)
        return ClosureFacet(facet.name, facet.control, facet.challenger, difference)

    @staticmethod
    def _decide(itt, thresholds):
        if itt.control.exposed < thresholds.min_per_arm or itt.challenger.exposed < thresholds.min_per_arm:
            return HOLD, ('insufficient-sample',)
        if itt.control.rate is None or itt.challenger.rate is None:
            return HOLD, ('insufficient-sample',)
        difference = itt.challenger.rate - itt.control.rate
        if difference < -thresholds.noninferiority_margin:
            return RETIRE, ('challenger-below-noninferiority-floor',)
        if difference >= thresholds.superiority_margin:
            return RETAIN, ('challenger-shows-superior-uplift',)
        return HOLD, ('uplift-within-indifference-zone',)
