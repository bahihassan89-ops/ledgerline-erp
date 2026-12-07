"""ETA e-invoicing: validation, document building (schema v1.0), canonical serialization, signing,
submission and status tracking.

Signing: ETA requires a CAdES-BES signature made with an approved eSeal certificate, normally on a USB
token. Tokens cannot be used from a server process, so the system calls a *signing agent* running on a
trusted machine with the token attached (see docs/ACCOUNTING_DESIGN.md §ETA for the contract).
"""
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, time, timedelta
from datetime import timezone as dt_tz
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone

from apps.approvals.models import DocumentType
from apps.approvals.services import ensure_approved
from apps.core import audit
from apps.core.exceptions import BusinessError
from apps.core.models import ExchangeRate
from apps.core.money import ZERO, D, round_to

from .models import ETA_SECRET_FIELDS, EtaDocState, EtaDocument, EtaReceivedDocument, EtaSettings, EtaSettingsChangeRequest

# Every EtaSettings field a change request is allowed to touch -- everything except id/company
# (not real fields on the request) and the secret fields (never gated, see ETA_SECRET_FIELDS).
_ETA_SETTINGS_FIELD_NAMES = {f.name for f in EtaSettings._meta.get_fields()
                            if f.name not in ("id", "company") and not f.is_relation} - ETA_SECRET_FIELDS

log = logging.getLogger("erp.eta")
_token_cache = {}


def eta_settings(company):
    return EtaSettings.objects.filter(company=company).first()


def enabled_for(company):
    s = eta_settings(company)
    return s if s and s.enabled else None


def doc_type(inv):
    if inv.move_type == "out_refund":
        return "C"
    if inv.move_type == "out_invoice" and inv.origin_invoice_id:
        return "D"
    return "I"


# ------------------------------------------------------------------ validation (before posting)

def _digits(v):
    return (v or "").replace(" ", "").replace("-", "")


def validate_for_eta(inv, lines):
    """Block posting of a customer document that ETA would reject, listing every problem at once."""
    st = enabled_for(inv.company)
    if not st:
        return
    c, p = inv.company, inv.partner
    errs = []
    if c.base_currency_id != "EGP":
        errs.append("ETA e-invoicing requires the company base currency to be EGP.")
    if len(_digits(c.tax_number)) != 9:
        errs.append("Company tax registration number must be 9 digits (Accounting Setup → Company).")
    if not st.taxpayer_activity_code:
        errs.append("Set the ETA taxpayer activity code (Integrations → ETA).")
    for f in ("governate", "region_city", "street", "building_number"):
        if not getattr(st, f):
            errs.append(f"Issuer address: '{f.replace('_', ' ')}' is required (Integrations → ETA).")
    if p.eta_receiver_type == "B":
        if len(_digits(p.tax_number)) != 9:
            errs.append(f"Customer {p.name}: a 9-digit tax registration number is required for business receivers.")
        for f in ("governate", "region_city", "street", "building_number"):
            if not getattr(p, f):
                errs.append(f"Customer {p.name}: address '{f.replace('_', ' ')}' is required.")
    elif p.eta_receiver_type == "P":
        total_egp = D(inv.amount_total) * D(inv.rate or 1)
        if total_egp >= st.person_id_threshold and len(_digits(p.national_id)) != 14:
            errs.append(f"Customer {p.name}: a 14-digit national ID is required for individuals when the total "
                        f"reaches EGP {st.person_id_threshold:,.0f}.")
    for ln in lines:
        tag = f"Line '{ln.description}'"
        if not ln.product_id:
            errs.append(f"{tag}: choose a product — ETA requires a registered item code on every line.")
        elif not ln.product.eta_item_code:
            errs.append(f"{tag}: product {ln.product.sku} has no ETA item code (EGS/GS1).")
        if not ln.tax_id:
            # Defense-in-depth: apps.billing.services._check_taxes() already requires ln.tax on every
            # line (customer and vendor, ETA-enabled or not), so this branch should be unreachable by
            # the time a customer document reaches here. Left in because this function also runs from
            # standalone ETA re-validation paths and should fail loudly on its own if that ever changes.
            errs.append(f"{tag}: choose a VAT code (use the exempt/zero-rated code if no VAT applies).")
        elif not (ln.tax.eta_type and ln.tax.eta_subtype):
            errs.append(f"{tag}: VAT code {ln.tax.code} has no ETA tax type/sub-type.")
        if ln.withholding_tax_id and not (ln.withholding_tax.eta_type and ln.withholding_tax.eta_subtype):
            errs.append(f"{tag}: withholding code {ln.withholding_tax.code} has no ETA tax type/sub-type.")
        if ln.other_tax_id and not (ln.other_tax.eta_type and ln.other_tax.eta_subtype):
            errs.append(f"{tag}: other-tax code {ln.other_tax.code} has no ETA tax type/sub-type.")
    if doc_type(inv) in ("C", "D"):
        o = getattr(inv.origin_invoice, "eta_document", None) if inv.origin_invoice_id else None
        if not o or not o.uuid:
            errs.append("Credit/debit notes must reference an original invoice that was accepted by ETA.")
    if errs:
        raise BusinessError("This document cannot be e-invoiced as entered.", "eta_validation", {"errors": errs})


