# No-card hosting path

## Temporary review link now

Cloudflare Quick Tunnels can expose the **running local app** through a temporary HTTPS address without an account, domain, or credit card. The local computer and GardenOps server must remain on. The address changes each time and has no uptime guarantee. Use it only for a short demo with test or approved data.

1. Install the current `cloudflared` from [Cloudflare's download page](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/).
2. Start GardenOps locally with `..\start.ps1` and set the owner password on first use.
3. In another PowerShell window, run `.\share-demo.ps1 -AllowedMail 'owner@example.com'` from this `deploy` folder. Add approved email addresses with commas if needed. Cloudflare will ask visitors to verify by email before reaching the app.
4. Share the printed `trycloudflare.com` address only with the approved reviewers. Stop the tunnel process when the review ends.

This script does **not** run automatically or publish data on its own. Data remains on the local machine; remote access passes through Cloudflare while the tunnel runs. The app still requires its own login.

## Persistent free pilot with MongoDB

The requested no-card database target is **MongoDB Atlas M0**. The owner's Atlas host and database username are saved in the ignored `atlas.local.env` file, with a password placeholder; [atlas.example.env](atlas.example.env) is safe to publish. Replace the placeholder only in a private `MONGODB_URI` environment variable, URL-encoding special characters in the password. The current application uses SQLite throughout and does not read `MONGODB_URI`; changing a connection string will not deploy it. This is a **planned backend port**, not a deployed service. No supplied business data has been uploaded.

The requested Vercel Hobby deployment can host a [development preview](../preview_site/) with synthetic data. The preview cannot record real sales or stock and resets on refresh. Vercel's Hobby terms allow personal or noncommercial use only; this deployment is not a live pharmacy register.

Once the actual password is set locally in `MONGODB_URI`, run `python -m pip install "pymongo[srv]>=4,<5"` and `python deploy/check_atlas.py` from the app folder to verify the connection. The checker prints no URI or password. It does not import data or change the running app.

Port the backend in this order:

1. Create separate MongoDB collections for users, sessions, products, locations, stock balances and immutable stock movements, staged imports, receipts, purchases, journals, and audit records. Add unique indexes for SKU, barcode, import source/row, supplier invoice, checkout idempotency key, and journal source.
2. Use MongoDB sessions and multi-document transactions for each opening-stock approval, supplier receipt, and checkout. Update stock balances with conditional writes so a concurrent sale cannot make stock negative; commit the stock movement, receipt and balanced journal together. Retry transient transaction errors safely using the idempotency key.
3. Preserve server-side roles, expiry/FEFO allocation, password handling, staged import decisions, and financial reconciliation. Test each against Atlas M0 before importing business data.
4. Configure Render to bind the web server to `0.0.0.0` on its `PORT` environment variable. Store the Atlas connection string and app secrets in Render environment variables, never in Git or a browser bundle. Allowlist the Render service's published outbound IP ranges in Atlas and give its database user only the required permissions.
5. Import the catalog only after the owner approves the migration plan. Keep the 54 opening units staged until each stock row and conflicting price is reviewed. Convert and review the legacy `.xls` separately. Test a manual database export and restore before live use.

Atlas M0 is intended for development and small proof-of-concept workloads. It has a 0.5 GB storage limit, operation and transfer limits, and pauses after 30 days without a connection. Free managed backup is not included. Render Free sleeps after 15 minutes without a request, and its free services are not intended for production. Use this pairing for a review pilot only; a live pharmacy register needs proven uptime, backup/restore, and the remaining PRD workflows.

## Official references

- [MongoDB Atlas free cluster and limits](https://www.mongodb.com/docs/atlas/reference/free-shared-limitations/)
- [MongoDB multi-document transactions](https://www.mongodb.com/docs/manual/core/transactions/)
- [Atlas free cluster backup options](https://www.mongodb.com/docs/atlas/backup/cloud-backup/free-cluster-backup/)
- [Render free web services](https://render.com/docs/free)
- [Render no-payment deploy guide](https://render.com/docs/your-first-deploy)
- [Render to Atlas connection guide](https://render.com/docs/connect-to-mongodb-atlas)
- [Vercel Hobby terms](https://vercel.com/legal/terms)
- [Quick Tunnels and limitations](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)
