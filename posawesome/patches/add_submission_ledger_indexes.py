import frappe


def execute():
    indexes = [
        (
            "POS Invoice Submission Ledger",
            ["document_type", "invoice_name"],
            "doctype_invoice_name_idx",
        ),
        (
            "POS Invoice Submission Ledger",
            ["state", "modified"],
            "state_modified_idx",
        ),
    ]

    for doctype, fields, index_name in indexes:
        try:
            frappe.db.add_index(doctype, fields, index_name=index_name)
        except Exception as error:
            frappe.log_error(str(error), f"Add submission ledger index: {index_name}")