# ------------------------------------------------------------------ document building

def _n(x, places=5):
    return float(round_to(x, places))


def _issued_at(inv):
    if inv.posted_at and timezone.localtime(inv.posted_at).date() == inv.date:
        dt = inv.posted_at
    else:
        dt = timezone.make_aware(datetime.combine(inv.date, time(10, 0)))
    return dt.astimezone(dt_tz.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_document(inv, st):
    c, p = inv.company, inv.partner
    rate = D(inv.rate or 1)
    foreign = inv.currency_id != "EGP"
    # ETA requires `currencyExchangeRate` to be the actual bank/CBE exchange rate of the invoice
    # date, which is not necessarily the same number as Invoice.rate -- that can be a
    # business-negotiated settlement rate agreed with the customer (or, per a related bug, an unset
    # default of 1). Look the day's real rate up independently of the invoice's own rate; amountEGP/
    # vat/wht/net above still use `rate` since those must stay consistent with what's actually posted
    # to the GL. `amountSold` is derived from the same bank_rate so it stays mathematically consistent
    # with `amountEGP` and `currencyExchangeRate` (amountEGP == amountSold * currencyExchangeRate),
    # rather than silently mixing two different rates in the same line. Falls back to the invoice's
    # own rate if no bank rate was ever recorded for that date, rather than failing the ETA submission.
    bank_rate = rate
    if foreign:
        try:
            bank_rate = ExchangeRate.rate_for(c, inv.currency_id, inv.date)
        except DjangoValidationError:
            bank_rate = rate
    issuer_address = {"branchID": st.branch_id or "0", "country": "EG", "governate": st.governate,
                      "regionCity": st.region_city, "street": st.street, "buildingNumber": st.building_number}
    for k, f in (("postalCode", "postal_code"), ("floor", "floor"), ("room", "room"), ("landmark", "landmark"),
                 ("additionalInformation", "additional_information")):
        if getattr(st, f):
            issuer_address[k] = getattr(st, f)
    receiver = {"address": {"country": (p.country or "EG").upper(), "governate": p.governate,
                            "regionCity": p.region_city, "street": p.street, "buildingNumber": p.building_number},
                "type": p.eta_receiver_type,
                "id": _digits(p.tax_number) if p.eta_receiver_type == "B" else
                (_digits(p.national_id) if p.eta_receiver_type == "P" else (p.tax_number or "")),
                "name": p.name_ar or p.name}
    lines = []
    tax_type_totals = defaultdict(lambda: ZERO)  # eta_type ("T1"/"T4"/"T2"/"T3"/...) -> amount, item #28
    other_grand_total = ZERO
    tot_sales = tot_disc = tot_net = ZERO
    for ln in inv.lines.select_related("product", "tax", "withholding_tax", "other_tax").order_by("sequence", "id"):
        net = D(ln.subtotal) * rate
        disc_pct = D(ln.discount_pct)
        sales = net / (1 - disc_pct / 100) if disc_pct < 100 else net
        disc_amt = sales - net
        unit_egp = sales / D(ln.quantity)
        vat = D(ln.tax_amount) * rate
        wht = D(ln.wht_amount) * rate
        other = D(ln.other_tax_amount) * rate
        taxable = [{"taxType": ln.tax.eta_type, "amount": _n(vat), "subType": ln.tax.eta_subtype,
                    "rate": _n(ln.tax.rate, 2)}]
        if wht:
            taxable.append({"taxType": ln.withholding_tax.eta_type, "amount": _n(wht),
                            "subType": ln.withholding_tax.eta_subtype, "rate": _n(ln.withholding_tax.rate, 2)})
        if other:
            taxable.append({"taxType": ln.other_tax.eta_type, "amount": _n(other),
                            "subType": ln.other_tax.eta_subtype, "rate": _n(ln.other_tax.rate, 2)})
            tax_type_totals[ln.other_tax.eta_type] += round_to(other, 5)
            other_grand_total += round_to(other, 5)
        unit_value = {"currencySold": inv.currency_id, "amountEGP": _n(unit_egp)}
        if foreign:
            unit_value.update({"amountSold": _n(unit_egp / bank_rate), "currencyExchangeRate": _n(bank_rate)})
        lines.append({
            "description": ln.description, "itemType": ln.product.eta_item_type, "itemCode": ln.product.eta_item_code,
            "unitType": ln.product.eta_unit_type or "EA", "quantity": _n(ln.quantity), "internalCode": ln.product.sku,
            "salesTotal": _n(sales), "total": _n(net + vat + other - wht), "valueDifference": 0, "totalTaxableFees": 0,
            "netTotal": _n(net), "itemsDiscount": 0, "unitValue": unit_value,
            "discount": {"rate": _n(disc_pct, 2), "amount": _n(disc_amt)}, "taxableItems": taxable,
        })
        tot_sales += round_to(sales, 5)
        tot_disc += round_to(disc_amt, 5)
        tot_net += round_to(net, 5)
        tax_type_totals[ln.tax.eta_type] += round_to(vat, 5)
        tax_type_totals["T4"] += round_to(wht, 5)
    t1_total = tax_type_totals.pop("T1", ZERO)  # always present, even when zero, as ETA expects
    t4_total = tax_type_totals.pop("T4", ZERO)
    tax_totals = [{"taxType": "T1", "amount": _n(t1_total)}]
    if t4_total:
        tax_totals.append({"taxType": "T4", "amount": _n(t4_total)})
    # Item #28 -- any remaining eta_type buckets are "other" ETA taxes (T2 table/excise, T3
    # entertainment, etc.); several distinct codes can appear on the same document, each totalled
    # separately under its own actual eta_type rather than a hardcoded literal.
    for eta_type, amount in tax_type_totals.items():
        if amount and eta_type:
            tax_totals.append({"taxType": eta_type, "amount": _n(amount)})
    doc = {
        "issuer": {"address": issuer_address, "type": "B", "id": _digits(c.tax_number),
                   "name": c.name_ar or c.legal_name or c.name},
        "receiver": receiver,
        "documentType": doc_type(inv),
        "documentTypeVersion": "0.9" if st.signer_mode == "unsigned_preprod" else "1.0",
        "dateTimeIssued": _issued_at(inv),
        "taxpayerActivityCode": st.taxpayer_activity_code,
        "internalID": inv.number,
    }
    if inv.reference:
        doc["purchaseOrderReference"] = inv.reference[:100]
    if inv.sales_order_id and inv.sales_order.number:
        doc["salesOrderReference"] = inv.sales_order.number
    if doc["documentType"] in ("C", "D"):
        doc["references"] = [inv.origin_invoice.eta_document.uuid]
    doc.update({
        "invoiceLines": lines,
        "totalDiscountAmount": _n(tot_disc), "totalSalesAmount": _n(tot_sales), "netAmount": _n(tot_net),
        "taxTotals": tax_totals, "totalAmount": _n(tot_net + t1_total + other_grand_total - t4_total),
        "extraDiscountAmount": 0, "totalItemsDiscountAmount": 0,
    })
    return doc


# ------------------------------------------------------------------ canonical serialization

def _scalar(v):
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)[1:-1]
    return json.dumps(v)


