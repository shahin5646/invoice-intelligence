# Client brief: Meridian Books (illustrative)

> **This client is fictional.** The brief is written from the project idea note to give the build a fixed target. Volumes, prices and names of people are left open on purpose. Replace it with a real brief if you get a real client. Otherwise treat it as read-only.

## The client

**Meridian Books** is an accounting and compliance practice that keeps books for many small and mid-sized businesses. Its clients send supplier invoices as PDFs and phone photos.

## The problem

Staff type invoice data into Excel or an accounting package by hand. It is slow, and mistakes surface late: a wrong total, a mistyped tax number, the same invoice entered twice.

## What they want

A tool where staff can:

- Upload a PDF or a photo of an invoice
- Get the supplier, tax numbers, invoice number, date, line items, taxes and total filled in
- See which values the system is unsure about, **highlighted on the page**
- Correct, approve or reject
- Export approved invoices to CSV or Excel
- Handle rupees, taka, dollars and other currencies without anything being converted behind their back

Later, across many client companies:

- Invoices arriving by email, API and in batches of hundreds
- Approved documents posted to Tally, Zoho Books or an ERP, each one once
- Bank statements and contracts, with risky clauses (penalties, auto-renewal) shown with the exact quote
- A record of who changed what

## What a good result looks like

A reviewer opens a flagged invoice, sees the one field in question with its place on the page, fixes it and approves, in seconds rather than minutes. This record is from the synthetic sample S05 (values are strings, money keeps its currency):

```json
{"supplier_name": "Sample Supplier 05 (fictional)", "supplier_tax_id": "0000000000101",
 "invoice_number": "SYN/26-27/0005", "invoice_date": "2026-10-11",
 "currency": "BDT", "grand_total": "23000.00",
 "line_items": [{"description": "Sample goods", "amount": "20000.00"}]}
```

## What trust means here

- A wrong value that looks right is worse than a blank that asks for help.
- Nothing is posted that a person rejected or has not approved.
- The same invoice must not be paid twice.
- One client company's documents are never visible to another's staff.
- A changed supplier bank account is pointed out, every time.

## Constraints

- Documents contain personal and commercial data. Whether they may be sent to an outside model provider, and in which country it may process them, is **TBD: owner?**.
- Documents may be from India, Bangladesh or elsewhere. Which tax rules matter first is **TBD: owner?** (the plan assumes India GST).
- Monthly volume, budget and hosting: **TBD: owner?**.

## Out of scope

- Filing tax returns or giving tax or legal advice
- Being the accounting system itself
- A chat assistant over the documents
- Handwritten documents without human review
