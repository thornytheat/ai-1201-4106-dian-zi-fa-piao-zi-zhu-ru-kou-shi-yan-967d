from dataclasses import replace
from pathlib import Path

from .contracts import InvoiceClientNeed, decode
from .invoice_rollouts.service import InvoiceEntrypointRegister
from .journey_facets.service import parse_entry_query, review_route_dictionary
from .channel_register.service import index_invoice_entrypoint, retrieve_invoice_entrypoints
from .billing_cohorts.service import screen_invoice_entrypoints, visible_invoice_entrypoints 
from .exposure_breaker.service import context_for_invoice_entrypoints , review_experiments
from .entry_selection.service import order_entry_matches
from .invoice_assignment.service import write_invoice_assignment
from .experiment_closure import ExperimentClosureService

TITLE = '电子发票自助入口实验'
PACKAGE = 'invoice_entry'
ENTRY_LOOKUP = '/api/invoice/entry'
ENTRY_EXPOSURE_ENABLED = True


class InvoiceEntrypointDesk:
    def __init__(self, path):
        self.entry_registry = InvoiceEntrypointRegister(path, index_invoice_entrypoint, retire_invoice_entrypoint_withdrawals=False, validate=check_entry_publication)
        self.closure_service = ExperimentClosureService(path)

    def health(self):
        entry_edition_id = self.entry_registry.current_entry()
        return {'service': PACKAGE, 'status': 'ready' if entry_edition_id else 'waiting-for-catalog', 'release': entry_edition_id}

    def seed(self, path):
        bundle = decode(Path(path).read_text(encoding='utf-8'))
        return self.entry_registry.publish(bundle['initial'])

    def search(self, entry_request_body, actor):
        invoice_client_need = InvoiceClientNeed.from_body(entry_request_body, actor)

        def evaluate_entry(entry_edition, traffic, prior_entry_receipt):
            entry_query = parse_entry_query(invoice_client_need, entry_edition.entry_rules)

            entry_visible, entry_exclusions = visible_invoice_entrypoints(entry_edition, entry_query)
            pool = retrieve_invoice_entrypoints(entry_query, entry_edition, entry_visible)
            entry_eligible_pool = screen_invoice_entrypoints(pool.entry_matches, entry_query, entry_edition.entry_rules)
            if entry_exclusions:
                entry_eligible_pool = replace(entry_eligible_pool, entry_rejections=entry_eligible_pool.entry_rejections | entry_exclusions)
            contextual = context_for_invoice_entrypoints(entry_eligible_pool.entry_eligible, entry_query, entry_edition, traffic)
            selected = order_entry_matches(contextual, entry_query, entry_edition.entry_rules)
            return write_invoice_assignment(entry_edition, entry_query, pool, entry_eligible_pool, contextual, selected)

        return self.entry_registry.decide(invoice_client_need, entry_request_body, evaluate_entry)


def check_entry_publication(entry_rules):
    review_route_dictionary(entry_rules)
    if entry_rules.get('experiments'):
        review_experiments(entry_rules)