def serialize(value):
    """ETA canonical form: for every property, in document order, "NAME" (upper-case) followed by the
    serialized value; scalar values are quoted; for arrays the property name is written once and then
    repeated before every element. The `signatures` property is excluded."""
    if isinstance(value, dict):
        out = []
        for k, v in value.items():
            if k == "signatures":
                continue
            key = '"' + k.upper() + '"'
            if isinstance(v, list):
                out.append(key + "".join(key + serialize(item) for item in v))
            else:
                out.append(key + serialize(v))
        return "".join(out)
    return '"' + _scalar(value) + '"'


# ------------------------------------------------------------------ transport / client

def http_transport(method, url, headers, body):
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        # url is the ETA/signing-agent endpoint from server-side company config (HTTPS only, set
        # by a controller/cfo-level admin), never taken from an API request body.
        with urllib.request.urlopen(req, timeout=60) as r:  # nosec B310
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw) if raw else {}
        except ValueError:
            return e.code, {"error": raw.decode(errors="replace")[:500]}


class EtaClient:
    def __init__(self, st, transport=None):
        self.st, self.t = st, transport or http_transport

    def token(self):
        key = (self.st.company_id, self.st.environment, self.st.client_id)
        cached = _token_cache.get(key)
        if cached and cached[1] > timezone.now():
            return cached[0]
        body = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": self.st.client_id,
                                       "client_secret": self.st.client_secret, "scope": "InvoicingAPI"}).encode()
        code, data = self.t("POST", self.st.hosts()["id"] + "/connect/token",
                            {"Content-Type": "application/x-www-form-urlencoded"}, body)
        if code != 200 or "access_token" not in data:
            raise BusinessError(f"ETA authentication failed ({code}). Check client ID/secret.", "eta_auth",
                                {"response": data})
        _token_cache[key] = (data["access_token"], timezone.now() + timedelta(seconds=int(data.get("expires_in", 3600)) - 60))
        return data["access_token"]

    def call(self, method, path, payload=None):
        headers = {"Authorization": f"Bearer {self.token()}", "Content-Type": "application/json",
                   "Accept-Language": "en"}
        body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
        return self.t(method, self.st.hosts()["api"] + path, headers, body)

    def submit(self, documents):
        return self.call("POST", "/api/v1/documentsubmissions", {"documents": documents})

    def details(self, uuid):
        return self.call("GET", f"/api/v1/documents/{uuid}/details")

    def cancel(self, uuid, reason):
        return self.call("PUT", f"/api/v1/documents/state/{uuid}/state", {"status": "cancelled", "reason": reason})

    def recent(self, page=1, size=100):
        return self.call("GET", f"/api/v1/documents/recent?pageNo={page}&pageSize={size}&InvoiceDirection=Received")


