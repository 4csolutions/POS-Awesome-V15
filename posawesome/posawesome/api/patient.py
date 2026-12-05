from datetime import timezone
import json

import frappe
from frappe import _
from frappe.utils import cint, convert_utc_to_system_timezone, flt, get_datetime
from posawesome.posawesome.api.utils import _ensure_pos_profile

ALLOWED_PHARMACY_POS_ROLES = {
    "System Manager",
    "POS User",
    "POS Manager",
    "POS Awesome Supervisor",
    "Sales User",
    "Sales Manager",
    "Physician",
    "Nursing User",
    "Healthcare Administrator",
    "Laboratory User",
}

EXCLUDED_MEDICATION_STATUSES = (
    "completed-Medication Request Status",
    "cancelled-Medication Request Status",
    "stopped-Medication Request Status",
    "entered-in-error-Medication Request Status",
)

MAX_PATIENT_PAGE_LIMIT = 1000
MAX_ENCOUNTER_LIMIT = 200


def _assert_pharmacy_pos_access(pos_profile=None):
    """Verify the current user is an authenticated POS or Healthcare user.

    Pharmacy often runs as a separate Company in the same Frappe instance as
    the hospital, so pharmacy cashiers may hold Company User Permissions scoped
    only to the pharmacy company and POS/Sales roles rather than Physician or
    Nursing roles. This check enforces a strict role/POS-profile boundary while
    still allowing authorized pharmacy users to read cross-company Patient and
    Medication Request records through the minimal POS dispensing APIs below.
    """
    user = getattr(getattr(frappe, "session", None), "user", None)
    if not user or user == "Guest":
        frappe.throw(_("Authentication is required to access pharmacy patient data."), frappe.PermissionError)

    if user == "Administrator":
        return

    user_roles = set(frappe.get_roles(user) or [])
    if user_roles & ALLOWED_PHARMACY_POS_ROLES:
        return

    if frappe.has_permission("Patient", "read"):
        return

    profile_name = None
    if isinstance(pos_profile, dict):
        profile_name = pos_profile.get("name")
    elif isinstance(pos_profile, str):
        raw = pos_profile.strip()
        if raw.startswith("{"):
            try:
                profile_name = json.loads(raw).get("name")
            except Exception:
                profile_name = None
        elif raw:
            profile_name = raw

    pos_user_filters = {"user": user}
    if profile_name:
        pos_user_filters["parent"] = profile_name

    if frappe.db.exists("POS Profile User", pos_user_filters):
        return

    frappe.throw(
        _("You do not have permission to access pharmacy patient data."),
        frappe.PermissionError,
    )


def _require_str_arg(value, field_label):
    if value is None:
        return None
    if not isinstance(value, str):
        frappe.throw(_("{0} must be a string.").format(field_label))
    cleaned = value.strip()
    return cleaned or None


def _build_medication_description(dosage, period, fallback_desc):
    if dosage and period:
        return f"{dosage} for {period}"
    if dosage:
        return f"{dosage}"
    if period:
        return f"for {period}"
    return fallback_desc


def _prefetch_item_price_map(item_codes, price_list):
    if not item_codes or not price_list:
        return {}
    rows = frappe.get_all(
        "Item Price",
        filters={
            "item_code": ["in", list(set(item_codes))],
            "price_list": price_list,
            "selling": 1,
        },
        fields=["item_code", "price_list_rate"],
        order_by="modified desc",
        limit_page_length=0,
    )
    price_map = {}
    for row in rows:
        if row.item_code not in price_map:
            price_map[row.item_code] = flt(row.price_list_rate)
    return price_map


@frappe.whitelist()
def is_healthcare_installed():
    _assert_pharmacy_pos_access()
    return "healthcare" in frappe.get_installed_apps()


