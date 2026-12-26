# Smart Electricity Bill Monitoring System

**VTU BCS501 Software Engineering Project**

A full-stack web application built with **Python Flask**, **SQLite**, **Bootstrap 5**, and **Chart.js** for monitoring household electricity consumption, calculating progressive tariff slab-based bills, tracking monthly usage trends, generating high-consumption alerts, and delivering personalized energy-saving suggestions.

---

## Features

### Consumer (User) Modules
1. **Authentication**: Secure registration, login, and logout with hashed passwords (`Werkzeug`).
2. **Interactive Dashboard**: KPI summary cards (latest units, estimated bill, total units tracked, budget utilization), monthly Chart.js consumption chart, slab breakdown doughnut chart, recent readings, and top saving tips.
3. **Meter Reading Management**: Add, edit, and delete monthly meter readings with automatic unit calculation, live bill preview, input validation, and **duplicate billing period prevention**.
4. **Automatic Slab-Based Billing**: Bills calculated dynamically from admin-configured progressive tariff slabs, including fixed charges and 5% electricity duty.
5. **Monthly Comparison Analytics**: Dual-axis Chart.js visualization comparing units consumed vs. bill amount, target budget comparison, and bill trend line.
6. **Usage History & CSV Export**: Filterable archive by year and payment status with one-click CSV download.
7. **High Consumption Alerts**: Automatic system alerts when monthly usage exceeds the user's target budget, critical threshold, or spikes by more than 25% month-over-month.
8. **Personalized Saving Suggestions**: Actionable tips tailored to the user's actual average consumption, peak month, slab bracket, and trend.
9. **Monthly Bill Reports**: Professional printable electricity invoice view (`Print / Save PDF`) with full slab calculation breakdown and demo payment marking.

### Administrator Modules
1. **Separate Admin Login**: Dedicated portal at `/admin/login` with strict role-based access control.
2. **Admin Dashboard**: System-wide KPIs (users, energy tracked, total billed, pending amount), aggregate Chart.js trend graph, and top consumers.
3. **User Management**: Search, activate/deactivate, view records, or delete registered consumers.
4. **Tariff Slab Configuration**: Add, edit, toggle active state, and delete tariff slabs with overlap validation and a **live interactive bill simulator**.
5. **Consumption Records**: View all consumer records with filters (user, year, status), toggle Paid/Unpaid status, and export CSV.
6. **Notification Management**: Publish, edit, delete, and target broadcast or user-specific announcements and advisories.

---

## Demo Credentials

The SQLite database (`instance/electricity_monitor.db`) is **automatically created and seeded** with realistic 12-month demonstration data on the first run.

| Role | Email | Password | Notes |
| --- | --- | --- | --- |
| **Admin** | `admin@smartpower.edu` | `admin123` | Separate login at `/admin/login` |
| **User 1** | `aarav@demo.com` | `user123` | Meter `KA-BLR-10421` (12 months data + alerts) |
| **User 2** | `priya@demo.com` | `user123` | Meter `KA-MYS-20815` (low-to-moderate usage) |
| **User 3** | `rohan@demo.com` | `user123` | Meter `KA-HUB-30944` (high usage + critical alerts) |

---

## Project Structure

```text
Smart_Electricity_Monitoring/
├── app.py                     # Main Flask application entry point
├── config.py                  # App config, billing & alert thresholds
├── requirements.txt           # Python dependencies
├── run.bat                    # Windows one-click launcher
├── README.md                  # Documentation & setup guide
├── instance/
│   └── electricity_monitor.db # SQLite database (auto-created)
├── models/
│   ├── __init__.py
│   └── database.py            # SQLAlchemy models
├── routes/
│   ├── __init__.py
│   ├── auth.py                # User & Admin authentication routes
│   ├── user.py                # Consumer dashboard & billing routes
│   └── admin.py               # Admin panel routes
├── utils/
│   ├── __init__.py
│   ├── auth_helpers.py        # Role-based access decorators
│   ├── billing.py             # Configurable slab calculation engine
│   ├── insights.py            # Alerts & saving suggestions engines
│   └── seed.py                # Idempotent demo data seeder
├── static/
│   ├── css/style.css          # Custom blue, white & green design system
│   └── js/
│       ├── main.js            # UI helpers, live preview & simulator
│       └── charts.js          # Reusable Chart.js builders
└── templates/
    ├── base.html              # Public layout
    ├── app_layout.html        # Authenticated sidebar layout
    ├── index.html             # Landing page
    ├── error.html             # Friendly 404/500 pages
    ├── auth/                  # Login, Register, Admin Login
    ├── user/                  # Dashboard, Readings, History, Analytics, Alerts, Tips, Reports, Invoice
    └── admin/                 # Dashboard, Users, Tariffs, Records, Notifications
```

---

## Installation & How to Run

### 1. Open terminal in the project folder
```powershell
cd c:\Users\Lenovo\Desktop\Smart_Electricity_Monitoring
```

### 2. Install dependencies
```powershell
py -m pip install -r requirements.txt
```
*(Or use `python -m pip install -r requirements.txt` if `python` is in your PATH.)*

### 3. Run the application
```powershell
py app.py
```
*(Or double-click `run.bat` on Windows.)*

### 4. Open in browser
- **Home / Landing Page**: http://127.0.0.1:5000/
- **User Login**: http://127.0.0.1:5000/login
- **Admin Login**: http://127.0.0.1:5000/admin/login

---

## Key Validations & Security
- Passwords hashed with `werkzeug.security.generate_password_hash`.
- Role-separated sessions (`login_required` for users, `admin_required` for admins).
- Users can only view, edit, delete, and export their own readings and bills.
- Meter reading validation rejects negative values and `current_reading < previous_reading`.
- Database-level unique constraint prevents duplicate `(user_id, billing_year, billing_month)` records.
- Historical bills store a JSON snapshot of the slab breakdown so future tariff changes never corrupt past invoices.