# ------------------------------------------------------------------ signing

def sign(st, document, transport=None):
    if st.signer_mode == "unsigned_preprod":
        if st.environment != "preprod":
            raise BusinessError("Unsigned documents are only accepted in pre-production.", "eta_signer")
        return document
    if not st.signer_url:
        raise BusinessError("Configure the signing agent URL (Integrations → ETA).", "eta_signer")
    canonical = serialize(document)
    code, data = (transport or http_transport)(
        "POST", st.signer_url, {"Content-Type": "application/json", "Authorization": f"Bearer {st.signer_token}"},
        json.dumps({"document": document, "canonical": canonical}, ensure_ascii=False).encode())
    if code != 200 or not data.get("signature"):
        raise BusinessError(f"Signing agent error ({code}): {data.get('error', '')}", "eta_signer")
    return {**document, "signatures": [{"signatureType": "I", "value": data["signature"]}]}


# ------------------------------------------------------------------ lifecycle

def queue(inv):
    """Called inside post_invoice for customer documents."""
    st = enabled_for(inv.company)
    if not st or inv.is_opening or not inv.is_customer:
        return None
    doc, _ = EtaDocument.objects.update_or_create(
        invoice=inv, defaults={"company": inv.company, "document_type": doc_type(inv), "internal_id": inv.number,
                               "state": EtaDocState.PENDING, "payload": {}, "errors": []})
    return doc


