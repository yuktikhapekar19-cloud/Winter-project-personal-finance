import json
import os
import tempfile
import unittest
from datetime import date
from unittest.mock import patch

from app import (
    ExternalAPIError,
    _AI_CACHE,
    _FX_BULK_RATES_CACHE,
    _FX_CURRENCIES_CACHE,
    _FX_RATE_CACHE,
    _FX_TREND_CACHE,
    _MACRO_CACHE,
    create_app,
)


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
        self.assertIn(b"Currency Exchange", dash_html)

        # Reset caches for isolated test
        _FX_CURRENCIES_CACHE["data"] = None
        _FX_CURRENCIES_CACHE["expires"] = 0.0
        _FX_RATE_CACHE.clear()
        _FX_BULK_RATES_CACHE.clear()

        def fake_frankfurter(path, params=None):
            if path == "/currencies":
                return {"INR": "Indian Rupee", "USD": "United States Dollar", "EUR": "Euro"}
            if path == "/latest":
                symbols = (params or {}).get("symbols", "")
                if "," in symbols:
                    return {
                        "amount": 1.0,
                        "base": params["base"],
                        "date": "2026-12-08",
                        "rates": {"USD": 0.012, "EUR": 0.011, "GBP": 0.0095},
                    }
                return {"amount": 1.0, "base": params["base"], "date": "2026-12-08", "rates": {symbols: 0.012}}
            raise AssertionError(f"Unexpected path {path}")

        with patch("app._fetch_frankfurter_json", side_effect=fake_frankfurter):
            curr_resp = self.client.get("/api/currency/currencies")
            self.assertEqual(curr_resp.status_code, 200)
            self.assertEqual(json.loads(curr_resp.data)["currencies"]["INR"], "Indian Rupee")

            rates_resp = self.client.get("/api/currency/rates?base=INR")
            self.assertEqual(rates_resp.status_code, 200)
            rates_data = json.loads(rates_resp.data)
            self.assertEqual(rates_data["base"], "INR")
            self.assertEqual(rates_data["rates"]["USD"], 0.012)
            self.assertIn("last_updated", rates_data)

            conv_resp = self.client.get("/api/currency/convert?amount=1000&from=INR&to=USD")
            self.assertEqual(conv_resp.status_code, 200)
            conv_data = json.loads(conv_resp.data)
            self.assertEqual(conv_data["converted_amount"], 12.0)
            self.assertEqual(conv_data["rate"], 0.012)
            self.assertIn("last_updated", conv_data)

            same_resp = self.client.get("/api/currency/convert?amount=500&from=INR&to=INR")
            self.assertEqual(same_resp.status_code, 200)
            self.assertEqual(json.loads(same_resp.data)["converted_amount"], 500.0)

            self.assertEqual(self.client.get("/api/currency/convert?amount=-5&from=INR&to=USD").status_code, 400)
            self.assertEqual(self.client.get("/api/currency/convert?amount=100&from=INVALID&to=USD").status_code, 400)

        # Timeout error handling -> 504
        _FX_RATE_CACHE.clear()
        with patch("app._fetch_frankfurter_json", side_effect=ExternalAPIError("Timed out", 504)):
            err_resp = self.client.get("/api/currency/convert?amount=100&from=INR&to=USD")
            self.assertEqual(err_resp.status_code, 504)
            self.assertIn("error", json.loads(err_resp.data))

    def test_financial_insights_api(self):
        self.register_and_login("Insight User", "ins@example.com", "pass1234")
        today_str = date.today().isoformat()
        self.client.post(
            "/income/add",
            data={"title": "Salary", "amount": "10000", "category": "Salary", "date": today_str, "payment_method": "Bank Transfer"},
        )
        self.client.post(
            "/expenses/add",
            data={"title": "Rent", "amount": "4000", "category": "Rent", "date": today_str, "payment_method": "UPI"},
        )

        _MACRO_CACHE["data"] = None
        _MACRO_CACHE["expires"] = 0.0
        _FX_TREND_CACHE.clear()

        def fake_wb(country, indicator):
            if indicator == "FP.CPI.TOTL.ZG":
                return {"indicator_id": indicator, "indicator_name": "Inflation", "country": "India", "year": "2025", "value": 4.9}
            return {"indicator_id": indicator, "indicator_name": "GDP growth", "country": "India", "year": "2025", "value": 6.5}

        def fake_trend(path, params=None):
            return {
                "rates": {
                    "2026-11-08": {"USD": 0.0115, "EUR": 0.0108, "GBP": 0.0091},
                    "2026-12-08": {"USD": 0.0120, "EUR": 0.0110, "GBP": 0.0095},
                }
            }

        with patch("app._fetch_worldbank_indicator", side_effect=fake_wb), patch(
            "app._fetch_frankfurter_json", side_effect=fake_trend
        ):
            resp = self.client.get("/api/financial-insights")
            self.assertEqual(resp.status_code, 200)
            payload = json.loads(resp.data)
            self.assertEqual(payload["user_savings_rate"], 60.0)
            self.assertEqual(payload["real_savings_margin"], 55.1)
            self.assertEqual(payload["macro"]["inflation"]["value"], 4.9)
            self.assertEqual(len(payload["fx_trend"]["trends"]), 3)

    def test_gemini_ai_assistant_api(self):
        unauth = self.client.post("/api/ai/ask", json={"question": "Analyze my spending"})
        self.assertEqual(unauth.status_code, 302)

        self.register_and_login("AI User", "ai@example.com", "pass1234")
        self.client.post(
            "/expenses/add",
            data={"title": "Dinner", "amount": "1200", "category": "Food", "date": date.today().isoformat(), "payment_method": "UPI"},
        )
        dash_html = self.client.get("/dashboard").data
        self.assertIn(b"geminiSideDrawer", dash_html)
        self.assertIn(b"FinPulse AI Assistant", dash_html)

        # Dynamic project-related search suggestions
        sugg_all = json.loads(self.client.get("/api/ai/suggestions").data)
        self.assertGreaterEqual(len(sugg_all["suggestions"]), 1)
        self.assertIn("Food", sugg_all["suggestions"][0]["title"])

        sugg_budget = json.loads(self.client.get("/api/ai/suggestions?q=budget").data)
        self.assertTrue(any("budget" in s["prompt"].lower() for s in sugg_budget["suggestions"]))

        sugg_tx = json.loads(self.client.get("/api/ai/suggestions?q=Dinner").data)
        self.assertTrue(any("Dinner" in s["title"] for s in sugg_tx["suggestions"]))

        _AI_CACHE.clear()
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False):
            local_resp = self.client.post("/api/ai/ask", json={"question": "Search my transactions for Dinner"})
            self.assertEqual(local_resp.status_code, 200)
            local_data = json.loads(local_resp.data)
            self.assertEqual(local_data["source"], "FinPulse Smart Search (Real DB)")
            self.assertIn("Dinner", local_data["answer"])
            self.assertIn("1,200.00", local_data["answer"])

        short_q = self.client.post("/api/ai/ask", json={"question": "hi"})
        self.assertEqual(short_q.status_code, 400)

        def fake_gemini(prompt_text, api_key, model="gemini-2.5-flash"):
            self.assertEqual(api_key, "test-secret-key")
            self.assertIn("Total Income", prompt_text)
            return {
                "candidates": [
                    {"content": {"parts": [{"text": "You are saving well. Keep tracking Food and Bills."}]}}
                ]
            }

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-secret-key"}, clear=False), patch(
            "app._post_gemini_json", side_effect=fake_gemini
        ):
            ok_resp = self.client.post("/api/ai/ask", json={"question": "How is my spending?"})
            self.assertEqual(ok_resp.status_code, 200)
            ok_data = json.loads(ok_resp.data)
            self.assertEqual(ok_data["source"], "Google Gemini API")
            self.assertIn("saving well", ok_data["answer"])


if __name__ == "__main__":
    unittest.main()
