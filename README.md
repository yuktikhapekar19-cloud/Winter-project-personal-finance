# Personal Finance and Expense Analytics System

A complete full-stack web application built with **HTML5, CSS3, JavaScript, Python Flask, JSON Persistent Storage (No SQL), Pandas, and Chart.js**.

## Features
- Secure Registration, Login, Logout, and User Profile management (Werkzeug password hashing + CSRF protection)
- Strict per-user data isolation in a thread-safe **JSON data store** (`instance/finance_data.json`, zero SQL required)
- Dynamic Financial Dashboard with KPIs (Total Income, Expenses, Savings, Current Balance) and Quick Add modal
- Complete CRUD for Income, Expenses, and unified Transaction History (search, filter, sort, pagination)
- Monthly & Category Budgets with progress bars and automatic Overspending Warnings
- Pandas & Chart.js Financial Analytics (Category Doughnut, Monthly Income vs Expenses Bar, Expense Trend Line, Payment Method breakdown) with date range filters
- Financial Reports & one-click **CSV** and **Excel (`.xlsx`)** export
- Optional isolated Sample Sandbox data for instant exploration

## Project Structure
```text
├── app.py                   # Flask app, JSON store, auth, CRUD, Pandas analytics & exports
├── requirements.txt         # Python dependencies
├── README.md                # Setup guide
├── static/
│   ├── css/style.css        # Responsive SaaS styling
│   └── js/app.js            # UI modals & Chart.js charts
├── templates/
│   ├── base.html            # Shared SaaS shell & modals
│   ├── auth.html            # Login & Registration
│   ├── dashboard.html       # Overview dashboard
│   ├── transactions.html    # Income, Expenses & Transaction History
│   ├── budget.html          # Monthly & Category budgets
│   ├── analytics.html       # Analytics charts & Reports/CSV export
│   └── profile.html         # Profile, password & sample data controls
└── tests/
    └── test_app.py          # Automated test suite
```

## Run Directly in VS Code
```powershell
pip install -r requirements.txt
python app.py
```
Open **http://127.0.0.1:5000/** in your browser.

## Run Tests
```powershell
python -m unittest discover -s tests -v
```