def submit_pending(company, transport=None, signer_transport=None, docs=None):
    st = enabled_for(company)
    if not st:
        return 0
    qs = docs if docs is not None else EtaDocument.objects.filter(company=company, state=EtaDocState.PENDING)[:50]
    batch, by_internal = [], {}
    for d in qs:
        try:
            payload = sign(st, build_document(d.invoice, st), signer_transport)
        except BusinessError as e:
            d.state, d.errors, d.attempts = EtaDocState.FAILED, [e.message], d.attempts + 1
            d.last_attempt_at = timezone.now()
            d.save()
            continue
        d.payload = payload
        batch.append(payload)
        by_internal[d.internal_id] = d
    if not batch:
        return 0
    client = EtaClient(st, transport)
    code, data = client.submit(batch)
    now = timezone.now()
    if code not in (200, 202):
        for d in by_internal.values():
            d.state, d.attempts, d.last_attempt_at = EtaDocState.FAILED, d.attempts + 1, now
            d.errors = [f"HTTP {code}", data]
            d.save()
        return 0
    sub = data.get("submissionId") or data.get("submissionUUID") or ""
    for a in data.get("acceptedDocuments", []):
        d = by_internal.get(a.get("internalId"))
        if d:
            d.state, d.submission_uuid = EtaDocState.SUBMITTED, sub
            d.uuid, d.long_id, d.hash_key = a.get("uuid", ""), a.get("longId", ""), a.get("hashKey", "")
            d.submitted_at, d.errors = now, []
    for r in data.get("rejectedDocuments", []):
        d = by_internal.get(r.get("internalId"))
        if d:
            d.state, d.errors = EtaDocState.REJECTED, [r.get("error", r)]
    for d in by_internal.values():
        d.attempts += 1
        d.last_attempt_at = now
        d.save()
        audit.record("eta_submit", d.invoice, {"state": d.state, "uuid": d.uuid, "errors": d.errors})
    return len(by_internal)


STATUS_MAP = {"valid": EtaDocState.VALID, "invalid": EtaDocState.INVALID, "rejected": EtaDocState.REJECTED,
              "cancelled": EtaDocState.CANCELLED, "submitted": EtaDocState.SUBMITTED}


def refresh(doc, transport=None):
    st = eta_settings(doc.company)
    code, data = EtaClient(st, transport).details(doc.uuid)
    if code != 200:
        raise BusinessError(f"ETA status lookup failed ({code}).", "eta_status", {"response": data})
    new = STATUS_MAP.get(str(data.get("status", "")).lower(), doc.state)
    if doc.state == EtaDocState.CANCEL_REQUESTED and new == EtaDocState.VALID:
        new = EtaDocState.CANCEL_REQUESTED  # still waiting for the receiver's approval
    doc.state = new
    if new == EtaDocState.VALID and not doc.validated_at:
        doc.validated_at = timezone.now()
    if new == EtaDocState.INVALID:
        steps = (data.get("validationResults") or {}).get("validationSteps", [])
        doc.errors = [{"step": s.get("name"), "error": s.get("error")} for s in steps
                      if str(s.get("status", "")).lower() == "invalid"] or [data.get("validationResults")]
    doc.save()
    return doc


