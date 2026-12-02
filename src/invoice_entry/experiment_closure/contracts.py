"""实验结项的数据契约与口径定义。

结项围绕两条业务事实展开：

* 办结（completion）：一张发票最终开成，记在某个实际上开成的入口上；
* 结项单（closure）：对一个实验纪元签发的结项结论，签发后不可变。

办结能否计入结项，只看它对应的分派是否留下过**确认过的实验曝光**。
归因同时保留两种口径，避免单一口径的偏差被忽略：

* ``assigned`` 首次分派口径（意图治疗 ITT）：按访客首次被分到的入口统计，
  衡量改版带来的整体增量，但会把转回旧入口才办成的功劳记在新入口上，
  因此可能高估新入口独自办成的能力；
* ``succeeded`` 实际开成口径（按方案 PP）：按发票真正开成的入口统计，
  反映入口自身的办成能力，但新入口引导后到旧入口完成的部分会被漏掉。
"""

from dataclasses import dataclass, field
from decimal import Decimal

from ..contracts import Rejected, identifier, integer, object_value

COMPLETION_PATH = '/api/completions'
CLOSURE_PATH = '/api/closures'

# 结项决定。
RETAIN = 'retain'      # 新入口可常驻
HOLD = 'hold'          # 证据不足，继续观察
RETIRE = 'retire'      # 新入口劣于对照，下线

# 办结被拒收 / 不计入的原因码。
NO_EXPOSURE = 'no-confirmed-exposure'
DUPLICATE_INVOICE = 'duplicate-invoice'
UNKNOWN_DECISION = 'unknown-decision'
NOT_EXPERIMENT = 'decision-not-experimental'

RATE_QUANT = Decimal('0.0001')


@dataclass(frozen=True)
class CompletionClaim:
    """一条开票办结申报。"""

    decision_id: str
    invoice_id: str
    succeeded_entry: str
    recorded_at: int

    @classmethod
    def from_body(cls, body):
        data = object_value(body, 'completion')
        unknown = data.keys() - {'decision_id', 'invoice_id', 'entry_id', 'recorded_at'}
        if unknown:
            raise Rejected('unknown-fields', 'unsupported completion fields: ' + ', '.join(sorted(unknown)))
        required = ('decision_id', 'invoice_id', 'entry_id', 'recorded_at')
        missing = [name for name in required if name not in data]
        if missing:
            raise Rejected('missing-fields', 'completion requires ' + ', '.join(sorted(missing)))
        return cls(
            identifier(data['decision_id'], 'decision_id'),
            identifier(data['invoice_id'], 'invoice_id'),
            identifier(data['entry_id'], 'entry_id'),
            integer(data['recorded_at'], 'recorded_at'),
        )


@dataclass(frozen=True)
class ClosureRequest:
    """一次结项申请。"""

    experiment: str
    closure_id: str
    cutoff_at: int | None
    issued_at: int | None

    @classmethod
    def from_body(cls, body):
        data = object_value(body, 'closure')
        unknown = data.keys() - {'experiment', 'closure_id', 'cutoff_at', 'issued_at'}
        if unknown:
            raise Rejected('unknown-fields', 'unsupported closure fields: ' + ', '.join(sorted(unknown)))
        if not {'experiment', 'closure_id'} <= data.keys():
            raise Rejected('missing-fields', 'closure requires experiment and closure_id')
        cutoff = integer(data['cutoff_at'], 'cutoff_at') if 'cutoff_at' in data else None
        issued = integer(data['issued_at'], 'issued_at') if 'issued_at' in data else None
        if cutoff is not None and issued is not None and issued < cutoff:
            raise Rejected('invalid-closure-window', 'issued_at cannot precede cutoff_at')
        return cls(identifier(data['experiment'], 'experiment'),
                   identifier(data['closure_id'], 'closure_id'), cutoff, issued)


@dataclass(frozen=True)
class ClosureThresholds:
    """常驻判定的阈值，均可在发布配置里覆盖。"""

    min_per_arm: int
    noninferiority_margin: Decimal
    superiority_margin: Decimal

    @classmethod
    def from_rules(cls, entry_rules):
        min_per_arm = integer(entry_rules.get('closure_min_per_arm', 30), 'closure_min_per_arm', 1, 1_000_000)
        margin = _decimal(entry_rules.get('closure_noninferiority_margin', 0.02), 'closure_noninferiority_margin')
        uplift = _decimal(entry_rules.get('closure_superiority_margin', 0.05), 'closure_superiority_margin')
        if not 0 <= margin < 1 or not 0 <= uplift <= 1:
            raise Rejected('invalid-closure-threshold', 'closure margins must lie within [0, 1)')
        return cls(min_per_arm, margin, uplift)


def _decimal(value, label):
    try:
        result = Decimal(str(value))
    except Exception as exc:  # InvalidOperation 等
        raise Rejected('invalid-decimal', f'{label} is not decimal') from exc
    if not result.is_finite():
        raise Rejected('invalid-decimal', f'{label} must be finite')
    return result


@dataclass(frozen=True)
class ArmRate:
    """一个入口在一种归因口径下的办成率。"""

    events: int
    exposed: int
    rate: Decimal | None

    def as_dict(self):
        return {
            'completions': self.events,
            'exposed': self.exposed,
            'success_rate': None if self.rate is None else str(self.rate),
        }


@dataclass(frozen=True)
class ClosureFacet:
    """一种归因口径下对照/新入口的双臂结果。"""

    name: str
    control: ArmRate
    challenger: ArmRate
    difference: Decimal | None = None

    def as_dict(self):
        payload = {'basis': self.name,
                   'control': self.control.as_dict(),
                   'challenger': self.challenger.as_dict()}
        if self.difference is not None:
            payload['challenger_minus_control'] = str(self.difference)
        return payload


@dataclass(frozen=True)
class ClosureReport:
    """结项计算结果（签发前的纯计算对象）。"""

    experiment: str
    facets: tuple[ClosureFacet, ...]
    crossover: dict
    decision: str
    reasons: tuple[str, ...] = field(default_factory=tuple)
    thresholds: dict = field(default_factory=dict)


def quantize_rate(numerator, denominator):
    if denominator == 0:
        return None
    return (Decimal(numerator) / Decimal(denominator)).quantize(RATE_QUANT)