@frappe.whitelist()
def get_patient_medications(patient, pos_profile, encounter=None):
    """Fetch submitted unpaid Medication Requests for a given patient.

    Intentionally reads cross-company Medication Requests (hospital company ->
    pharmacy company) after verifying POS/Healthcare authorization, and
    prioritizes explicit Medication Linked Item rates over Item Price rates.
    """
    _assert_pharmacy_pos_access(pos_profile)
    patient = _require_str_arg(patient, _("Patient"))
    encounter = _require_str_arg(encounter, _("Encounter"))
    if not patient:
        return []

    profile_dict, _profile_json = _ensure_pos_profile(pos_profile)

    filters = {
        "patient": patient,
        "docstatus": 1,
        "status": ["not in", list(EXCLUDED_MEDICATION_STATUSES)],
        "billing_status": ["!=", "Invoiced"],
    }
    if encounter:
        filters["order_group"] = encounter

    requests = frappe.get_all(
        "Medication Request",
        filters=filters,
        fields=[
            "name",
            "medication",
            "medication_item",
            "quantity",
            "total_dispensable_quantity",
            "qty_invoiced",
            "dosage",
            "period",
        ],
        limit_page_length=0,
    )
    if not requests:
        return []

    item_rows = []
    medication_names = []
    for req in requests:
        dispensable = (
            req.get("total_dispensable_quantity")
            if isinstance(req, dict)
            else getattr(req, "total_dispensable_quantity", None)
        )
        prescribed_total = flt(dispensable) or flt(req.quantity)
        qty_to_bill = prescribed_total - flt(req.qty_invoiced)
        if qty_to_bill <= 0:
            continue
        if req.medication:
            medication_names.append(req.medication)
        item_rows.append(
            {
                "item_code": req.medication_item,
                "medication": req.medication,
                "qty": qty_to_bill,
                "max_billable_qty": max(flt(dispensable) - flt(req.qty_invoiced), 0.0),
                "dosage": req.dosage,
                "period": req.period,
                "reference_dt": "Medication Request",
                "reference_dn": req.name,
            }
        )

    if not item_rows:
        return []

    medication_rates = {}
    if medication_names:
        linked_items = frappe.get_all(
            "Medication Linked Item",
            filters={"parent": ["in", list(set(medication_names))]},
            fields=["parent", "item_code", "rate"],
            limit_page_length=0,
        )
        for li in linked_items:
            medication_rates[(li.parent, li.item_code)] = flt(li.rate)

    customer = frappe.db.get_value("Patient", patient, "customer")
    price_list = profile_dict.get("selling_price_list")

    from posawesome.posawesome.api.item_fetchers import ItemDetailAggregator

    aggregator = ItemDetailAggregator(profile_dict, price_list=price_list, customer=customer)
    agg_items = [{"item_code": r["item_code"]} for r in item_rows if r.get("item_code")]
    enrichment_map = {d["item_code"]: d for d in aggregator.build_details(agg_items)}
    fallback_price_map = _prefetch_item_price_map(
        [r["item_code"] for r in item_rows if r.get("item_code")],
        price_list,
    )

    final_cart_items = []
    for row in item_rows:
        item_code = row.get("item_code")
        qty = flt(row.get("qty"))
        medication = row.get("medication")
        ref_dn = row.get("reference_dn")
        default_desc = f"(Medication Request: {ref_dn})"

        try:
            item_details = enrichment_map.get(item_code)
            if not item_details:
                desc = _build_medication_description(row.get("dosage"), row.get("period"), default_desc)
                final_cart_items.append(
                    {
                        "item_code": item_code,
                        "qty": qty,
                        "rate": 0,
                        "amount": 0,
                        "description": desc,
                        "reference_dt": "Medication Request",
                        "reference_dn": ref_dn,
                        "posa_row_id": frappe.generate_hash(length=12),
                        "has_batch_no": 0,
                        "batch_no_data": [],
                    }
                )
                continue

            explicit_rate = medication_rates.get((medication, item_code)) if medication else None
            if explicit_rate is not None and explicit_rate > 0:
                rate = explicit_rate
            else:
                rate = (
                    flt(item_details.get("price_list_rate"))
                    or flt(item_details.get("base_price_list_rate"))
                    or flt(item_details.get("rate", 0))
                    or fallback_price_map.get(item_code, 0)
                )

            desc = _build_medication_description(
                row.get("dosage"),
                row.get("period"),
                item_details.get("description") or default_desc,
            )

            final_cart_items.append(
                {
                    "item_code": item_code,
                    "item_name": item_details.get("item_name"),
                    "description": desc,
                    "qty": qty,
                    "uom": item_details.get("uom") or item_details.get("stock_uom"),
                    "stock_uom": item_details.get("stock_uom"),
                    "conversion_factor": item_details.get("conversion_factor", 1.0),
                    "rate": rate,
                    "price_list_rate": rate,
                    "original_rate": rate,
                    "base_rate": rate,
                    "base_price_list_rate": rate,
                    "amount": qty * rate,
                    "actual_qty": item_details.get("actual_qty", 0),
                    "has_batch_no": item_details.get("has_batch_no", 0),
                    "has_serial_no": item_details.get("has_serial_no", 0),
                    "is_stock_item": item_details.get("is_stock_item", 0),
                    "allow_negative_stock": item_details.get("allow_negative_stock", 0),
                    "item_uoms": item_details.get("item_uoms")
                    or [{"uom": item_details.get("uom"), "conversion_factor": 1}],
                    "batch_no_data": item_details.get("batch_no_data") or [],
                    "serial_no_data": item_details.get("serial_no_data") or [],
                    "reference_dt": "Medication Request",
                    "reference_dn": ref_dn,
                    "posa_row_id": frappe.generate_hash(length=12),
                    "item_tax_template": item_details.get("item_tax_template"),
                    "discount_percentage": item_details.get("discount_percentage", 0),
                }
            )
        except Exception as exc:
            frappe.log_error(f"Error fetching item details for {item_code}: {exc}", "Medication Fetch Error")
            explicit_rate = medication_rates.get((medication, item_code)) if medication else 0
            fallback_rate = flt(explicit_rate) or fallback_price_map.get(item_code, 0)
            fallback_desc = _build_medication_description(row.get("dosage"), row.get("period"), default_desc)
            final_cart_items.append(
                {
                    "item_code": item_code,
                    "qty": qty,
                    "rate": fallback_rate,
                    "price_list_rate": fallback_rate,
                    "amount": qty * fallback_rate,
                    "description": fallback_desc,
                    "reference_dt": "Medication Request",
                    "reference_dn": ref_dn,
                    "posa_row_id": frappe.generate_hash(length=12),
                }
            )

    return final_cart_items