def refresh_submitted(company, transport=None):
    n = 0
    for d in EtaDocument.objects.filter(company=company, state__in=[EtaDocState.SUBMITTED,
                                                                    EtaDocState.CANCEL_REQUESTED]):
        try:
            refresh(d, transport)
            n += 1
        except BusinessError as e:
            log.warning("ETA refresh %s: %s", d.uuid, e.message)
    return n


# ETA states in which a referencing credit/debit note still counts as "open" on the portal --
# cancelling the original invoice while one of these exists would orphan the note (FC review:
# "a document with a referencing credit note cannot be cancelled until the credit note is
# cancelled"). Terminal non-blocking states (cancelled/rejected/invalid/failed) are excluded:
# a note ETA never accepted, or has already removed, isn't a live reference anymore.
_OPEN_NOTE_STATES = [EtaDocState.PENDING, EtaDocState.SUBMITTED, EtaDocState.VALID, EtaDocState.CANCEL_REQUESTED]


@transaction.atomic
def request_cancel(doc, reason, user, transport=None):
    if doc.state != EtaDocState.VALID:
        raise BusinessError("Only valid documents can be cancelled on ETA.", "invalid_state")
    if not reason:
        raise BusinessError("A cancellation reason is required.", "reason_required")
    open_notes = list(doc.invoice.refunds.filter(eta_document__state__in=_OPEN_NOTE_STATES)
                      .values_list("number", flat=True))
    if open_notes:
        raise BusinessError(
            "This document has a referencing credit/debit note that must be cancelled on ETA first: "
            + ", ".join(open_notes), "referencing_note_open", {"notes": open_notes})
    st = eta_settings(doc.company)
    window = st.note_cancellation_window_hours if doc.document_type in ("C", "D") else st.cancellation_window_hours
    if doc.validated_at and timezone.now() > doc.validated_at + timedelta(hours=window):
        raise BusinessError(
            f"ETA's {window}-hour cancellation window for this document type has passed; "
            "issue a credit or debit note instead.", "cancellation_window_passed", {"window_hours": window})
    code, data = EtaClient(eta_settings(doc.company), transport).cancel(doc.uuid, reason)
    if code not in (200, 202, 204):
        raise BusinessError(f"ETA refused the cancellation ({code}).", "eta_cancel", {"response": data})
    doc.state = EtaDocState.CANCEL_REQUESTED
    doc.save(update_fields=["state"])
    audit.record("eta_cancel_request", doc.invoice, {"uuid": doc.uuid, "reason": reason})
    return doc


def resubmit(doc):
    """After fixing master data (addresses, item codes) for an invalid/rejected/failed document."""
    if doc.state not in (EtaDocState.INVALID, EtaDocState.REJECTED, EtaDocState.FAILED):
        raise BusinessError("Only invalid, rejected or failed documents can be resubmitted.", "invalid_state")
    lines = list(doc.invoice.lines.select_related("product", "tax", "withholding_tax"))
    validate_for_eta(doc.invoice, lines)
    doc.state, doc.errors = EtaDocState.PENDING, []
    doc.save(update_fields=["state", "errors"])
    return doc


