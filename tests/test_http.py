import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app import Handler, add_user, connect, initialize


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        path = Path(self.temp.name) / 'http.db'
        initialize(path=path, password='owner-password-strong-123')
        db = connect(path)
        add_user(db, 'cashier', 'Test Cashier', 'cashier', 'cashier-password-123')
        department = db.execute("SELECT id FROM departments WHERE name='Unclassified'").fetchone()[0]
        db.execute("""INSERT INTO products(sku,name,department_id,price_cents,cost_cents,created_at)
            VALUES('PRIVATE-COST','Test stock',?,50000,20000,'test')""", (department,))
        db.close()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.db_path = path
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def request(self, route, method='GET', data=None, cookie=None, csrf=None):
        headers = {}
        if data is not None:
            headers['Content-Type'] = 'application/json'
        if cookie:
            headers['Cookie'] = cookie
        if csrf:
            headers['X-CSRF-Token'] = csrf
        req = Request(self.base + route, method=method,
                      data=json.dumps(data).encode() if data is not None else None,
                      headers=headers)
        return urlopen(req)

    def test_login_role_and_csrf(self):
        with self.request('/api/login', 'POST', {'username':'cashier','password':'cashier-password-123'}) as response:
            identity = json.load(response)
            cookie = response.headers['Set-Cookie'].split(';', 1)[0]
        with self.request('/api/products', cookie=cookie) as response:
            products = json.load(response)
            self.assertEqual(len(products), 1)
            self.assertNotIn('cost_cents', products[0])
        with self.assertRaises(HTTPError) as error:
            self.request('/api/suppliers', cookie=cookie)
        self.assertEqual(error.exception.code, 403)
        with self.assertRaises(HTTPError) as error:
            self.request('/api/checkout', 'POST', {'items':[]}, cookie=cookie)
        self.assertEqual(error.exception.code, 403)
        with self.assertRaises(HTTPError) as error:
            self.request('/api/receive', 'POST', {}, cookie=cookie, csrf=identity['csrf'])
        self.assertEqual(error.exception.code, 403)

    def test_login_attempts_are_limited(self):
        for _ in range(8):
            with self.assertRaises(HTTPError) as error:
                self.request('/api/login', 'POST', {'username':'admin','password':'wrong'})
            self.assertEqual(error.exception.code, 401)
        with self.assertRaises(HTTPError) as error:
            self.request('/api/login', 'POST', {'username':'admin','password':'owner-password-strong-123'})
        self.assertEqual(error.exception.code, 429)


if __name__ == '__main__':
    unittest.main()