@frappe.whitelist()
def search_patients(search_term=""):
    _assert_pharmacy_pos_access()
    if search_term is None:
        search_term = ""
    if not isinstance(search_term, str):
        frappe.throw(_("search_term must be a string."))
    search_term = search_term.strip()

    meta = frappe.get_meta("Patient")
    valid_fields = {f.fieldname for f in meta.fields}
    search_fields = [f.strip() for f in (meta.search_fields or "").split(",") if f.strip()]

    or_filters = {"name": ["like", f"%{search_term}%"]}
    for field in search_fields:
        if field in valid_fields:
            or_filters[field] = ["like", f"%{search_term}%"]

    return frappe.get_all(
        "Patient",
        filters={"status": ["!=", "Disabled"]},
        or_filters=or_filters,
        fields=["name", "patient_name", "mobile", "customer"],
        limit_page_length=20,
    )


@frappe.whitelist()
def get_patient_names(pos_profile=None, limit=None, offset=None, start_after=None, modified_after=None):
    _assert_pharmacy_pos_access(pos_profile)
    start_after = _require_str_arg(start_after, _("start_after"))
    modified_after = _require_str_arg(modified_after, _("modified_after"))

    resolved_limit = cint(limit) if limit not in (None, "") else MAX_PATIENT_PAGE_LIMIT
    resolved_limit = max(1, min(resolved_limit, MAX_PATIENT_PAGE_LIMIT))
    resolved_offset = max(0, cint(offset)) if offset not in (None, "") else None

    filters = {"status": ["!=", "Disabled"]}
    if modified_after:
        try:
            parsed_modified_after = get_datetime(modified_after)
            if parsed_modified_after.tzinfo is not None:
                utc_naive = parsed_modified_after.astimezone(timezone.utc).replace(tzinfo=None)
                parsed_modified_after = convert_utc_to_system_timezone(utc_naive)
        except Exception:
            frappe.throw(_("modified_after must be a valid ISO datetime"))
        filters["modified"] = [">", parsed_modified_after.strftime("%Y-%m-%d %H:%M:%S")]

    if start_after:
        filters["name"] = [">", start_after]

    return frappe.get_all(
        "Patient",
        filters=filters,
        fields=["name", "patient_name", "mobile", "customer"],
        order_by="name",
        limit_start=None if start_after else resolved_offset,
        limit_page_length=resolved_limit,
    )