def fetch_received(company, transport=None, pages=5):
    """Pull documents vendors issued to us and match them to vendor bills (tax no. + bill reference)."""
    from apps.billing.models import Invoice
    st = enabled_for(company)
    if not st:
        return 0
    client, n = EtaClient(st, transport), 0
    for page in range(1, pages + 1):
        code, data = client.recent(page)
        if code != 200:
            break
        items = data.get("result", [])
        for it in items:
            obj, _ = EtaReceivedDocument.objects.update_or_create(company=company, uuid=it.get("uuid"), defaults={
                "internal_id": it.get("internalId", ""), "document_type": it.get("typeName", "")[:2],
                "issuer_id": it.get("issuerId", ""), "issuer_name": it.get("issuerName", ""),
                "date_issued": it.get("dateTimeIssued"), "total": D(it.get("total", 0)),
                "status": it.get("status", "")})
            if not obj.bill_id:
                bill = Invoice.objects.filter(company=company, move_type="in_invoice", state="posted",
                                              partner__tax_number__in=[obj.issuer_id],
                                              reference=obj.internal_id).first()
                if bill:
                    obj.bill = bill
                    obj.save(update_fields=["bill"])
            n += 1
        if len(items) < 100:
            break
    return n


@transaction.atomic
def signoff_match(doc, user, bill_id=None):
    """Item #11 -- a Controller reviews the candidate match fetch_received() established (or
    links one manually, if auto-match missed it) and signs off. That releases the bill's
    input VAT from the unmatched-VAT suspense account (see billing.services.post_invoice) into
    the real input-VAT account -- recomputed from the bill's own lines rather than stored
    anywhere, since the suspense amount is just "whatever the normal tax-line loop would have
    posted to tax.account.\""""
    from apps.billing.models import Invoice
    from apps.ledger import services as gl

    doc = EtaReceivedDocument.objects.select_for_update().get(pk=doc.pk)
    if doc.signed_off_at:
        raise BusinessError("This match was already signed off.", "already_signed_off")
    if "einvoice.vendor_match.signoff" not in user.permissions_for(doc.company_id):
        raise BusinessError("You are not allowed to sign off vendor e-invoice matches.", "forbidden")
    if not doc.bill_id:
        if not bill_id:
            raise BusinessError("Link this document to a vendor bill before signing off.", "no_bill")
        bill = Invoice.objects.select_for_update().get(pk=bill_id, company_id=doc.company_id,
                                                       move_type="in_invoice", state="posted")
        doc.bill = bill
    else:
        bill = Invoice.objects.select_for_update().get(pk=doc.bill_id)
    if bill.vat_input_withheld:
        taxes = defaultdict(Decimal)
        for ln in bill.lines.select_related("tax"):
            if ln.tax and ln.tax.account.account_type == "tax_input" and ln.tax_amount:
                taxes[ln.tax] += ln.tax_amount
        if taxes:
            st = gl.settings_for(doc.company)
            suspense = gl.require_account(st.vat_input_unmatched_account, "unmatched input VAT")
            specs = []
            for tax, amount in taxes.items():
                specs.append(gl.LineSpec(account=tax.account, debit=amount, credit=ZERO, tax=tax,
                                         description=f"Release withheld {tax.name} — {bill.number}"))
                specs.append(gl.LineSpec(account=suspense, debit=ZERO, credit=amount, tax=tax,
                                         description=f"Release withheld {tax.name} — {bill.number}"))
            journal = gl.journal_for(doc.company, "general_journal", "general")
            entry = gl.create_entry(doc.company, journal, timezone.localdate(), specs, user=user,
                                    reference=bill.number,
                                    narration=f"Input VAT released — ETA match signed off: {bill.number}",
                                    source=("eta_match_signoff", doc.pk))
            gl.post_entry(entry, user, allow_control=True)
        bill.vat_input_withheld = False
        bill.save(update_fields=["vat_input_withheld"])
    doc.signed_off_by, doc.signed_off_at = user, timezone.now()
    doc.save(update_fields=["bill", "signed_off_by", "signed_off_at"])
    audit.record("eta_match_signoff", doc.bill, {"received_document": doc.pk, "uuid": doc.uuid})
    return doc


