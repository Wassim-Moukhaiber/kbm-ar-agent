# KBM AI Accounts Receivable Agent

An AI-powered Accounts Receivable management system built with Python and tkinter. Uses Claude AI (Anthropic) to automatically parse contracts and extract key financial data.

## Features

- **AI Contract Parsing**: Upload PDF contracts (English/Arabic) and automatically extract customer name, contract value, payment terms, milestones, and currency (KWD/USD)
- **Sequential Opportunity & Invoice References**: Auto-generated OPP-0001, INV-2026-0001, etc.
- **Multi-Currency Support**: Handles KWD and USD with automatic conversion on dashboard
- **Invoice Generation**: Create invoices from contract milestones with auto-generated PDF output
- **Payment Tracking**: Record payments manually or import from bank statements
- **Bank Statement Matching**: AI-powered bank statement parsing with multi-invoice matching and difference allocation (bank charges, retention, exchange rate)
- **Arabic Document Support**: Correctly identifies First Party (customer) vs Second Party (vendor) in Arabic government contracts
- **Multi-Page PDF Handling**: Supports contracts up to 30 pages with smart page selection
- **User Authentication**: Login system with user management
- **Professional Invoice PDFs**: A4 format with KBM branding, payment terms, and bank details

## Setup

1. Install Python 3.9+
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Set your Anthropic API key:
   ```bash
   export ANTHROPIC_API_KEY="your-api-key-here"
   ```
   On Windows:
   ```cmd
   set ANTHROPIC_API_KEY=your-api-key-here
   ```
4. Run the application:
   ```bash
   python ar_agent.py
   ```

## Default Users

| User ID | Password  |
|---------|-----------|
| AR1     | ar1@2026  |
| AR2     | ar2@2026  |

## Architecture

- **Single-file application**: `ar_agent.py`
- **Database**: SQLite (`ar_agent.db`, auto-created)
- **AI**: Claude Sonnet via Anthropic API (Vision for PDF parsing)
- **PDF Generation**: ReportLab for invoice PDFs
- **PDF Reading**: PyMuPDF (fitz) for rendering contract pages

## Database Tables

- `opportunities` - Track contract opportunities with value, invoiced, paid, balance
- `contracts` - Contract documents with AI-parsed data
- `milestones` - Payment milestones extracted from contracts
- `invoices` / `invoice_lines` - Generated invoices
- `payments` - Payment records (manual and bank imports)
- `bank_imports` - Bank statement import history
- `activity_log` - System activity audit trail
- `users` - User authentication

## License

Proprietary - Kuwait Business Machines (KBM)
