import json
import os
import tempfile
import unittest
from datetime import date
from unittest.mock import patch

from app import _FX_CURRENCIES_CACHE, _FX_RATE_CACHE, create_app


class FinanceAppTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data_file = os.path.join(self.tmp_dir.name, "test_finance.json")
        self.app = create_app(
            {
                "TESTING": True,
                "WTF_CSRF_ENABLED": False,
                "DATA_FILE": self.data_file,
            }
        )
        self.store = self.app.extensions["finance_store"]
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp_dir.cleanup()

    def register_and_login(self, name="Test User", email="test@example.com", password="password123"):
        self.client.post(
            "/register",
            data={"name": name, "email": email, "password": password, "confirm_password": password},
            follow_redirects=True,
        )
        return self.client.post(
            "/login", data={"email": email, "password": password}, follow_redirects=True
        )

    def test_auth_and_isolation(self):
        resp = self.client.get("/dashboard")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login", resp.location)

        login_resp = self.register_and_login("User One", "u1@example.com", "secret123")
        self.assertEqual(login_resp.status_code, 200)
        self.assertIn(b"Financial Dashboard", login_resp.data)

        self.client.post(
            "/income/add",
            data={
                "title": "U1 Salary",
                "amount": "25000",
                "category": "Salary",
                "date": date.today().isoformat(),
                "payment_method": "Bank Transfer",
            },
        )
        u1 = self.store.get_user_by_email("u1@example.com")
        u1_txs = self.store.list_transactions(u1.id, is_sample=False)
        self.assertEqual(len(u1_txs), 1)
        tx = u1_txs[0]
        self.client.post("/logout", follow_redirects=True)

        self.register_and_login("User Two", "u2@example.com", "secret123")
        self.assertNotIn(b"U1 Salary", self.client.get("/dashboard").data)
        del_resp = self.client.post(f"/income/delete/{tx.id}", follow_redirects=True)
        self.assertIn(b"unauthorized", del_resp.data.lower())
        self.assertIsNotNone(self.store.get_transaction(tx.id, u1.id))

    def test_crud_analytics_budget_and_exports(self):
        self.register_and_login("Aarav", "aarav@example.com", "pass1234")
        user = self.store.get_user_by_email("aarav@example.com")
        today_str = date.today().isoformat()

        bad = self.client.post(
            "/expenses/add",
            data={"title": "Bad", "amount": "-10", "category": "Food", "date": today_str, "payment_method": "UPI"},
            follow_redirects=True,
        )
        self.assertIn(b"valid positive number", bad.data.lower())

        self.client.post(
            "/income/add",
            data={"title": "Salary", "amount": "25000", "category": "Salary", "date": today_str, "payment_method": "Bank Transfer"},
        )
        self.client.post(
            "/expenses/add",
            data={"title": "Groceries", "amount": "3000", "category": "Food", "date": today_str, "payment_method": "UPI"},
        )
        tx = [t for t in self.store.list_transactions(user.id, is_sample=False) if t.title == "Groceries"][0]

        self.client.post(
            f"/expenses/edit/{tx.id}",
            data={"title": "Groceries Updated", "amount": "3500", "category": "Food", "date": today_str, "payment_method": "UPI"},
        )
        updated = self.store.get_transaction(tx.id, user.id)
        self.assertEqual(updated.amount, 3500.0)
        self.assertEqual(updated.title, "Groceries Updated")

        api = json.loads(self.client.get("/api/analytics?range=this_month").data)
        self.assertEqual(api["summary"]["total_income"], 25000.0)
        self.assertEqual(api["summary"]["total_expenses"], 3500.0)
        self.assertEqual(api["summary"]["total_savings"], 21500.0)

        today = date.today()
        self.client.post("/budget/save", data={"category": "Food", "amount": "2500", "month": today.month, "year": today.year})
        budget_html = self.client.get(f"/budget?month={today.month}&year={today.year}").data
        self.assertIn(b"Overspending Warning", budget_html)

        csv_resp = self.client.get("/reports/export?report_type=date_transactions&format=csv")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn(b"Groceries Updated", csv_resp.data)

        xlsx_resp = self.client.get("/reports/export?report_type=savings&format=xlsx")
        self.assertEqual(xlsx_resp.status_code, 200)
        self.assertIn("spreadsheetml", xlsx_resp.content_type)

    def test_profile_and_sample_isolation(self):
        self.register_and_login("Priya", "priya@example.com", "pass1234")
        self.client.post(
            "/profile",
            data={"action": "update_profile", "name": "Priya Verma", "email": "priya.v@example.com"},
            follow_redirects=True,
        )
        self.assertIsNotNone(self.store.get_user_by_email("priya.v@example.com"))

        self.client.post("/sample-data/load", follow_redirects=True)
        sample_api = json.loads(self.client.get("/api/analytics?range=this_year").data)
        self.assertGreater(sample_api["transaction_count"], 5)

        self.client.post("/scope/switch", data={"scope": "real"}, follow_redirects=True)
        real_api = json.loads(self.client.get("/api/analytics?range=this_year").data)
        self.assertEqual(real_api["transaction_count"], 0)

    def test_currency_converter_api_and_validation(self):
        # Protected route check
        unauth = self.client.get("/api/currency/convert?amount=100&from=INR&to=USD")
        self.assertEqual(unauth.status_code, 302)

        self.register_and_login("Fx User", "fx@example.com", "pass1234")
        dash_html = self.client.get("/dashboard").data
        self.assertIn(b"Currency Converter", dash_html)

        # Reset caches for isolated test
        _FX_CURRENCIES_CACHE["data"] = None
        _FX_CURRENCIES_CACHE["expires"] = 0.0
        _FX_RATE_CACHE.clear()

        def fake_frankfurter(path, params=None):
            if path == "/currencies":
                return {"INR": "Indian Rupee", "USD": "United States Dollar", "EUR": "Euro"}
            if path == "/latest":
                return {"amount": 1.0, "base": params["base"], "date": "2026-12-08", "rates": {params["symbols"]: 0.012}}
            raise AssertionError(f"Unexpected path {path}")

        with patch("app._fetch_frankfurter_json", side_effect=fake_frankfurter):
            curr_resp = self.client.get("/api/currency/currencies")
            self.assertEqual(curr_resp.status_code, 200)
            curr_data = json.loads(curr_resp.data)
            self.assertEqual(curr_data["currencies"]["INR"], "Indian Rupee")

            conv_resp = self.client.get("/api/currency/convert?amount=1000&from=INR&to=USD")
            self.assertEqual(conv_resp.status_code, 200)
            conv_data = json.loads(conv_resp.data)
            self.assertEqual(conv_data["converted_amount"], 12.0)
            self.assertEqual(conv_data["rate"], 0.012)
            self.assertEqual(conv_data["date"], "2026-12-08")

            # Same currency 1:1
            same_resp = self.client.get("/api/currency/convert?amount=500&from=INR&to=INR")
            self.assertEqual(same_resp.status_code, 200)
            self.assertEqual(json.loads(same_resp.data)["converted_amount"], 500.0)

            # Invalid amount and invalid currency code
            bad_amt = self.client.get("/api/currency/convert?amount=-5&from=INR&to=USD")
            self.assertEqual(bad_amt.status_code, 400)
            bad_code = self.client.get("/api/currency/convert?amount=100&from=INVALID&to=USD")
            self.assertEqual(bad_code.status_code, 400)


if __name__ == "__main__":
    unittest.main()
