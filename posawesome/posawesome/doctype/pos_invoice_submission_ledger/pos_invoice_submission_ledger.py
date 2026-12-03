import frappe
from frappe.model.document import Document
from frappe.query_builder import Interval
from frappe.query_builder.functions import Now
from frappe.utils import cint

TERMINAL_CLEANUP_STATES = ("POST_SUBMIT_DONE", "FAILED")


class POSInvoiceSubmissionLedger(Document):
    def validate(self):
        if not self.client_request_id:
            frappe.throw("Client Request ID is required")
        if not self.company:
            frappe.throw("Company is required")
        if not self.pos_profile:
            frappe.throw("POS Profile is required")
        if not self.document_type:
            frappe.throw("Document Type is required")
        if not self.ledger_key:
            frappe.throw("Ledger Key is required")

    @staticmethod
    def clear_old_logs(days=30):
        retention_days = max(cint(days), 1)
        table = frappe.qb.DocType("POS Invoice Submission Ledger")
        frappe.db.delete(
            table,
            filters=(
                (table.state.isin(TERMINAL_CLEANUP_STATES))
                & (table.modified < (Now() - Interval(days=retention_days)))
            ),
        )


def on_doctype_update():
    frappe.db.add_index(
        "POS Invoice Submission Ledger",
        ["document_type", "invoice_name"],
        index_name="doctype_invoice_name_idx",
    )
    frappe.db.add_index(
        "POS Invoice Submission Ledger",
        ["state", "modified"],
        index_name="state_modified_idx",
    )
