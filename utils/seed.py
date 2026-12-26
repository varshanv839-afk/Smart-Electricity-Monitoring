from datetime import date, datetime, timedelta

from models import Bill, MeterReading, Notification, TariffSlab, User, db
from utils.billing import calculate_bill, default_due_date, generate_bill_number
from utils.insights import evaluate_and_create_alerts


def seed_database():
    """
    Populate the SQLite database with realistic demonstration data if empty.
    Safe to run multiple times (idempotent).
    """
    # 1. Seed default tariff slabs (Karnataka / BESCOM inspired domestic structure)
    if TariffSlab.query.count() == 0:
        slabs = [
            TariffSlab(
                name="Slab 1 – Subsidized",
                min_units=0,
                max_units=100,
                rate_per_unit=3.25,
                fixed_charge=50.0,
                description="Basic domestic consumption up to 100 units/month",
                is_active=True,
            ),
            TariffSlab(
                name="Slab 2 – Standard",
                min_units=100,
                max_units=200,
                rate_per_unit=5.20,
                fixed_charge=65.0,
                description="Moderate household usage between 101 and 200 units",
                is_active=True,
            ),
            TariffSlab(
                name="Slab 3 – High Usage",
                min_units=200,
                max_units=350,
                rate_per_unit=7.10,
                fixed_charge=85.0,
                description="Above-average consumption between 201 and 350 units",
                is_active=True,
            ),
            TariffSlab(
                name="Slab 4 – Peak Domestic",
                min_units=350,
                max_units=None,
                rate_per_unit=8.90,
                fixed_charge=110.0,
                description="High-load domestic usage above 350 units/month",
                is_active=True,
            ),
        ]
        db.session.add_all(slabs)
        db.session.commit()

    # 2. Seed Admin account
    admin = User.query.filter_by(email="admin@smartpower.edu").first()
    if not admin:
        admin = User(
            full_name="System Administrator",
            email="admin@smartpower.edu",
            role="admin",
            meter_number=None,
            phone="9845000001",
            address="Smart Energy Operations Center, Bengaluru",
            monthly_budget_units=0.0,
            is_active=True,
        )
        admin.set_password("admin123")
        db.session.add(admin)
        db.session.commit()

    # 3. Seed Demo Users if no regular users exist
    if User.query.filter_by(role="user").count() == 0:
        demo_users = [
            {
                "full_name": "Aarav Sharma",
                "email": "aarav@demo.com",
                "password": "user123",
                "meter_number": "KA-BLR-10421",
                "phone": "9876543210",
                "address": "42 Indiranagar 2nd Stage, Bengaluru",
                "budget": 300.0,
                "start_reading": 4200.0,
                "monthly_units": [210, 228, 255, 318, 365, 342, 290, 268, 245, 272, 312, 384],
            },
            {
                "full_name": "Priya Nair",
                "email": "priya@demo.com",
                "password": "user123",
                "meter_number": "KA-MYS-20815",
                "phone": "9876501234",
                "address": "18 Kuvempunagar Main Rd, Mysuru",
                "budget": 220.0,
                "start_reading": 2150.0,
                "monthly_units": [135, 148, 162, 185, 210, 198, 174, 160, 152, 168, 182, 195],
            },
            {
                "full_name": "Rohan Kulkarni",
                "email": "rohan@demo.com",
                "password": "user123",
                "meter_number": "KA-HUB-30944",
                "phone": "9845123456",
                "address": "7 Vidyanagar Cross, Hubballi",
                "budget": 350.0,
                "start_reading": 6800.0,
                "monthly_units": [290, 310, 340, 410, 465, 430, 355, 330, 312, 348, 395, 458],
            },
        ]

        # Build the last 12 months ending at Dec 2026
        today = date.today()
        base_year, base_month = today.year, today.month
        periods = []
        for i in range(11, -1, -1):
            y = base_year
            m = base_month - i
            while m <= 0:
                m += 12
                y -= 1
            periods.append((y, m))

        for udata in demo_users:
            user = User(
                full_name=udata["full_name"],
                email=udata["email"],
                role="user",
                meter_number=udata["meter_number"],
                phone=udata["phone"],
                address=udata["address"],
                monthly_budget_units=udata["budget"],
                is_active=True,
            )
            user.set_password(udata["password"])
            db.session.add(user)
            db.session.flush()

            prev = udata["start_reading"]
            for idx, (year, month) in enumerate(periods):
                units = float(udata["monthly_units"][idx])
                curr = prev + units
                reading_day = min(28, 25 if idx < 11 else max(1, today.day - 1))
                r_date = date(year, month, reading_day)

                reading = MeterReading(
                    user_id=user.id,
                    billing_year=year,
                    billing_month=month,
                    reading_date=r_date,
                    previous_reading=prev,
                    current_reading=curr,
                    units_consumed=units,
                    notes="Auto-verified smart meter reading" if idx % 3 == 0 else "Monthly household reading",
                )
                db.session.add(reading)
                db.session.flush()

                calc = calculate_bill(units)
                is_paid = idx < 11  # Mark previous 11 months Paid, latest month Unpaid
                bill = Bill(
                    bill_number=generate_bill_number(year, month, user.id),
                    user_id=user.id,
                    reading_id=reading.id,
                    billing_year=year,
                    billing_month=month,
                    units_consumed=calc["units_consumed"],
                    energy_charge=calc["energy_charge"],
                    fixed_charge=calc["fixed_charge"],
                    tax_amount=calc["tax_amount"],
                    total_amount=calc["total_amount"],
                    slab_breakdown_json=calc["breakdown_json"],
                    status="Paid" if is_paid else "Unpaid",
                    due_date=default_due_date(r_date),
                    generated_at=datetime.combine(r_date, datetime.min.time()) + timedelta(hours=10),
                    paid_at=(
                        datetime.combine(r_date + timedelta(days=6), datetime.min.time())
                        if is_paid
                        else None
                    ),
                )
                db.session.add(bill)
                db.session.flush()

                # Trigger alerts only for the last 2 months so the alerts panel feels fresh
                if idx >= 10:
                    evaluate_and_create_alerts(user, reading, bill)

                prev = curr

        db.session.commit()

    # 4. Seed Admin Broadcast Notifications
    if Notification.query.filter_by(is_system=False).count() == 0:
        broadcasts = [
            Notification(
                title="Updated Tariff Slabs Effective This Quarter",
                message=(
                    "Please review the latest domestic tariff slab rates on your dashboard. "
                    "Keeping monthly usage under 200 units helps maximize subsidized rates."
                ),
                category="info",
                target_user_id=None,
                created_by=admin.id,
                is_system=False,
                is_active=True,
            ),
            Notification(
                title="Monthly Energy Saving Tip: Peak Hours",
                message=(
                    "Shift heavy appliance loads (washing machines, dishwashers, water pumps) "
                    "away from 6 PM – 10 PM evening peak hours to improve grid stability."
                ),
                category="tip",
                target_user_id=None,
                created_by=admin.id,
                is_system=False,
                is_active=True,
            ),
            Notification(
                title="Scheduled Portal Maintenance Notice",
                message=(
                    "Smart Electricity Monitoring services will undergo routine database "
                    "optimization this Sunday from 2:00 AM to 2:30 AM IST."
                ),
                category="billing",
                target_user_id=None,
                created_by=admin.id,
                is_system=False,
                is_active=True,
            ),
        ]
        db.session.add_all(broadcasts)
        db.session.commit()