def overdue_documents(company):
    st = eta_settings(company)
    days = st.max_submission_days if st else 7
    limit = timezone.now() - timedelta(days=days)
    return EtaDocument.objects.filter(company=company, state__in=[EtaDocState.PENDING, EtaDocState.FAILED,
                                                                  EtaDocState.REJECTED, EtaDocState.INVALID],
                                      created_at__lt=limit)


def _validate_eta_settings_merge(current, payload):
    """Re-implements the cross-field checks from EtaSettingsSerializer.validate() (apps/einvoice/api.py)
    against the *merged* view of `current` EtaSettings values and a proposed `payload` -- duplicated
    here (not imported) because api.py does `from . import services`, so services.py cannot import
    from api.py without a circular import. Keep these two checks in sync by hand if either changes.
    Run at both request-time and apply-time, since other settings may change between the two."""
    env = payload.get("environment", current.environment)
    mode = payload.get("signer_mode", current.signer_mode)
    if env == "prod" and mode == "unsigned_preprod":
        raise BusinessError("Production requires a signing agent (USB token).", "unsigned_in_prod")
    url = payload.get("signer_url", current.signer_url)
    if url and not url.startswith("https://") and not url.startswith("http://127.0.0.1") \
            and not url.startswith("http://localhost"):
        raise BusinessError("signer_url must use HTTPS (or a local agent on localhost).", "insecure_signer_url")


@transaction.atomic
def request_eta_settings_change(company, user, payload, reason=""):
    """Open a maker-checker request to change EtaSettings' non-secret fields (item #3, FC review
    Section 17 item 5). client_secret/signer_token are never gated here -- see ETA_SECRET_FIELDS;
    they stay directly PATCH-able via EtaSettingsView.patch(). Never writes to EtaSettings directly
    -- see apply_eta_settings_change() for the only path that does, and only once approved."""
    if not payload:
        raise BusinessError("No settings were changed.", "empty_payload")
    bad_keys = set(payload) & ETA_SECRET_FIELDS
    if bad_keys:
        raise BusinessError(f"{', '.join(sorted(bad_keys))} cannot go through a settings change "
                             f"request -- update it directly.", "secret_field_in_payload")
    unknown = set(payload) - _ETA_SETTINGS_FIELD_NAMES
    if unknown:
        raise BusinessError(f"Unknown EtaSettings field(s): {', '.join(sorted(unknown))}.", "unknown_field")
    st, _ = EtaSettings.objects.get_or_create(company=company)
    _validate_eta_settings_merge(st, payload)
    previous = {k: getattr(st, k) for k in payload}
    req = EtaSettingsChangeRequest.objects.create(
        company=company, payload=payload, previous=previous, reason=reason, created_by=user)
    # Same "always route through approved" fallback as request_bank_change()/request_tax_rate_change():
    # the seeded ApprovalRule has min_amount=0 (unconditional), but if a company somehow has no
    # matching rule yet, ensure_approved() returns True without touching req.state -- still mark it
    # "approved" so apply_eta_settings_change() isn't skipped.
    if ensure_approved(company, DocumentType.ETA_SETTINGS_CHANGE, req, 0, user):
        req.state = "approved"
        req.save(update_fields=["state"])
    return req


@transaction.atomic
def apply_eta_settings_change(req, user):
    """Copy the proposed payload onto the real EtaSettings row -- the only place that ever writes
    to these fields for an existing company (besides the secret fields, which bypass this gate)."""
    if req.state != "approved":
        raise BusinessError("This settings change must be approved before it can be applied.", "not_approved")
    st, _ = EtaSettings.objects.get_or_create(company=req.company)
    _validate_eta_settings_merge(st, req.payload)  # re-check: other settings may have changed since request time
    for field, value in req.payload.items():
        setattr(st, field, value)
    st.save(update_fields=list(req.payload.keys()))
    req.state = "done"
    req.save(update_fields=["state"])
    audit.record("apply_eta_settings_change", st, {"request": req.pk, "fields": sorted(req.payload)})
    return st