@frappe.whitelist()
def get_pending_medication_encounters(patient):
    """Fetch submitted Patient Encounters with at least one uninvoiced Medication Request."""
    _assert_pharmacy_pos_access()
    patient = _require_str_arg(patient, _("Patient"))
    if not patient:
        return []

    pe = frappe.qb.DocType("Patient Encounter")
    mr = frappe.qb.DocType("Medication Request")

    query = (
        frappe.qb.from_(pe)
        .join(mr)
        .on(mr.order_group == pe.name)
        .select(
            pe.name,
            pe.encounter_date,
            pe.practitioner,
            pe.practitioner_name,
            pe.creation,
        )
        .distinct()
        .where(
            (pe.patient == patient)
            & (pe.docstatus == 1)
            & (mr.docstatus == 1)
            & (mr.billing_status != "Invoiced")
            & (mr.status.notin(list(EXCLUDED_MEDICATION_STATUSES)))
        )
        .orderby(pe.creation, order=frappe.qb.desc)
        .limit(MAX_ENCOUNTER_LIMIT)
    )
    return query.run(as_dict=True)


@frappe.whitelist()
def get_patients_count(pos_profile=None):
    _assert_pharmacy_pos_access(pos_profile)
    return frappe.db.count("Patient", {"status": ["!=", "Disabled"]})


@frappe.whitelist()
def get_practitioners():
    """Fetch active Healthcare Practitioners for POS invoice selection."""
    _assert_pharmacy_pos_access()
    if not frappe.db.exists("DocType", "Healthcare Practitioner"):
        return []

    return frappe.get_all(
        "Healthcare Practitioner",
        filters={"status": "Active"},
        fields=["name", "practitioner_name", "department"],
        order_by="practitioner_name asc",
        limit_page_length=0,
    )


@frappe.whitelist()
def get_patient_inpatient_flags(patient=None):
    """Fetch inpatient record package and insured flags for a Patient."""
    _assert_pharmacy_pos_access()
    patient = _require_str_arg(patient, _("Patient"))
    if not patient or not frappe.db.exists("DocType", "Inpatient Record"):
        return {"inpatient_record": None, "is_patient_insured": 0, "custom_is_package": 0}

    inpatient_record = frappe.db.get_value("Patient", patient, "inpatient_record")
    if not inpatient_record:
        return {"inpatient_record": None, "is_patient_insured": 0, "custom_is_package": 0}

    fields = []
    if frappe.db.has_column("Inpatient Record", "is_patient_insured"):
        fields.append("is_patient_insured")
    if frappe.db.has_column("Inpatient Record", "custom_is_package"):
        fields.append("custom_is_package")

    values = (
        frappe.db.get_value("Inpatient Record", inpatient_record, fields, as_dict=True)
        if fields
        else {}
    ) or {}

    return {
        "inpatient_record": inpatient_record,
        "is_patient_insured": cint(values.get("is_patient_insured")),
        "custom_is_package": cint(values.get("custom_is_package")),
    }
