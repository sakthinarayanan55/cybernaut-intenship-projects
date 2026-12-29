"""InvoiceService: sequential INV-YYYY-XXXX numbering, B2B/B2C snapshots, HTML & async PDF generation."""
import io
import logging
import os
import threading
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from payments.models import (
    Invoice,
    InvoiceSequence,
    InvoiceStatus,
    InvoiceType,
    Payment,
    TransactionType,
)

logger = logging.getLogger(__name__)


_ONES = [
    "", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
    "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
    "Seventeen", "Eighteen", "Nineteen",
]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _two_digits(n: int) -> str:
    if n < 20:
        return _ONES[n]
    return (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else "")).strip()


def _int_to_words_indian(n: int) -> str:
    if n == 0:
        return "Zero"
    parts = []
    crore, n = divmod(n, 10000000)
    if crore:
        parts.append(f"{_int_to_words_indian(crore)} Crore")
    lakh, n = divmod(n, 100000)
    if lakh:
        parts.append(f"{_two_digits(lakh)} Lakh")
    thousand, n = divmod(n, 1000)
    if thousand:
        parts.append(f"{_two_digits(thousand)} Thousand")
    hundred, n = divmod(n, 100)
    if hundred:
        parts.append(f"{_ONES[hundred]} Hundred")
    if n:
        parts.append(_two_digits(n))
    return " ".join(parts).strip()


def amount_to_words_inr(amount: Decimal) -> str:
    """Convert Decimal INR amount into Indian numbering system words."""
    q = Decimal(amount or 0).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    rupees = int(q)
    paise = int(((q - rupees) * 100).to_integral_value(rounding=ROUND_HALF_UP))
    words = f"Rupees {_int_to_words_indian(rupees)}"
    if paise:
        words += f" and {_two_digits(paise)} Paise"
    return f"{words} Only"


def _user_snapshot(user, fallback_name: str = "") -> dict:
    if not user:
        return {
            "name": fallback_name or getattr(settings, "INVOICE_COMPANY_NAME", "Uzhavan Ulagam"),
            "username": "",
            "business_name": getattr(settings, "INVOICE_COMPANY_NAME", "Uzhavan Ulagam"),
            "address": getattr(settings, "INVOICE_COMPANY_ADDRESS", ""),
            "phone": getattr(settings, "INVOICE_COMPANY_PHONE", ""),
            "email": getattr(settings, "INVOICE_COMPANY_EMAIL", ""),
            "gstin": getattr(settings, "INVOICE_COMPANY_GSTIN", ""),
            "role": "platform",
        }
    prof = getattr(user, "profile", None)
    display = prof.display_name if prof else (user.get_full_name() or user.username)
    return {
        "name": display,
        "username": user.username,
        "business_name": (prof.business_name if prof and prof.business_name else display),
        "address": (prof.village_area if prof and prof.village_area else "-"),
        "phone": (prof.contact_phone if prof and prof.contact_phone else "-"),
        "email": user.email or "-",
        "gstin": (prof.gstin if prof and prof.gstin else ""),
        "role": (prof.get_role_display() if prof else ""),
    }


def _tax_rate_for(tx_type: str) -> Decimal:
    mapping = {
        TransactionType.VEG_ORDER: getattr(settings, "TAX_RATE_VEG_PCT", "0.00"),
        TransactionType.MANURE_ORDER: getattr(settings, "TAX_RATE_MANURE_PCT", "5.00"),
        TransactionType.TRANSPORT_BOOKING: getattr(settings, "TAX_RATE_TRANSPORT_PCT", "5.00"),
        TransactionType.WASTE_FEED: getattr(settings, "TAX_RATE_WASTE_FEED_PCT", "0.00"),
    }
    return Decimal(str(mapping.get(tx_type, "0.00"))).quantize(Decimal("0.01"))


