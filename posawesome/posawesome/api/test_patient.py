import importlib.util
import pathlib
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace


REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
PATIENT_API_PATH = REPO_ROOT / "posawesome" / "posawesome" / "api" / "patient.py"
LEDGER_PATH = (
    REPO_ROOT
    / "posawesome"
    / "posawesome"
    / "doctype"
    / "pos_invoice_submission_ledger"
    / "pos_invoice_submission_ledger.py"
)


class FakePermissionError(Exception):
    pass


def _install_patient_stubs():
    state = {
        "user": "pharmacy_cashier@example.com",
        "roles": ["POS User"],
        "has_patient_perm": False,
        "pos_profile_user_exists": False,
        "get_all_calls": [],
        "get_all_responses": {},
        "db_get_value_calls": [],
        "db_count_calls": [],
        "qb_runs": [],
    }

    frappe_module = types.ModuleType("frappe")
    frappe_utils_module = types.ModuleType("frappe.utils")
    pos_utils_module = types.ModuleType("posawesome.posawesome.api.utils")
    item_fetchers_module = types.ModuleType("posawesome.posawesome.api.item_fetchers")

    def throw(message, exc=None):
        if exc is FakePermissionError:
            raise FakePermissionError(message)
        raise Exception(message)

    def get_all(doctype, **kwargs):
        state["get_all_calls"].append((doctype, kwargs))
        return list(state["get_all_responses"].get(doctype, []))

    def db_get_value(doctype, *args, **kwargs):
        state["db_get_value_calls"].append((doctype, args, kwargs))
        if doctype == "Patient":
            return "CUST-PAT-001"
        if doctype == "Inpatient Record":
            return {"is_patient_insured": 1, "custom_is_package": 0}
        return None

    def db_exists(doctype, filters=None):
        if doctype == "POS Profile User":
            return state["pos_profile_user_exists"]
        return True

    def db_count(doctype, filters=None):
        state["db_count_calls"].append((doctype, filters))
        return 42

    class _FakeExpr:
        def __init__(self, desc):
            self.desc = desc

        def __eq__(self, other):
            return _FakeExpr(("eq", self.desc, other))

        def __ne__(self, other):
            return _FakeExpr(("ne", self.desc, other))

        def __and__(self, other):
            return _FakeExpr(("and", self.desc, other.desc if isinstance(other, _FakeExpr) else other))

        def notin(self, values):
            return _FakeExpr(("notin", self.desc, tuple(values)))

    class _FakeTable:
        def __init__(self, doctype):
            self.doctype = doctype

        def __getattr__(self, item):
            return _FakeExpr(f"{self.doctype}.{item}")

    class _FakeQuery:
        def __init__(self, table):
            self.table = table
            self.limit_value = None

        def join(self, other):
            return self

        def on(self, cond):
            return self

        def select(self, *fields):
            return self

        def distinct(self):
            return self

        def where(self, cond):
            return self

        def orderby(self, *args, **kwargs):
            return self

        def limit(self, value):
            self.limit_value = value
            return self

        def run(self, as_dict=False):
            state["qb_runs"].append({"limit": self.limit_value, "as_dict": as_dict})
            return [{"name": "HLC-ENC-001", "practitioner": "DR-1"}]

    frappe_module.PermissionError = FakePermissionError
    frappe_module.whitelist = lambda *args, **kwargs: (lambda fn: fn)
    frappe_module._ = lambda text: text
    frappe_module.throw = throw
    frappe_module.session = SimpleNamespace(user=state["user"])
    frappe_module.get_roles = lambda user=None: list(state["roles"])
    frappe_module.has_permission = lambda doctype, ptype="read", *args, **kwargs: (
        state["has_patient_perm"] if doctype == "Patient" else False
    )
    frappe_module.get_installed_apps = lambda: ["frappe", "erpnext", "healthcare", "posawesome"]
    frappe_module.get_all = get_all
    frappe_module.get_meta = lambda doctype: SimpleNamespace(
        search_fields="patient_name, mobile",
        fields=[SimpleNamespace(fieldname="patient_name"), SimpleNamespace(fieldname="mobile")],
    )
    frappe_module.generate_hash = lambda length=12: "abc123def456"[:length]
    frappe_module.log_error = lambda *args, **kwargs: None
    frappe_module.db = SimpleNamespace(
        get_value=db_get_value,
        exists=db_exists,
        count=db_count,
        has_column=lambda doctype, col: True,
    )
    frappe_module.qb = SimpleNamespace(
        DocType=_FakeTable,
        from_=lambda table: _FakeQuery(table),
        desc="DESC",
    )

    def fake_get_datetime(val):
        if isinstance(val, datetime):
            return val
        return datetime.fromisoformat(str(val).replace("Z", "+00:00"))

    def fake_convert_utc(dt):
        # Simulate IST (+05:30) site timezone conversion
        return dt + timedelta(hours=5, minutes=30)

    frappe_utils_module.cint = lambda v: int(v or 0)
    frappe_utils_module.flt = lambda v: float(v or 0)
    frappe_utils_module.get_datetime = fake_get_datetime
    frappe_utils_module.convert_utc_to_system_timezone = fake_convert_utc
    frappe_module.utils = frappe_utils_module

    pos_utils_module._ensure_pos_profile = lambda p: (
        {"name": "Pharmacy POS", "company": "Pharmacy Co", "selling_price_list": "Standard Selling"},
        "{}",
    )

    class _FakeAggregator:
        def __init__(self, *args, **kwargs):
            pass

        def build_details(self, items):
            return [
                {
                    "item_code": row["item_code"],
                    "item_name": f"Name {row['item_code']}",
                    "uom": "Nos",
                    "stock_uom": "Nos",
                    "price_list_rate": 0,
                    "actual_qty": 10,
                    "has_batch_no": 0,
                    "is_stock_item": 1,
                }
                for row in items
            ]

    item_fetchers_module.ItemDetailAggregator = _FakeAggregator

    sys.modules["frappe"] = frappe_module
    sys.modules["frappe.utils"] = frappe_utils_module
    sys.modules["posawesome.posawesome.api.utils"] = pos_utils_module
    sys.modules["posawesome.posawesome.api.item_fetchers"] = item_fetchers_module

    spec = importlib.util.spec_from_file_location("posawesome.posawesome.api.patient", PATIENT_API_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["posawesome.posawesome.api.patient"] = module
    spec.loader.exec_module(module)
    return module, frappe_module, state


class TestPharmacyPatientApi(unittest.TestCase):
    def test_guest_user_is_blocked(self):
        patient_api, frappe_mod, _state = _install_patient_stubs()
        frappe_mod.session.user = "Guest"

        with self.assertRaises(FakePermissionError):
            patient_api.get_patient_names()

    def test_non_pos_non_healthcare_user_is_blocked(self):
        patient_api, _frappe_mod, state = _install_patient_stubs()
        state["roles"] = ["Employee"]
        state["has_patient_perm"] = False
        state["pos_profile_user_exists"] = False

        with self.assertRaises(FakePermissionError):
            patient_api.get_pending_medication_encounters("PAT-001")

    def test_pharmacy_pos_user_without_patient_perm_can_read_cross_company_data(self):
        patient_api, _frappe_mod, state = _install_patient_stubs()
        state["roles"] = ["POS User"]
        state["has_patient_perm"] = False

        encounters = patient_api.get_pending_medication_encounters("PAT-001")
        self.assertEqual(len(encounters), 1)
        self.assertEqual(state["qb_runs"][0]["limit"], 200)

    def test_pos_profile_assigned_user_is_allowed_without_standard_role(self):
        patient_api, _frappe_mod, state = _install_patient_stubs()
        state["roles"] = ["Custom Cashier Role"]
        state["has_patient_perm"] = False
        state["pos_profile_user_exists"] = True

        count = patient_api.get_patients_count("Pharmacy POS")
        self.assertEqual(count, 42)

    def test_get_patient_names_caps_limit_and_converts_utc_modified_after(self):
        patient_api, _frappe_mod, state = _install_patient_stubs()

        patient_api.get_patient_names(
            pos_profile="Pharmacy POS",
            limit=999999,
            modified_after="2026-12-03T10:00:00Z",
        )

        doctype, kwargs = state["get_all_calls"][0]
        self.assertEqual(doctype, "Patient")
        self.assertEqual(kwargs["limit_page_length"], 1000)
        # 10:00 UTC -> 15:30 IST
        self.assertEqual(kwargs["filters"]["modified"], [">", "2026-12-03 15:30:00"])

    def test_get_patient_names_rejects_non_string_start_after(self):
        patient_api, _frappe_mod, _state = _install_patient_stubs()

        with self.assertRaises(Exception):
            patient_api.get_patient_names(start_after=["!=", ""])

    def test_get_patient_medications_uses_unbounded_fetch_and_batched_item_prices(self):
        patient_api, _frappe_mod, state = _install_patient_stubs()
        state["get_all_responses"]["Medication Request"] = [
            SimpleNamespace(
                name="MR-1",
                medication="MED-A",
                medication_item="ITEM-1",
                quantity=10,
                qty_invoiced=0,
                dosage="1-0-1",
                period="5 Days",
            ),
            SimpleNamespace(
                name="MR-2",
                medication="MED-B",
                medication_item="ITEM-2",
                quantity=5,
                qty_invoiced=0,
                dosage="0-0-1",
                period="5 Days",
            ),
        ]
        state["get_all_responses"]["Medication Linked Item"] = []
        state["get_all_responses"]["Item Price"] = [
            SimpleNamespace(item_code="ITEM-1", price_list_rate=25.0),
            SimpleNamespace(item_code="ITEM-2", price_list_rate=40.0),
        ]

        items = patient_api.get_patient_medications("PAT-001", "Pharmacy POS", "ENC-001")

        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["rate"], 25.0)
        self.assertEqual(items[1]["rate"], 40.0)

        mr_call = next(kw for dt, kw in state["get_all_calls"] if dt == "Medication Request")
        self.assertEqual(mr_call["limit_page_length"], 0)
        mli_call = next(kw for dt, kw in state["get_all_calls"] if dt == "Medication Linked Item")
        self.assertEqual(mli_call["limit_page_length"], 0)
        item_price_calls = [kw for dt, kw in state["get_all_calls"] if dt == "Item Price"]
        self.assertEqual(len(item_price_calls), 1)


