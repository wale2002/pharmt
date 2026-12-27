# GardenOps starter

A working local first release for the attached retail and pharmacy PRD. It uses Python 3 and SQLite, with no web framework or package installation. The server listens on `127.0.0.1` only.

For the requested Vercel deployment, [preview_site](preview_site/) is a separate browser-only demonstration with synthetic data. It cannot record real sales and resets on refresh. See [deploy/README.md](deploy/README.md) for hosting and MongoDB migration details. The operational app below still runs locally on SQLite.

## Start

In PowerShell, from this folder:

```powershell
.\start.ps1
```

On first start, choose an owner password of at least 12 characters. The script imports `Products.csv` and `stocks-520330258.csv` from the current user's Downloads folder when present. Open `http://127.0.0.1:8765` and sign in as `admin`. Later starts reuse the same database. Use `-PythonPath` if the script cannot find Python 3.

To add staff, use the same script. It prompts for a unique password of at least 12 characters:

```powershell
.\start.ps1 -Action add-user -Username cashier1 -DisplayName "Cashier One" -Role cashier
```

Allowed roles: `admin`, `cashier`, `inventory`. Admins can see costs and journals. Cashiers can post sales, but cannot receive stock or view product costs through the API. Inventory staff can add products, suppliers and receipts, but cannot post sales. The first release uses one outlet and one selling location.

Create a **local** database snapshot with `.\start.ps1 -Action backup`. It is stored in `data/backups/`. Arrange encrypted off-site backup and restore testing before live operations.

## Implemented

- Import the 15,904-row price catalog with generated legacy SKUs. The source has no SKU or stock quantity columns.
- Stage nine stock rows, including their shop/warehouse quantities, costs and barcode data. The 54 source units do **not** enter live stock until an owner reviews and approves rows in Data review. Conflicting prices require an explicit choice. Approval records a reason and posts inventory against opening balance clearing.
- Search products by name, SKU or barcode; add products and suppliers.
- Post one-line supplier receiving documents with stock movement and balanced inventory/payables journal.
- Sell from the shop using cash, bank transfer or card references; save a receipt and balance the sales/COGS journal in one SQLite transaction.
- Block overselling and expired batch sales; use first-expiry-first-out allocation for tracked batches. Retrying the same checkout key returns the original receipt.
- Show sales, journal totals, stock, department counts and import issues.
- Password login, session revocation on logout, CSRF token, local-only binding and server-side role checks.

## Before production

This is a **starter**, not a production pharmacy system. Taxes are not configured, and external payments are recorded from manually confirmed references. Imported product prices with conflicts remain at their `Products.csv` value until reviewed. Opening stock is staged for review, as requested. The `.xls` report was not imported because a compatible legacy Excel reader was unavailable in this environment. It can be converted to CSV or XLSX for the next migration pass.

The PRD's remaining P0 workflows still require implementation and business decisions: multi-outlet permissions, pack/price profiles, purchase review and multi-line invoices, stock counts, transfers, quarantine and returns, shift controls, refunds and approvals, full accounting and reconciliation, off-site backups, restore drills, tax treatment and pharmacy restrictions. Do not use imported opening balances for live trading until operations and finance reconcile them.

## Tests

From this folder, run `python -m unittest discover -s tests -v`. Tests cover receiving, sale posting, balanced journals, idempotent checkout, expiry blocks and concurrent sale of the last unit.
