// Browser-only sample API for the Vercel development preview. No data leaves this page.
(() => {
  const originalFetch = window.fetch.bind(window);
  const now = () => new Date().toISOString();
  const user = { id: 1, username: 'demo', display_name: 'Preview owner', role: 'admin', csrf: 'preview-only' };
  let signedIn = true;
  let nextProduct = 5, nextSale = 1, nextPurchase = 1, nextJournal = 1;
  const products = [
    { id: 1, sku: 'SAMPLE-001', barcode: '100000000001', name: 'Sample first aid kit', department: 'First aid', department_id: 2, unit: 'KIT', price_cents: 250000, cost_cents: 160000, reorder_min: 2, expiry_tracked: 0, sellable_qty: 4, total_qty: 4, active: 1, source: 'sample' },
    { id: 2, sku: 'SAMPLE-002', barcode: '100000000002', name: 'Sample wellness tablets', department: 'Wellness', department_id: 3, unit: 'PACK', price_cents: 120000, cost_cents: 76000, reorder_min: 3, expiry_tracked: 1, sellable_qty: 8, total_qty: 8, active: 1, source: 'sample' },
    { id: 3, sku: 'SAMPLE-003', barcode: '100000000003', name: 'Sample hand wash', department: 'Personal care', department_id: 4, unit: 'BOTTLE', price_cents: 85000, cost_cents: 50000, reorder_min: 4, expiry_tracked: 0, sellable_qty: 12, total_qty: 15, active: 1, source: 'sample' },
    { id: 4, sku: 'SAMPLE-004', barcode: '100000000004', name: 'Sample glucose strips', department: 'Wellness', department_id: 3, unit: 'BOX', price_cents: 110000, cost_cents: 70000, reorder_min: 2, expiry_tracked: 0, sellable_qty: 0, total_qty: 0, active: 1, source: 'sample' }
  ];
  const departments = [
    { id: 1, name: 'Unclassified' }, { id: 2, name: 'First aid' },
    { id: 3, name: 'Wellness' }, { id: 4, name: 'Personal care' }
  ];
  const suppliers = [{ id: 1, name: 'Sample supplier', phone: '', email: '', active: 1 }];
  const locations = [{ id: 1, code: 'SHOP', name: 'Shop', sellable: 1 }, { id: 2, code: 'WAREHOUSE', name: 'Warehouse', sellable: 0 }];
  const staged = [{ id: 1, source: 'sample-stock.csv', source_row: 2, product_id: 4,
    shop_qty: 5, warehouse_qty: 3, unit_cost_cents: 70000, source_price_cents: 120000,
    raw_json: JSON.stringify(Array.from({ length: 18 }, (_, i) => i === 13 ? 'sample unmapped value' : '')),
    status: 'pending', approved_at: null, approval_reason: null }];
  const issues = [
    { id: 1, source: 'sample-stock.csv', source_row: 2, code: 'header_shift', detail: 'Sample extra column needs review.', resolved: 0 },
    { id: 2, source: 'sample-stock.csv', source_row: 2, code: 'price_conflict', detail: 'Catalog and stock export show different sample prices.', resolved: 0 }
  ];
  const sales = [], journals = [], purchases = [], checkoutKeys = new Map();
  const error = (status, message) => ({ status, body: { error: message } });
  const ok = (body, status = 200) => ({ status, body });
  const integer = value => Number.isInteger(Number(value)) && Number(value) > 0 ? Number(value) : null;
  const amount = value => Number.isFinite(Number(value)) && Number(value) >= 0 ? Math.round(Number(value) * 100) : null;

  function route(path, method, data, query) {
    if (path === '/login' && method === 'POST') { signedIn = true; return ok(user); }
    if (path === '/me' && method === 'GET') return signedIn ? ok(user) : error(401, 'Enter the preview.');
    if (!signedIn) return error(401, 'Enter the preview.');
    if (path === '/logout' && method === 'POST') { signedIn = false; return ok({ ok: true }); }
    if (path === '/summary' && method === 'GET') {
      return ok({ products: products.filter(p => p.active).length,
        on_hand: products.reduce((n, p) => n + p.total_qty, 0),
        sales_cents: sales.reduce((n, s) => n + s.total_cents, 0), transactions: sales.length,
        issues: issues.filter(x => !x.resolved).length,
        staged_units: staged.filter(x => x.status === 'pending').reduce((n, x) => n + x.shop_qty + x.warehouse_qty, 0),
        staged_rows: staged.filter(x => x.status === 'pending').length,
        departments: departments.map(d => ({ name: d.name, products: products.filter(p => p.department_id === d.id).length })).sort((a, b) => b.products - a.products),
        recent: sales.slice().reverse().slice(0, 8).map(s => ({ id: s.id, receipt_no: s.receipt_no, total_cents: s.total_cents, created_at: s.created_at })) });
    }
    if (path === '/products' && method === 'GET') {
      const q = (query.get('q') || '').toLowerCase();
      return ok(products.filter(p => [p.name, p.sku, p.barcode].some(v => String(v || '').toLowerCase().includes(q))).sort((a, b) => a.name.localeCompare(b.name)).slice(0, 80));
    }
    if (path === '/products' && method === 'POST') {
      const sku = String(data.sku || '').trim(), name = String(data.name || '').trim();
      const price = amount(data.price), dept = departments.find(d => d.id === Number(data.department_id));
      if (!sku || !name || !dept || price === null) return error(422, 'Enter a product name, SKU, department and price.');
      if (products.some(p => p.sku.toLowerCase() === sku.toLowerCase())) return error(409, 'SKU already exists.');
      const id = nextProduct++;
      products.push({ id, sku, barcode: String(data.barcode || ''), name, department: dept.name, department_id: dept.id,
        unit: String(data.unit || 'PIECE'), price_cents: price, cost_cents: null, reorder_min: Number(data.reorder_min) || 0,
        expiry_tracked: data.expiry_tracked ? 1 : 0, sellable_qty: 0, total_qty: 0, active: 1, source: 'sample session' });
      return ok({ id }, 201);
    }
    if (path === '/departments' && method === 'GET') return ok(departments);
    if (path === '/suppliers' && method === 'GET') return ok(suppliers);
    if (path === '/suppliers' && method === 'POST') {
      const name = String(data.name || '').trim();
      if (!name) return error(422, 'Supplier name is required.');
      if (suppliers.some(s => s.name.toLowerCase() === name.toLowerCase())) return error(409, 'Supplier already exists.');
      const id = suppliers.length + 1;
      suppliers.push({ id, name, phone: String(data.phone || ''), email: String(data.email || ''), active: 1 });
      return ok({ id }, 201);
    }
    if (path === '/locations' && method === 'GET') return ok(locations);
    if (path === '/receive' && method === 'POST') {
      const product = products.find(p => p.id === Number(data.product_id));
      const supplier = suppliers.find(s => s.id === Number(data.supplier_id));
      const location = locations.find(l => l.id === Number(data.location_id));
      const qty = integer(data.qty), cost = amount(data.unit_cost), invoice = String(data.invoice_no || '').trim();
      if (!product || !supplier || !location || !qty || cost === null || !invoice) return error(422, 'Complete all required receiving fields.');
      if (product.expiry_tracked && (!data.batch || !data.expiry)) return error(422, 'Batch and expiry are required for this product.');
      if (purchases.some(p => p.supplier_id === supplier.id && p.invoice_no === invoice)) return error(409, 'Supplier invoice already posted in this preview.');
      const id = nextPurchase++, total = qty * cost;
      purchases.push({ id, supplier_id: supplier.id, invoice_no: invoice });
      product.total_qty += qty; if (location.sellable) product.sellable_qty += qty;
      product.cost_cents = cost;
      journals.push({ id: nextJournal++, source_type: 'purchase', source_id: id, created_at: now(), debits_cents: total, credits_cents: total });
      return ok({ id, total_cents: total }, 201);
    }
    if (path === '/checkout' && method === 'POST') {
      const key = String(data.idempotency_key || '');
      if (checkoutKeys.has(key)) return ok(checkoutKeys.get(key), 201);
      if (key.length < 12 || !Array.isArray(data.items) || !data.items.length) return error(422, 'Add items before completing the sale.');
      if (!['cash', 'transfer', 'card'].includes(data.payment_method)) return error(422, 'Choose a payment method.');
      if (data.payment_method !== 'cash' && !String(data.payment_ref || '').trim()) return error(422, 'Payment reference is required.');
      const merged = new Map();
      for (const item of data.items) {
        const qty = integer(item.qty), product = products.find(p => p.id === Number(item.product_id));
        if (!product || !qty) return error(422, 'Choose valid products and quantities.');
        merged.set(product.id, (merged.get(product.id) || 0) + qty);
      }
      for (const [id, qty] of merged) {
        const product = products.find(p => p.id === id);
        if (product.sellable_qty < qty) return error(409, `Insufficient sample stock for ${product.name}.`);
      }
      const lines = [...merged].map(([id, qty]) => {
        const p = products.find(x => x.id === id);
        return { product_id: id, sku: p.sku, name: p.name, qty, unit_price_cents: p.price_cents, total_cents: qty * p.price_cents, cost_cents: qty * (p.cost_cents || 0) };
      });
      const total = lines.reduce((n, x) => n + x.total_cents, 0);
      if (!total) return error(422, 'Zero-value checkout is not supported.');
      for (const line of lines) { const p = products.find(x => x.id === line.product_id); p.sellable_qty -= line.qty; p.total_qty -= line.qty; }
      const id = nextSale++;
      const receipt = { id, receipt_no: `DEMO-${String(id).padStart(6, '0')}`, idempotency_key: key,
        payment_method: data.payment_method, payment_ref: data.payment_ref || null, total_cents: total,
        actor_id: 1, cashier: user.display_name, created_at: now(), lines };
      sales.push(receipt); checkoutKeys.set(key, receipt);
      journals.push({ id: nextJournal++, source_type: 'sale', source_id: id, created_at: now(), debits_cents: total + lines.reduce((n, x) => n + x.cost_cents, 0), credits_cents: total + lines.reduce((n, x) => n + x.cost_cents, 0) });
      return ok(receipt, 201);
    }
    if (path === '/sales' && method === 'GET') return ok(sales.slice().reverse().map(({ lines, ...rest }) => rest));
    if (path.startsWith('/receipt/') && method === 'GET') {
      const receipt = sales.find(s => s.id === Number(path.split('/').pop()));
      return receipt ? ok(receipt) : error(404, 'Receipt not found.');
    }
    if (path === '/journals' && method === 'GET') return ok(journals.slice().reverse());
    if (path === '/issues' && method === 'GET') return ok(issues.filter(x => !x.resolved));
    if (path === '/staged-stock' && method === 'GET') return ok(staged.map(s => {
      const p = products.find(x => x.id === s.product_id);
      return { ...s, name: p.name, sku: p.sku, catalog_price_cents: p.price_cents };
    }));
    if (/^\/staged-stock\/\d+\/approve$/.test(path) && method === 'POST') {
      const row = staged.find(s => s.id === Number(path.split('/')[2]));
      if (!row) return error(404, 'Staged row not found.');
      if (row.status === 'approved') return ok({ id: row.id, status: 'approved' });
      const reason = String(data.reason || '').trim(), product = products.find(p => p.id === row.product_id);
      if (reason.length < 8) return error(422, 'Enter a review reason of at least 8 characters.');
      if (product.price_cents !== row.source_price_cents && !['catalog', 'source'].includes(data.price_choice)) return error(422, 'Choose which price to keep.');
      if (data.price_choice === 'source') product.price_cents = row.source_price_cents;
      product.sellable_qty += row.shop_qty; product.total_qty += row.shop_qty + row.warehouse_qty;
      row.status = 'approved'; row.approved_at = now(); row.approval_reason = reason;
      issues.filter(x => x.source === row.source && x.source_row === row.source_row).forEach(x => { x.resolved = 1; });
      const valuation = (row.shop_qty + row.warehouse_qty) * row.unit_cost_cents;
      journals.push({ id: nextJournal++, source_type: 'opening_stock', source_id: row.id, created_at: now(), debits_cents: valuation, credits_cents: valuation });
      return ok({ id: row.id, status: 'approved', valuation_cents: valuation });
    }
    return error(404, 'Preview route not found.');
  }

  window.fetch = async (input, options = {}) => {
    const url = typeof input === 'string' ? input : input.url;
    const parsed = new URL(url, location.origin);
    if (parsed.origin !== location.origin || !parsed.pathname.startsWith('/api/')) return originalFetch(input, options);
    const method = String(options.method || 'GET').toUpperCase();
    let data = {};
    if (options.body) { try { data = JSON.parse(options.body); } catch { return new Response(JSON.stringify({ error: 'Invalid JSON.' }), { status: 400, headers: { 'Content-Type': 'application/json' } }); } }
    const result = route(parsed.pathname.slice(4), method, data, parsed.searchParams);
    return new Response(JSON.stringify(result.body), { status: result.status, headers: { 'Content-Type': 'application/json' } });
  };
})();
