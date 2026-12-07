"""Server-side PDF rendering for emailed invoices/bills and partner statements. Ports the
bilingual A4 layout from frontend/src/pages/Print.tsx (display:flex instead of display:grid --
WeasyPrint's CSS Grid support is less mature than its flexbox support)."""
import base64
from io import BytesIO

import qrcode
from django.template.loader import render_to_string
from django.utils import timezone
from weasyprint import HTML


def _money(v, decimals=2):
    n = float(v or 0)
    s = f"{abs(n):,.{decimals}f}"
    return f"({s})" if n < 0 else s


def _qr_data_uri(url):
    if not url:
        return ""
    img = qrcode.make(url, border=0)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _eta_context(invoice):
    from apps.einvoice.models import EtaDocument
    try:
        d = invoice.eta_document
    except EtaDocument.DoesNotExist:
        return None, ""
    return {"uuid": d.uuid, "state": d.state}, d.public_url()


def render_invoice_pdf(invoice) -> bytes:
    from apps.billing.models import InvoiceType

    is_customer = invoice.is_customer
    is_debit_note = invoice.move_type == InvoiceType.OUT_INVOICE and invoice.origin_invoice_id
    titles = {
        InvoiceType.OUT_INVOICE: ("Tax Invoice", "فاتورة ضريبية"), InvoiceType.OUT_REFUND: ("Credit Note", "إشعار دائن"),
        InvoiceType.IN_INVOICE: ("Vendor Bill", "فاتورة مورد"), InvoiceType.IN_REFUND: ("Debit Note", "إشعار مدين"),
    }
    title_en, title_ar = ("Debit Note", "إشعار مدين") if is_debit_note else titles[invoice.move_type]
    partner = invoice.partner
    eta, eta_url = _eta_context(invoice)
    address = ", ".join(filter(None, [partner.street, partner.building_number, partner.region_city,
                                      partner.governate])) or partner.address
    lines = []
    for i, l in enumerate(invoice.lines.select_related("product").order_by("sequence", "id"), start=1):
        lines.append({
            "idx": i, "description": l.description, "sku": getattr(l.product, "sku", "") if l.product_id else "",
            "quantity": _money(l.quantity, 4) if l.quantity % 1 else str(int(l.quantity)),
            "unit_price": _money(l.unit_price), "discount_pct": _money(l.discount_pct, 2) if l.discount_pct else "",
            "tax_amount": _money(l.tax_amount), "subtotal": _money(l.subtotal),
        })
    html = render_to_string("billing/invoice_pdf.html", {
        "company": invoice.company,
        "title_en": title_en, "title_ar": title_ar,
        "doc_number": invoice.number or f"DRAFT-{invoice.pk}",
        "date": invoice.date.isoformat(), "due_date": invoice.due_date.isoformat() if invoice.due_date else "",
        "reference": invoice.reference, "origin_number": invoice.origin_invoice.number if invoice.origin_invoice_id else "",
        "partner_label_en": "Bill to" if is_customer else "Vendor",
        "partner_label_ar": "العميل" if is_customer else "المورد",
        "partner": partner, "partner_address": address,
        "currency": invoice.currency_id,
        "rate": invoice.rate if invoice.rate != 1 else None,
        "eta": eta, "qr_data_uri": _qr_data_uri(eta_url),
        "lines": lines,
        "amount_untaxed": _money(invoice.amount_untaxed), "amount_tax": _money(invoice.amount_tax),
        "amount_wht": _money(invoice.amount_wht) if invoice.amount_wht else "",
        "amount_total": _money(invoice.amount_total),
        "amount_residual": _money(invoice.amount_residual) if (
            invoice.state == "posted" and invoice.amount_residual != invoice.amount_total) else "",
        "notes": invoice.notes,
        "generated_at": timezone.now().strftime("%Y-%m-%d %H:%M"),
    })
    return HTML(string=html).write_pdf()


def render_statement_pdf(partner, date_from, date_to, rows, opening_balance, closing_balance, note) -> bytes:
    html = render_to_string("partners/statement_pdf.html", {
        "company": partner.company,
        "partner": partner,
        "date_from": date_from.isoformat(), "date_to": date_to.isoformat(),
        "rows": [{**r, "debit": _money(r["debit"]) if float(r["debit"] or 0) else "",
                 "credit": _money(r["credit"]) if float(r["credit"] or 0) else "", "balance": _money(r["balance"])}
                for r in rows],
        "opening_balance": _money(opening_balance), "closing_balance": _money(closing_balance),
        "note": note,
        "generated_at": timezone.now().strftime("%Y-%m-%d %H:%M"),
    })
    return HTML(string=html).write_pdf()
