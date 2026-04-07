#!/usr/bin/env python3
"""
KBM AI Accounts Receivable Agent
Standalone local application for contract management, invoice generation, and payment tracking.
Uses Claude Vision API to scan contracts and bank statements.
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog, scrolledtext
import sqlite3
import os
import sys
import json
import re
import base64
import threading
import shutil
from datetime import datetime, timedelta

# Set API key from environment variable
# Export ANTHROPIC_API_KEY in your shell before running this application
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")

# ── Configuration ────────────────────────────────────────────────────────────

APP_TITLE = "KBM AI Accounts Receivable Agent"
DB_NAME = "ar_agent.db"
DOCS_DIR = "ar_documents"
INVOICES_DIR = os.path.join(DOCS_DIR, "invoices")
CONTRACTS_DIR = os.path.join(DOCS_DIR, "contracts")
DELIVERY_DIR = os.path.join(DOCS_DIR, "delivery_notes")
FONT_MAIN = ("Segoe UI", 10)
FONT_SMALL = ("Consolas", 9)
FONT_HEADING = ("Segoe UI", 12, "bold")

# Ensure directories exist
for d in [DOCS_DIR, INVOICES_DIR, CONTRACTS_DIR, DELIVERY_DIR]:
    os.makedirs(d, exist_ok=True)


# ── Database ─────────────────────────────────────────────────────────────────

def get_db():
    db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), DB_NAME)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    conn = get_db()
    c = conn.cursor()

    c.execute("""CREATE TABLE IF NOT EXISTS opportunities (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        opp_ref TEXT UNIQUE NOT NULL,
        customer_name TEXT DEFAULT '',
        description TEXT DEFAULT '',
        total_value REAL DEFAULT 0,
        invoiced_amount REAL DEFAULT 0,
        paid_amount REAL DEFAULT 0,
        balance REAL DEFAULT 0,
        currency TEXT DEFAULT 'USD',
        status TEXT DEFAULT 'Open',
        created_at TEXT,
        updated_at TEXT
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS contracts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        opportunity_id INTEGER REFERENCES opportunities(id),
        contract_ref TEXT DEFAULT '',
        customer_name TEXT DEFAULT '',
        description TEXT DEFAULT '',
        contract_value REAL DEFAULT 0,
        currency TEXT DEFAULT 'USD',
        start_date TEXT DEFAULT '',
        end_date TEXT DEFAULT '',
        payment_terms_json TEXT DEFAULT '[]',
        payment_terms_text TEXT DEFAULT '',
        file_name TEXT DEFAULT '',
        file_path TEXT DEFAULT '',
        parse_status TEXT DEFAULT 'Pending',
        ai_raw_response TEXT DEFAULT '',
        created_at TEXT,
        updated_at TEXT
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS milestones (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        contract_id INTEGER REFERENCES contracts(id),
        opportunity_id INTEGER REFERENCES opportunities(id),
        milestone_number INTEGER DEFAULT 1,
        description TEXT DEFAULT '',
        percentage REAL DEFAULT 0,
        amount REAL DEFAULT 0,
        condition TEXT DEFAULT '',
        due_date TEXT DEFAULT '',
        status TEXT DEFAULT 'Pending',
        invoice_id INTEGER DEFAULT NULL,
        created_at TEXT
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS invoices (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        invoice_number TEXT UNIQUE NOT NULL,
        opportunity_id INTEGER REFERENCES opportunities(id),
        contract_id INTEGER,
        milestone_id INTEGER,
        customer_name TEXT DEFAULT '',
        contract_ref TEXT DEFAULT '',
        opp_ref TEXT DEFAULT '',
        description TEXT DEFAULT '',
        invoice_date TEXT,
        due_date TEXT,
        amount REAL DEFAULT 0,
        vat_pct REAL DEFAULT 0,
        vat_amount REAL DEFAULT 0,
        total_amount REAL DEFAULT 0,
        amount_paid REAL DEFAULT 0,
        balance_due REAL DEFAULT 0,
        payment_terms TEXT DEFAULT '',
        currency TEXT DEFAULT 'USD',
        status TEXT DEFAULT 'Draft',
        delivery_note_path TEXT DEFAULT '',
        signoff_path TEXT DEFAULT '',
        pdf_path TEXT DEFAULT '',
        created_at TEXT,
        updated_at TEXT
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS invoice_lines (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        invoice_id INTEGER REFERENCES invoices(id),
        line_number INTEGER DEFAULT 1,
        description TEXT DEFAULT '',
        quantity REAL DEFAULT 1,
        unit_price REAL DEFAULT 0,
        amount REAL DEFAULT 0
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS payments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        opportunity_id INTEGER REFERENCES opportunities(id),
        invoice_id INTEGER,
        payment_date TEXT,
        amount REAL DEFAULT 0,
        currency TEXT DEFAULT 'USD',
        reference TEXT DEFAULT '',
        bank_description TEXT DEFAULT '',
        source TEXT DEFAULT 'Manual',
        created_at TEXT
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS bank_imports (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_name TEXT,
        file_path TEXT,
        import_date TEXT,
        transactions_found INTEGER DEFAULT 0,
        transactions_matched INTEGER DEFAULT 0,
        ai_raw_response TEXT DEFAULT '',
        status TEXT DEFAULT 'Imported'
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS activity_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        entity_type TEXT,
        entity_id INTEGER,
        action TEXT,
        details TEXT DEFAULT '',
        created_at TEXT
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        full_name TEXT DEFAULT '',
        role TEXT DEFAULT 'AR',
        active INTEGER DEFAULT 1
    )""")

    # Seed default users
    for uname, pwd, fname in [("AR1", "ar1@2026", "AR User 1"), ("AR2", "ar2@2026", "AR User 2")]:
        existing = c.execute("SELECT id FROM users WHERE username=?", (uname,)).fetchone()
        if not existing:
            c.execute("INSERT INTO users (username, password, full_name, role) VALUES (?,?,?,?)",
                      (uname, pwd, fname, "AR"))

    conn.commit()
    conn.close()


def log_activity(entity_type, entity_id, action, details=""):
    conn = get_db()
    conn.execute("INSERT INTO activity_log (entity_type, entity_id, action, details, created_at) VALUES (?,?,?,?,?)",
                 (entity_type, entity_id, action, details, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()
    conn.close()


def next_opp_ref():
    conn = get_db()
    row = conn.execute("SELECT opp_ref FROM opportunities ORDER BY id DESC LIMIT 1").fetchone()
    conn.close()
    if row and row["opp_ref"]:
        try:
            num = int(row["opp_ref"].split("-")[1]) + 1
        except (IndexError, ValueError):
            num = 1
    else:
        num = 1
    return f"OPP-{num:04d}"


def next_invoice_number():
    year = datetime.now().year
    conn = get_db()
    row = conn.execute("SELECT invoice_number FROM invoices WHERE invoice_number LIKE ? ORDER BY id DESC LIMIT 1",
                       (f"INV-{year}-%",)).fetchone()
    conn.close()
    if row:
        try:
            num = int(row["invoice_number"].split("-")[2]) + 1
        except (IndexError, ValueError):
            num = 1
    else:
        num = 1
    return f"INV-{year}-{num:04d}"


def recalc_opportunity(opp_id):
    conn = get_db()
    c = conn.cursor()
    # Total from contracts
    row = c.execute("SELECT COALESCE(SUM(contract_value),0) FROM contracts WHERE opportunity_id=?", (opp_id,)).fetchone()
    total = row[0]
    # Invoiced
    row = c.execute("SELECT COALESCE(SUM(total_amount),0) FROM invoices WHERE opportunity_id=? AND status != 'Cancelled'",
                    (opp_id,)).fetchone()
    invoiced = row[0]
    # Paid
    row = c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE opportunity_id=?", (opp_id,)).fetchone()
    paid = row[0]
    balance = total - paid
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    status = "Closed" if balance <= 0 and total > 0 else "Open"
    c.execute("UPDATE opportunities SET total_value=?, invoiced_amount=?, paid_amount=?, balance=?, status=?, updated_at=? WHERE id=?",
              (total, invoiced, paid, balance, status, now, opp_id))
    conn.commit()
    conn.close()


# ── AI Parsing ───────────────────────────────────────────────────────────────

CONTRACT_PROMPT = """Analyze this contract/invoice/awarding letter document and extract the following information as JSON.
The document may be in Arabic, English, or both. Read ALL text carefully including Arabic text.
Return ONLY valid JSON, no markdown fences, no explanation.

{
  "contract_ref": "the contract number, transaction number (رقم المعاملة), or reference number from the document",
  "customer_name": "the customer/client/awarding organization name (e.g. the entity issuing the contract or awarding letter)",
  "description": "brief description/scope of work in English (translate from Arabic if needed, 1-2 sentences)",
  "contract_value": 0.00,
  "currency": "KWD or USD (IMPORTANT: If document is from Kuwait, Arabic, mentions د.ك or دينار كويتي, or amounts have no explicit USD/$, default to KWD)",
  "start_date": "YYYY-MM-DD or empty string",
  "end_date": "YYYY-MM-DD or empty string (look for فترة العقد للتوريد)",
  "payment_terms": "e.g. Net 30 days, or 50% advance + 50% on delivery, etc. Summarize all payment conditions in English.",
  "payment_milestones": [
    {
      "milestone_number": 1,
      "description": "milestone description in English",
      "percentage": 0.0,
      "amount": 0.0,
      "condition": "payment condition/trigger"
    }
  ]
}

Important:
- The CUSTOMER is the FIRST PARTY (الطرف الأول) - the entity PAYING for services (e.g. government body, organization).
  Examples: الهيئة العامة للمعلومات المدنية = Public Authority for Civil Information (PACI),
  جامعة الكويت = Kuwait University
- The VENDOR/SUPPLIER is the SECOND PARTY (الطرف الثاني) - Khorafi Business Machines / GBM / KBM. This is NOT the customer.
- contract_ref: Look for عقد رقم (contract number), رقم المعاملة (transaction number), or any reference number.
- contract_value: Look for قيمة العقد (contract value), القيمة الإجمالية (total value), الإجمالي العام (grand total).
  Parse Arabic-Indian numbers correctly. KWD amounts use د.ك currency.
- payment_terms: Look for شروط الدفع (payment terms), التأمين النهائي (final guarantee/bond),
  كفالة بنكية (bank guarantee). Include guarantee percentages and conditions.
  Also look in the price schedule (جدول الأسعار) for payment structure.
- If a field cannot be determined, use empty string or 0.
- For payment_milestones, extract ALL payment terms, installments, or milestone payments mentioned.
- If no milestones found, return a single milestone with 100% and the full contract value.
- Look for bank guarantee (كفالة بنكية / التأمين النهائي) amounts and conditions — include in payment_terms."""

BANK_PROMPT = """Extract ALL credit transactions from this bank statement as a JSON array.
Return ONLY valid JSON, no markdown fences.
[{"date": "YYYY-MM-DD", "description": "text", "amount": 0.00, "reference": "ref if any"}]"""


class AIParser:
    """Parse PDFs using Claude Vision API."""

    def __init__(self):
        self.client = None
        self.error = None

    def _init_client(self):
        if self.client:
            return True
        try:
            from anthropic import Anthropic
            API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
            self.client = Anthropic(api_key=API_KEY)
            return True
        except Exception as e:
            self.error = str(e)
            self.client = None
            return False

    def _pdf_to_images(self, pdf_path, max_pages=30, dpi=150):
        import fitz
        doc = fitz.open(pdf_path)
        total = len(doc)
        # Auto-reduce DPI for large documents to stay within API limits
        if total > 20:
            dpi = 100
        elif total > 10:
            dpi = 120
        images = []
        for i in range(min(total, max_pages)):
            pix = doc[i].get_pixmap(dpi=dpi)
            b64 = base64.b64encode(pix.tobytes("png")).decode()
            images.append({
                "type": "image",
                "source": {"type": "base64", "media_type": "image/png", "data": b64}
            })
        doc.close()
        return images

    def _pdf_to_text(self, pdf_path):
        """Extract text from all pages as fallback/supplement."""
        import fitz
        doc = fitz.open(pdf_path)
        text = ""
        for i in range(len(doc)):
            page_text = doc[i].get_text()
            if page_text.strip():
                text += f"\n--- Page {i+1} ---\n{page_text}"
        doc.close()
        return text

    def parse_contract(self, pdf_path):
        """Returns (dict, error_string)."""
        if not self._init_client():
            return None, f"Claude API not available: {self.error}"
        try:
            import fitz
        except ImportError:
            return None, "PyMuPDF not installed. Run: pip install PyMuPDF"
        try:
            # Get page count
            doc = fitz.open(pdf_path)
            total_pages = len(doc)
            doc.close()

            # For large docs, send images of key pages + full text extraction
            if total_pages > 15:
                # Send first page, last 5 pages as images (where financials usually are)
                # Plus full text of all pages
                images = []
                doc = fitz.open(pdf_path)
                # First 3 pages (cover, parties, intro)
                key_pages = list(range(min(3, total_pages)))
                # Last 8 pages (usually have commercials, payment terms, pricing)
                key_pages += list(range(max(total_pages - 8, 3), total_pages))
                # Remove duplicates, keep order
                key_pages = sorted(set(key_pages))
                for i in key_pages:
                    pix = doc[i].get_pixmap(dpi=120)
                    b64 = base64.b64encode(pix.tobytes("png")).decode()
                    images.append({
                        "type": "image",
                        "source": {"type": "base64", "media_type": "image/png", "data": b64}
                    })
                doc.close()

                # Also extract all text
                full_text = self._pdf_to_text(pdf_path)
                text_note = (f"\n\nNote: This document has {total_pages} pages. "
                             f"Images of pages {[p+1 for p in key_pages]} are shown above. "
                             f"Below is the full text extracted from ALL {total_pages} pages:\n"
                             f"{full_text[:15000]}")

                content = images + [{"type": "text", "text": CONTRACT_PROMPT + text_note}]
            else:
                images = self._pdf_to_images(pdf_path)
                content = images + [{"type": "text", "text": CONTRACT_PROMPT}]

            msg = self.client.messages.create(
                model="claude-sonnet-4-20250514",
                max_tokens=4096,
                messages=[{"role": "user", "content": content}]
            )
            raw = msg.content[0].text.strip()
            if raw.startswith("```"):
                raw = re.sub(r"^```\w*\n?", "", raw)
                raw = re.sub(r"\n?```$", "", raw)
            return json.loads(raw), None
        except json.JSONDecodeError as e:
            return None, f"Failed to parse AI response as JSON: {e}\nRaw: {raw[:500]}"
        except Exception as e:
            return None, f"AI parsing error: {e}"

    def parse_bank_statement(self, pdf_path):
        """Returns (list_of_transactions, error_string)."""
        if not self._init_client():
            return None, f"Claude API not available: {self.error}"
        try:
            images = self._pdf_to_images(pdf_path, max_pages=10)
            content = images + [{"type": "text", "text": BANK_PROMPT}]
            msg = self.client.messages.create(
                model="claude-sonnet-4-20250514",
                max_tokens=4096,
                messages=[{"role": "user", "content": content}]
            )
            raw = msg.content[0].text.strip()
            if raw.startswith("```"):
                raw = re.sub(r"^```\w*\n?", "", raw)
                raw = re.sub(r"\n?```$", "", raw)
            return json.loads(raw), None
        except Exception as e:
            return None, str(e)


_parser = AIParser()


# ── Invoice PDF Generator ────────────────────────────────────────────────────

class InvoicePDF:
    @staticmethod
    def generate(invoice, lines, output_path):
        try:
            from reportlab.lib.pagesizes import A4
            from reportlab.lib import colors
            from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
            from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
            from reportlab.lib.units import mm
        except ImportError:
            return "reportlab not installed. Run: pip install reportlab"

        doc = SimpleDocTemplate(output_path, pagesize=A4,
                                topMargin=20*mm, bottomMargin=20*mm,
                                leftMargin=15*mm, rightMargin=15*mm)
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle("InvTitle", parent=styles["Title"], fontSize=18, spaceAfter=2*mm)
        normal = styles["Normal"]
        elements = []

        # Header
        elements.append(Paragraph("<b>Kuwait Business Machines (KBM)</b>", title_style))
        elements.append(Paragraph("P.O. Box 295, Safat 13003, Kuwait", normal))
        elements.append(Paragraph("+965 2243 0800", normal))
        elements.append(Spacer(1, 8*mm))

        # Invoice info
        cust_name = invoice.get("customer_name", "")
        inv_data = [
            ["INVOICE", "", "", ""],
            ["Invoice #:", invoice.get("invoice_number", ""), "Date:", invoice.get("invoice_date", "")],
            ["Customer:", Paragraph(cust_name, normal), "Due Date:", invoice.get("due_date", "")],
            ["Contract Ref:", invoice.get("contract_ref", ""), "Opp Ref:", invoice.get("opp_ref", "")],
        ]
        if invoice.get("description"):
            inv_data.append(["Description:", Paragraph(invoice["description"], normal), "", ""])
        t = Table(inv_data, colWidths=[80, 200, 60, 120])
        t.setStyle(TableStyle([
            ("SPAN", (0, 0), (3, 0)),
            ("FONTNAME", (0, 0), (3, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (3, 0), 16),
            ("BOTTOMPADDING", (0, 0), (3, 0), 10),
            ("FONTNAME", (0, 1), (0, -1), "Helvetica-Bold"),
            ("FONTNAME", (2, 1), (2, -1), "Helvetica-Bold"),
            ("FONTSIZE", (0, 1), (-1, -1), 10),
        ]))
        elements.append(t)
        elements.append(Spacer(1, 6*mm))

        # Line items table
        cur = invoice.get("currency", "USD") or "USD"
        header = ["#", "Description", "Qty", "Unit Price", f"Amount ({cur})"]
        table_data = [header]
        for ln in lines:
            table_data.append([
                str(ln.get("line_number", "")),
                str(ln.get("description", "")),
                f"{ln.get('quantity', 1):g}",
                f"{ln.get('unit_price', 0):,.2f}",
                f"{ln.get('amount', 0):,.2f}",
            ])
        subtotal = invoice.get("amount", 0)
        vat = invoice.get("vat_amount", 0)
        total = invoice.get("total_amount", 0)
        table_data.append(["", "", "", "Subtotal:", f"{cur} {subtotal:,.2f}"])
        if vat > 0:
            table_data.append(["", "", "", f"VAT ({invoice.get('vat_pct', 0):.1f}%):", f"{cur} {vat:,.2f}"])
        table_data.append(["", "", "", "TOTAL:", f"{cur} {total:,.2f}"])

        lt = Table(table_data, colWidths=[25, 240, 40, 70, 70])
        lt.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1a237e")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("GRID", (0, 0), (-1, len(lines)), 0.5, colors.grey),
            ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
            ("FONTNAME", (3, -1), (4, -1), "Helvetica-Bold"),
            ("LINEABOVE", (3, -1), (4, -1), 1.5, colors.black),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        elements.append(lt)
        elements.append(Spacer(1, 8*mm))

        # Payment terms from contract
        pay_terms = invoice.get("payment_terms", "")
        if pay_terms:
            elements.append(Paragraph(f"<b>Payment Terms:</b> {pay_terms}", normal))
            elements.append(Spacer(1, 4*mm))

        # Bank details - currency-specific account
        elements.append(Paragraph("<b>Payment Instructions:</b>", normal))
        elements.append(Paragraph("Please pay this Invoice to: Khorafi Business Machines Co. W.L.L.,", normal))
        if cur == "KWD":
            elements.append(Paragraph("Account No. 1003183490 KWD, IBAN: KW10NBOK0000000000001003183490", normal))
        else:
            elements.append(Paragraph("Account No. 1003183490 USD, IBAN: KW10NBOK0000000000001003183490", normal))
        elements.append(Paragraph("National Bank of Kuwait, PIFSS Branch, P.O.Box 95, 13001 Safat, Kuwait", normal))
        elements.append(Paragraph("Swift: NBOKKWKW", normal))
        elements.append(Spacer(1, 3*mm))
        elements.append(Paragraph("Or deliver your cheque to the order of Khorafi Business Machines W.L.L. "
                                   "to an authorized KBM representative.", normal))
        elements.append(Spacer(1, 5*mm))
        elements.append(Paragraph("<b>Conditions:</b> Net 30 days from date of invoice unless otherwise specified. "
                                   "Any question regarding this invoice should be directed to your local KBM representative.", normal))
        elements.append(Spacer(1, 5*mm))
        elements.append(Paragraph("<i>**This is a system generated invoice and does not require any signature or stamp.**</i>", normal))

        try:
            doc.build(elements)
            return None
        except Exception as e:
            return str(e)


# ── Main Application ─────────────────────────────────────────────────────────

class ARAgentApp:
    def __init__(self, root):
        self.root = root
        self.root.title(APP_TITLE)
        # Maximize to fill screen
        screen_w = root.winfo_screenwidth()
        screen_h = root.winfo_screenheight()
        self.root.geometry(f"{screen_w}x{screen_h}+0+0")
        self.root.minsize(1100, 600)

        # Style
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Heading.TLabel", font=FONT_HEADING)
        style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"))
        style.configure("Treeview", font=FONT_SMALL, rowheight=22)
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))

        # Status bar
        self.status_var = tk.StringVar(value="Ready")
        status_bar = ttk.Label(root, textvariable=self.status_var, relief="sunken", padding=(8, 3))
        status_bar.pack(side="bottom", fill="x")

        # Notebook
        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True, padx=5, pady=5)

        self.dashboard_tab = DashboardTab(self.notebook, self)
        self.contracts_tab = ContractsTab(self.notebook, self)
        self.invoices_tab = InvoicesTab(self.notebook, self)
        self.payments_tab = PaymentsTab(self.notebook, self)

        self.notebook.add(self.dashboard_tab, text="  Dashboard  ")
        self.notebook.add(self.contracts_tab, text="  Contracts  ")
        self.notebook.add(self.invoices_tab, text="  Invoices  ")
        self.notebook.add(self.payments_tab, text="  Payments  ")

        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_change)
        self.root.after(100, self._initial_refresh)

    def _initial_refresh(self):
        self.dashboard_tab.refresh()
        self.contracts_tab.refresh_list()
        self.invoices_tab.refresh_list()
        self.payments_tab.refresh_list()

    def _on_tab_change(self, _event=None):
        idx = self.notebook.index("current")
        tabs = [self.dashboard_tab, self.contracts_tab, self.invoices_tab, self.payments_tab]
        if idx < len(tabs):
            tab = tabs[idx]
            if hasattr(tab, "refresh"):
                tab.refresh()
            elif hasattr(tab, "refresh_list"):
                tab.refresh_list()

    def set_status(self, msg):
        self.status_var.set(msg)
        self.root.update_idletasks()


# ── Dashboard Tab ────────────────────────────────────────────────────────────

class DashboardTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=15)
        self.app = app

        ttk.Label(self, text="AR Dashboard", style="Heading.TLabel").pack(anchor="w")
        ttk.Separator(self).pack(fill="x", pady=8)

        # KPI cards
        cards = ttk.Frame(self)
        cards.pack(fill="x", pady=(0, 10))

        self.kpi_labels = {}
        kpis = [("Opportunities", "opps"), ("Total Value", "total"),
                ("Invoiced", "invoiced"), ("Received", "paid"),
                ("Outstanding", "balance"), ("To Collect", "to_collect")]
        for i, (label, key) in enumerate(kpis):
            f = ttk.LabelFrame(cards, text=label, padding=8)
            f.grid(row=0, column=i, padx=4, pady=3, sticky="nsew")
            cards.columnconfigure(i, weight=1)
            lbl = ttk.Label(f, text="0", font=("Segoe UI", 14, "bold"))
            lbl.pack()
            self.kpi_labels[key] = lbl

        # Recent activity
        ttk.Label(self, text="Recent Activity", style="Heading.TLabel").pack(anchor="w", pady=(10, 5))
        self.activity_text = scrolledtext.ScrolledText(self, height=18, font=FONT_SMALL,
                                                        state="disabled", wrap="word")
        self.activity_text.pack(fill="both", expand=True)

    def refresh(self):
        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM opportunities")
        self.kpi_labels["opps"].config(text=str(c.fetchone()[0]))

        # Convert all amounts to USD for dashboard totals (KWD to USD rate ~3.27)
        KWD_TO_USD = 3.27
        c.execute("SELECT total_value, invoiced_amount, paid_amount, balance, currency FROM opportunities")
        total_val = 0
        total_inv = 0
        total_paid = 0
        for row in c.fetchall():
            rate = KWD_TO_USD if (row["currency"] or "USD") == "KWD" else 1.0
            total_val += (row["total_value"] or 0) * rate
            total_inv += (row["invoiced_amount"] or 0) * rate
            total_paid += (row["paid_amount"] or 0) * rate

        # Outstanding = Total Invoiced - Total Received
        outstanding = total_inv - total_paid

        # To Collect = sum of balance_due on invoices with status Draft/Issued/Partial
        c.execute("SELECT balance_due, currency FROM invoices WHERE status IN ('Draft', 'Issued', 'Partial')")
        to_collect = 0
        for row in c.fetchall():
            rate = KWD_TO_USD if (row["currency"] or "USD") == "KWD" else 1.0
            to_collect += (row["balance_due"] or 0) * rate

        self.kpi_labels["total"].config(text=f"${total_val:,.0f}")
        self.kpi_labels["invoiced"].config(text=f"${total_inv:,.0f}")
        self.kpi_labels["paid"].config(text=f"${total_paid:,.0f}")
        self.kpi_labels["balance"].config(text=f"${outstanding:,.0f}")
        self.kpi_labels["to_collect"].config(text=f"${to_collect:,.0f}",
                                              foreground="#c62828" if to_collect > 0 else "#2e7d32")

        # Activity log
        c.execute("SELECT * FROM activity_log ORDER BY id DESC LIMIT 30")
        rows = c.fetchall()
        conn.close()

        self.activity_text.config(state="normal")
        self.activity_text.delete("1.0", "end")
        for r in rows:
            self.activity_text.insert("end", f"[{r['created_at']}] {r['entity_type']} #{r['entity_id']}: "
                                              f"{r['action']} {r['details']}\n")
        if not rows:
            self.activity_text.insert("end", "No activity yet. Upload a contract to get started!")
        self.activity_text.config(state="disabled")


# ── Contracts Tab ────────────────────────────────────────────────────────────

class ContractsTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=10)
        self.app = app
        self.selected_opp_id = None

        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True)

        # Left: opportunity list
        left = ttk.Frame(pw)
        pw.add(left, weight=3)

        tb = ttk.Frame(left)
        tb.pack(fill="x", pady=(0, 5))
        ttk.Label(tb, text="Opportunities & Contracts", style="Heading.TLabel").pack(side="left")
        ttk.Button(tb, text="+ Upload Contract", style="Accent.TButton",
                   command=self._upload_contract).pack(side="right", padx=3)
        ttk.Button(tb, text="Delete", command=self._delete_opp).pack(side="right", padx=3)

        cols = ("ID", "Opp Ref", "Customer", "Contract Ref", "Value", "Invoiced", "Paid", "Balance", "Status")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", height=20)
        widths = {"ID": 30, "Opp Ref": 75, "Customer": 130, "Contract Ref": 100,
                  "Value": 80, "Invoiced": 75, "Paid": 75, "Balance": 75, "Status": 60}
        for col in cols:
            self.tree.heading(col, text=col)
            self.tree.column(col, width=widths.get(col, 70), minwidth=30)
        vsb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        # Right: details
        right = ttk.Frame(pw, padding=10)
        pw.add(right, weight=2)

        ttk.Label(right, text="Details", style="Heading.TLabel").pack(anchor="w")
        ttk.Separator(right).pack(fill="x", pady=5)
        self.detail_text = scrolledtext.ScrolledText(right, height=25, font=FONT_SMALL,
                                                      state="disabled", wrap="word")
        self.detail_text.pack(fill="both", expand=True)

        abtn = ttk.Frame(right)
        abtn.pack(fill="x", pady=(8, 0))
        ttk.Button(abtn, text="Re-Parse with AI", command=self._reparse).pack(side="left", padx=2)
        ttk.Button(abtn, text="Create Invoice", style="Accent.TButton",
                   command=self._create_invoice_from_opp).pack(side="right", padx=2)

    def refresh_list(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        conn = get_db()
        c = conn.cursor()
        c.execute("""SELECT o.*, c.contract_ref FROM opportunities o
                     LEFT JOIN contracts c ON c.opportunity_id = o.id
                     ORDER BY o.id DESC""")
        for row in c.fetchall():
            cur = row['currency'] or 'USD'
            self.tree.insert("", "end", iid=str(row["id"]), values=(
                row["id"], row["opp_ref"], row["customer_name"],
                row["contract_ref"] or "", f"{cur} {row['total_value']:,.0f}",
                f"{cur} {row['invoiced_amount']:,.0f}", f"{cur} {row['paid_amount']:,.0f}",
                f"{cur} {row['balance']:,.0f}", row["status"]))
        conn.close()

    def _on_select(self, _event=None):
        sel = self.tree.selection()
        if not sel:
            return
        self.selected_opp_id = int(sel[0])
        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT * FROM opportunities WHERE id=?", (self.selected_opp_id,))
        opp = c.fetchone()
        if not opp:
            conn.close()
            return

        c.execute("SELECT * FROM contracts WHERE opportunity_id=?", (self.selected_opp_id,))
        contracts = c.fetchall()

        c.execute("SELECT * FROM milestones WHERE opportunity_id=? ORDER BY milestone_number", (self.selected_opp_id,))
        milestones = c.fetchall()

        c.execute("SELECT * FROM invoices WHERE opportunity_id=? ORDER BY id", (self.selected_opp_id,))
        invoices = c.fetchall()
        conn.close()

        self.detail_text.config(state="normal")
        self.detail_text.delete("1.0", "end")
        t = self.detail_text

        t.insert("end", f"OPPORTUNITY: {opp['opp_ref']}\n{'='*50}\n")
        t.insert("end", f"Customer:    {opp['customer_name']}\n")
        t.insert("end", f"Description: {opp['description']}\n")
        cur = opp['currency'] or 'USD'
        t.insert("end", f"Total Value: {cur} {opp['total_value']:,.2f}\n")
        t.insert("end", f"Invoiced:    {cur} {opp['invoiced_amount']:,.2f}\n")
        t.insert("end", f"Paid:        {cur} {opp['paid_amount']:,.2f}\n")
        t.insert("end", f"Balance:     {cur} {opp['balance']:,.2f}\n")
        t.insert("end", f"Status:      {opp['status']}\n\n")

        for ct in contracts:
            t.insert("end", f"CONTRACT: {ct['contract_ref']}\n{'-'*40}\n")
            t.insert("end", f"File:        {ct['file_name']}\n")
            t.insert("end", f"Value:       {ct['currency'] or 'USD'} {ct['contract_value']:,.2f}\n")
            t.insert("end", f"Period:      {ct['start_date']} to {ct['end_date']}\n")
            t.insert("end", f"Parse:       {ct['parse_status']}\n")
            if ct['payment_terms_text']:
                t.insert("end", f"Pay Terms:   {ct['payment_terms_text']}\n")
            t.insert("end", "\n")

        if milestones:
            t.insert("end", f"MILESTONES\n{'-'*40}\n")
            for m in milestones:
                status_mark = "[x]" if m["status"] == "Invoiced" else "[ ]"
                t.insert("end", f"  {status_mark} #{m['milestone_number']}: {m['description']}\n")
                t.insert("end", f"      Amount: {cur} {m['amount']:,.2f} ({m['percentage']:.0f}%)"
                                f"  Due: {m['due_date'] or 'N/A'}  Status: {m['status']}\n")
            t.insert("end", "\n")

        if invoices:
            t.insert("end", f"INVOICES\n{'-'*40}\n")
            for inv in invoices:
                t.insert("end", f"  {inv['invoice_number']}: {inv['currency'] or cur} {inv['total_amount']:,.2f} - {inv['status']}\n")

        self.detail_text.config(state="disabled")

    def _upload_contract(self):
        filepath = filedialog.askopenfilename(
            parent=self, title="Select Contract PDF",
            filetypes=[("PDF Files", "*.pdf"), ("All Files", "*.*")])
        if not filepath:
            return

        fname = os.path.basename(filepath)
        dest = os.path.join(CONTRACTS_DIR, fname)
        shutil.copy2(filepath, dest)

        # Create opportunity
        opp_ref = next_opp_ref()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn = get_db()
        c = conn.cursor()
        c.execute("INSERT INTO opportunities (opp_ref, customer_name, status, created_at, updated_at) VALUES (?,?,?,?,?)",
                  (opp_ref, "", "Parsing...", now, now))
        opp_id = c.lastrowid
        c.execute("INSERT INTO contracts (opportunity_id, file_name, file_path, parse_status, created_at) VALUES (?,?,?,?,?)",
                  (opp_id, fname, dest, "Parsing...", now))
        contract_id = c.lastrowid
        conn.commit()
        conn.close()

        log_activity("Opportunity", opp_id, "Created", f"Ref: {opp_ref}, file: {fname}")
        self.app.set_status(f"Parsing contract with AI... ({fname})")
        self.refresh_list()

        # Parse in background
        def do_parse():
            data, err = _parser.parse_contract(dest)
            self.after(0, lambda: self._on_parse_done(opp_id, contract_id, opp_ref, data, err))

        threading.Thread(target=do_parse, daemon=True).start()

    def _on_parse_done(self, opp_id, contract_id, opp_ref, data, error):
        conn = get_db()
        c = conn.cursor()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if error:
            c.execute("UPDATE contracts SET parse_status='Failed', ai_raw_response=?, updated_at=? WHERE id=?",
                      (error, now, contract_id))
            c.execute("UPDATE opportunities SET status='Parse Failed', updated_at=? WHERE id=?", (now, opp_id))
            conn.commit()
            conn.close()
            self.app.set_status(f"Parse failed: {error[:80]}")
            messagebox.showerror("AI Parse Failed", error, parent=self)
            self.refresh_list()
            self._on_select()
            return

        # Show review dialog
        dlg = ContractReviewDialog(self, data, opp_ref)
        self.winfo_toplevel().wait_window(dlg)
        if not dlg.confirmed:
            c.execute("UPDATE contracts SET parse_status='Cancelled', updated_at=? WHERE id=?", (now, contract_id))
            c.execute("UPDATE opportunities SET status='Open', updated_at=? WHERE id=?", (now, opp_id))
            conn.commit()
            conn.close()
            self.app.set_status("Contract review cancelled")
            self.refresh_list()
            return

        final = dlg.final_data
        # Update contract
        c.execute("""UPDATE contracts SET contract_ref=?, customer_name=?, description=?,
                     contract_value=?, currency=?, start_date=?, end_date=?,
                     payment_terms_json=?, payment_terms_text=?, ai_raw_response=?, parse_status='Parsed', updated_at=?
                     WHERE id=?""",
                  (final.get("contract_ref", ""), final.get("customer_name", ""),
                   final.get("description", ""), final.get("contract_value", 0),
                   final.get("currency", "USD"), final.get("start_date", ""),
                   final.get("end_date", ""), json.dumps(final.get("payment_milestones", [])),
                   final.get("payment_terms", ""), json.dumps(final), now, contract_id))

        # Update opportunity
        c.execute("""UPDATE opportunities SET customer_name=?, description=?, total_value=?,
                     balance=?, currency=?, status='Open', updated_at=? WHERE id=?""",
                  (final.get("customer_name", ""), final.get("description", ""),
                   final.get("contract_value", 0), final.get("contract_value", 0),
                   final.get("currency", "USD"), now, opp_id))

        # Create milestones
        for ms in final.get("payment_milestones", []):
            c.execute("""INSERT INTO milestones (contract_id, opportunity_id, milestone_number,
                         description, percentage, amount, condition, status, created_at)
                         VALUES (?,?,?,?,?,?,?,?,?)""",
                      (contract_id, opp_id, ms.get("milestone_number", 1),
                       ms.get("description", ""), ms.get("percentage", 0),
                       ms.get("amount", 0), ms.get("condition", ""), "Pending", now))

        conn.commit()
        conn.close()

        log_activity("Contract", contract_id, "Parsed",
                     f"Ref: {final.get('contract_ref','')}, Value: ${final.get('contract_value',0):,.2f}")
        self.app.set_status(f"Contract parsed: {final.get('contract_ref', '')} - {final.get('customer_name', '')}")
        self.refresh_list()
        self._on_select()

    def _reparse(self):
        if not self.selected_opp_id:
            return
        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT * FROM contracts WHERE opportunity_id=? LIMIT 1", (self.selected_opp_id,))
        ct = c.fetchone()
        conn.close()
        if not ct or not ct["file_path"]:
            messagebox.showwarning("No Contract", "No contract file found.", parent=self)
            return
        if not os.path.exists(ct["file_path"]):
            messagebox.showerror("File Missing", f"File not found: {ct['file_path']}", parent=self)
            return

        self.app.set_status("Re-parsing contract with AI...")

        # Delete old milestones
        conn = get_db()
        conn.execute("DELETE FROM milestones WHERE contract_id=?", (ct["id"],))
        conn.commit()
        conn.close()

        opp_ref = ""
        conn = get_db()
        row = conn.execute("SELECT opp_ref FROM opportunities WHERE id=?", (self.selected_opp_id,)).fetchone()
        if row:
            opp_ref = row["opp_ref"]
        conn.close()

        def do_parse():
            data, err = _parser.parse_contract(ct["file_path"])
            self.after(0, lambda: self._on_parse_done(self.selected_opp_id, ct["id"], opp_ref, data, err))

        threading.Thread(target=do_parse, daemon=True).start()

    def _delete_opp(self):
        if not self.selected_opp_id:
            return
        if not messagebox.askyesno("Delete", "Delete this opportunity and all related data?", parent=self):
            return
        conn = get_db()
        conn.execute("DELETE FROM milestones WHERE opportunity_id=?", (self.selected_opp_id,))
        conn.execute("DELETE FROM invoice_lines WHERE invoice_id IN (SELECT id FROM invoices WHERE opportunity_id=?)",
                     (self.selected_opp_id,))
        conn.execute("DELETE FROM invoices WHERE opportunity_id=?", (self.selected_opp_id,))
        conn.execute("DELETE FROM payments WHERE opportunity_id=?", (self.selected_opp_id,))
        conn.execute("DELETE FROM contracts WHERE opportunity_id=?", (self.selected_opp_id,))
        conn.execute("DELETE FROM opportunities WHERE id=?", (self.selected_opp_id,))
        conn.commit()
        conn.close()
        self.selected_opp_id = None
        self.refresh_list()
        self.detail_text.config(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.config(state="disabled")
        self.app.set_status("Opportunity deleted")

    def _create_invoice_from_opp(self):
        if not self.selected_opp_id:
            return
        self.app.notebook.select(2)  # Switch to invoices tab
        self.app.invoices_tab._create_invoice(preselect_opp_id=self.selected_opp_id)


# ── Contract Review Dialog ───────────────────────────────────────────────────

class ContractReviewDialog(tk.Toplevel):
    def __init__(self, parent, data, opp_ref=""):
        super().__init__(parent)
        self.title("Review AI-Extracted Contract Data")
        self.geometry("650x620")
        self.transient(parent)
        self.grab_set()
        self.confirmed = False
        self.final_data = None

        ttk.Label(self, text="AI extracted the following data. Review and edit before saving.",
                  font=FONT_MAIN).pack(padx=10, pady=(10, 5))

        main = ttk.Frame(self, padding=10)
        main.pack(fill="both", expand=True)

        fields = [
            ("Opp Ref:", opp_ref, True),
            ("Contract Ref:", data.get("contract_ref", ""), False),
            ("Customer:", data.get("customer_name", ""), False),
            ("Description:", data.get("description", ""), False),
            ("Value:", str(data.get("contract_value", 0)), False),
            ("Currency:", data.get("currency", "USD"), False),
            ("Start Date:", data.get("start_date", ""), False),
            ("End Date:", data.get("end_date", ""), False),
            ("Payment Terms:", data.get("payment_terms", ""), False),
        ]

        self.entries = {}
        for i, (label, val, readonly) in enumerate(fields):
            ttk.Label(main, text=label, font=("Segoe UI", 10, "bold")).grid(row=i, column=0, sticky="w", pady=2)
            e = ttk.Entry(main, width=50, font=FONT_MAIN)
            e.insert(0, val)
            if readonly:
                e.config(state="readonly")
            e.grid(row=i, column=1, sticky="ew", pady=2, padx=(5, 0))
            self.entries[label] = e
        main.columnconfigure(1, weight=1)

        # Milestones
        ttk.Label(main, text="Payment Milestones:", font=("Segoe UI", 10, "bold")).grid(
            row=len(fields), column=0, columnspan=2, sticky="w", pady=(10, 3))

        ms_frame = ttk.Frame(main)
        ms_frame.grid(row=len(fields)+1, column=0, columnspan=2, sticky="nsew")
        main.rowconfigure(len(fields)+1, weight=1)

        cols = ("#", "Description", "%", "Amount", "Condition")
        self.ms_tree = ttk.Treeview(ms_frame, columns=cols, show="headings", height=6)
        for col in cols:
            self.ms_tree.heading(col, text=col)
        self.ms_tree.column("#", width=30)
        self.ms_tree.column("Description", width=200)
        self.ms_tree.column("%", width=50)
        self.ms_tree.column("Amount", width=80)
        self.ms_tree.column("Condition", width=150)
        self.ms_tree.pack(fill="both", expand=True)

        self.milestones_data = data.get("payment_milestones", [])
        for ms in self.milestones_data:
            self.ms_tree.insert("", "end", values=(
                ms.get("milestone_number", ""), ms.get("description", ""),
                f"{ms.get('percentage', 0):.0f}%", f"${ms.get('amount', 0):,.2f}",
                ms.get("condition", "")))

        # Buttons
        btn_frame = ttk.Frame(self)
        btn_frame.pack(fill="x", padx=10, pady=10)
        ttk.Button(btn_frame, text="Confirm & Save", style="Accent.TButton",
                   command=self._confirm).pack(side="right", padx=3)
        ttk.Button(btn_frame, text="Cancel", command=self.destroy).pack(side="right", padx=3)

    def _confirm(self):
        try:
            value = float(self.entries["Value:"].get() or 0)
        except ValueError:
            value = 0
        self.final_data = {
            "contract_ref": self.entries["Contract Ref:"].get().strip(),
            "customer_name": self.entries["Customer:"].get().strip(),
            "description": self.entries["Description:"].get().strip(),
            "contract_value": value,
            "currency": self.entries["Currency:"].get().strip() or "USD",
            "start_date": self.entries["Start Date:"].get().strip(),
            "end_date": self.entries["End Date:"].get().strip(),
            "payment_terms": self.entries["Payment Terms:"].get().strip(),
            "payment_milestones": self.milestones_data,
        }
        self.confirmed = True
        self.destroy()


# ── Invoices Tab ─────────────────────────────────────────────────────────────

class InvoicesTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=10)
        self.app = app
        self.selected_id = None

        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True)

        # Left: invoice list
        left = ttk.Frame(pw)
        pw.add(left, weight=3)

        tb = ttk.Frame(left)
        tb.pack(fill="x", pady=(0, 5))
        ttk.Label(tb, text="Invoices", style="Heading.TLabel").pack(side="left")
        ttk.Button(tb, text="+ Create Invoice", style="Accent.TButton",
                   command=self._create_invoice).pack(side="right", padx=3)
        ttk.Button(tb, text="Generate PDF", command=self._generate_pdf).pack(side="right", padx=3)

        cols = ("ID", "Invoice #", "Customer", "Date", "Amount", "Paid", "Balance", "Status")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", height=20)
        iw = {"ID": 30, "Invoice #": 100, "Customer": 130, "Date": 80,
              "Amount": 80, "Paid": 70, "Balance": 70, "Status": 65}
        for c in cols:
            self.tree.heading(c, text=c)
            self.tree.column(c, width=iw.get(c, 70), minwidth=30)
        vsb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        # Right: detail
        right = ttk.Frame(pw, padding=10)
        pw.add(right, weight=2)

        ttk.Label(right, text="Invoice Details", style="Heading.TLabel").pack(anchor="w")
        ttk.Separator(right).pack(fill="x", pady=5)
        self.detail_text = scrolledtext.ScrolledText(right, height=16, font=FONT_SMALL,
                                                      state="disabled", wrap="word")
        self.detail_text.pack(fill="both", expand=True)

        abtn = ttk.Frame(right)
        abtn.pack(fill="x", pady=(8, 0))
        ttk.Button(abtn, text="Issue Invoice", command=self._issue).pack(side="left", padx=2)
        ttk.Button(abtn, text="Attach Delivery Note",
                   command=lambda: self._attach("delivery_note")).pack(side="left", padx=2)
        ttk.Button(abtn, text="Attach Sign-Off",
                   command=lambda: self._attach("signoff")).pack(side="left", padx=2)
        ttk.Button(abtn, text="Cancel Invoice", command=self._cancel).pack(side="right", padx=2)

    def refresh_list(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT * FROM invoices ORDER BY id DESC")
        for row in c.fetchall():
            icur = row['currency'] or 'USD'
            self.tree.insert("", "end", iid=str(row["id"]), values=(
                row["id"], row["invoice_number"], row["customer_name"],
                row["invoice_date"], f"{icur} {row['total_amount']:,.0f}",
                f"{icur} {row['amount_paid']:,.0f}", f"{icur} {row['balance_due']:,.0f}",
                row["status"]))
        conn.close()

    def _on_select(self, _event=None):
        sel = self.tree.selection()
        if not sel:
            return
        self.selected_id = int(sel[0])
        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT * FROM invoices WHERE id=?", (self.selected_id,))
        inv = c.fetchone()
        if not inv:
            conn.close()
            return

        c.execute("SELECT * FROM invoice_lines WHERE invoice_id=? ORDER BY line_number", (self.selected_id,))
        lines = c.fetchall()
        conn.close()

        self.detail_text.config(state="normal")
        self.detail_text.delete("1.0", "end")
        t = self.detail_text

        t.insert("end", f"INVOICE: {inv['invoice_number']}\n{'='*45}\n")
        t.insert("end", f"Customer:     {inv['customer_name']}\n")
        t.insert("end", f"Contract Ref: {inv['contract_ref']}\n")
        t.insert("end", f"Opp Ref:      {inv['opp_ref']}\n")
        t.insert("end", f"Description:  {inv['description']}\n")
        t.insert("end", f"Date:         {inv['invoice_date']}\n")
        t.insert("end", f"Due Date:     {inv['due_date']}\n")
        t.insert("end", f"Status:       {inv['status']}\n\n")
        icur = inv['currency'] or 'USD'
        t.insert("end", f"Amount:       {icur} {inv['amount']:,.2f}\n")
        if inv['vat_amount'] > 0:
            t.insert("end", f"VAT ({inv['vat_pct']:.1f}%):  {icur} {inv['vat_amount']:,.2f}\n")
        t.insert("end", f"Total:        {icur} {inv['total_amount']:,.2f}\n")
        t.insert("end", f"Paid:         {icur} {inv['amount_paid']:,.2f}\n")
        t.insert("end", f"Balance:      {icur} {inv['balance_due']:,.2f}\n")
        if inv['payment_terms']:
            t.insert("end", f"Pay Terms:    {inv['payment_terms']}\n")
        t.insert("end", "\n")

        if lines:
            t.insert("end", f"LINE ITEMS\n{'-'*40}\n")
            for ln in lines:
                t.insert("end", f"  {ln['line_number']}. {ln['description']}\n")
                t.insert("end", f"     Qty: {ln['quantity']:g}  x  {icur} {ln['unit_price']:,.2f}  =  {icur} {ln['amount']:,.2f}\n")

        if inv['delivery_note_path']:
            t.insert("end", f"\nDelivery Note: {os.path.basename(inv['delivery_note_path'])}\n")
        if inv['signoff_path']:
            t.insert("end", f"Sign-Off: {os.path.basename(inv['signoff_path'])}\n")
        if inv['pdf_path']:
            t.insert("end", f"PDF: {os.path.basename(inv['pdf_path'])}\n")

        self.detail_text.config(state="disabled")

    def _create_invoice(self, preselect_opp_id=None):
        conn = get_db()
        c = conn.cursor()
        c.execute("""SELECT o.id, o.opp_ref, o.customer_name, o.currency, c.contract_ref, c.contract_value
                     FROM opportunities o
                     LEFT JOIN contracts c ON c.opportunity_id = o.id
                     WHERE o.status != 'Closed'
                     ORDER BY o.id DESC""")
        opps = [dict(r) for r in c.fetchall()]
        conn.close()

        if not opps:
            messagebox.showinfo("No Opportunities", "Create an opportunity by uploading a contract first.", parent=self)
            return

        dlg = InvoiceCreateDialog(self, opps, preselect_opp_id)
        self.winfo_toplevel().wait_window(dlg)
        if dlg.result:
            self._save_invoice(dlg.result)

    def _save_invoice(self, data):
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        inv_num = next_invoice_number()
        conn = get_db()
        c = conn.cursor()

        amount = data["amount"]
        vat_pct = data.get("vat_pct", 0)
        vat_amount = amount * vat_pct / 100
        total = amount + vat_amount

        # Get payment terms from contract
        payment_terms = data.get("payment_terms", "")
        if not payment_terms and data.get("contract_id"):
            ct_row = c.execute("SELECT payment_terms_text FROM contracts WHERE id=?", (data["contract_id"],)).fetchone()
            if ct_row:
                payment_terms = ct_row["payment_terms_text"] or ""

        c.execute("""INSERT INTO invoices (invoice_number, opportunity_id, contract_id, milestone_id,
                     customer_name, contract_ref, opp_ref, description,
                     invoice_date, due_date, amount, vat_pct, vat_amount, total_amount,
                     amount_paid, balance_due, payment_terms, currency, status, created_at, updated_at)
                     VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,?,?,?,?,?)""",
                  (inv_num, data["opp_id"], data.get("contract_id"), data.get("milestone_id"),
                   data["customer_name"], data.get("contract_ref", ""), data.get("opp_ref", ""),
                   data["description"], data["invoice_date"], data["due_date"],
                   amount, vat_pct, vat_amount, total, total, payment_terms,
                   data.get("currency", "USD"), "Draft", now, now))
        inv_id = c.lastrowid

        # Line items
        for i, line in enumerate(data.get("lines", [{"description": data["description"], "quantity": 1, "unit_price": amount}]), 1):
            ln_amt = line.get("quantity", 1) * line.get("unit_price", 0)
            c.execute("INSERT INTO invoice_lines (invoice_id, line_number, description, quantity, unit_price, amount) VALUES (?,?,?,?,?,?)",
                      (inv_id, i, line.get("description", ""), line.get("quantity", 1), line.get("unit_price", 0), ln_amt))

        # Mark milestone as invoiced
        if data.get("milestone_id"):
            c.execute("UPDATE milestones SET status='Invoiced', invoice_id=? WHERE id=?",
                      (inv_id, data["milestone_id"]))

        conn.commit()
        conn.close()

        recalc_opportunity(data["opp_id"])
        log_activity("Invoice", inv_id, "Created", f"{inv_num} for ${total:,.2f}")
        self.app.set_status(f"Invoice {inv_num} created")
        self.refresh_list()

    def _issue(self):
        if not self.selected_id:
            return
        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT status FROM invoices WHERE id=?", (self.selected_id,))
        inv = c.fetchone()
        if not inv or inv["status"] != "Draft":
            messagebox.showwarning("Cannot Issue", "Only Draft invoices can be issued.", parent=self)
            conn.close()
            return
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        c.execute("UPDATE invoices SET status='Issued', updated_at=? WHERE id=?", (now, self.selected_id))
        conn.commit()
        conn.close()
        log_activity("Invoice", self.selected_id, "Issued", "")
        self.app.set_status("Invoice issued - generating PDF...")

        # Auto-generate PDF and open it
        self._generate_pdf(auto_open=True)
        self.refresh_list()
        self._on_select()

    def _attach(self, doc_type):
        if not self.selected_id:
            return
        filepath = filedialog.askopenfilename(
            parent=self, title=f"Attach {doc_type.replace('_', ' ').title()}",
            filetypes=[("All Files", "*.*"), ("PDF", "*.pdf"), ("Images", "*.png;*.jpg")])
        if not filepath:
            return
        fname = os.path.basename(filepath)
        dest = os.path.join(DELIVERY_DIR, f"{self.selected_id}_{fname}")
        shutil.copy2(filepath, dest)
        col = "delivery_note_path" if doc_type == "delivery_note" else "signoff_path"
        conn = get_db()
        conn.execute(f"UPDATE invoices SET {col}=? WHERE id=?", (dest, self.selected_id))
        conn.commit()
        conn.close()
        self.app.set_status(f"{doc_type.replace('_', ' ').title()} attached")
        self._on_select()

    def _generate_pdf(self, auto_open=True):
        if not self.selected_id:
            return
        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT * FROM invoices WHERE id=?", (self.selected_id,))
        inv = dict(c.fetchone())
        c.execute("SELECT * FROM invoice_lines WHERE invoice_id=? ORDER BY line_number", (self.selected_id,))
        lines = [dict(r) for r in c.fetchall()]
        conn.close()

        pdf_name = f"{inv['invoice_number'].replace('-', '_')}.pdf"
        pdf_path = os.path.join(INVOICES_DIR, pdf_name)
        err = InvoicePDF.generate(inv, lines, pdf_path)
        if err:
            messagebox.showerror("PDF Error", err, parent=self)
            return

        conn = get_db()
        conn.execute("UPDATE invoices SET pdf_path=? WHERE id=?", (pdf_path, self.selected_id))
        conn.commit()
        conn.close()

        self.app.set_status(f"PDF generated: {pdf_name}")
        self._on_select()

        # Open the PDF for printing
        if auto_open:
            if sys.platform == "win32":
                os.startfile(pdf_path)
            else:
                import subprocess
                subprocess.Popen(["xdg-open", pdf_path])

    def _cancel(self):
        if not self.selected_id:
            return
        if not messagebox.askyesno("Cancel", "Cancel this invoice?", parent=self):
            return
        conn = get_db()
        c = conn.cursor()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        c.execute("UPDATE invoices SET status='Cancelled', updated_at=? WHERE id=?", (now, self.selected_id))
        # Un-mark milestone
        c.execute("UPDATE milestones SET status='Pending', invoice_id=NULL WHERE invoice_id=?", (self.selected_id,))
        c.execute("SELECT opportunity_id FROM invoices WHERE id=?", (self.selected_id,))
        row = c.fetchone()
        conn.commit()
        conn.close()
        if row:
            recalc_opportunity(row["opportunity_id"])
        self.refresh_list()
        self._on_select()


# ── Invoice Create Dialog ────────────────────────────────────────────────────

class InvoiceCreateDialog(tk.Toplevel):
    def __init__(self, parent, opps, preselect_opp_id=None):
        super().__init__(parent)
        self.title("Create Invoice")
        self.geometry("580x550")
        self.transient(parent)
        self.grab_set()
        self.result = None
        self.opps = opps
        self.milestones = []

        main = ttk.Frame(self, padding=15)
        main.pack(fill="both", expand=True)

        # Opportunity selector
        ttk.Label(main, text="Opportunity:", font=("Segoe UI", 10, "bold")).grid(row=0, column=0, sticky="w", pady=3)
        self.opp_var = tk.StringVar()
        opp_values = [f"{o['opp_ref']} - {o['customer_name']} ({(o['currency'] or 'USD')} {o['contract_value'] or 0:,.0f})" for o in opps]
        self.opp_combo = ttk.Combobox(main, textvariable=self.opp_var, values=opp_values, width=50, state="readonly")
        self.opp_combo.grid(row=0, column=1, sticky="ew", pady=3, padx=(5, 0))
        self.opp_combo.bind("<<ComboboxSelected>>", self._on_opp_change)

        # Milestone selector
        ttk.Label(main, text="Milestone:", font=("Segoe UI", 10, "bold")).grid(row=1, column=0, sticky="w", pady=3)
        self.ms_var = tk.StringVar()
        self.ms_combo = ttk.Combobox(main, textvariable=self.ms_var, width=50, state="readonly")
        self.ms_combo.grid(row=1, column=1, sticky="ew", pady=3, padx=(5, 0))
        self.ms_combo.bind("<<ComboboxSelected>>", self._on_ms_change)

        # Fields
        labels = ["Customer:", "Contract Ref:", "Description:", "Amount:", "VAT %:",
                  "Invoice Date:", "Due Date:", "Currency:"]
        self.fields = {}
        for i, label in enumerate(labels, 2):
            ttk.Label(main, text=label, font=("Segoe UI", 10, "bold")).grid(row=i, column=0, sticky="w", pady=3)
            e = ttk.Entry(main, width=50, font=FONT_MAIN)
            e.grid(row=i, column=1, sticky="ew", pady=3, padx=(5, 0))
            self.fields[label] = e

        # Defaults
        self.fields["Invoice Date:"].insert(0, datetime.now().strftime("%Y-%m-%d"))
        self.fields["Due Date:"].insert(0, (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d"))
        self.fields["VAT %:"].insert(0, "0")
        self.fields["Currency:"].insert(0, "USD")

        main.columnconfigure(1, weight=1)

        # Buttons
        bf = ttk.Frame(self)
        bf.pack(fill="x", padx=15, pady=10)
        ttk.Button(bf, text="Create Invoice", style="Accent.TButton",
                   command=self._create).pack(side="right", padx=3)
        ttk.Button(bf, text="Cancel", command=self.destroy).pack(side="right", padx=3)

        # Pre-select
        if preselect_opp_id:
            for i, o in enumerate(opps):
                if o["id"] == preselect_opp_id:
                    self.opp_combo.current(i)
                    self._on_opp_change()
                    break

    def _on_opp_change(self, _event=None):
        idx = self.opp_combo.current()
        if idx < 0:
            return
        opp = self.opps[idx]
        self.fields["Customer:"].delete(0, "end")
        self.fields["Customer:"].insert(0, opp["customer_name"] or "")
        self.fields["Contract Ref:"].delete(0, "end")
        self.fields["Contract Ref:"].insert(0, opp["contract_ref"] or "")
        # Set currency from opportunity
        cur = opp.get("currency") or "USD"
        self.fields["Currency:"].delete(0, "end")
        self.fields["Currency:"].insert(0, cur)

        # Load milestones
        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT * FROM milestones WHERE opportunity_id=? AND status='Pending' ORDER BY milestone_number",
                  (opp["id"],))
        self.milestones = [dict(r) for r in c.fetchall()]
        conn.close()

        opp = self.opps[self.opp_combo.current()]
        cur = opp.get("currency") or "USD"
        ms_values = [f"#{m['milestone_number']}: {m['description']} ({cur} {m['amount']:,.0f})" for m in self.milestones]
        ms_values.insert(0, "-- Custom Amount --")
        self.ms_combo.config(values=ms_values)
        if len(ms_values) > 1:
            self.ms_combo.current(1)
            self._on_ms_change()
        else:
            self.ms_combo.current(0)

    def _on_ms_change(self, _event=None):
        idx = self.ms_combo.current()
        if idx <= 0 or idx - 1 >= len(self.milestones):
            return
        ms = self.milestones[idx - 1]
        self.fields["Amount:"].delete(0, "end")
        self.fields["Amount:"].insert(0, f"{ms['amount']:.2f}")
        self.fields["Description:"].delete(0, "end")
        self.fields["Description:"].insert(0, ms["description"])

    def _create(self):
        idx = self.opp_combo.current()
        if idx < 0:
            messagebox.showwarning("Select Opportunity", "Please select an opportunity.", parent=self)
            return
        opp = self.opps[idx]
        try:
            amount = float(self.fields["Amount:"].get() or 0)
        except ValueError:
            amount = 0
        if amount <= 0:
            messagebox.showwarning("Invalid Amount", "Enter a valid amount.", parent=self)
            return

        ms_idx = self.ms_combo.current()
        milestone_id = None
        if ms_idx > 0 and ms_idx - 1 < len(self.milestones):
            milestone_id = self.milestones[ms_idx - 1]["id"]

        try:
            vat = float(self.fields["VAT %:"].get() or 0)
        except ValueError:
            vat = 0

        # Get contract_id
        conn = get_db()
        row = conn.execute("SELECT id FROM contracts WHERE opportunity_id=? LIMIT 1", (opp["id"],)).fetchone()
        contract_id = row["id"] if row else None
        conn.close()

        self.result = {
            "opp_id": opp["id"],
            "contract_id": contract_id,
            "milestone_id": milestone_id,
            "customer_name": self.fields["Customer:"].get().strip(),
            "contract_ref": self.fields["Contract Ref:"].get().strip(),
            "opp_ref": opp["opp_ref"],
            "description": self.fields["Description:"].get().strip(),
            "amount": amount,
            "vat_pct": vat,
            "invoice_date": self.fields["Invoice Date:"].get().strip(),
            "due_date": self.fields["Due Date:"].get().strip(),
            "currency": self.fields["Currency:"].get().strip() or "USD",
        }
        self.destroy()


# ── Payments Tab ─────────────────────────────────────────────────────────────

class PaymentsTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=10)
        self.app = app
        self.selected_id = None

        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True)

        # Left: payments list
        left = ttk.Frame(pw)
        pw.add(left, weight=3)

        tb = ttk.Frame(left)
        tb.pack(fill="x", pady=(0, 5))
        ttk.Label(tb, text="Payments", style="Heading.TLabel").pack(side="left")
        ttk.Button(tb, text="+ Record Payment", style="Accent.TButton",
                   command=self._record_payment).pack(side="right", padx=3)
        ttk.Button(tb, text="Import Bank Statement (AI)",
                   command=self._import_bank).pack(side="right", padx=3)
        ttk.Button(tb, text="Partial Collections",
                   command=self._show_partial_collections).pack(side="right", padx=3)
        ttk.Button(tb, text="Delete", command=self._delete_payment).pack(side="right", padx=3)

        cols = ("ID", "Date", "Opp Ref", "Customer", "Invoice", "Amount", "Reference", "Source")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", height=20)
        pw_widths = {"ID": 30, "Date": 80, "Opp Ref": 75, "Customer": 120,
                     "Invoice": 100, "Amount": 80, "Reference": 100, "Source": 60}
        for c in cols:
            self.tree.heading(c, text=c)
            self.tree.column(c, width=pw_widths.get(c, 70), minwidth=30)
        vsb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        # Right: detail
        right = ttk.Frame(pw, padding=10)
        pw.add(right, weight=2)

        ttk.Label(right, text="Payment Details", style="Heading.TLabel").pack(anchor="w")
        ttk.Separator(right).pack(fill="x", pady=5)
        self.detail_text = scrolledtext.ScrolledText(right, height=20, font=FONT_SMALL,
                                                      state="disabled", wrap="word")
        self.detail_text.pack(fill="both", expand=True)

        # Bank import results
        ttk.Label(right, text="Bank Import Log", style="Heading.TLabel").pack(anchor="w", pady=(10, 3))
        self.import_text = scrolledtext.ScrolledText(right, height=8, font=FONT_SMALL,
                                                      state="disabled", wrap="word")
        self.import_text.pack(fill="both", expand=True)

    def refresh_list(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        conn = get_db()
        c = conn.cursor()
        c.execute("""SELECT p.*, o.opp_ref, o.customer_name, i.invoice_number
                     FROM payments p
                     LEFT JOIN opportunities o ON o.id = p.opportunity_id
                     LEFT JOIN invoices i ON i.id = p.invoice_id
                     ORDER BY p.id DESC""")
        for row in c.fetchall():
            self.tree.insert("", "end", iid=str(row["id"]), values=(
                row["id"], row["payment_date"], row["opp_ref"] or "",
                row["customer_name"] or "", row["invoice_number"] or "",
                f"${row['amount']:,.2f}", row["reference"], row["source"]))
        conn.close()

        # Refresh import log
        self._refresh_import_log()

    def _refresh_import_log(self):
        conn = get_db()
        rows = conn.execute("SELECT * FROM bank_imports ORDER BY id DESC LIMIT 10").fetchall()
        conn.close()
        self.import_text.config(state="normal")
        self.import_text.delete("1.0", "end")
        for r in rows:
            self.import_text.insert("end",
                f"[{r['import_date']}] {r['file_name']}: {r['transactions_found']} txns found, "
                f"{r['transactions_matched']} matched - {r['status']}\n")
        self.import_text.config(state="disabled")

    def _on_select(self, _event=None):
        sel = self.tree.selection()
        if not sel:
            return
        self.selected_id = int(sel[0])
        conn = get_db()
        c = conn.cursor()
        c.execute("""SELECT p.*, o.opp_ref, o.customer_name
                     FROM payments p
                     LEFT JOIN opportunities o ON o.id = p.opportunity_id
                     WHERE p.id=?""", (self.selected_id,))
        pay = c.fetchone()
        conn.close()
        if not pay:
            return

        self.detail_text.config(state="normal")
        self.detail_text.delete("1.0", "end")
        t = self.detail_text
        t.insert("end", f"PAYMENT #{pay['id']}\n{'='*40}\n")
        t.insert("end", f"Date:        {pay['payment_date']}\n")
        t.insert("end", f"Amount:      {pay['currency'] or 'USD'} {pay['amount']:,.2f}\n")
        t.insert("end", f"Reference:   {pay['reference']}\n")
        t.insert("end", f"Description: {pay['bank_description']}\n")
        t.insert("end", f"Opp Ref:     {pay['opp_ref'] or 'N/A'}\n")
        t.insert("end", f"Customer:    {pay['customer_name'] or 'N/A'}\n")
        t.insert("end", f"Source:      {pay['source']}\n")
        self.detail_text.config(state="disabled")

    def _record_payment(self):
        dlg = PaymentDialog(self, self.app)
        self.winfo_toplevel().wait_window(dlg)
        if dlg.result:
            self._save_payment(dlg.result)

    def _save_payment(self, data):
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn = get_db()
        c = conn.cursor()
        c.execute("""INSERT INTO payments (opportunity_id, invoice_id, payment_date, amount,
                     currency, reference, bank_description, source, created_at)
                     VALUES (?,?,?,?,?,?,?,?,?)""",
                  (data["opp_id"], data.get("invoice_id"), data["date"], data["amount"],
                   data.get("currency", "USD"), data.get("reference", ""),
                   data.get("description", ""), data.get("source", "Manual"), now))
        pay_id = c.lastrowid

        # Update invoice paid amount
        if data.get("invoice_id"):
            c.execute("SELECT amount_paid, total_amount FROM invoices WHERE id=?", (data["invoice_id"],))
            inv = c.fetchone()
            if inv:
                new_paid = inv["amount_paid"] + data["amount"]
                new_balance = inv["total_amount"] - new_paid
                status = "Paid" if new_balance <= 0 else "Partial"
                c.execute("UPDATE invoices SET amount_paid=?, balance_due=?, status=?, updated_at=? WHERE id=?",
                          (new_paid, max(0, new_balance), status, now, data["invoice_id"]))

        conn.commit()
        conn.close()

        if data.get("opp_id"):
            recalc_opportunity(data["opp_id"])

        log_activity("Payment", pay_id, "Recorded", f"${data['amount']:,.2f} ref: {data.get('reference', '')}")
        self.app.set_status(f"Payment recorded: ${data['amount']:,.2f}")
        self.refresh_list()

    def _import_bank(self):
        filepath = filedialog.askopenfilename(
            parent=self, title="Select Bank Statement PDF",
            filetypes=[("PDF Files", "*.pdf"), ("All Files", "*.*")])
        if not filepath:
            return

        self.app.set_status("Parsing bank statement with AI...")

        def do_parse():
            data, err = _parser.parse_bank_statement(filepath)
            self.after(0, lambda: self._on_bank_parsed(filepath, data, err))

        threading.Thread(target=do_parse, daemon=True).start()

    def _on_bank_parsed(self, filepath, transactions, error):
        fname = os.path.basename(filepath)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if error:
            conn = get_db()
            conn.execute("INSERT INTO bank_imports (file_name, file_path, import_date, status, ai_raw_response) VALUES (?,?,?,?,?)",
                         (fname, filepath, now, "Failed", error))
            conn.commit()
            conn.close()
            self.app.set_status(f"Bank parse failed: {error[:80]}")
            messagebox.showerror("Parse Failed", error, parent=self)
            self._refresh_import_log()
            return

        if not transactions:
            messagebox.showinfo("No Transactions", "No credit transactions found.", parent=self)
            return

        # Show matching dialog
        dlg = BankMatchDialog(self, transactions, self.app)
        self.winfo_toplevel().wait_window(dlg)

        matched = 0
        if dlg.matched_payments:
            for pay_data in dlg.matched_payments:
                self._save_payment(pay_data)
                matched += 1

        conn = get_db()
        conn.execute("INSERT INTO bank_imports (file_name, file_path, import_date, transactions_found, transactions_matched, status) VALUES (?,?,?,?,?,?)",
                     (fname, filepath, now, len(transactions), matched, "Imported"))
        conn.commit()
        conn.close()

        self.app.set_status(f"Bank import: {matched}/{len(transactions)} transactions matched")
        self.refresh_list()

    def _delete_payment(self):
        if not self.selected_id:
            return
        if not messagebox.askyesno("Delete", "Delete this payment?", parent=self):
            return
        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT * FROM payments WHERE id=?", (self.selected_id,))
        pay = c.fetchone()
        if pay:
            # Reverse invoice payment
            if pay["invoice_id"]:
                c.execute("SELECT amount_paid, total_amount FROM invoices WHERE id=?", (pay["invoice_id"],))
                inv = c.fetchone()
                if inv:
                    new_paid = max(0, inv["amount_paid"] - pay["amount"])
                    new_balance = inv["total_amount"] - new_paid
                    status = "Issued" if new_paid == 0 else "Partial"
                    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    c.execute("UPDATE invoices SET amount_paid=?, balance_due=?, status=?, updated_at=? WHERE id=?",
                              (new_paid, new_balance, status, now, pay["invoice_id"]))
            c.execute("DELETE FROM payments WHERE id=?", (self.selected_id,))
            conn.commit()
            if pay["opportunity_id"]:
                recalc_opportunity(pay["opportunity_id"])
        conn.close()
        self.selected_id = None
        self.refresh_list()
        self.app.set_status("Payment deleted")

    def _show_partial_collections(self):
        """Show all issued/partial invoices with remaining balance to collect."""
        conn = get_db()
        c = conn.cursor()
        c.execute("""SELECT i.invoice_number, i.customer_name, i.currency,
                     i.total_amount, i.amount_paid, i.balance_due, i.status, i.invoice_date
                     FROM invoices i
                     WHERE i.status IN ('Draft', 'Issued', 'Partial')
                     ORDER BY i.balance_due DESC""")
        rows = [dict(r) for r in c.fetchall()]
        conn.close()

        dlg = tk.Toplevel(self)
        dlg.title("Partial Collections - Invoices To Collect")
        sw = dlg.winfo_screenwidth()
        sh = dlg.winfo_screenheight()
        dlg.geometry(f"{min(sw-60, 900)}x{min(sh-60, 520)}")
        dlg.transient(self.winfo_toplevel())
        dlg.grab_set()

        ttk.Label(dlg, text="Invoices with Outstanding Balance to Collect",
                  font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=10, pady=(10, 5))

        KWD_TO_USD = 3.27
        total_to_collect = 0
        total_collected = 0
        total_issued = 0
        for r in rows:
            rate = KWD_TO_USD if (r["currency"] or "USD") == "KWD" else 1.0
            total_to_collect += (r["balance_due"] or 0) * rate
            total_collected += (r["amount_paid"] or 0) * rate
            total_issued += (r["total_amount"] or 0) * rate

        sf = ttk.Frame(dlg)
        sf.pack(fill="x", padx=10, pady=5)
        ttk.Label(sf, text=f"Total Issued: ${total_issued:,.0f}",
                  font=("Segoe UI", 11, "bold")).pack(side="left", padx=10)
        ttk.Label(sf, text=f"Collected: ${total_collected:,.0f}",
                  font=("Segoe UI", 11, "bold"), foreground="#2e7d32").pack(side="left", padx=10)
        ttk.Label(sf, text=f"To Collect: ${total_to_collect:,.0f}",
                  font=("Segoe UI", 11, "bold"), foreground="#c62828").pack(side="left", padx=10)

        ttk.Separator(dlg).pack(fill="x", padx=10, pady=5)

        cols = ("Invoice #", "Customer", "Date", "Currency", "Invoiced", "Paid", "To Collect", "Status")
        tree = ttk.Treeview(dlg, columns=cols, show="headings", height=14)
        widths = {"Invoice #": 110, "Customer": 180, "Date": 85, "Currency": 60,
                  "Invoiced": 100, "Paid": 100, "To Collect": 100, "Status": 70}
        for col in cols:
            tree.heading(col, text=col)
            tree.column(col, width=widths.get(col, 80), minwidth=40)

        vsb = ttk.Scrollbar(dlg, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True, padx=(10, 0), pady=5)
        vsb.pack(side="left", fill="y", pady=5, padx=(0, 10))

        for r in rows:
            cur = r["currency"] or "USD"
            tag = "partial" if r["amount_paid"] > 0 else "unpaid"
            tree.insert("", "end", values=(
                r["invoice_number"], r["customer_name"], r["invoice_date"], cur,
                f"{r['total_amount']:,.2f}", f"{r['amount_paid']:,.2f}",
                f"{r['balance_due']:,.2f}", r["status"]), tags=(tag,))

        tree.tag_configure("partial", background="#fff3e0")
        tree.tag_configure("unpaid", background="#ffebee")

        bf = ttk.Frame(dlg)
        bf.pack(fill="x", padx=10, pady=8)
        ttk.Button(bf, text="Close", command=dlg.destroy).pack(side="right", padx=3)
        ttk.Button(bf, text="Refresh Dashboard", style="Accent.TButton",
                   command=lambda: [self.app.dashboard_tab.refresh(), dlg.destroy()]).pack(side="right", padx=3)


# ── Payment Dialog ───────────────────────────────────────────────────────────

class PaymentDialog(tk.Toplevel):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.title("Record Payment")
        self.geometry("500x400")
        self.transient(parent)
        self.grab_set()
        self.result = None

        main = ttk.Frame(self, padding=15)
        main.pack(fill="both", expand=True)

        # Invoice selector
        conn = get_db()
        c = conn.cursor()
        c.execute("""SELECT i.id, i.invoice_number, i.customer_name, i.balance_due, i.opportunity_id, i.currency
                     FROM invoices i WHERE i.status IN ('Issued','Partial')
                     ORDER BY i.id DESC""")
        self.invoices = [dict(r) for r in c.fetchall()]
        conn.close()

        ttk.Label(main, text="Invoice:", font=("Segoe UI", 10, "bold")).grid(row=0, column=0, sticky="w", pady=3)
        self.inv_var = tk.StringVar()
        inv_values = ["-- No Invoice (manual) --"] + [
            f"{inv['invoice_number']} - {inv['customer_name']} ({inv.get('currency','USD')} {inv['balance_due']:,.0f} due)"
            for inv in self.invoices]
        self.inv_combo = ttk.Combobox(main, textvariable=self.inv_var, values=inv_values, width=45, state="readonly")
        self.inv_combo.grid(row=0, column=1, sticky="ew", pady=3, padx=(5, 0))
        self.inv_combo.current(0)
        self.inv_combo.bind("<<ComboboxSelected>>", self._on_inv_change)

        labels = ["Date:", "Amount:", "Reference:", "Description:", "Currency:"]
        self.fields = {}
        for i, label in enumerate(labels, 1):
            ttk.Label(main, text=label, font=("Segoe UI", 10, "bold")).grid(row=i, column=0, sticky="w", pady=3)
            e = ttk.Entry(main, width=45, font=FONT_MAIN)
            e.grid(row=i, column=1, sticky="ew", pady=3, padx=(5, 0))
            self.fields[label] = e

        self.fields["Date:"].insert(0, datetime.now().strftime("%Y-%m-%d"))
        self.fields["Currency:"].insert(0, "USD")
        main.columnconfigure(1, weight=1)

        # Opportunity selector (for manual payments)
        ttk.Label(main, text="Opportunity:", font=("Segoe UI", 10, "bold")).grid(row=len(labels)+1, column=0, sticky="w", pady=3)
        conn = get_db()
        opps = conn.execute("SELECT id, opp_ref, customer_name FROM opportunities WHERE status='Open' ORDER BY id DESC").fetchall()
        conn.close()
        self.opps = [dict(r) for r in opps]
        self.opp_var = tk.StringVar()
        opp_values = ["-- None --"] + [f"{o['opp_ref']} - {o['customer_name']}" for o in self.opps]
        self.opp_combo = ttk.Combobox(main, textvariable=self.opp_var, values=opp_values, width=45, state="readonly")
        self.opp_combo.grid(row=len(labels)+1, column=1, sticky="ew", pady=3, padx=(5, 0))
        self.opp_combo.current(0)

        bf = ttk.Frame(self)
        bf.pack(fill="x", padx=15, pady=10)
        ttk.Button(bf, text="Record Payment", style="Accent.TButton",
                   command=self._save).pack(side="right", padx=3)
        ttk.Button(bf, text="Cancel", command=self.destroy).pack(side="right", padx=3)

    def _on_inv_change(self, _event=None):
        idx = self.inv_combo.current()
        if idx > 0 and idx - 1 < len(self.invoices):
            inv = self.invoices[idx - 1]
            self.fields["Amount:"].delete(0, "end")
            self.fields["Amount:"].insert(0, f"{inv['balance_due']:.2f}")
            self.fields["Currency:"].delete(0, "end")
            self.fields["Currency:"].insert(0, inv.get("currency", "USD") or "USD")

    def _save(self):
        try:
            amount = float(self.fields["Amount:"].get() or 0)
        except ValueError:
            amount = 0
        if amount <= 0:
            messagebox.showwarning("Invalid", "Enter a valid amount.", parent=self)
            return

        inv_idx = self.inv_combo.current()
        invoice_id = None
        opp_id = None
        if inv_idx > 0 and inv_idx - 1 < len(self.invoices):
            inv = self.invoices[inv_idx - 1]
            invoice_id = inv["id"]
            opp_id = inv["opportunity_id"]
        else:
            opp_idx = self.opp_combo.current()
            if opp_idx > 0 and opp_idx - 1 < len(self.opps):
                opp_id = self.opps[opp_idx - 1]["id"]

        self.result = {
            "opp_id": opp_id,
            "invoice_id": invoice_id,
            "date": self.fields["Date:"].get().strip(),
            "amount": amount,
            "reference": self.fields["Reference:"].get().strip(),
            "description": self.fields["Description:"].get().strip(),
            "currency": self.fields["Currency:"].get().strip() or "USD",
            "source": "Manual",
        }
        self.destroy()


# ── Bank Match Dialog ────────────────────────────────────────────────────────

class BankMatchDialog(tk.Toplevel):
    def __init__(self, parent, transactions, app):
        super().__init__(parent)
        self.title("Match Bank Transactions to Invoices")
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        self.geometry(f"{sw-40}x{sh-40}+20+20")
        self.transient(parent)
        self.grab_set()
        self.matched_payments = []
        self.transactions = transactions
        self.app = app

        # Load open invoices
        conn = get_db()
        c = conn.cursor()
        c.execute("""SELECT i.id, i.invoice_number, i.customer_name, i.balance_due,
                     i.opportunity_id, i.currency, i.invoice_date, i.total_amount
                     FROM invoices i WHERE i.status IN ('Draft', 'Issued', 'Partial')
                     ORDER BY i.id DESC""")
        self.invoices = [dict(r) for r in c.fetchall()]
        conn.close()

        # ── Top: Bank Transactions ──
        ttk.Label(self, text="1. Select a bank transaction, then select invoices to match against it.",
                  font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=10, pady=(10, 3))

        txn_frame = ttk.LabelFrame(self, text="Bank Transactions", padding=5)
        txn_frame.pack(fill="x", padx=10, pady=(0, 5))

        txn_cols = ("Date", "Description", "Amount", "Reference", "Status")
        self.txn_tree = ttk.Treeview(txn_frame, columns=txn_cols, show="headings", height=5)
        for col in txn_cols:
            self.txn_tree.heading(col, text=col)
        self.txn_tree.column("Date", width=90)
        self.txn_tree.column("Description", width=350)
        self.txn_tree.column("Amount", width=120)
        self.txn_tree.column("Reference", width=150)
        self.txn_tree.column("Status", width=120)
        self.txn_tree.pack(fill="x")

        for txn in transactions:
            self.txn_tree.insert("", "end", values=(
                txn.get("date", ""), txn.get("description", ""),
                f"{txn.get('amount', 0):,.2f}", txn.get("reference", ""),
                "Unmatched"))

        self.txn_tree.bind("<<TreeviewSelect>>", self._on_txn_select)

        # ── Middle: Invoice Selection ──
        inv_frame = ttk.LabelFrame(self, text="2. Select Invoices to Match (check multiple)", padding=5)
        inv_frame.pack(fill="both", expand=True, padx=10, pady=5)

        inv_cols = ("Select", "Invoice #", "Customer", "Date", "Currency", "Amount", "Balance Due")
        self.inv_tree = ttk.Treeview(inv_frame, columns=inv_cols, show="headings", height=6)
        for col in inv_cols:
            self.inv_tree.heading(col, text=col)
        self.inv_tree.column("Select", width=50, anchor="center")
        self.inv_tree.column("Invoice #", width=120)
        self.inv_tree.column("Customer", width=200)
        self.inv_tree.column("Date", width=90)
        self.inv_tree.column("Currency", width=60)
        self.inv_tree.column("Amount", width=100, anchor="e")
        self.inv_tree.column("Balance Due", width=100, anchor="e")
        self.inv_tree.pack(fill="both", expand=True)

        self.selected_invoices = {}  # inv_id -> True/False
        for inv in self.invoices:
            iid = self.inv_tree.insert("", "end", values=(
                "", inv["invoice_number"], inv["customer_name"],
                inv.get("invoice_date", ""), inv.get("currency", "USD"),
                f"{inv['total_amount']:,.2f}", f"{inv['balance_due']:,.2f}"))
            self.selected_invoices[iid] = False

        self.inv_tree.bind("<Double-1>", self._toggle_invoice)

        # ── Bottom: Summary & Allocation (compact grid) ──
        summary_frame = ttk.LabelFrame(self, text="3. Reconciliation", padding=4)
        summary_frame.pack(fill="x", padx=8, pady=3)

        sg = ttk.Frame(summary_frame)
        sg.pack(fill="x")

        # Row 0: Bank Amount | Total Invoices | Difference
        ttk.Label(sg, text="Bank Amt:", font=FONT_MAIN).grid(row=0, column=0, sticky="w", padx=3)
        self.lbl_bank_amt = ttk.Label(sg, text="0.00", font=("Segoe UI", 10, "bold"))
        self.lbl_bank_amt.grid(row=0, column=1, sticky="w", padx=3)
        ttk.Label(sg, text="Inv Total:", font=FONT_MAIN).grid(row=0, column=2, sticky="w", padx=3)
        self.lbl_inv_total = ttk.Label(sg, text="0.00", font=("Segoe UI", 10, "bold"))
        self.lbl_inv_total.grid(row=0, column=3, sticky="w", padx=3)
        ttk.Label(sg, text="Diff:", font=FONT_MAIN).grid(row=0, column=4, sticky="w", padx=3)
        self.lbl_diff = ttk.Label(sg, text="0.00", font=("Segoe UI", 10, "bold"), foreground="red")
        self.lbl_diff.grid(row=0, column=5, sticky="w", padx=3)

        # Row 1: Bank Charges | Ret-IBM | Ret-KBM
        ttk.Label(sg, text="Bank Chg:", font=FONT_MAIN).grid(row=1, column=0, sticky="w", padx=3, pady=1)
        self.ent_bank_charges = ttk.Entry(sg, width=12, font=FONT_MAIN)
        self.ent_bank_charges.grid(row=1, column=1, padx=3, pady=1)
        self.ent_bank_charges.insert(0, "0.00")
        ttk.Label(sg, text="Ret-IBM:", font=FONT_MAIN).grid(row=1, column=2, sticky="w", padx=3, pady=1)
        self.ent_ret_ibm = ttk.Entry(sg, width=12, font=FONT_MAIN)
        self.ent_ret_ibm.grid(row=1, column=3, padx=3, pady=1)
        self.ent_ret_ibm.insert(0, "0.00")
        ttk.Label(sg, text="Ret-KBM:", font=FONT_MAIN).grid(row=1, column=4, sticky="w", padx=3, pady=1)
        self.ent_ret_kbm = ttk.Entry(sg, width=12, font=FONT_MAIN)
        self.ent_ret_kbm.grid(row=1, column=5, padx=3, pady=1)
        self.ent_ret_kbm.insert(0, "0.00")

        # Row 2: Ret-Contract | FX Diff | Unallocated
        ttk.Label(sg, text="Ret-Ctr:", font=FONT_MAIN).grid(row=2, column=0, sticky="w", padx=3, pady=1)
        self.ent_ret_contract = ttk.Entry(sg, width=12, font=FONT_MAIN)
        self.ent_ret_contract.grid(row=2, column=1, padx=3, pady=1)
        self.ent_ret_contract.insert(0, "0.00")
        ttk.Label(sg, text="FX Diff:", font=FONT_MAIN).grid(row=2, column=2, sticky="w", padx=3, pady=1)
        self.ent_fx_diff = ttk.Entry(sg, width=12, font=FONT_MAIN)
        self.ent_fx_diff.grid(row=2, column=3, padx=3, pady=1)
        self.ent_fx_diff.insert(0, "0.00")
        ttk.Label(sg, text="Unalloc:", font=("Segoe UI", 10, "bold")).grid(row=2, column=4, sticky="w", padx=3, pady=1)
        self.lbl_unallocated = ttk.Label(sg, text="0.00", font=("Segoe UI", 10, "bold"), foreground="red")
        self.lbl_unallocated.grid(row=2, column=5, sticky="w", padx=3, pady=1)

        for ent in [self.ent_bank_charges, self.ent_ret_ibm, self.ent_ret_kbm, self.ent_ret_contract, self.ent_fx_diff]:
            ent.bind("<KeyRelease>", self._update_summary)

        # Buttons - always visible
        bf = ttk.Frame(self)
        bf.pack(fill="x", padx=8, pady=(4, 6))
        ttk.Button(bf, text="Done - Close", command=self.destroy).pack(side="right", padx=3)
        ttk.Button(bf, text="Apply Match", style="Accent.TButton",
                   command=self._apply).pack(side="right", padx=3)

        self._current_txn_idx = None

    def _on_txn_select(self, _event=None):
        sel = self.txn_tree.selection()
        if not sel:
            return
        idx = self.txn_tree.index(sel[0])
        self._current_txn_idx = idx
        txn = self.transactions[idx]
        self.lbl_bank_amt.config(text=f"{txn.get('amount', 0):,.2f}")
        # Clear invoice selections
        for iid in self.selected_invoices:
            self.selected_invoices[iid] = False
            vals = list(self.inv_tree.item(iid, "values"))
            vals[0] = ""
            self.inv_tree.item(iid, values=vals)
        self._update_summary()

    def _toggle_invoice(self, event):
        item = self.inv_tree.identify_row(event.y)
        if not item or item not in self.selected_invoices:
            return
        self.selected_invoices[item] = not self.selected_invoices[item]
        vals = list(self.inv_tree.item(item, "values"))
        vals[0] = ">>>" if self.selected_invoices[item] else ""
        self.inv_tree.item(item, values=vals)
        self._update_summary()

    def _get_selected_invoice_total(self):
        total = 0
        for iid, selected in self.selected_invoices.items():
            if selected:
                inv_idx = list(self.selected_invoices.keys()).index(iid)
                if inv_idx < len(self.invoices):
                    total += self.invoices[inv_idx]["balance_due"]
        return total

    def _get_alloc_total(self):
        total = 0
        for ent in [self.ent_bank_charges, self.ent_ret_ibm, self.ent_ret_kbm, self.ent_ret_contract, self.ent_fx_diff]:
            try:
                total += float(ent.get() or 0)
            except ValueError:
                pass
        return total

    def _update_summary(self, _event=None):
        inv_total = self._get_selected_invoice_total()
        self.lbl_inv_total.config(text=f"{inv_total:,.2f}")

        bank_amt = 0
        if self._current_txn_idx is not None:
            bank_amt = self.transactions[self._current_txn_idx].get("amount", 0)

        diff = bank_amt - inv_total
        self.lbl_diff.config(text=f"{diff:,.2f}")
        self.lbl_diff.config(foreground="green" if abs(diff) < 0.01 else "red")

        alloc = self._get_alloc_total()
        unalloc = diff - alloc
        self.lbl_unallocated.config(text=f"{unalloc:,.2f}")
        self.lbl_unallocated.config(foreground="green" if abs(unalloc) < 0.01 else "red")

    def _apply(self):
        if self._current_txn_idx is None:
            messagebox.showwarning("Select Transaction", "Please select a bank transaction first.", parent=self)
            return

        txn = self.transactions[self._current_txn_idx]
        selected_invs = []
        for iid, selected in self.selected_invoices.items():
            if selected:
                inv_idx = list(self.selected_invoices.keys()).index(iid)
                if inv_idx < len(self.invoices):
                    selected_invs.append(self.invoices[inv_idx])

        if not selected_invs:
            messagebox.showwarning("Select Invoices", "Please select at least one invoice to match.", parent=self)
            return

        bank_amt = txn.get("amount", 0)
        inv_total = sum(inv["balance_due"] for inv in selected_invs)
        diff = bank_amt - inv_total
        alloc = self._get_alloc_total()
        unalloc = diff - alloc

        if abs(unalloc) > 0.01:
            if not messagebox.askyesno("Unallocated Difference",
                    f"There is an unallocated difference of {unalloc:,.2f}.\nContinue anyway?", parent=self):
                return

        # Create payment for each selected invoice (pay its balance_due)
        for inv in selected_invs:
            self.matched_payments.append({
                "opp_id": inv["opportunity_id"],
                "invoice_id": inv["id"],
                "date": txn.get("date", datetime.now().strftime("%Y-%m-%d")),
                "amount": inv["balance_due"],
                "reference": txn.get("reference", ""),
                "description": txn.get("description", ""),
                "currency": inv.get("currency", "USD"),
                "source": "Bank Import",
            })

        # Record difference allocations as separate entries
        diff_items = [
            (self.ent_bank_charges, "Bank Charges"),
            (self.ent_ret_ibm, "Retention - IBM"),
            (self.ent_ret_kbm, "Retention - KBM"),
            (self.ent_ret_contract, "Retention - Contract"),
            (self.ent_fx_diff, "Exchange Rate Difference"),
        ]
        # Use first selected invoice's opp_id for difference logging
        ref_opp_id = selected_invs[0]["opportunity_id"] if selected_invs else None
        for ent, label in diff_items:
            try:
                val = float(ent.get() or 0)
            except ValueError:
                val = 0
            if abs(val) > 0.001:
                self.matched_payments.append({
                    "opp_id": ref_opp_id,
                    "invoice_id": None,
                    "date": txn.get("date", datetime.now().strftime("%Y-%m-%d")),
                    "amount": val,
                    "reference": txn.get("reference", ""),
                    "description": f"{label}: {txn.get('description', '')}",
                    "currency": selected_invs[0].get("currency", "USD") if selected_invs else "USD",
                    "source": f"Bank Import - {label}",
                })

        # Mark transaction as matched in tree
        sel = self.txn_tree.selection()
        if sel:
            vals = list(self.txn_tree.item(sel[0], "values"))
            vals[4] = f"Matched ({len(selected_invs)} inv)"
            self.txn_tree.item(sel[0], values=vals)

        # Clear selections for next transaction
        self._current_txn_idx = None
        for iid in self.selected_invoices:
            self.selected_invoices[iid] = False
            vals = list(self.inv_tree.item(iid, "values"))
            vals[0] = ""
            self.inv_tree.item(iid, values=vals)
        self.lbl_bank_amt.config(text="0.00")
        self._update_summary()

        messagebox.showinfo("Matched", f"Matched {len(selected_invs)} invoice(s) to bank transaction.", parent=self)


# ── Main ─────────────────────────────────────────────────────────────────────

# ── Login Dialog ─────────────────────────────────────────────────────────────

class LoginDialog(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.title("AR Agent - Login")
        self.geometry("380x250")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self.result = None

        # Center on screen
        self.update_idletasks()
        x = (self.winfo_screenwidth() - 380) // 2
        y = (self.winfo_screenheight() - 250) // 2
        self.geometry(f"+{x}+{y}")

        main = ttk.Frame(self, padding=25)
        main.pack(fill="both", expand=True)

        ttk.Label(main, text="KBM AI Accounts Receivable", font=("Segoe UI", 14, "bold")).pack(pady=(0, 5))
        ttk.Label(main, text="Please sign in to continue", font=FONT_MAIN).pack(pady=(0, 15))

        row1 = ttk.Frame(main)
        row1.pack(fill="x", pady=3)
        ttk.Label(row1, text="User ID:", font=("Segoe UI", 10, "bold"), width=10).pack(side="left")
        self.user_entry = ttk.Entry(row1, width=25, font=FONT_MAIN)
        self.user_entry.pack(side="left", padx=(5, 0))

        row2 = ttk.Frame(main)
        row2.pack(fill="x", pady=3)
        ttk.Label(row2, text="Password:", font=("Segoe UI", 10, "bold"), width=10).pack(side="left")
        self.pass_entry = ttk.Entry(row2, width=25, font=FONT_MAIN, show="*")
        self.pass_entry.pack(side="left", padx=(5, 0))

        self.pass_entry.bind("<Return>", lambda e: self._login())

        bf = ttk.Frame(main)
        bf.pack(fill="x", pady=(15, 0))
        ttk.Button(bf, text="Login", style="Accent.TButton", command=self._login).pack(side="right", padx=3)
        ttk.Button(bf, text="Exit", command=self._on_cancel).pack(side="right", padx=3)

        self.user_entry.focus_set()

    def _login(self):
        username = self.user_entry.get().strip().upper()
        password = self.pass_entry.get().strip()

        if not username or not password:
            messagebox.showwarning("Login", "Please enter User ID and Password.", parent=self)
            return

        conn = get_db()
        row = conn.execute("SELECT * FROM users WHERE UPPER(username)=? AND password=? AND active=1",
                           (username, password)).fetchone()
        conn.close()

        if row:
            self.result = {"id": row["id"], "username": row["username"], "full_name": row["full_name"], "role": row["role"]}
            self.destroy()
        else:
            messagebox.showerror("Login Failed", "Invalid User ID or Password.", parent=self)
            self.pass_entry.delete(0, "end")
            self.pass_entry.focus_set()

    def _on_cancel(self):
        self.result = None
        self.destroy()


def main():
    init_db()
    root = tk.Tk()
    root.title("AR Agent - Login")
    root.geometry("380x250")
    root.resizable(False, False)
    root.update_idletasks()
    x = (root.winfo_screenwidth() - 380) // 2
    y = (root.winfo_screenheight() - 250) // 2
    root.geometry(f"+{x}+{y}")
    root.attributes("-topmost", True)
    root.after(500, lambda: root.attributes("-topmost", False))

    main_frame = ttk.Frame(root, padding=25)
    main_frame.pack(fill="both", expand=True)
    ttk.Label(main_frame, text="KBM AI Accounts Receivable", font=("Segoe UI", 14, "bold")).pack(pady=(0, 5))
    ttk.Label(main_frame, text="Please sign in to continue", font=FONT_MAIN).pack(pady=(0, 15))

    row1 = ttk.Frame(main_frame)
    row1.pack(fill="x", pady=3)
    ttk.Label(row1, text="User ID:", font=("Segoe UI", 10, "bold"), width=10).pack(side="left")
    user_entry = ttk.Entry(row1, width=25, font=FONT_MAIN)
    user_entry.pack(side="left", padx=(5, 0))

    row2 = ttk.Frame(main_frame)
    row2.pack(fill="x", pady=3)
    ttk.Label(row2, text="Password:", font=("Segoe UI", 10, "bold"), width=10).pack(side="left")
    pass_entry = ttk.Entry(row2, width=25, font=FONT_MAIN, show="*")
    pass_entry.pack(side="left", padx=(5, 0))

    def do_login(_event=None):
        username = user_entry.get().strip().upper()
        password = pass_entry.get().strip()
        if not username or not password:
            messagebox.showwarning("Login", "Please enter User ID and Password.")
            return
        conn = get_db()
        row = conn.execute("SELECT * FROM users WHERE UPPER(username)=? AND password=? AND active=1",
                           (username, password)).fetchone()
        conn.close()
        if row:
            user = {"id": row["id"], "username": row["username"], "full_name": row["full_name"], "role": row["role"]}
            for w in root.winfo_children():
                w.destroy()
            sw = root.winfo_screenwidth()
            sh = root.winfo_screenheight()
            root.geometry(f"{sw}x{sh}+0+0")
            root.minsize(1100, 600)
            root.resizable(True, True)
            app = ARAgentApp(root)
            app.current_user = user
            root.title(f"{APP_TITLE} - {user['username']} ({user['full_name']})")
            app.set_status(f"Logged in as {user['username']}")
        else:
            messagebox.showerror("Login Failed", "Invalid User ID or Password.")
            pass_entry.delete(0, "end")
            pass_entry.focus_set()

    pass_entry.bind("<Return>", do_login)
    bf = ttk.Frame(main_frame)
    bf.pack(fill="x", pady=(15, 0))
    ttk.Button(bf, text="Login", style="Accent.TButton", command=do_login).pack(side="right", padx=3)
    ttk.Button(bf, text="Exit", command=root.destroy).pack(side="right", padx=3)
    user_entry.focus_set()
    root.mainloop()


if __name__ == "__main__":
    main()