class TestSubmissionLedgerRetention(unittest.TestCase):
    def test_clear_old_logs_deletes_only_terminal_states_older_than_cutoff(self):
        deleted = {}
        frappe_module = types.ModuleType("frappe")
        frappe_model_doc = types.ModuleType("frappe.model.document")
        frappe_qb_mod = types.ModuleType("frappe.query_builder")
        frappe_qb_fn = types.ModuleType("frappe.query_builder.functions")
        frappe_utils_mod = types.ModuleType("frappe.utils")

        class _Expr:
            def __init__(self, desc):
                self.desc = desc

            def isin(self, vals):
                return _Expr(("isin", self.desc, tuple(vals)))

            def __lt__(self, other):
                return _Expr(("lt", self.desc, other.desc if isinstance(other, _Expr) else other))

            def __sub__(self, other):
                return _Expr(("sub", self.desc, other.desc if isinstance(other, _Expr) else other))

            def __and__(self, other):
                return _Expr(("and", self.desc, other.desc))

        class _Table:
            def __init__(self, doctype):
                self.doctype = doctype
                self.state = _Expr("state")
                self.modified = _Expr("modified")

        frappe_model_doc.Document = object
        frappe_qb_mod.Interval = lambda days=0: _Expr(("interval", days))
        frappe_qb_fn.Now = lambda: _Expr("NOW")
        frappe_utils_mod.cint = lambda v: int(v or 0)
        frappe_module.qb = SimpleNamespace(DocType=_Table)
        frappe_module.db = SimpleNamespace(
            delete=lambda table, filters=None: deleted.update(
                table=table.doctype,
                filters=filters.desc,
            ),
            add_index=lambda *args, **kwargs: None,
        )

        sys.modules["frappe"] = frappe_module
        sys.modules["frappe.model.document"] = frappe_model_doc
        sys.modules["frappe.query_builder"] = frappe_qb_mod
        sys.modules["frappe.query_builder.functions"] = frappe_qb_fn
        sys.modules["frappe.utils"] = frappe_utils_mod

        spec = importlib.util.spec_from_file_location("test_ledger_mod", LEDGER_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        module.POSInvoiceSubmissionLedger.clear_old_logs(days=30)

        self.assertEqual(deleted["table"], "POS Invoice Submission Ledger")
        self.assertEqual(
            deleted["filters"],
            (
                "and",
                ("isin", "state", ("POST_SUBMIT_DONE", "FAILED")),
                ("lt", "modified", ("sub", "NOW", ("interval", 30))),
            ),
        )


if __name__ == "__main__":
    unittest.main()