def build_invoice_payload(target, tx_type: str) -> dict:
    """Build seller, buyer, line items, and domain metadata from any transaction object."""
    tax_pct = _tax_rate_for(tx_type)
    shipping = Decimal("0.00")
    discount = Decimal("0.00")
    meta = {}
    seller = None
    buyer = None
    order_ref = ""
    invoice_type = InvoiceType.VEG_SALE
    line_items = []

    if tx_type == TransactionType.VEG_ORDER:
        invoice_type = InvoiceType.VEG_SALE
        seller = target.listing.farmer
        buyer = target.buyer
        order_ref = target.readable_id
        qty = Decimal(target.qty_kg)
        unit_price = Decimal(target.unit_price)
        base_total = (qty * unit_price).quantize(Decimal("0.01"))
        tax_amt = (base_total * tax_pct / Decimal("100")).quantize(Decimal("0.01"))
        line_items.append({
            "name": target.listing.vegetable.name_en,
            "description": f"{target.listing.vegetable.name_ta} | Grade {target.listing.grade} | Listing {target.listing.readable_id}",
            "qty": str(qty),
            "unit": "kg",
            "unit_price": str(unit_price),
            "tax_pct": str(tax_pct),
            "tax_amount": str(tax_amt),
            "line_total": str((base_total + tax_amt).quantize(Decimal("0.01"))),
        })
        meta = {
            "listing_ref": target.listing.readable_id,
            "grade": target.listing.grade,
            "pickup_area": target.listing.village_area,
            "drop_area": target.drop_area,
            "hsn_sac": "0709 (Fresh Vegetables)",
        }

    elif tx_type == TransactionType.MANURE_ORDER:
        invoice_type = InvoiceType.MANURE_SALE
        seller = target.manure_listing.farm_owner
        buyer = target.farmer_buyer
        order_ref = target.readable_id
        qty = Decimal(target.qty_kg)
        unit_price = Decimal(target.unit_price)
        unit_label = getattr(target.manure_listing, "unit", "kg") or "kg"
        base_total = (qty * unit_price).quantize(Decimal("0.01"))
        tax_amt = (base_total * tax_pct / Decimal("100")).quantize(Decimal("0.01"))
        line_items.append({
            "name": str(target.manure_listing.get_manure_type_display()),
            "description": f"{target.manure_listing.get_category_display()} | Listing {target.manure_listing.readable_id}",
            "qty": str(qty),
            "unit": unit_label,
            "unit_price": str(unit_price),
            "tax_pct": str(tax_pct),
            "tax_amount": str(tax_amt),
            "line_total": str((base_total + tax_amt).quantize(Decimal("0.01"))),
        })
        meta = {
            "listing_ref": target.manure_listing.readable_id,
            "category": str(target.manure_listing.get_category_display()),
            "pickup_area": target.manure_listing.village_area,
            "drop_area": target.drop_area,
            "hsn_sac": "Farm Product / Organic Input",
        }

    elif tx_type == TransactionType.TRANSPORT_BOOKING:
        invoice_type = InvoiceType.TRANSPORT_BOOKING
        seller = target.owner
        buyer = target.renter
        order_ref = target.readable_id
        base_total = Decimal(target.total_price).quantize(Decimal("0.01"))
        tax_amt = (base_total * tax_pct / Decimal("100")).quantize(Decimal("0.01"))
        veh = target.vehicle
        line_items.append({
            "name": f"{veh.display_name} Rental",
            "description": f"{veh.get_vehicle_type_display()} | {veh.vehicle_number} | {target.pickup_location} -> {target.drop_location} ({target.distance_km} km, {target.duration_days} day(s))",
            "qty": str(target.duration_days),
            "unit": "booking",
            "unit_price": str(base_total),
            "tax_pct": str(tax_pct),
            "tax_amount": str(tax_amt),
            "line_total": str((base_total + tax_amt).quantize(Decimal("0.01"))),
        })
        meta = {
            "vehicle_number": veh.vehicle_number,
            "vehicle_type": str(veh.get_vehicle_type_display()),
            "capacity_kg": str(veh.capacity_kg),
            "pickup_location": target.pickup_location,
            "drop_location": target.drop_location,
            "distance_km": str(target.distance_km),
            "booking_date": str(target.booking_date),
            "duration_days": target.duration_days,
            "cargo_description": target.cargo_description,
            "hsn_sac": "996511 (Goods Transport Service)",
        }

    elif tx_type == TransactionType.WASTE_FEED:
        invoice_type = InvoiceType.WASTE_FEED
        seller = target.waste_lot.sorted_by
        buyer = target.farm_owner
        order_ref = target.readable_id
        qty = Decimal(target.qty_kg)
        # Nominal handling fee ₹1/kg for feed-safe waste sorting & logistics
        unit_price = Decimal("1.00")
        base_total = (qty * unit_price).quantize(Decimal("0.01"))
        tax_amt = (base_total * tax_pct / Decimal("100")).quantize(Decimal("0.01"))
        line_items.append({
            "name": f"Feed-Safe {target.waste_lot.vegetable.name_en} Lot",
            "description": f"Wastage Lot {target.waste_lot.readable_id} | Drop: {target.drop_area}",
            "qty": str(qty),
            "unit": "kg",
            "unit_price": str(unit_price),
            "tax_pct": str(tax_pct),
            "tax_amount": str(tax_amt),
            "line_total": str((base_total + tax_amt).quantize(Decimal("0.01"))),
        })
        meta = {
            "lot_ref": target.waste_lot.readable_id,
            "drop_area": target.drop_area,
            "hsn_sac": "2308 (Vegetable Animal Feed)",
        }

    subtotal = sum((Decimal(item["qty"]) * Decimal(item["unit_price"]) for item in line_items), Decimal("0.00"))
    # For transport booking line item, unit_price is already the full trip base fare for duration_days
    if tx_type == TransactionType.TRANSPORT_BOOKING and line_items:
        subtotal = Decimal(line_items[0]["unit_price"])
    subtotal = subtotal.quantize(Decimal("0.01"))
    tax = sum((Decimal(item["tax_amount"]) for item in line_items), Decimal("0.00")).quantize(Decimal("0.01"))
    grand_total = (subtotal + tax + shipping - discount).quantize(Decimal("0.01"))

    seller_snap = _user_snapshot(seller)
    buyer_snap = _user_snapshot(buyer)
    is_b2b = bool(buyer_snap.get("gstin"))

    return {
        "invoice_type": invoice_type,
        "seller": seller,
        "buyer": buyer,
        "order_ref": order_ref,
        "seller_snapshot": seller_snap,
        "buyer_snapshot": buyer_snap,
        "is_b2b": is_b2b,
        "line_items": line_items,
        "subtotal": subtotal,
        "tax": tax,
        "shipping": shipping,
        "discount": discount,
        "total": grand_total,
        "meta": meta,
    }


