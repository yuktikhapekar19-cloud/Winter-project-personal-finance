from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from io import BytesIO
import json
import math
import os
import re
import threading
import time
from typing import Optional
import urllib.error
import urllib.request
from urllib.parse import urlencode, urlsplit

from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from flask_login import (
    LoginManager,
    UserMixin,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from flask_wtf.csrf import CSRFError, CSRFProtect
import numpy as np
import pandas as pd
from werkzeug.security import check_password_hash, generate_password_hash

# ------------------------------------------------------------------
# Constants
# ------------------------------------------------------------------
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
INSTANCE_DIR = os.path.join(BASE_DIR, "instance")
DEFAULT_DATA_FILE = os.path.join(INSTANCE_DIR, "finance_data.json")
EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _load_env_file(env_path: str) -> None:
    """Load key=value pairs from .env into os.environ without overwriting existing vars."""
    if not os.path.isfile(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as fh:
            for raw_line in fh:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key:
                    os.environ.setdefault(key, value)
    except OSError:
        pass


_load_env_file(os.path.join(BASE_DIR, ".env"))

INCOME_CATEGORIES = ["Salary", "Pocket Money", "Business", "Freelancing", "Other Income"]
EXPENSE_CATEGORIES = [
    "Food",
    "Shopping",
    "Travel",
    "Education",
    "Bills",
    "Entertainment",
    "Healthcare",
    "Rent",
    "Other",
]
PAYMENT_METHODS = ["Cash", "UPI", "Debit Card", "Credit Card", "Net Banking"]
INCOME_PAYMENT_METHODS = ["Bank Transfer", "UPI", "Cash", "Net Banking", "Cheque"]
OVERALL_BUDGET_CATEGORY = "Overall"

DEFAULT_BASE_CURRENCY = (os.environ.get("BASE_CURRENCY") or "INR").strip().upper()
MAJOR_TARGET_CURRENCIES = ("USD", "EUR", "GBP", "JPY", "AUD", "CAD", "SGD", "CHF")
FRANKFURTER_BASES = tuple(
    b.rstrip("/")
    for b in (
        os.environ.get("FRANKFURTER_API_BASE") or "https://api.frankfurter.dev/v1",
        os.environ.get("FRANKFURTER_FALLBACK_BASE") or "https://api.frankfurter.app",
    )
    if b
)
WORLDBANK_API_BASE = (os.environ.get("WORLDBANK_API_BASE") or "https://api.worldbank.org/v2").rstrip("/")
GEMINI_API_BASE = (os.environ.get("GEMINI_API_BASE") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
GEMINI_MODEL = (os.environ.get("GEMINI_MODEL") or "gemini-2.5-flash").strip()
API_TIMEOUT_SECONDS = max(2, int(os.environ.get("API_TIMEOUT_SECONDS") or 6))
API_CACHE_TTL_SECONDS = max(60, int(os.environ.get("API_CACHE_TTL_SECONDS") or 600))
CURRENCY_CODE_REGEX = re.compile(r"^[A-Z]{3}$")

_FX_CACHE_LOCK = threading.RLock()
_FX_CURRENCIES_CACHE: dict = {"expires": 0.0, "data": None}
_FX_RATE_CACHE: dict[tuple[str, str], dict] = {}
_FX_BULK_RATES_CACHE: dict[tuple[str, str], dict] = {}
_MACRO_CACHE: dict = {"expires": 0.0, "data": None}
_FX_TREND_CACHE: dict[str, dict] = {}
_AI_CACHE: dict[tuple, dict] = {}


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ------------------------------------------------------------------
# Domain Entities & Pagination
# ------------------------------------------------------------------
class User(UserMixin):
    def __init__(self, data: dict):
        self.id = int(data["id"])
        self.name = str(data["name"])
        self.email = str(data["email"])
        self.password = str(data["password"])
        created_raw = data.get("created_at")
        self.created_at = (
            datetime.fromisoformat(created_raw) if isinstance(created_raw, str) else utcnow()
        )

    def check_password(self, raw_password: str) -> bool:
        return check_password_hash(self.password, raw_password)


@dataclass
class Transaction:
    id: int
    user_id: int
    title: str
    amount: float
    type: str
    category: str
    date: date
    payment_method: str
    description: str
    is_sample: bool
    created_at: str

    @classmethod
    def from_dict(cls, data: dict) -> "Transaction":
        return cls(
            id=int(data["id"]),
            user_id=int(data["user_id"]),
            title=str(data["title"]),
            amount=float(data["amount"]),
            type=str(data["type"]),
            category=str(data["category"]),
            date=datetime.strptime(data["date"], "%Y-%m-%d").date(),
            payment_method=str(data.get("payment_method") or "UPI"),
            description=str(data.get("description") or ""),
            is_sample=bool(data.get("is_sample", False)),
            created_at=str(data.get("created_at") or ""),
        )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "title": self.title,
            "amount": self.amount,
            "type": self.type,
            "category": self.category,
            "date": self.date.isoformat(),
            "payment_method": self.payment_method,
            "description": self.description,
            "is_sample": self.is_sample,
        }


@dataclass
class Budget:
    id: int
    user_id: int
    category: str
    amount: float
    month: int
    year: int

    @classmethod
    def from_dict(cls, data: dict) -> "Budget":
        return cls(
            id=int(data["id"]),
            user_id=int(data["user_id"]),
            category=str(data["category"]),
            amount=float(data["amount"]),
            month=int(data["month"]),
            year=int(data["year"]),
        )


class Pagination:
    def __init__(self, items: list, page: int, per_page: int, total: int):
        self.items = items
        self.page = page
        self.per_page = per_page
        self.total = total
        self.pages = max(1, math.ceil(total / per_page)) if total else 0
        self.has_prev = page > 1
        self.has_next = page < self.pages
        self.prev_num = page - 1 if self.has_prev else None
        self.next_num = page + 1 if self.has_next else None


# ------------------------------------------------------------------
# Thread-Safe JSON Persistent Data Store (Zero SQL)
# ------------------------------------------------------------------
class JsonFinanceStore:
    """Thread-safe, atomic JSON file storage replacing any SQL database."""

    def __init__(self, file_path: str):
        self.file_path = file_path
        self._lock = threading.RLock()
        self.ensure_initialized()

    @staticmethod
    def _empty_state() -> dict:
        return {
            "next_ids": {"users": 1, "transactions": 1, "budgets": 1},
            "users": [],
            "transactions": [],
            "budgets": [],
        }

    def ensure_initialized(self) -> None:
        with self._lock:
            parent = os.path.dirname(self.file_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            if not os.path.exists(self.file_path):
                self._write(self._empty_state())

    def _read(self) -> dict:
        self.ensure_initialized()
        with open(self.file_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        for key in ("users", "transactions", "budgets"):
            data.setdefault(key, [])
        data.setdefault("next_ids", {"users": 1, "transactions": 1, "budgets": 1})
        return data

    def _write(self, data: dict) -> None:
        parent = os.path.dirname(self.file_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp_path = f"{self.file_path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp_path, self.file_path)

    # Users
    def get_user_by_id(self, user_id: int) -> Optional[User]:
        with self._lock:
            data = self._read()
            row = next((u for u in data["users"] if int(u["id"]) == int(user_id)), None)
            return User(row) if row else None

    def get_user_by_email(self, email: str) -> Optional[User]:
        target = email.strip().lower()
        with self._lock:
            data = self._read()
            row = next((u for u in data["users"] if u["email"].lower() == target), None)
            return User(row) if row else None

    def create_user(self, name: str, email: str, raw_password: str) -> Optional[User]:
        clean_email = email.strip().lower()
        with self._lock:
            data = self._read()
            if any(u["email"].lower() == clean_email for u in data["users"]):
                return None
            uid = int(data["next_ids"]["users"])
            data["next_ids"]["users"] = uid + 1
            row = {
                "id": uid,
                "name": name.strip(),
                "email": clean_email,
                "password": generate_password_hash(raw_password),
                "created_at": utcnow().isoformat(),
            }
            data["users"].append(row)
            self._write(data)
            return User(row)

    def update_user_profile(self, user_id: int, name: str, email: str) -> tuple[bool, str]:
        clean_email = email.strip().lower()
        with self._lock:
            data = self._read()
            if any(u["email"].lower() == clean_email and int(u["id"]) != int(user_id) for u in data["users"]):
                return False, "That email is already registered to another account."
            for u in data["users"]:
                if int(u["id"]) == int(user_id):
                    u["name"] = name.strip()
                    u["email"] = clean_email
                    self._write(data)
                    return True, "Profile updated successfully!"
            return False, "User not found."

    def update_user_password(self, user_id: int, new_password: str) -> None:
        with self._lock:
            data = self._read()
            for u in data["users"]:
                if int(u["id"]) == int(user_id):
                    u["password"] = generate_password_hash(new_password)
                    self._write(data)
                    return

    # Transactions
    def list_transactions(self, user_id: int, is_sample: Optional[bool] = None) -> list[Transaction]:
        with self._lock:
            data = self._read()
            rows = [r for r in data["transactions"] if int(r["user_id"]) == int(user_id)]
            if is_sample is not None:
                rows = [r for r in rows if bool(r.get("is_sample", False)) == is_sample]
            return [Transaction.from_dict(r) for r in rows]

    def get_transaction(self, tx_id: int, user_id: int) -> Optional[Transaction]:
        with self._lock:
            data = self._read()
            row = next(
                (r for r in data["transactions"] if int(r["id"]) == int(tx_id) and int(r["user_id"]) == int(user_id)),
                None,
            )
            return Transaction.from_dict(row) if row else None

    def add_transaction(
        self,
        user_id: int,
        title: str,
        amount: float,
        tx_type: str,
        category: str,
        tx_date: date,
        payment_method: str,
        description: str = "",
        is_sample: bool = False,
    ) -> Transaction:
        with self._lock:
            data = self._read()
            tid = int(data["next_ids"]["transactions"])
            data["next_ids"]["transactions"] = tid + 1
            row = {
                "id": tid,
                "user_id": int(user_id),
                "title": title,
                "amount": round(float(amount), 2),
                "type": tx_type,
                "category": category,
                "date": tx_date.isoformat(),
                "payment_method": payment_method,
                "description": description,
                "is_sample": bool(is_sample),
                "created_at": utcnow().isoformat(),
            }
            data["transactions"].append(row)
            self._write(data)
            return Transaction.from_dict(row)

    def add_transactions_bulk(self, items: list[dict]) -> int:
        with self._lock:
            data = self._read()
            tid = int(data["next_ids"]["transactions"])
            for item in items:
                item["id"] = tid
                item["created_at"] = utcnow().isoformat()
                data["transactions"].append(item)
                tid += 1
            data["next_ids"]["transactions"] = tid
            self._write(data)
            return len(items)

    def update_transaction(
        self,
        tx_id: int,
        user_id: int,
        title: str,
        amount: float,
        category: str,
        tx_date: date,
        payment_method: str,
        description: str = "",
    ) -> bool:
        with self._lock:
            data = self._read()
            for r in data["transactions"]:
                if int(r["id"]) == int(tx_id) and int(r["user_id"]) == int(user_id):
                    r["title"] = title
                    r["amount"] = round(float(amount), 2)
                    r["category"] = category
                    r["date"] = tx_date.isoformat()
                    r["payment_method"] = payment_method
                    r["description"] = description
                    self._write(data)
                    return True
            return False

    def delete_transaction(self, tx_id: int, user_id: int) -> bool:
        with self._lock:
            data = self._read()
            before = len(data["transactions"])
            data["transactions"] = [
                r for r in data["transactions"]
                if not (int(r["id"]) == int(tx_id) and int(r["user_id"]) == int(user_id))
            ]
            if len(data["transactions"]) < before:
                self._write(data)
                return True
            return False

    def clear_sample_transactions(self, user_id: int) -> int:
        with self._lock:
            data = self._read()
            before = len(data["transactions"])
            data["transactions"] = [
                r for r in data["transactions"]
                if not (int(r["user_id"]) == int(user_id) and bool(r.get("is_sample", False)))
            ]
            deleted = before - len(data["transactions"])
            if deleted > 0:
                self._write(data)
            return deleted

    # Budgets
    def list_budgets(self, user_id: int, month: Optional[int] = None, year: Optional[int] = None) -> list[Budget]:
        with self._lock:
            data = self._read()
            rows = [r for r in data["budgets"] if int(r["user_id"]) == int(user_id)]
            if month is not None:
                rows = [r for r in rows if int(r["month"]) == int(month)]
            if year is not None:
                rows = [r for r in rows if int(r["year"]) == int(year)]
            return [Budget.from_dict(r) for r in rows]

    def save_budget(self, user_id: int, category: str, amount: float, month: int, year: int) -> tuple[Budget, bool]:
        with self._lock:
            data = self._read()
            for r in data["budgets"]:
                if (
                    int(r["user_id"]) == int(user_id)
                    and r["category"] == category
                    and int(r["month"]) == int(month)
                    and int(r["year"]) == int(year)
                ):
                    r["amount"] = round(float(amount), 2)
                    self._write(data)
                    return Budget.from_dict(r), False

            bid = int(data["next_ids"]["budgets"])
            data["next_ids"]["budgets"] = bid + 1
            row = {
                "id": bid,
                "user_id": int(user_id),
                "category": category,
                "amount": round(float(amount), 2),
                "month": int(month),
                "year": int(year),
                "created_at": utcnow().isoformat(),
            }
            data["budgets"].append(row)
            self._write(data)
            return Budget.from_dict(row), True

    def delete_budget(self, budget_id: int, user_id: int) -> Optional[Budget]:
        with self._lock:
            data = self._read()
            target = next(
                (r for r in data["budgets"] if int(r["id"]) == int(budget_id) and int(r["user_id"]) == int(user_id)),
                None,
            )
            if not target:
                return None
            removed = Budget.from_dict(target)
            data["budgets"] = [
                r for r in data["budgets"]
                if not (int(r["id"]) == int(budget_id) and int(r["user_id"]) == int(user_id))
            ]
            self._write(data)
            return removed


# ------------------------------------------------------------------
# Helpers: Parsing, Pandas Analytics, Budgets & Exports
# ------------------------------------------------------------------
def parse_date_safe(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def parse_positive_amount(raw_value: str) -> Optional[float]:
    try:
        val = Decimal(str(raw_value).strip())
        if val <= 0 or val > Decimal("999999999.99"):
            return None
        return float(val.quantize(Decimal("0.01")))
    except (InvalidOperation, ValueError, TypeError):
        return None


def resolve_date_range(
    range_key: str,
    start_str: Optional[str] = None,
    end_str: Optional[str] = None,
    today: Optional[date] = None,
) -> tuple[Optional[date], Optional[date], str]:
    ref = today or date.today()
    key = (range_key or "this_year").strip().lower()

    if key == "this_month":
        return ref.replace(day=1), ref.replace(day=monthrange(ref.year, ref.month)[1]), key
    if key == "last_month":
        last_prev = ref.replace(day=1) - timedelta(days=1)
        return last_prev.replace(day=1), last_prev, key
    if key == "last_3_months":
        m, y = ref.month - 2, ref.year
        while m <= 0:
            m += 12
            y -= 1
        return date(y, m, 1), ref.replace(day=monthrange(ref.year, ref.month)[1]), key
    if key == "custom":
        start, end = parse_date_safe(start_str), parse_date_safe(end_str)
        if start and end and start > end:
            start, end = end, start
        return start, end, key
    if key == "all_time":
        return None, None, "all_time"
    return date(ref.year, 1, 1), date(ref.year, 12, 31), "this_year"


def fetch_transactions_df(
    store: JsonFinanceStore,
    user_id: int,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    is_sample: bool = False,
) -> pd.DataFrame:
    rows = store.list_transactions(user_id, is_sample=is_sample)
    if start_date:
        rows = [r for r in rows if r.date >= start_date]
    if end_date:
        rows = [r for r in rows if r.date <= end_date]
    rows.sort(key=lambda r: (r.date, r.id))

    if not rows:
        return pd.DataFrame(
            columns=["id", "title", "amount", "type", "category", "date", "payment_method", "description", "is_sample"]
        )
    df = pd.DataFrame([r.to_dict() for r in rows])
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0).astype(float)
    df["date"] = pd.to_datetime(df["date"])
    return df


def get_dashboard_summary(store: JsonFinanceStore, user_id: int, is_sample: bool = False) -> dict:
    df = fetch_transactions_df(store, user_id, is_sample=is_sample)
    today = date.today()
    month_start = pd.Timestamp(today.replace(day=1))
    month_end = pd.Timestamp(today.replace(day=monthrange(today.year, today.month)[1]))

    if df.empty:
        return {
            "total_income": 0.0,
            "total_expenses": 0.0,
            "total_savings": 0.0,
            "current_balance": 0.0,
            "month_income": 0.0,
            "month_expenses": 0.0,
            "month_savings": 0.0,
            "month_tx_count": 0,
            "total_tx_count": 0,
            "category_summary": [],
        }

    total_income = float(np.round(df.loc[df["type"] == "income", "amount"].sum(), 2))
    total_expenses = float(np.round(df.loc[df["type"] == "expense", "amount"].sum(), 2))
    total_savings = float(np.round(total_income - total_expenses, 2))

    month_df = df[(df["date"] >= month_start) & (df["date"] <= month_end)]
    month_income = float(np.round(month_df.loc[month_df["type"] == "income", "amount"].sum(), 2))
    month_expenses = float(np.round(month_df.loc[month_df["type"] == "expense", "amount"].sum(), 2))

    exp_source = month_df[month_df["type"] == "expense"]
    if exp_source.empty:
        exp_source = df[df["type"] == "expense"]

    cat_summary = []
    if not exp_source.empty:
        grouped = exp_source.groupby("category")["amount"].sum().sort_values(ascending=False)
        denom = float(grouped.sum()) or 1.0
        for cat, amt in grouped.items():
            val = float(np.round(amt, 2))
            cat_summary.append({"category": cat, "amount": val, "percentage": float(np.round((val / denom) * 100, 1))})

    return {
        "total_income": total_income,
        "total_expenses": total_expenses,
        "total_savings": total_savings,
        "current_balance": total_savings,
        "month_income": month_income,
        "month_expenses": month_expenses,
        "month_savings": float(np.round(month_income - month_expenses, 2)),
        "month_tx_count": int(len(month_df)),
        "total_tx_count": int(len(df)),
        "category_summary": cat_summary,
    }


def compute_analytics(
    store: JsonFinanceStore,
    user_id: int,
    range_key: str = "this_year",
    start_str: Optional[str] = None,
    end_str: Optional[str] = None,
    is_sample: bool = False,
) -> dict:
    start_date, end_date, normalized_key = resolve_date_range(range_key, start_str, end_str)
    df = fetch_transactions_df(store, user_id, start_date=start_date, end_date=end_date, is_sample=is_sample)

    if df.empty:
        return {
            "range": normalized_key,
            "start_date": start_date.isoformat() if start_date else "",
            "end_date": end_date.isoformat() if end_date else "",
            "transaction_count": 0,
            "summary": {
                "total_income": 0.0,
                "total_expenses": 0.0,
                "total_savings": 0.0,
                "current_balance": 0.0,
                "savings_percentage": 0.0,
                "average_monthly_expense": 0.0,
                "monthly_savings": 0.0,
            },
            "highest_spending_category": None,
            "highest_expense_transaction": None,
            "income_vs_expense": {"income": 0.0, "expense": 0.0, "difference": 0.0, "expense_ratio": 0.0, "status": "No Data"},
            "category_distribution": {"labels": [], "amounts": [], "percentages": [], "items": []},
            "monthly_comparison": {"labels": [], "income": [], "expenses": [], "savings": []},
            "payment_methods": {"labels": [], "amounts": []},
        }

    income_df = df[df["type"] == "income"]
    expense_df = df[df["type"] == "expense"]

    total_income = float(np.round(income_df["amount"].sum(), 2))
    total_expenses = float(np.round(expense_df["amount"].sum(), 2))
    total_savings = float(np.round(total_income - total_expenses, 2))
    savings_pct = float(np.round((total_savings / total_income) * 100, 2)) if total_income > 0 else 0.0

    cat_labels, cat_amounts, cat_percentages, cat_items = [], [], [], []
    highest_cat = None
    if not expense_df.empty:
        cat_group = expense_df.groupby("category")["amount"].agg(["sum", "count"]).sort_values(by="sum", ascending=False)
        exp_sum = float(cat_group["sum"].sum()) or 1.0
        for category, row in cat_group.iterrows():
            amt = float(np.round(row["sum"], 2))
            pct = float(np.round((amt / exp_sum) * 100, 2))
            cat_labels.append(str(category))
            cat_amounts.append(amt)
            cat_percentages.append(pct)
            cat_items.append({"category": str(category), "amount": amt, "percentage": pct, "count": int(row["count"])})
        highest_cat = cat_items[0]

    highest_tx = None
    if not expense_df.empty:
        top_row = expense_df.loc[expense_df["amount"].idxmax()]
        highest_tx = {
            "id": int(top_row["id"]),
            "title": str(top_row["title"]),
            "amount": float(np.round(top_row["amount"], 2)),
            "category": str(top_row["category"]),
            "date": top_row["date"].strftime("%Y-%m-%d"),
            "payment_method": str(top_row["payment_method"]),
        }

    df["month_period"] = df["date"].dt.to_period("M")
    pivot = df.pivot_table(index="month_period", columns="type", values="amount", aggfunc="sum", fill_value=0.0).sort_index()
    for col in ("income", "expense"):
        if col not in pivot.columns:
            pivot[col] = 0.0
    if len(pivot.index) > 1:
        full_idx = pd.period_range(pivot.index.min(), pivot.index.max(), freq="M")
        if len(full_idx) <= 24:
            pivot = pivot.reindex(full_idx, fill_value=0.0)
    pivot["savings"] = pivot["income"] - pivot["expense"]

    month_labels = [p.strftime("%b %Y") for p in pivot.index]
    month_income = [float(np.round(v, 2)) for v in pivot["income"].tolist()]
    month_expenses = [float(np.round(v, 2)) for v in pivot["expense"].tolist()]
    month_savings = [float(np.round(v, 2)) for v in pivot["savings"].tolist()]

    pm_labels, pm_amounts = [], []
    if not expense_df.empty:
        pm_group = expense_df.groupby("payment_method")["amount"].sum().sort_values(ascending=False)
        pm_labels = [str(k) for k in pm_group.index]
        pm_amounts = [float(np.round(v, 2)) for v in pm_group.values]

    diff = float(np.round(total_income - total_expenses, 2))
    expense_ratio = float(np.round((total_expenses / total_income) * 100, 1)) if total_income > 0 else (100.0 if total_expenses > 0 else 0.0)
    status = "Surplus" if diff > 0 else ("Deficit" if diff < 0 else "Balanced")

    return {
        "range": normalized_key,
        "start_date": start_date.isoformat() if start_date else "",
        "end_date": end_date.isoformat() if end_date else "",
        "transaction_count": int(len(df)),
        "summary": {
            "total_income": total_income,
            "total_expenses": total_expenses,
            "total_savings": total_savings,
            "current_balance": total_savings,
            "savings_percentage": savings_pct,
            "average_monthly_expense": float(np.round(np.mean(month_expenses), 2)) if month_expenses else 0.0,
            "monthly_savings": month_savings[-1] if month_savings else 0.0,
        },
        "highest_spending_category": highest_cat,
        "highest_expense_transaction": highest_tx,
        "income_vs_expense": {"income": total_income, "expense": total_expenses, "difference": diff, "expense_ratio": expense_ratio, "status": status},
        "category_distribution": {"labels": cat_labels, "amounts": cat_amounts, "percentages": cat_percentages, "items": cat_items},
        "monthly_comparison": {"labels": month_labels, "income": month_income, "expenses": month_expenses, "savings": month_savings},
        "payment_methods": {"labels": pm_labels, "amounts": pm_amounts},
    }


def compute_budget_overview(
    store: JsonFinanceStore, user_id: int, month: int, year: int, is_sample: bool = False
) -> dict:
    start, end = date(year, month, 1), date(year, month, monthrange(year, month)[1])
    budgets = store.list_budgets(user_id, month=month, year=year)
    df = fetch_transactions_df(store, user_id, start_date=start, end_date=end, is_sample=is_sample)
    expense_df = df[df["type"] == "expense"] if not df.empty else pd.DataFrame()

    spent_by_cat: dict[str, float] = {}
    total_month_spent = 0.0
    if not expense_df.empty:
        total_month_spent = float(np.round(expense_df["amount"].sum(), 2))
        spent_by_cat = {
            str(cat): float(np.round(val, 2))
            for cat, val in expense_df.groupby("category")["amount"].sum().items()
        }

    overall_obj = next((b for b in budgets if b.category == OVERALL_BUDGET_CATEGORY), None)
    cat_budgets = [b for b in budgets if b.category != OVERALL_BUDGET_CATEGORY]

    overall_limit = float(overall_obj.amount) if overall_obj else 0.0
    overall_remaining = float(np.round(overall_limit - total_month_spent, 2))
    overall_pct = float(np.round((total_month_spent / overall_limit) * 100, 1)) if overall_limit > 0 else 0.0

    warnings = []
    if overall_limit > 0 and total_month_spent > overall_limit:
        warnings.append(
            {"scope": "Monthly Overall Budget", "budget": overall_limit, "spent": total_month_spent, "over_by": float(np.round(total_month_spent - overall_limit, 2))}
        )

    category_items = []
    for b in sorted(cat_budgets, key=lambda x: x.category):
        limit = float(b.amount)
        used = spent_by_cat.get(b.category, 0.0)
        remaining = float(np.round(limit - used, 2))
        pct = float(np.round((used / limit) * 100, 1)) if limit > 0 else 0.0
        is_over = used > limit
        if is_over:
            warnings.append({"scope": b.category, "budget": limit, "spent": used, "over_by": float(np.round(used - limit, 2))})
        category_items.append(
            {
                "id": b.id,
                "category": b.category,
                "budget": limit,
                "used": used,
                "remaining": remaining,
                "percentage": pct,
                "progress_width": min(pct, 100.0),
                "is_over": is_over,
                "status": "danger" if is_over else ("warning" if pct >= 75 else "success"),
            }
        )

    return {
        "month": month,
        "year": year,
        "overall": {
            "id": overall_obj.id if overall_obj else None,
            "limit": overall_limit,
            "used": total_month_spent,
            "remaining": overall_remaining,
            "percentage": overall_pct,
            "progress_width": min(overall_pct, 100.0),
            "is_over": overall_limit > 0 and total_month_spent > overall_limit,
            "has_budget": overall_obj is not None,
        },
        "categories": category_items,
        "warnings": warnings,
        "available_categories": EXPENSE_CATEGORIES,
    }


def build_report_data(
    store: JsonFinanceStore,
    user_id: int,
    report_type: str,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    is_sample: bool = False,
) -> tuple[str, pd.DataFrame, dict]:
    df = fetch_transactions_df(store, user_id, start_date=start_date, end_date=end_date, is_sample=is_sample)
    rtype = (report_type or "date_transactions").strip().lower()

    if rtype in ("monthly_income", "monthly_expense"):
        tx_kind = "income" if rtype == "monthly_income" else "expense"
        title = "Monthly Income Report" if tx_kind == "income" else "Monthly Expense Report"
        col_label = "Total Income (INR)" if tx_kind == "income" else "Total Expenses (INR)"
        sub = df[df["type"] == tx_kind].copy() if not df.empty else df.copy()
        if sub.empty:
            return title, pd.DataFrame(columns=["Month", "Transactions", col_label]), {"total": 0.0, "count": 0}
        sub["Month"] = sub["date"].dt.strftime("%Y-%m")
        out = sub.groupby("Month", as_index=False).agg(Transactions=("id", "count"), **{col_label: ("amount", "sum")}).sort_values("Month", ascending=False)
        out[col_label] = out[col_label].round(2)
        return title, out, {"total": float(np.round(out[col_label].sum(), 2)), "count": int(out["Transactions"].sum())}

    if rtype == "category_expense":
        title = "Category-wise Expense Report"
        sub = df[df["type"] == "expense"].copy() if not df.empty else df.copy()
        if sub.empty:
            return title, pd.DataFrame(columns=["Category", "Transactions", "Total Amount (INR)", "Share (%)"]), {"total": 0.0, "count": 0}
        out = (
            sub.groupby("category", as_index=False)
            .agg(Transactions=("id", "count"), **{"Total Amount (INR)": ("amount", "sum")})
            .rename(columns={"category": "Category"})
            .sort_values("Total Amount (INR)", ascending=False)
        )
        total_exp = float(out["Total Amount (INR)"].sum()) or 1.0
        out["Total Amount (INR)"] = out["Total Amount (INR)"].round(2)
        out["Share (%)"] = ((out["Total Amount (INR)"] / total_exp) * 100).round(2)
        return title, out, {"total": float(np.round(out["Total Amount (INR)"].sum(), 2)), "count": int(out["Transactions"].sum())}

    if rtype == "savings":
        title = "Savings Report"
        if df.empty:
            return title, pd.DataFrame(columns=["Month", "Income (INR)", "Expenses (INR)", "Net Savings (INR)", "Savings Rate (%)"]), {"total_savings": 0.0, "total_income": 0.0, "total_expense": 0.0}
        temp = df.copy()
        temp["Month"] = temp["date"].dt.strftime("%Y-%m")
        piv = temp.pivot_table(index="Month", columns="type", values="amount", aggfunc="sum", fill_value=0.0).reset_index()
        for col in ("income", "expense"):
            if col not in piv.columns:
                piv[col] = 0.0
        piv["Net Savings (INR)"] = (piv["income"] - piv["expense"]).round(2)
        piv["Savings Rate (%)"] = np.where(piv["income"] > 0, ((piv["Net Savings (INR)"] / piv["income"]) * 100).round(2), 0.0)
        out = piv.rename(columns={"income": "Income (INR)", "expense": "Expenses (INR)"})[
            ["Month", "Income (INR)", "Expenses (INR)", "Net Savings (INR)", "Savings Rate (%)"]
        ].sort_values("Month", ascending=False)
        out["Income (INR)"] = out["Income (INR)"].round(2)
        out["Expenses (INR)"] = out["Expenses (INR)"].round(2)
        return title, out, {
            "total_income": float(np.round(out["Income (INR)"].sum(), 2)),
            "total_expense": float(np.round(out["Expenses (INR)"].sum(), 2)),
            "total_savings": float(np.round(out["Net Savings (INR)"].sum(), 2)),
        }

    title = "Date-wise Transaction Report"
    if df.empty:
        return title, pd.DataFrame(columns=["Transaction ID", "Date", "Title", "Type", "Category", "Payment Method", "Amount (INR)", "Description"]), {"count": 0, "total_income": 0.0, "total_expense": 0.0}
    sub = df.sort_values(by=["date", "id"], ascending=[False, False]).copy()
    out = pd.DataFrame(
        {
            "Transaction ID": sub["id"],
            "Date": sub["date"].dt.strftime("%Y-%m-%d"),
            "Title": sub["title"],
            "Type": sub["type"].str.title(),
            "Category": sub["category"],
            "Payment Method": sub["payment_method"],
            "Amount (INR)": sub["amount"].round(2),
            "Description": sub["description"],
        }
    )
    return title, out, {
        "count": int(len(sub)),
        "total_income": float(np.round(sub.loc[sub["type"] == "income", "amount"].sum(), 2)),
        "total_expense": float(np.round(sub.loc[sub["type"] == "expense", "amount"].sum(), 2)),
    }


def export_dataframe(df: pd.DataFrame, fmt: str, title: str) -> tuple[BytesIO, str, str]:
    buf = BytesIO()
    if fmt == "xlsx":
        safe_sheet = title[:31] or "Report"
        with pd.ExcelWriter(buf, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name=safe_sheet)
            ws = writer.sheets[safe_sheet]
            for idx, col in enumerate(df.columns, start=1):
                max_len = max([len(str(col))] + [len(str(v)) for v in df[col].tolist()])
                ws.column_dimensions[ws.cell(row=1, column=idx).column_letter].width = min(max_len + 4, 42)
        buf.seek(0)
        return buf, "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    buf.write(df.to_csv(index=False).encode("utf-8-sig"))
    buf.seek(0)
    return buf, "csv", "text/csv; charset=utf-8"


def seed_sample_transactions_for_user(store: JsonFinanceStore, user_id: int) -> int:
    if len(store.list_transactions(user_id, is_sample=True)) > 0:
        return 0
    today = date.today()

    def month_day(months_ago: int, day: int) -> str:
        m, y = today.month - months_ago, today.year
        while m <= 0:
            m += 12
            y -= 1
        return date(y, m, min(day, monthrange(y, m)[1])).isoformat()

    specs = [
        ("Monthly Salary", 25000.00, "income", "Salary", month_day(0, 1), "Bank Transfer", "Sample monthly salary"),
        ("Freelance Web Project", 6500.00, "income", "Freelancing", month_day(0, 10), "UPI", "Sample freelance project"),
        ("Groceries & Dining", 3000.00, "expense", "Food", month_day(0, 3), "UPI", "Sample groceries"),
        ("Online Shopping", 2000.00, "expense", "Shopping", month_day(0, 6), "Credit Card", "Sample order"),
        ("Metro & Cab Commute", 1500.00, "expense", "Travel", month_day(0, 8), "UPI", "Sample city travel"),
        ("Electricity & Internet", 2000.00, "expense", "Bills", month_day(0, 9), "Net Banking", "Sample utility bills"),
        ("Online Course & Books", 1000.00, "expense", "Education", month_day(0, 12), "Debit Card", "Sample learning"),
        ("Monthly Salary", 25000.00, "income", "Salary", month_day(1, 1), "Bank Transfer", "Sample salary - prev month"),
        ("Food & Cafe", 3400.00, "expense", "Food", month_day(1, 5), "UPI", "Sample food"),
        ("House Rent", 6500.00, "expense", "Rent", month_day(1, 4), "Net Banking", "Sample rent"),
        ("Utility Bills", 1900.00, "expense", "Bills", month_day(1, 18), "UPI", "Sample bills"),
        ("Monthly Salary", 24000.00, "income", "Salary", month_day(2, 1), "Bank Transfer", "Sample salary - 2m ago"),
        ("Pocket Money Bonus", 2000.00, "income", "Pocket Money", month_day(2, 7), "Cash", "Sample allowance"),
        ("Food & Mess", 2800.00, "expense", "Food", month_day(2, 9), "UPI", "Sample food"),
        ("Train Ticket", 1800.00, "expense", "Travel", month_day(2, 12), "Credit Card", "Sample travel"),
        ("House Rent", 6500.00, "expense", "Rent", month_day(2, 4), "Net Banking", "Sample rent"),
    ]
    payload = [
        {
            "user_id": int(user_id),
            "title": title,
            "amount": amt,
            "type": tx_type,
            "category": cat,
            "date": tx_date,
            "payment_method": method,
            "description": desc,
            "is_sample": True,
        }
        for title, amt, tx_type, cat, tx_date, method, desc in specs
    ]
    return store.add_transactions_bulk(payload)


# ------------------------------------------------------------------
# External API Helpers (Frankfurter FX & World Bank Financial Data)
# ------------------------------------------------------------------
class ExternalAPIError(RuntimeError):
    """Raised when an upstream financial API fails or times out."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def _http_get_json(url: str, timeout: int = API_TIMEOUT_SECONDS):
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "FinPulse/1.0"},
    )
    api_key = os.environ.get("EXTERNAL_API_KEY", "").strip()
    if api_key:
        req.add_header("X-Api-Key", api_key)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status != 200:
            raise ExternalAPIError(f"Upstream service returned HTTP {resp.status}.", 502)
        return json.loads(resp.read().decode("utf-8"))


def _fetch_frankfurter_json(endpoint_path: str, params: Optional[dict] = None) -> dict:
    """Fetch JSON from Frankfurter API with fallback mirror, timeout, and error mapping."""
    query = f"?{urlencode(params)}" if params else ""
    last_error = "Unknown error"
    timed_out = False
    for base in FRANKFURTER_BASES:
        url = f"{base}{endpoint_path}{query}"
        try:
            return _http_get_json(url)
        except TimeoutError as exc:
            timed_out = True
            last_error = str(exc) or "Request timed out"
        except (urllib.error.URLError, urllib.error.HTTPError, ValueError, ExternalAPIError) as exc:
            if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError):
                timed_out = True
            last_error = str(exc)
    status = 504 if timed_out else 502
    raise ExternalAPIError(f"Currency exchange service unavailable: {last_error}", status)


def get_supported_currencies() -> dict[str, str]:
    """Return ISO currency codes mapped to full names from Frankfurter API."""
    now = time.monotonic()
    with _FX_CACHE_LOCK:
        if _FX_CURRENCIES_CACHE["data"] and _FX_CURRENCIES_CACHE["expires"] > now:
            return dict(_FX_CURRENCIES_CACHE["data"])

    payload = _fetch_frankfurter_json("/currencies")
    if not isinstance(payload, dict) or not payload:
        raise ExternalAPIError("Invalid currency list received from Frankfurter API.", 502)

    cleaned = {str(k).upper(): str(v) for k, v in sorted(payload.items())}
    with _FX_CACHE_LOCK:
        _FX_CURRENCIES_CACHE["data"] = cleaned
        _FX_CURRENCIES_CACHE["expires"] = now + 3600.0
    return dict(cleaned)


def get_latest_exchange_rates(base_currency: str = DEFAULT_BASE_CURRENCY, symbols: tuple[str, ...] = MAJOR_TARGET_CURRENCIES) -> dict:
    """Fetch latest exchange rates for major currencies against base_currency."""
    base = base_currency.strip().upper()
    if not CURRENCY_CODE_REGEX.match(base):
        raise ValueError("Invalid base currency code.")

    targets = [s for s in symbols if s != base]
    symbols_str = ",".join(targets)
    cache_key = (base, symbols_str)
    now = time.monotonic()
    with _FX_CACHE_LOCK:
        entry = _FX_BULK_RATES_CACHE.get(cache_key)
        if entry and entry["expires"] > now:
            return dict(entry["data"])

    payload = _fetch_frankfurter_json("/latest", {"base": base, "symbols": symbols_str})
    raw_rates = payload.get("rates") or {}
    if not isinstance(raw_rates, dict) or not raw_rates:
        raise ExternalAPIError("No exchange rates returned by Frankfurter API.", 502)

    result = {
        "base": base,
        "date": str(payload.get("date") or date.today().isoformat()),
        "last_updated": utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        "rates": {str(k).upper(): round(float(v), 6) for k, v in raw_rates.items()},
        "source": "Frankfurter API",
    }
    with _FX_CACHE_LOCK:
        _FX_BULK_RATES_CACHE[cache_key] = {"data": result, "expires": now + float(API_CACHE_TTL_SECONDS)}
    return dict(result)


def convert_currency_via_frankfurter(amount: float, from_currency: str, to_currency: str) -> dict:
    """Convert an amount between two currencies using Frankfurter latest rates."""
    src = from_currency.strip().upper()
    dst = to_currency.strip().upper()
    if not CURRENCY_CODE_REGEX.match(src) or not CURRENCY_CODE_REGEX.match(dst):
        raise ValueError("Invalid currency code.")

    if src == dst:
        return {
            "amount": round(float(amount), 2),
            "from": src,
            "to": dst,
            "rate": 1.0,
            "converted_amount": round(float(amount), 2),
            "date": date.today().isoformat(),
            "last_updated": utcnow().strftime("%Y-%m-%d %H:%M UTC"),
            "source": "Frankfurter API",
        }

    now = time.monotonic()
    cache_key = (src, dst)
    cached_entry = None
    with _FX_CACHE_LOCK:
        entry = _FX_RATE_CACHE.get(cache_key)
        if entry and entry["expires"] > now:
            cached_entry = entry

    if cached_entry is None:
        payload = _fetch_frankfurter_json("/latest", {"base": src, "symbols": dst})
        rates = payload.get("rates") or {}
        if dst not in rates:
            raise ValueError(f"Exchange rate for {src} to {dst} is unavailable.")
        rate = float(rates[dst])
        rate_date = str(payload.get("date") or date.today().isoformat())
        last_updated = utcnow().strftime("%Y-%m-%d %H:%M UTC")
        with _FX_CACHE_LOCK:
            _FX_RATE_CACHE[cache_key] = {
                "rate": rate,
                "date": rate_date,
                "last_updated": last_updated,
                "expires": now + float(API_CACHE_TTL_SECONDS),
            }
    else:
        rate = float(cached_entry["rate"])
        rate_date = cached_entry["date"]
        last_updated = cached_entry["last_updated"]

    return {
        "amount": round(float(amount), 2),
        "from": src,
        "to": dst,
        "rate": round(rate, 6),
        "converted_amount": round(float(amount) * rate, 2),
        "date": rate_date,
        "last_updated": last_updated,
        "source": "Frankfurter API",
    }


def _fetch_worldbank_indicator(country: str, indicator: str) -> Optional[dict]:
    """Fetch latest non-null indicator observation from World Bank Indicators API v2."""
    url = f"{WORLDBANK_API_BASE}/country/{country}/indicator/{indicator}?format=json&mrv=6"
    try:
        payload = _http_get_json(url)
    except TimeoutError as exc:
        raise ExternalAPIError(f"World Bank API timed out: {exc}", 504)
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError, ExternalAPIError) as exc:
        raise ExternalAPIError(f"World Bank API unavailable: {exc}", 502)

    if not isinstance(payload, list) or len(payload) < 2 or not isinstance(payload[1], list):
        return None
    for obs in payload[1]:
        if isinstance(obs, dict) and obs.get("value") is not None:
            return {
                "indicator_id": indicator,
                "indicator_name": str((obs.get("indicator") or {}).get("value") or indicator),
                "country": str((obs.get("country") or {}).get("value") or country),
                "year": str(obs.get("date") or ""),
                "value": round(float(obs["value"]), 2),
            }
    return None


def get_worldbank_macro_insights() -> dict:
    """Return cached India CPI inflation and GDP growth benchmarks from World Bank API."""
    now = time.monotonic()
    with _FX_CACHE_LOCK:
        if _MACRO_CACHE["data"] and _MACRO_CACHE["expires"] > now:
            return dict(_MACRO_CACHE["data"])

    inflation = _fetch_worldbank_indicator("IND", "FP.CPI.TOTL.ZG")
    gdp_growth = _fetch_worldbank_indicator("IND", "NY.GDP.MKTP.KD.ZG")
    if not inflation and not gdp_growth:
        raise ExternalAPIError("No benchmark observations returned by World Bank API.", 502)

    result = {
        "inflation": inflation,
        "gdp_growth": gdp_growth,
        "last_updated": utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        "source": "World Bank Indicators API v2",
    }
    with _FX_CACHE_LOCK:
        _MACRO_CACHE["data"] = result
        _MACRO_CACHE["expires"] = now + 3600.0
    return dict(result)


def get_fx_30d_trend(base_currency: str = DEFAULT_BASE_CURRENCY) -> dict:
    """Fetch 30-day exchange rate trend for USD, EUR, GBP via Frankfurter time-series API."""
    base = base_currency.strip().upper()
    now = time.monotonic()
    with _FX_CACHE_LOCK:
        entry = _FX_TREND_CACHE.get(base)
        if entry and entry["expires"] > now:
            return dict(entry["data"])

    end_d = date.today()
    start_d = end_d - timedelta(days=30)
    payload = _fetch_frankfurter_json(
        f"/{start_d.isoformat()}..{end_d.isoformat()}",
        {"base": base, "symbols": "USD,EUR,GBP"},
    )
    rates_map = payload.get("rates") or {}
    if not isinstance(rates_map, dict) or not rates_map:
        raise ExternalAPIError("No historical FX trend returned by Frankfurter API.", 502)

    sorted_dates = sorted(rates_map.keys())
    first_rates = rates_map[sorted_dates[0]]
    latest_rates = rates_map[sorted_dates[-1]]

    trends = []
    for code in ("USD", "EUR", "GBP"):
        if code in first_rates and code in latest_rates:
            start_val = float(first_rates[code])
            end_val = float(latest_rates[code])
            pct_change = round(((end_val - start_val) / start_val) * 100, 2) if start_val else 0.0
            trends.append(
                {
                    "currency": code,
                    "start_rate": round(start_val, 6),
                    "latest_rate": round(end_val, 6),
                    "change_pct": pct_change,
                }
            )

    result = {
        "base": base,
        "start_date": sorted_dates[0],
        "end_date": sorted_dates[-1],
        "trends": trends,
        "source": "Frankfurter Historical API",
    }
    with _FX_CACHE_LOCK:
        _FX_TREND_CACHE[base] = {"data": result, "expires": now + float(API_CACHE_TTL_SECONDS)}
    return dict(result)


def get_financial_insights(store: JsonFinanceStore, user_id: int, is_sample: bool = False) -> dict:
    """Combine user's real DB savings rate with live World Bank & Frankfurter benchmarks."""
    user_analytics = compute_analytics(store, user_id, range_key="this_year", is_sample=is_sample)
    user_savings_rate = float(user_analytics["summary"]["savings_percentage"])

    macro = None
    macro_error = None
    try:
        macro = get_worldbank_macro_insights()
    except ExternalAPIError as exc:
        macro_error = str(exc)

    fx_trend = None
    fx_error = None
    try:
        fx_trend = get_fx_30d_trend(DEFAULT_BASE_CURRENCY)
    except ExternalAPIError as exc:
        fx_error = str(exc)

    if macro is None and fx_trend is None:
        raise ExternalAPIError(macro_error or fx_error or "External financial APIs unavailable.", 502)

    inflation_val = macro["inflation"]["value"] if (macro and macro.get("inflation")) else None
    real_savings_margin = (
        round(user_savings_rate - inflation_val, 2) if inflation_val is not None else None
    )

    return {
        "base_currency": DEFAULT_BASE_CURRENCY,
        "user_savings_rate": user_savings_rate,
        "real_savings_margin": real_savings_margin,
        "macro": macro,
        "macro_error": macro_error,
        "fx_trend": fx_trend,
        "fx_error": fx_error,
        "last_updated": utcnow().strftime("%Y-%m-%d %H:%M UTC"),
    }


def _post_gemini_json(prompt_text: str, api_key: str, model: str = GEMINI_MODEL) -> dict:
    """Call Google Gemini generateContent REST API using x-goog-api-key header."""
    url = f"{GEMINI_API_BASE}/models/{model}:generateContent"
    body = json.dumps({"contents": [{"parts": [{"text": prompt_text}]}]}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "x-goog-api-key": api_key,
            "User-Agent": "FinPulse/1.0",
        },
    )
    timeout = max(API_TIMEOUT_SECONDS, 12)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="ignore")
            err_msg = (json.loads(err_body).get("error") or {}).get("message") or f"HTTP {exc.code}"
        except Exception:
            err_msg = f"HTTP {exc.code}"
        if exc.code in (401, 403):
            raise ExternalAPIError("Gemini API key was rejected. Check GEMINI_API_KEY in .env.", 502)
        if exc.code == 429:
            raise ExternalAPIError("Gemini API rate limit reached. Please wait a moment and try again.", 502)
        raise ExternalAPIError(f"Gemini API error: {err_msg}", 502)
    except TimeoutError as exc:
        raise ExternalAPIError(f"Gemini API request timed out: {exc}", 504)
    except (urllib.error.URLError, ValueError) as exc:
        if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError):
            raise ExternalAPIError("Gemini API request timed out.", 504)
        raise ExternalAPIError(f"Gemini API unavailable: {exc}", 502)


def build_local_finance_answer(
    store: JsonFinanceStore,
    user_id: int,
    question: str,
    is_sample: bool = False,
) -> dict:
    """Analyze the user's real DB transactions, budgets, and categories directly."""
    q = question.strip().lower()
    summary = get_dashboard_summary(store, user_id, is_sample=is_sample)
    today = date.today()
    budget_info = compute_budget_overview(store, user_id, today.month, today.year, is_sample=is_sample)
    all_tx = sorted(
        store.list_transactions(user_id, is_sample=is_sample),
        key=lambda t: (t.date, t.id),
        reverse=True,
    )

    # Keyword search across user's real transactions & categories
    stop_words = {
        "show", "find", "search", "analyze", "my", "the", "and", "for", "with",
        "how", "can", "what", "are", "this", "month", "year", "about", "check",
        "review", "summarize", "total", "give", "from", "into", "your", "please",
    }
    tokens = [w for w in re.findall(r"[a-z0-9]+", q) if len(w) >= 3 and w not in stop_words]
    matched_tx = [
        t for t in all_tx
        if any(tok in t.title.lower() or tok in t.category.lower() or tok in t.payment_method.lower() or tok in t.description.lower() for tok in tokens)
    ] if tokens else []

    lines: list[str] = []
    scope_label = "Sample Sandbox" if is_sample else "Real Records"

    if matched_tx and not any(k in q for k in ("summarize", "income vs", "overall")):
        inc_sum = sum(t.amount for t in matched_tx if t.type == "income")
        exp_sum = sum(t.amount for t in matched_tx if t.type == "expense")
        lines.append(f"Search Results ({scope_label}) — {len(matched_tx)} matching transaction(s):")
        if inc_sum > 0:
            lines.append(f"• Matching Income: ₹{inc_sum:,.2f}")
        if exp_sum > 0:
            lines.append(f"• Matching Expenses: ₹{exp_sum:,.2f}")
        for t in matched_tx[:5]:
            sign = "+" if t.type == "income" else "-"
            lines.append(f"• {t.date.isoformat()} | {t.title} ({t.category}, {t.payment_method}): {sign}₹{t.amount:,.2f}")
    elif any(k in q for k in ("budget", "overspend", "limit", "exceed")):
        ov = budget_info["overall"]
        lines.append(f"Budget Overview ({today.strftime('%b %Y')}, {scope_label}):")
        if ov["has_budget"]:
            lines.append(f"• Monthly Budget: ₹{ov['limit']:,.2f} | Used: ₹{ov['used']:,.2f} ({ov['percentage']}%) | Remaining: ₹{ov['remaining']:,.2f}")
        else:
            lines.append(f"• No overall monthly budget set yet. Month expenses so far: ₹{ov['used']:,.2f}.")
        if budget_info["categories"]:
            for c in budget_info["categories"][:4]:
                lines.append(f"• {c['category']}: ₹{c['used']:,.2f} / ₹{c['budget']:,.2f} ({c['percentage']}%)")
        if budget_info["warnings"]:
            for w in budget_info["warnings"]:
                lines.append(f"• Warning: {w['scope']} is over budget by ₹{w['over_by']:,.2f}.")
        else:
            lines.append("• All set budgets are currently within limit.")
    elif any(k in q for k in ("recent", "transaction", "history", "payment", "upi", "card")):
        lines.append(f"Recent Transactions ({scope_label}):")
        if not all_tx:
            lines.append("• No transactions recorded yet. Use Quick Add to add income or expenses.")
        for t in all_tx[:5]:
            sign = "+" if t.type == "income" else "-"
            lines.append(f"• {t.date.isoformat()} | {t.title} ({t.category}, {t.payment_method}): {sign}₹{t.amount:,.2f}")
    elif any(k in q for k in ("report", "csv", "excel", "export")):
        lines.append("Reports & Export Guide:")
        lines.append("• Open 'Reports & CSV' in the left sidebar (or use Export CSV on Transaction History).")
        lines.append("• Available reports: Monthly Income, Monthly Expense, Category-wise Expense, Savings Report, and Date-wise Transactions.")
        lines.append("• Download any report in CSV or Excel (.xlsx) format with one click.")
    elif any(k in q for k in ("currency", "usd", "eur", "gbp", "convert", "exchange")):
        lines.append("Currency Converter Guide:")
        lines.append(f"• Your base balance is ₹{summary['current_balance']:,.2f} INR across {summary['total_tx_count']} transactions.")
        lines.append("• Scroll to the Currency Exchange & Converter card at the bottom of the Dashboard to convert any amount via live Frankfurter API rates.")
    else:
        savings_rate = round((summary["total_savings"] / summary["total_income"]) * 100, 1) if summary["total_income"] > 0 else 0.0
        lines.append(f"Financial Summary ({scope_label}):")
        lines.append(f"• Total Income: ₹{summary['total_income']:,.2f} | Total Expenses: ₹{summary['total_expenses']:,.2f}")
        lines.append(f"• Total Savings / Balance: ₹{summary['total_savings']:,.2f} (Savings rate: {savings_rate}%)")
        lines.append(f"• This Month: Income ₹{summary['month_income']:,.2f}, Expenses ₹{summary['month_expenses']:,.2f}, Savings ₹{summary['month_savings']:,.2f}")
        if summary["category_summary"]:
            top_c = summary["category_summary"][0]
            lines.append(f"• Highest Expense Category: {top_c['category']} — ₹{top_c['amount']:,.2f} ({top_c['percentage']}% of expenses)")
        if budget_info["warnings"]:
            lines.append(f"• Budget Alert: {len(budget_info['warnings'])} budget limit(s) exceeded this month.")

    return {
        "answer": "\n".join(lines),
        "model": "local-analytics",
        "source": "FinPulse Smart Search (Real DB)",
        "generated_at": utcnow().strftime("%Y-%m-%d %H:%M UTC"),
    }


def ask_gemini_financial_advisor(
    store: JsonFinanceStore,
    user_id: int,
    question: str,
    is_sample: bool = False,
) -> dict:
    """Answer via Google Gemini API when GEMINI_API_KEY is configured, else real local DB search."""
    clean_q = (question or "").strip()
    if len(clean_q) < 3 or len(clean_q) > 500:
        raise ValueError("Please enter a question between 3 and 500 characters.")

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return build_local_finance_answer(store, user_id, clean_q, is_sample=is_sample)

    summary = get_dashboard_summary(store, user_id, is_sample=is_sample)
    today = date.today()
    budget_info = compute_budget_overview(store, user_id, today.month, today.year, is_sample=is_sample)
    model = (os.environ.get("GEMINI_MODEL") or GEMINI_MODEL).strip()

    cache_key = (
        user_id,
        is_sample,
        clean_q.lower(),
        summary["total_tx_count"],
        summary["total_income"],
        summary["total_expenses"],
        len(budget_info["warnings"]),
    )
    now = time.monotonic()
    with _FX_CACHE_LOCK:
        cached = _AI_CACHE.get(cache_key)
        if cached and cached["expires"] > now:
            return dict(cached["data"])

    top_cats = ", ".join(
        f"{c['category']}: INR {c['amount']:,.2f} ({c['percentage']}%)"
        for c in summary["category_summary"][:5]
    ) or "None yet"
    budget_warnings = ", ".join(
        f"{w['scope']} over by INR {w['over_by']:,.2f}" for w in budget_info["warnings"]
    ) or "None"
    recent_list = sorted(
        store.list_transactions(user_id, is_sample=is_sample),
        key=lambda t: (t.date, t.id),
        reverse=True,
    )[:5]
    recent_text = ", ".join(
        f"{t.date.isoformat()} {t.type.upper()} {t.title} ({t.category}, ₹{t.amount:,.2f})"
        for t in recent_list
    ) or "No transactions recorded"

    prompt_text = (
        "You are FinPulse AI, a personal finance assistant embedded in the Personal Finance & Expense Analytics System. "
        "Answer ONLY with practical, project-relevant financial insights (3-5 concise bullets, max 140 words) using Indian Rupees (₹). "
        "Use ONLY the user's real financial data below—never invent transactions.\n\n"
        f"Snapshot ({'Sample Sandbox' if is_sample else 'Real Data'}):\n"
        f"- Total Income: ₹{summary['total_income']:,.2f}\n"
        f"- Total Expenses: ₹{summary['total_expenses']:,.2f}\n"
        f"- Total Savings / Balance: ₹{summary['total_savings']:,.2f}\n"
        f"- Current Month Income: ₹{summary['month_income']:,.2f}, Expenses: ₹{summary['month_expenses']:,.2f}\n"
        f"- Top Expense Categories: {top_cats}\n"
        f"- Overall Monthly Budget Limit: ₹{budget_info['overall']['limit']:,.2f} (Used: ₹{budget_info['overall']['used']:,.2f})\n"
        f"- Budget Warnings: {budget_warnings}\n"
        f"- Recent Transactions: {recent_text}\n\n"
        f"User Question: {clean_q}"
    )

    payload = _post_gemini_json(prompt_text, api_key=api_key, model=model)
    candidates = payload.get("candidates") or []
    parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
    answer_text = "\n".join(str(p.get("text", "")).strip() for p in parts if p.get("text")).strip()
    if not answer_text:
        raise ExternalAPIError("Gemini API returned an empty response.", 502)

    result = {
        "answer": answer_text,
        "model": model,
        "source": "Google Gemini API",
        "generated_at": utcnow().strftime("%Y-%m-%d %H:%M UTC"),
    }
    with _FX_CACHE_LOCK:
        _AI_CACHE[cache_key] = {"data": result, "expires": now + 120.0}
    return dict(result)


def get_project_ai_suggestions(
    store: JsonFinanceStore,
    user_id: int,
    query: str = "",
    is_sample: bool = False,
) -> list[dict]:
    """Generate dynamic project-related AI search suggestions from live user records."""
    summary = get_dashboard_summary(store, user_id, is_sample=is_sample)
    today = date.today()
    budget_info = compute_budget_overview(store, user_id, today.month, today.year, is_sample=is_sample)

    suggestions: list[dict] = []
    if summary["category_summary"]:
        top_cat = summary["category_summary"][0]
        suggestions.append(
            {
                "title": f"Analyze {top_cat['category']} spending ({top_cat['percentage']}%)",
                "category": "Expenses",
                "prompt": f"Analyze my {top_cat['category']} expenses (₹{top_cat['amount']:,.2f}) and suggest how to optimize them.",
            }
        )
    for w in budget_info["warnings"][:2]:
        suggestions.append(
            {
                "title": f"Fix {w['scope']} overspending",
                "category": "Budgets",
                "prompt": f"I exceeded my {w['scope']} budget by ₹{w['over_by']:,.2f}. How should I control spending for the rest of the month?",
            }
        )

    suggestions.extend(
        [
            {
                "title": "Summarize my income vs expenses",
                "category": "Dashboard",
                "prompt": "Summarize my total income, total expenses, and current savings balance.",
            },
            {
                "title": "How can I increase my monthly savings?",
                "category": "Savings",
                "prompt": "Based on my current income and expense categories, give me 3 practical ways to increase my monthly savings.",
            },
            {
                "title": "Check my monthly & category budgets",
                "category": "Budgets",
                "prompt": "Review my monthly overall and category budget limits and highlight any risks.",
            },
            {
                "title": "Review my recent transactions",
                "category": "Transactions",
                "prompt": "Review my recent transactions and identify any unusual or avoidable expenses.",
            },
            {
                "title": "Compare savings with inflation rate",
                "category": "Analytics",
                "prompt": "How can I protect my savings against inflation using my current income and expenses?",
            },
            {
                "title": "How to export CSV / Excel reports?",
                "category": "Reports",
                "prompt": "Which reports should I export in CSV or Excel to track monthly income, expenses, and savings?",
            },
            {
                "title": "Currency conversion & international spending tips",
                "category": "Currency",
                "prompt": "How does converting INR expenses to USD or EUR affect my travel or shopping budget?",
            },
        ]
    )

    q = (query or "").strip().lower()
    if q:
        # Also search user's real matching transactions by title/category/payment method
        all_tx = store.list_transactions(user_id, is_sample=is_sample)
        matching_tx = [
            t for t in all_tx
            if q in t.title.lower() or q in t.category.lower() or q in t.payment_method.lower() or q in t.description.lower()
        ]
        dynamic_hits: list[dict] = []
        if matching_tx:
            total_amt = sum(t.amount for t in matching_tx)
            dynamic_hits.append(
                {
                    "title": f"Search \"{query.strip()}\" ({len(matching_tx)} records, ₹{total_amt:,.2f})",
                    "category": "Search Results",
                    "prompt": f"Search my transactions for {query.strip()}",
                }
            )
        filtered = [
            s
            for s in suggestions
            if q in s["title"].lower() or q in s["category"].lower() or q in s["prompt"].lower()
        ]
        combined = dynamic_hits + filtered
        if combined:
            return combined[:6]
        return [
            {
                "title": f"Ask FinPulse AI about \"{query.strip()}\"",
                "category": "Project Finance",
                "prompt": f"In the context of my personal income, expenses, budgets, and savings: {query.strip()}",
            }
        ]
    return suggestions[:6]


# ------------------------------------------------------------------
# Flask Application Factory & Routes
# ------------------------------------------------------------------
def create_app(test_config: Optional[dict] = None) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY") or "finpulse-dev-secret-key-change-in-production",
        DATA_FILE=os.environ.get("DATA_FILE") or DEFAULT_DATA_FILE,
        WTF_CSRF_ENABLED=True,
        WTF_CSRF_TIME_LIMIT=3600,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PER_PAGE=10,
    )
    if test_config:
        app.config.update(test_config)

    store = JsonFinanceStore(app.config["DATA_FILE"])
    app.extensions["finance_store"] = store
    CSRFProtect(app)

    login_manager = LoginManager(app)
    login_manager.login_view = "login"
    login_manager.login_message = "Please sign in to access your financial dashboard."
    login_manager.login_message_category = "warning"

    @login_manager.user_loader
    def load_user(user_id: str):
        try:
            return store.get_user_by_id(int(user_id))
        except (TypeError, ValueError):
            return None

    def is_sample_mode() -> bool:
        return session.get("data_scope", "real") == "sample"

    def safe_redirect_target(fallback_endpoint: str) -> str:
        next_url = (request.form.get("next") or request.args.get("next") or "").strip()
        if (
            next_url
            and urlsplit(next_url).netloc == ""
            and next_url.startswith("/")
            and not next_url.startswith("//")
            and "\\" not in next_url
        ):
            return next_url
        return url_for(fallback_endpoint)

    @app.template_filter("inr")
    def format_inr(value) -> str:
        try:
            num = float(value or 0)
        except (TypeError, ValueError):
            num = 0.0
        sign = "-" if num < 0 else ""
        integer_part, dec_part = f"{abs(num):.2f}".split(".")
        if len(integer_part) > 3:
            last3, rest = integer_part[-3:], integer_part[:-3]
            groups = []
            while len(rest) > 2:
                groups.append(rest[-2:])
                rest = rest[:-2]
            if rest:
                groups.append(rest)
            formatted_int = ",".join(reversed(groups)) + "," + last3
        else:
            formatted_int = integer_part
        return f"{sign}₹{formatted_int}.{dec_part}"

    @app.context_processor
    def inject_globals():
        sample_count = real_count = 0
        if current_user.is_authenticated:
            sample_count = len(store.list_transactions(current_user.id, is_sample=True))
            real_count = len(store.list_transactions(current_user.id, is_sample=False))
        today = date.today()
        return {
            "INCOME_CATEGORIES": INCOME_CATEGORIES,
            "EXPENSE_CATEGORIES": EXPENSE_CATEGORIES,
            "PAYMENT_METHODS": PAYMENT_METHODS,
            "INCOME_PAYMENT_METHODS": INCOME_PAYMENT_METHODS,
            "OVERALL_BUDGET_CATEGORY": OVERALL_BUDGET_CATEGORY,
            "is_sample_mode": is_sample_mode(),
            "sample_tx_count": sample_count,
            "real_tx_count": real_count,
            "today_iso": today.isoformat(),
            "current_month": today.month,
            "current_year": today.year,
            "gemini_configured": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
        }

    # Error Handlers
    @app.errorhandler(CSRFError)
    def handle_csrf_error(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": f"CSRF error: {error.description}"}), 400
        flash(f"Security token expired or invalid ({error.description}). Please try again.", "warning")
        return redirect(request.referrer or url_for("dashboard"))

    @app.errorhandler(404)
    def handle_404(_err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Not found"}), 404
        if current_user.is_authenticated:
            flash("The requested page or record was not found.", "warning")
            return redirect(url_for("dashboard"))
        return redirect(url_for("login"))

    @app.errorhandler(403)
    def handle_403(_err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Forbidden"}), 403
        flash("You do not have permission to access that resource.", "danger")
        return redirect(url_for("dashboard") if current_user.is_authenticated else url_for("login"))

    @app.errorhandler(500)
    def handle_500(_err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Internal server error"}), 500
        flash("An unexpected error occurred. Please try again.", "danger")
        return redirect(url_for("dashboard") if current_user.is_authenticated else url_for("login"))

    # Authentication Routes
    @app.route("/")
    def index():
        return redirect(url_for("dashboard") if current_user.is_authenticated else url_for("login"))

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            name = (request.form.get("name") or "").strip()
            email = (request.form.get("email") or "").strip().lower()
            password = request.form.get("password") or ""
            confirm_pw = request.form.get("confirm_password") or ""

            if len(name) < 2 or len(name) > 120:
                flash("Full name must be between 2 and 120 characters.", "danger")
                return render_template("auth.html", mode="register", form_name=name, form_email=email)
            if not EMAIL_REGEX.match(email):
                flash("Please enter a valid email address.", "danger")
                return render_template("auth.html", mode="register", form_name=name, form_email=email)
            if len(password) < 6:
                flash("Password must be at least 6 characters long.", "danger")
                return render_template("auth.html", mode="register", form_name=name, form_email=email)
            if password != confirm_pw:
                flash("Passwords do not match.", "danger")
                return render_template("auth.html", mode="register", form_name=name, form_email=email)

            created = store.create_user(name, email, password)
            if not created:
                flash("An account with this email already exists. Please sign in.", "warning")
                return render_template("auth.html", mode="register", form_name=name, form_email=email)

            flash("Account created successfully! Please sign in.", "success")
            return redirect(url_for("login"))
        return render_template("auth.html", mode="register")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            email = (request.form.get("email") or "").strip().lower()
            password = request.form.get("password") or ""
            remember = request.form.get("remember") == "on"
            if not email or not password:
                flash("Email and password are required.", "danger")
                return render_template("auth.html", mode="login", form_email=email)
            user = store.get_user_by_email(email)
            if not user or not user.check_password(password):
                flash("Invalid email or password.", "danger")
                return render_template("auth.html", mode="login", form_email=email)
            login_user(user, remember=remember)
            session.setdefault("data_scope", "real")
            flash(f"Welcome back, {user.name}!", "success")
            return redirect(safe_redirect_target("dashboard"))
        return render_template("auth.html", mode="login")

    @app.route("/logout", methods=["POST"])
    @login_required
    def logout():
        session.pop("data_scope", None)
        logout_user()
        flash("You have been logged out securely.", "info")
        return redirect(url_for("login"))

    # Sample Data Sandbox
    @app.route("/scope/switch", methods=["POST"])
    @login_required
    def switch_scope():
        session["data_scope"] = "sample" if request.form.get("scope") == "sample" else "real"
        label = "Sample Sandbox Data" if is_sample_mode() else "Real User Data"
        flash(f"Switched workspace view to {label}.", "info")
        return redirect(safe_redirect_target("dashboard"))

    @app.route("/sample-data/load", methods=["POST"])
    @login_required
    def load_sample_data():
        added = seed_sample_transactions_for_user(store, current_user.id)
        session["data_scope"] = "sample"
        flash(
            f"Loaded {added} isolated sample transactions." if added > 0 else "Switched to Sample Sandbox view.",
            "success" if added > 0 else "info",
        )
        return redirect(safe_redirect_target("dashboard"))

    @app.route("/sample-data/clear", methods=["POST"])
    @login_required
    def clear_sample_data():
        deleted = store.clear_sample_transactions(current_user.id)
        session["data_scope"] = "real"
        flash(f"Removed {deleted} sample transactions and switched back to real records.", "info")
        return redirect(safe_redirect_target("dashboard"))

    # Dashboard
    @app.route("/dashboard")
    @login_required
    def dashboard():
        sample_flag = is_sample_mode()
        today = date.today()
        all_tx = sorted(
            store.list_transactions(current_user.id, is_sample=sample_flag),
            key=lambda t: (t.date, t.id),
            reverse=True,
        )
        return render_template(
            "dashboard.html",
            summary=get_dashboard_summary(store, current_user.id, is_sample=sample_flag),
            recent_transactions=all_tx[:6],
            budget_overview=compute_budget_overview(store, current_user.id, today.month, today.year, is_sample=sample_flag),
            analytics_data=compute_analytics(store, current_user.id, range_key="this_year", is_sample=sample_flag),
        )

    # Shared Transaction Validation & Save Helper
    def _validate_and_save_transaction(tx_type: str, tx: Optional[Transaction] = None) -> tuple[bool, str]:
        title = (request.form.get("title") or "").strip()
        amount = parse_positive_amount(request.form.get("amount", ""))
        category = (request.form.get("category") or "").strip()
        tx_date = parse_date_safe(request.form.get("date"))
        method = (request.form.get("payment_method") or "").strip()
        desc = (request.form.get("description") or "").strip()

        if len(title) < 2 or len(title) > 150:
            return False, "Title must be between 2 and 150 characters."
        if len(desc) > 500:
            return False, "Description must be 500 characters or fewer."
        if amount is None:
            return False, "Amount must be a valid positive number."
        if not tx_date:
            return False, "Please provide a valid date."

        if tx_type == "income":
            if category not in INCOME_CATEGORIES:
                return False, "Please select a valid income category."
            if not method:
                method = "Bank Transfer"
            elif method not in INCOME_PAYMENT_METHODS + PAYMENT_METHODS:
                return False, "Please select a valid payment method."
        else:
            if category not in EXPENSE_CATEGORIES:
                return False, "Please select a valid expense category."
            if method not in PAYMENT_METHODS:
                return False, "Please select a valid payment method."

        if tx is None:
            store.add_transaction(
                user_id=current_user.id,
                title=title,
                amount=amount,
                tx_type=tx_type,
                category=category,
                tx_date=tx_date,
                payment_method=method,
                description=desc,
                is_sample=is_sample_mode(),
            )
        else:
            store.update_transaction(
                tx_id=tx.id,
                user_id=current_user.id,
                title=title,
                amount=amount,
                category=category,
                tx_date=tx_date,
                payment_method=method,
                description=desc,
            )
        return True, "Saved successfully."

    # Unified Transaction Ledger Helper (serves /income, /expenses, /transactions)
    def _render_ledger(page_mode: str):
        sample_flag = is_sample_mode()
        q = (request.args.get("q") or "").strip().lower()
        category = (request.args.get("category") or "").strip()
        method = (request.args.get("payment_method") or "").strip()
        start_date = parse_date_safe(request.args.get("start_date"))
        end_date = parse_date_safe(request.args.get("end_date"))
        sort_by = (request.args.get("sort") or "date_desc").strip()
        tx_type_filter = (request.args.get("type") or "all").strip().lower()
        page = max(1, request.args.get("page", 1, type=int))

        rows = store.list_transactions(current_user.id, is_sample=sample_flag)
        if page_mode == "income":
            rows = [r for r in rows if r.type == "income"]
        elif page_mode == "expenses":
            rows = [r for r in rows if r.type == "expense"]
        elif tx_type_filter in ("income", "expense"):
            rows = [r for r in rows if r.type == tx_type_filter]

        if q:
            rows = [r for r in rows if q in r.title.lower() or q in r.description.lower()]
        if category:
            rows = [r for r in rows if r.category == category]
        if method:
            rows = [r for r in rows if r.payment_method == method]
        if start_date:
            rows = [r for r in rows if r.date >= start_date]
        if end_date:
            rows = [r for r in rows if r.date <= end_date]

        if sort_by == "date_asc":
            rows.sort(key=lambda r: (r.date, r.id))
        elif sort_by == "amount_desc":
            rows.sort(key=lambda r: (r.amount, r.date, r.id), reverse=True)
        elif sort_by == "amount_asc":
            rows.sort(key=lambda r: (r.amount, r.date, r.id))
        else:
            rows.sort(key=lambda r: (r.date, r.id), reverse=True)

        per_page = app.config["PER_PAGE"]
        total = len(rows)
        start_idx = (page - 1) * per_page
        pagination = Pagination(rows[start_idx : start_idx + per_page], page, per_page, total)

        return render_template(
            "transactions.html",
            page_mode=page_mode,
            pagination=pagination,
            transactions=pagination.items,
            total_count=total,
            filtered_income=round(sum(r.amount for r in rows if r.type == "income"), 2),
            filtered_expense=round(sum(r.amount for r in rows if r.type == "expense"), 2),
            all_categories=INCOME_CATEGORIES + EXPENSE_CATEGORIES,
            filters={
                "q": request.args.get("q", "").strip(),
                "type": tx_type_filter,
                "category": category,
                "payment_method": method,
                "start_date": start_date.isoformat() if start_date else "",
                "end_date": end_date.isoformat() if end_date else "",
                "sort": sort_by,
            },
        )

    @app.route("/income")
    @login_required
    def income():
        return _render_ledger("income")

    @app.route("/expenses")
    @login_required
    def expenses():
        return _render_ledger("expenses")

    @app.route("/transactions")
    @login_required
    def transactions():
        return _render_ledger("all")

    @app.route("/income/add", methods=["POST"])
    @login_required
    def add_income():
        ok, msg = _validate_and_save_transaction("income")
        flash("Income added successfully!" if ok else msg, "success" if ok else "danger")
        return redirect(safe_redirect_target("income"))

    @app.route("/expenses/add", methods=["POST"])
    @login_required
    def add_expense():
        ok, msg = _validate_and_save_transaction("expense")
        flash("Expense added successfully!" if ok else msg, "success" if ok else "danger")
        return redirect(safe_redirect_target("expenses"))

    @app.route("/transactions/add", methods=["POST"])
    @login_required
    def quick_add_transaction():
        tx_type = (request.form.get("type") or "expense").strip().lower()
        if tx_type not in ("income", "expense"):
            flash("Invalid transaction type.", "danger")
            return redirect(safe_redirect_target("dashboard"))
        ok, msg = _validate_and_save_transaction(tx_type)
        flash(f"{tx_type.title()} added successfully!" if ok else msg, "success" if ok else "danger")
        return redirect(safe_redirect_target("dashboard"))

    @app.route("/income/edit/<int:tx_id>", methods=["POST"])
    @app.route("/expenses/edit/<int:tx_id>", methods=["POST"])
    @app.route("/transactions/edit/<int:tx_id>", methods=["POST"])
    @login_required
    def edit_transaction(tx_id: int):
        tx = store.get_transaction(tx_id, current_user.id)
        fallback = "income" if "/income/" in request.path else ("expenses" if "/expenses/" in request.path else "transactions")
        if not tx:
            flash("Transaction not found or unauthorized.", "danger")
            return redirect(url_for(fallback))
        ok, msg = _validate_and_save_transaction(tx.type, tx=tx)
        flash("Transaction updated successfully!" if ok else msg, "success" if ok else "danger")
        return redirect(safe_redirect_target(fallback))

    @app.route("/income/delete/<int:tx_id>", methods=["POST"])
    @app.route("/expenses/delete/<int:tx_id>", methods=["POST"])
    @app.route("/transactions/delete/<int:tx_id>", methods=["POST"])
    @login_required
    def delete_transaction(tx_id: int):
        fallback = "income" if "/income/" in request.path else ("expenses" if "/expenses/" in request.path else "transactions")
        if not store.delete_transaction(tx_id, current_user.id):
            flash("Transaction not found or unauthorized.", "danger")
            return redirect(url_for(fallback))
        flash("Transaction deleted successfully.", "info")
        return redirect(safe_redirect_target(fallback))

    # Budgets
    @app.route("/budget")
    @login_required
    def budget():
        today = date.today()
        month = request.args.get("month", today.month, type=int)
        year = request.args.get("year", today.year, type=int)
        if not (1 <= month <= 12):
            month = today.month
        if not (2000 <= year <= 2100):
            year = today.year
        return render_template(
            "budget.html",
            overview=compute_budget_overview(store, current_user.id, month, year, is_sample=is_sample_mode()),
            month_names=[(i, datetime(2025, i, 1).strftime("%B")) for i in range(1, 13)],
            year_options=list(range(today.year - 2, today.year + 3)),
        )

    @app.route("/budget/save", methods=["POST"])
    @login_required
    def save_budget():
        category = (request.form.get("category") or "").strip()
        amount = parse_positive_amount(request.form.get("amount", ""))
        try:
            month = int(request.form.get("month", date.today().month))
            year = int(request.form.get("year", date.today().year))
        except (TypeError, ValueError):
            flash("Invalid month or year.", "danger")
            return redirect(url_for("budget"))

        if category not in [OVERALL_BUDGET_CATEGORY] + EXPENSE_CATEGORIES:
            flash("Please choose a valid budget category.", "danger")
            return redirect(url_for("budget", month=month, year=year))
        if amount is None:
            flash("Budget amount must be a positive number.", "danger")
            return redirect(url_for("budget", month=month, year=year))
        if not (1 <= month <= 12 and 2000 <= year <= 2100):
            flash("Invalid month or year selected.", "danger")
            return redirect(url_for("budget"))

        _, created = store.save_budget(current_user.id, category, amount, month, year)
        action_verb = "Set" if created else "Updated"
        flash(f"{action_verb} {category} budget for {month:02d}/{year}.", "success")
        return redirect(url_for("budget", month=month, year=year))

    @app.route("/budget/delete/<int:budget_id>", methods=["POST"])
    @login_required
    def delete_budget(budget_id: int):
        removed = store.delete_budget(budget_id, current_user.id)
        if not removed:
            flash("Budget entry not found or unauthorized.", "danger")
            return redirect(url_for("budget"))
        flash("Budget removed.", "info")
        return redirect(url_for("budget", month=removed.month, year=removed.year))

    # Analytics & Reports
    @app.route("/analytics")
    @app.route("/reports")
    @login_required
    def analytics_page():
        sample_flag = is_sample_mode()
        active_tab = "reports" if request.path == "/reports" else "analytics"
        range_key = request.args.get("range", "this_year")
        start_str = request.args.get("start_date", "")
        end_str = request.args.get("end_date", "")

        report_type = (request.args.get("report_type") or "date_transactions").strip()
        r_start = parse_date_safe(request.args.get("report_start") or start_str)
        r_end = parse_date_safe(request.args.get("report_end") or end_str)
        if r_start and r_end and r_start > r_end:
            r_start, r_end = r_end, r_start

        analytics_data = compute_analytics(
            store, current_user.id, range_key=range_key, start_str=start_str, end_str=end_str, is_sample=sample_flag
        )
        r_title, r_df, r_meta = build_report_data(
            store, current_user.id, report_type=report_type, start_date=r_start, end_date=r_end, is_sample=sample_flag
        )
        return render_template(
            "analytics.html",
            active_tab=active_tab,
            analytics_data=analytics_data,
            report_type=report_type,
            report_title=r_title,
            report_columns=list(r_df.columns),
            report_rows=r_df.to_dict(orient="records"),
            report_meta=r_meta,
            report_start=r_start.isoformat() if r_start else "",
            report_end=r_end.isoformat() if r_end else "",
        )

    @app.route("/api/analytics")
    @login_required
    def api_analytics():
        return jsonify(
            compute_analytics(
                store,
                current_user.id,
                range_key=request.args.get("range", "this_year"),
                start_str=request.args.get("start_date", ""),
                end_str=request.args.get("end_date", ""),
                is_sample=is_sample_mode(),
            )
        )

    @app.route("/api/currency/currencies")
    @login_required
    def api_currency_list():
        try:
            return jsonify({"currencies": get_supported_currencies()})
        except ExternalAPIError as exc:
            return jsonify({"error": str(exc)}), exc.status_code

    @app.route("/api/currency/rates")
    @login_required
    def api_currency_rates():
        base_curr = (request.args.get("base") or DEFAULT_BASE_CURRENCY).strip().upper()
        try:
            return jsonify(get_latest_exchange_rates(base_curr))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except ExternalAPIError as exc:
            return jsonify({"error": str(exc)}), exc.status_code

    @app.route("/api/currency/convert")
    @login_required
    def api_currency_convert():
        amount = parse_positive_amount(request.args.get("amount", ""))
        from_curr = (request.args.get("from") or DEFAULT_BASE_CURRENCY).strip().upper()
        to_curr = (request.args.get("to") or "USD").strip().upper()
        if amount is None:
            return jsonify({"error": "Please enter a valid positive amount."}), 400
        try:
            return jsonify(convert_currency_via_frankfurter(amount, from_curr, to_curr))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except ExternalAPIError as exc:
            return jsonify({"error": str(exc)}), exc.status_code

    @app.route("/api/financial-insights")
    @login_required
    def api_financial_insights():
        try:
            return jsonify(get_financial_insights(store, current_user.id, is_sample=is_sample_mode()))
        except ExternalAPIError as exc:
            return jsonify({"error": str(exc)}), exc.status_code

    @app.route("/api/ai/suggestions")
    @login_required
    def api_ai_suggestions():
        q = (request.args.get("q") or "").strip()
        return jsonify(
            {
                "suggestions": get_project_ai_suggestions(
                    store, current_user.id, query=q, is_sample=is_sample_mode()
                )
            }
        )

    @app.route("/api/ai/ask", methods=["POST"])
    @login_required
    def api_ai_ask():
        data = request.get_json(silent=True) or {}
        question = data.get("question") or request.form.get("question") or ""
        try:
            return jsonify(
                ask_gemini_financial_advisor(
                    store, current_user.id, question=question, is_sample=is_sample_mode()
                )
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except ExternalAPIError as exc:
            return jsonify({"error": str(exc)}), exc.status_code

    @app.route("/reports/export")
    @login_required
    def export_report():
        report_type = (request.args.get("report_type") or "date_transactions").strip()
        fmt = (request.args.get("format") or "csv").strip().lower()
        start_d = parse_date_safe(request.args.get("start_date"))
        end_d = parse_date_safe(request.args.get("end_date"))
        if start_d and end_d and start_d > end_d:
            start_d, end_d = end_d, start_d

        title, df, _ = build_report_data(
            store, current_user.id, report_type=report_type, start_date=start_d, end_date=end_d, is_sample=is_sample_mode()
        )
        buf, ext, mime = export_dataframe(df, fmt, title)
        slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")
        return send_file(buf, as_attachment=True, download_name=f"{slug}_{date.today().isoformat()}.{ext}", mimetype=mime)

    # Profile
    @app.route("/profile", methods=["GET", "POST"])
    @login_required
    def profile():
        if request.method == "POST":
            action = request.form.get("action", "update_profile")
            if action == "change_password":
                cur_pw = request.form.get("current_password") or ""
                new_pw = request.form.get("new_password") or ""
                confirm_pw = request.form.get("confirm_password") or ""
                if not current_user.check_password(cur_pw):
                    flash("Current password is incorrect.", "danger")
                elif len(new_pw) < 6:
                    flash("New password must be at least 6 characters.", "danger")
                elif new_pw != confirm_pw:
                    flash("New passwords do not match.", "danger")
                else:
                    store.update_user_password(current_user.id, new_pw)
                    flash("Password updated successfully!", "success")
                return redirect(url_for("profile"))

            name = (request.form.get("name") or "").strip()
            email = (request.form.get("email") or "").strip().lower()
            if len(name) < 2 or len(name) > 120:
                flash("Name must be between 2 and 120 characters.", "danger")
            elif not EMAIL_REGEX.match(email):
                flash("Please enter a valid email address.", "danger")
            else:
                ok, msg = store.update_user_profile(current_user.id, name, email)
                flash(msg, "success" if ok else "danger")
            return redirect(url_for("profile"))

        return render_template(
            "profile.html",
            real_count=len(store.list_transactions(current_user.id, is_sample=False)),
            sample_count=len(store.list_transactions(current_user.id, is_sample=True)),
            budget_count=len(store.list_budgets(current_user.id)),
        )

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)
