import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import AppError, approve_staged_stock, checkout, connect, initialize, receive, stock_rows


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "test.db"
        initialize(path=self.db_path, password="test-password-strong-123")
        self.db = connect(self.db_path)
        dept = self.db.execute("SELECT id FROM departments WHERE name='Unclassified'").fetchone()[0]
        self.product = self.db.execute("""INSERT INTO products(sku,name,department_id,price_cents,created_at)
            VALUES('TEST-1','Test item',?,50000,'test')""", (dept,)).lastrowid
        self.supplier = self.db.execute("INSERT INTO suppliers(name) VALUES('Test supplier')").lastrowid
        self.shop = self.db.execute("SELECT id FROM locations WHERE code='SHOP'").fetchone()[0]

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def receive(self, qty=5, invoice='INV-1', expiry=None):
        return receive(self.db, 1, {"supplier_id": self.supplier, "product_id": self.product,
            "location_id": self.shop, "qty": qty, "unit_cost": "200.00",
            "invoice_no": invoice, "batch": "LOT-A", "expiry": expiry or ""})

    def sale(self, key='checkout-key-1234', qty=2):
        return checkout(self.db, 1, {"idempotency_key": key, "payment_method": "cash",
            "items": [{"product_id": self.product, "qty": qty}]})

    def test_receive_sell_idempotency_and_balanced_journals(self):
        self.receive()
        first = self.sale()
        again = self.sale()
        self.assertEqual(first['receipt_no'], again['receipt_no'])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT SUM(qty) FROM movements WHERE product_id=?", (self.product,)).fetchone()[0], 3)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM journals").fetchone()[0], 2)
        for row in self.db.execute("""SELECT SUM(debit_cents) AS debits,SUM(credit_cents) AS credits
            FROM journal_lines GROUP BY journal_id"""):
            self.assertEqual(row['debits'], row['credits'])

    def test_oversell_and_duplicate_invoice_rollback(self):
        self.receive(qty=1)
        with self.assertRaises(AppError):
            self.receive(qty=1)
        self.sale(qty=1)
        with self.assertRaises(AppError):
            self.sale(key='another-checkout-key-123', qty=1)
        self.assertEqual(self.db.execute("SELECT SUM(qty) FROM movements").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 1)

    def test_expired_batch_is_not_sellable(self):
        self.db.execute("UPDATE products SET expiry_tracked=1 WHERE id=?", (self.product,))
        yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
        self.receive(qty=2, expiry=yesterday)
        with self.assertRaises(AppError):
            self.sale(qty=1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 0)
        self.assertEqual(stock_rows(self.db, 'Test item')[0]['sellable_qty'], 0)

    def test_two_cashiers_cannot_sell_last_unit(self):
        self.receive(qty=1)
        barrier = threading.Barrier(2)
        results = []
        def worker(key):
            db = connect(self.db_path)
            try:
                barrier.wait()
                checkout(db, 1, {"idempotency_key": key, "payment_method": "cash",
                    "items": [{"product_id": self.product, "qty": 1}]})
                results.append('ok')
            except AppError:
                results.append('blocked')
            finally:
                db.close()
        threads = [threading.Thread(target=worker, args=(f'concurrent-key-{i}-1234',)) for i in range(2)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertCountEqual(results, ['ok', 'blocked'])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 1)

    def test_opening_stock_waits_for_approval(self):
        staged = self.db.execute("""INSERT INTO staged_stock(source,source_row,product_id,shop_qty,
            warehouse_qty,unit_cost_cents,source_price_cents,raw_json)
            VALUES('stock.csv',2,?,3,0,20000,50000,'[]')""", (self.product,)).lastrowid
        self.assertEqual(stock_rows(self.db, 'Test item')[0]['sellable_qty'], 0)
        with self.assertRaises(AppError):
            approve_staged_stock(self.db, 1, staged, 'short')
        approve_staged_stock(self.db, 1, staged, 'Count checked against source')
        approve_staged_stock(self.db, 1, staged, 'Count checked against source')
        self.assertEqual(stock_rows(self.db, 'Test item')[0]['sellable_qty'], 3)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM movements").fetchone()[0], 1)
        journal = self.db.execute("""SELECT SUM(debit_cents),SUM(credit_cents)
            FROM journal_lines""").fetchone()
        self.assertEqual(tuple(journal), (60000, 60000))

    def test_conflicting_price_needs_explicit_choice(self):
        staged = self.db.execute("""INSERT INTO staged_stock(source,source_row,product_id,shop_qty,
            warehouse_qty,unit_cost_cents,source_price_cents,raw_json)
            VALUES('stock.csv',2,?,1,0,20000,45000,'[]')""", (self.product,)).lastrowid
        self.db.execute("""INSERT INTO import_issues(source,source_row,code,detail)
            VALUES('stock.csv',2,'price_conflict','test')""")
        with self.assertRaises(AppError):
            approve_staged_stock(self.db, 1, staged, 'Reviewed against source')
        self.assertEqual(stock_rows(self.db, 'Test item')[0]['sellable_qty'], 0)
        approve_staged_stock(self.db, 1, staged, 'Reviewed against source', 'source')
        self.assertEqual(self.db.execute("SELECT price_cents FROM products WHERE id=?", (self.product,)).fetchone()[0], 45000)
        self.assertEqual(self.db.execute("SELECT price_decision FROM staged_stock WHERE id=?", (staged,)).fetchone()[0], 'source')
        self.assertEqual(self.db.execute("SELECT resolved FROM import_issues").fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main()