class InvoiceService:
    """Reusable service for generating immutable sequential invoices and PDFs."""

    @staticmethod
    def next_invoice_number(year: int | None = None) -> str:
        year = year or timezone.now().year
        with transaction.atomic():
            seq, _ = InvoiceSequence.objects.select_for_update().get_or_create(
                year=year,
                defaults={"last_number": 0},
            )
            seq.last_number += 1
            seq.save(update_fields=["last_number"])
            return f"INV-{year}-{seq.last_number:04d}"

    @classmethod
    def create_for_payment(cls, payment: Payment, *, async_pdf: bool = True) -> Invoice:
        """Create or retrieve the immutable Invoice for a successful Payment."""
        existing = Invoice.objects.filter(payment=payment).first()
        if existing:
            return existing

        target = payment.target
        if target is None:
            raise ValueError(f"Payment {payment.readable_id} has no linked transaction target.")

        payload = build_invoice_payload(target, payment.transaction_type)
        now_date = timezone.localdate()

        with transaction.atomic():
            # Double-check inside transaction for idempotency
            existing = Invoice.objects.filter(payment=payment).first()
            if existing:
                return existing

            inv_no = cls.next_invoice_number(now_date.year)
            invoice = Invoice.objects.create(
                user=payment.user,
                seller=payload["seller"],
                payment=payment,
                order=payment.order,
                content_type=payment.content_type,
                object_id=payment.object_id,
                invoice_type=payload["invoice_type"],
                invoice_no=inv_no,
                invoice_date=now_date,
                due_date=now_date + timedelta(days=7),
                order_ref=payload["order_ref"] or payment.order_ref,
                is_b2b=payload["is_b2b"],
                subtotal=payment.subtotal_amount or payload["subtotal"],
                tax=payment.tax_amount,
                shipping_charges=payment.shipping_amount,
                discount=payment.discount_amount,
                total=payment.amount,
                currency=payment.currency,
                amount_in_words=amount_to_words_inr(payment.amount),
                seller_snapshot=payload["seller_snapshot"],
                buyer_snapshot=payload["buyer_snapshot"],
                line_items=payload["line_items"],
                meta=payload["meta"],
                payment_method=payment.get_method_display(),
                payment_ref=payment.gateway_payment_id or payment.readable_id,
                status=InvoiceStatus.GENERATING,
            )

        if async_pdf and not getattr(settings, "TESTING", False):
            cls.schedule_pdf_generation(invoice.pk)
        else:
            cls.generate_pdf_for_invoice(invoice.pk)
            invoice.refresh_from_db()

        return invoice

    @classmethod
    def schedule_pdf_generation(cls, invoice_id: int) -> None:
        """Run PDF rendering in a background thread (non-blocking) after DB commit."""
        def _run():
            try:
                cls.generate_pdf_for_invoice(invoice_id)
            except Exception:
                logger.exception("Async PDF generation failed for invoice %s", invoice_id)

        def _dispatch():
            t = threading.Thread(target=_run, daemon=True, name=f"invoice-pdf-{invoice_id}")
            t.start()

        transaction.on_commit(_dispatch)

    @classmethod
    def get_logo_path(cls):
        """Return absolute filesystem path to the website cow-farmer logo (static/images/logo.png)."""
        from pathlib import Path

        path = Path(settings.BASE_DIR) / "static" / "images" / "logo.png"
        return path if path.exists() else None

    @classmethod
    def get_logo_data_uri(cls) -> str:
        import base64

        path = cls.get_logo_path()
        if not path:
            return ""
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        return f"data:image/png;base64,{b64}"

    @classmethod
    def render_pdf_bytes(cls, invoice: Invoice) -> bytes:
        """Render invoice PDF using WeasyPrint when available, else crisp ReportLab layout."""
        try:
            import weasyprint  # type: ignore

            html = render_to_string(
                "payments/invoice_pdf.html",
                {
                    "invoice": invoice,
                    "logo_data_uri": cls.get_logo_data_uri(),
                    "company_name": settings.INVOICE_COMPANY_NAME,
                    "company_address": settings.INVOICE_COMPANY_ADDRESS,
                    "company_gstin": settings.INVOICE_COMPANY_GSTIN,
                    "company_email": settings.INVOICE_COMPANY_EMAIL,
                    "company_phone": settings.INVOICE_COMPANY_PHONE,
                },
            )
            return weasyprint.HTML(string=html).write_pdf()
        except Exception:
            return cls._render_reportlab_pdf(invoice)

    @classmethod
    def _render_reportlab_pdf(cls, invoice: Invoice) -> bytes:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

        buf = io.BytesIO()
        doc = SimpleDocTemplate(
            buf,
            pagesize=A4,
            leftMargin=16 * mm,
            rightMargin=16 * mm,
            topMargin=16 * mm,
            bottomMargin=16 * mm,
            title=f"Invoice {invoice.invoice_no}",
        )
        styles = getSampleStyleSheet()
        brand_green = colors.HexColor("#1b5e36")
        light_bg = colors.HexColor("#f2f7f4")
        border_col = colors.HexColor("#d1dfd6")
        muted = colors.HexColor("#4b5563")

        h_title = ParagraphStyle("InvTitle", parent=styles["Heading1"], textColor=brand_green, fontSize=18, spaceAfter=2)
        h_sub = ParagraphStyle("InvSub", parent=styles["Normal"], textColor=muted, fontSize=9, spaceAfter=4)
        label = ParagraphStyle("Label", parent=styles["Normal"], textColor=brand_green, fontSize=8.5, leading=11, spaceAfter=2)
        cell = ParagraphStyle("Cell", parent=styles["Normal"], fontSize=8.5, leading=11)
        cell_bold = ParagraphStyle("CellBold", parent=styles["Normal"], fontSize=9, leading=12)

        elements = []

        # Header banner table with exact website cow-farmer logo
        company_name = getattr(settings, "INVOICE_COMPANY_NAME", "Uzhavan Ulagam")
        company_addr = getattr(settings, "INVOICE_COMPANY_ADDRESS", "")
        company_gstin = getattr(settings, "INVOICE_COMPANY_GSTIN", "")
        inv_kind = "TAX INVOICE (B2B)" if invoice.is_b2b else "INVOICE (B2C)"

        logo_path = cls.get_logo_path()
        if logo_path:
            logo_flowable = RLImage(str(logo_path), width=26 * mm, height=13 * mm, kind="proportional")
            brand_cell = Table(
                [[logo_flowable, Paragraph(f"<b>{company_name}</b><br/><font size=8 color='#4b5563'>{company_addr}<br/>GSTIN: {company_gstin}</font>", h_sub)]],
                colWidths=[28 * mm, 82 * mm],
            )
            brand_cell.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]))
            header_data = [
                [
                    brand_cell,
                    Paragraph(
                        f"<b><font color='#1b5e36'>{inv_kind}</font></b><br/>"
                        f"<font size=11 color='#1b5e36'><b>{invoice.invoice_no}</b></font><br/>"
                        f"<font size=8 color='#4b5563'>Date: {invoice.invoice_date} | Due: {invoice.due_date}<br/>"
                        f"Order Ref: <b>{invoice.order_ref}</b></font>",
                        ParagraphStyle("R", parent=styles["Normal"], alignment=2, leading=11),
                    ),
                ],
            ]
            ht = Table(header_data, colWidths=[112 * mm, 66 * mm])
            ht.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LINEBELOW", (0, 0), (-1, 0), 1.5, brand_green),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 8),
            ]))
        else:
            header_data = [
                [
                    Paragraph(f"<b>{company_name}</b>", h_title),
                    Paragraph(f"<b>{inv_kind}</b><br/><font size=10>{invoice.invoice_no}</font>", ParagraphStyle("R", parent=styles["Normal"], alignment=2, textColor=brand_green)),
                ],
                [
                    Paragraph(f"{company_addr}<br/>GSTIN: {company_gstin}", h_sub),
                    Paragraph(
                        f"Date: {invoice.invoice_date}<br/>Due: {invoice.due_date}<br/>Order Ref: <b>{invoice.order_ref}</b>",
                        ParagraphStyle("RM", parent=styles["Normal"], alignment=2, fontSize=8.5, textColor=muted),
                    ),
                ],
            ]
            ht = Table(header_data, colWidths=[110 * mm, 68 * mm])
            ht.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 1), (-1, 1), 1.5, brand_green),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 8),
            ]))
        elements.append(ht)
        elements.append(Spacer(1, 6 * mm))

        # Seller & Buyer blocks
        s = invoice.seller_snapshot or {}
        b = invoice.buyer_snapshot or {}
        s_gst = f"<br/>GSTIN: {s.get('gstin')}" if s.get("gstin") else ""
        b_gst = f"<br/>GSTIN: {b.get('gstin')}" if b.get("gstin") else ""

        parties = Table(
            [
                [Paragraph("<b>SELLER / SUPPLIER</b>", label), Paragraph("<b>BILL TO / BUYER</b>", label)],
                [
                    Paragraph(
                        f"<b>{s.get('business_name', s.get('name', '-'))}</b><br/>"
                        f"{s.get('address', '-')}<br/>Phone: {s.get('phone', '-')}{s_gst}",
                        cell,
                    ),
                    Paragraph(
                        f"<b>{b.get('business_name', b.get('name', '-'))}</b><br/>"
                        f"{b.get('address', '-')}<br/>Phone: {b.get('phone', '-')}<br/>Email: {b.get('email', '-')}{b_gst}",
                        cell,
                    ),
                ],
            ],
            colWidths=[89 * mm, 89 * mm],
        )
        parties.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), light_bg),
            ("BOX", (0, 0), (-1, -1), 0.5, border_col),
            ("INNERGRID", (0, 0), (1, 1), 0.5, border_col),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("PADDING", (0, 0), (-1, -1), 6),
        ]))
        elements.append(parties)
        elements.append(Spacer(1, 5 * mm))

        # Transport / extra metadata strip if present
        meta = invoice.meta or {}
        if invoice.invoice_type == InvoiceType.TRANSPORT_BOOKING and meta:
            route_tbl = Table(
                [[
                    Paragraph(f"<b>Vehicle:</b> {meta.get('vehicle_number', '-')} ({meta.get('vehicle_type', '-')})", cell),
                    Paragraph(f"<b>Route:</b> {meta.get('pickup_location', '-')} to {meta.get('drop_location', '-')}", cell),
                    Paragraph(f"<b>Distance:</b> {meta.get('distance_km', '-')} km | <b>Date:</b> {meta.get('booking_date', '-')}", cell),
                ]],
                colWidths=[60 * mm, 68 * mm, 50 * mm],
            )
            route_tbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#eef4fb")),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#bfd3ec")),
                ("PADDING", (0, 0), (-1, -1), 6),
            ]))
            elements.append(route_tbl)
            elements.append(Spacer(1, 4 * mm))

        # Line items table
        rows = [[
            Paragraph("<b>Item &amp; Description</b>", ParagraphStyle("TH", parent=cell, textColor=colors.white)),
            Paragraph("<b>Qty</b>", ParagraphStyle("THR", parent=cell, textColor=colors.white, alignment=2)),
            Paragraph("<b>Unit Price</b>", ParagraphStyle("THR", parent=cell, textColor=colors.white, alignment=2)),
            Paragraph("<b>GST %</b>", ParagraphStyle("THR", parent=cell, textColor=colors.white, alignment=2)),
            Paragraph("<b>Tax (Rs.)</b>", ParagraphStyle("THR", parent=cell, textColor=colors.white, alignment=2)),
            Paragraph("<b>Line Total</b>", ParagraphStyle("THR", parent=cell, textColor=colors.white, alignment=2)),
        ]]
        for item in invoice.line_items or []:
            desc = (item.get("description") or "").replace("→", "->").replace("₹", "Rs. ")
            name = (item.get("name") or "").replace("₹", "Rs. ")
            # Keep ASCII-safe fallback for core Helvetica font
            rows.append([
                Paragraph(f"<b>{name}</b><br/><font size=7.5 color='#555555'>{desc}</font>", cell),
                Paragraph(f"{item.get('qty')} {item.get('unit', '')}", ParagraphStyle("R", parent=cell, alignment=2)),
                Paragraph(f"Rs. {item.get('unit_price')}", ParagraphStyle("R", parent=cell, alignment=2)),
                Paragraph(f"{item.get('tax_pct')}%", ParagraphStyle("R", parent=cell, alignment=2)),
                Paragraph(f"Rs. {item.get('tax_amount')}", ParagraphStyle("R", parent=cell, alignment=2)),
                Paragraph(f"<b>Rs. {item.get('line_total')}</b>", ParagraphStyle("R", parent=cell, alignment=2)),
            ])

        items_tbl = Table(rows, colWidths=[72 * mm, 20 * mm, 24 * mm, 16 * mm, 22 * mm, 24 * mm], repeatRows=1)
        items_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), brand_green),
            ("GRID", (0, 0), (-1, -1), 0.5, border_col),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("PADDING", (0, 0), (-1, -1), 6),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, light_bg]),
        ]))
        elements.append(items_tbl)
        elements.append(Spacer(1, 5 * mm))

        # Totals summary
        totals_data = [
            ["Subtotal", f"Rs. {invoice.subtotal}"],
            ["GST / Tax", f"Rs. {invoice.tax}"],
            ["Shipping / Transport", f"Rs. {invoice.shipping_charges}"],
            ["Discount", f"- Rs. {invoice.discount}"],
            ["GRAND TOTAL", f"Rs. {invoice.total}"],
        ]
        totals_tbl = Table(totals_data, colWidths=[50 * mm, 34 * mm], hAlign="RIGHT")
        totals_tbl.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.4, border_col),
            ("ALIGN", (1, 0), (1, -1), "RIGHT"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("PADDING", (0, 0), (-1, -1), 5),
            ("BACKGROUND", (0, -1), (-1, -1), brand_green),
            ("TEXTCOLOR", (0, -1), (-1, -1), colors.white),
            ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ]))
        elements.append(totals_tbl)
        elements.append(Spacer(1, 4 * mm))

        # Amount in words + payment reference
        elements.append(Paragraph(f"<b>Amount in Words:</b> {invoice.amount_in_words}", cell_bold))
        elements.append(Spacer(1, 2 * mm))
        elements.append(Paragraph(
            f"<b>Payment Method:</b> {invoice.payment_method} &nbsp;|&nbsp; "
            f"<b>Transaction Ref:</b> {invoice.payment_ref} &nbsp;|&nbsp; "
            f"<b>Status:</b> {invoice.get_status_display()}",
            cell,
        ))
        elements.append(Spacer(1, 6 * mm))

        # Terms & footer
        elements.append(Paragraph(
            "<b>Terms &amp; Conditions:</b> This is a computer-generated invoice issued via Uzhavan Ulagam marketplace. "
            "Fresh agricultural produce is exempt from GST under applicable HSN rules. "
            "Disputes, if any, are subject to Coimbatore jurisdiction. "
            f"For support contact {getattr(settings, 'INVOICE_COMPANY_EMAIL', 'billing@uzhavanulagam.example')}.",
            ParagraphStyle("Terms", parent=styles["Normal"], fontSize=7.5, textColor=muted, leading=10),
        ))

        doc.build(elements)
        return buf.getvalue()

    @classmethod
    def generate_pdf_for_invoice(cls, invoice_id: int) -> Invoice | None:
        invoice = Invoice.objects.filter(pk=invoice_id).first()
        if not invoice:
            return None
        try:
            pdf_bytes = cls.render_pdf_bytes(invoice)
            if not os.environ.get("VERCEL"):
                filename = f"{invoice.invoice_no}.pdf"
                invoice.file.save(filename, ContentFile(pdf_bytes), save=False)
            if invoice.status == InvoiceStatus.GENERATING:
                invoice.status = InvoiceStatus.ISSUED
            update_fields = ["status", "updated_at"] if os.environ.get("VERCEL") else ["file", "status", "updated_at"]
            invoice.save(update_fields=update_fields)
            return invoice
        except Exception:
            logger.exception("Failed to save PDF for invoice %s", invoice_id)
            invoice.status = InvoiceStatus.FAILED
            invoice.save(update_fields=["status", "updated_at"])
            return invoice
