"""Deterministic demo data for "Nova Electronics", a fictional regional retailer."""
from __future__ import annotations

import random
from datetime import datetime, timedelta
from pathlib import Path

from .db import connect

PRODUCTS = [
    ("Laptops", "Nova Book 14 Pro", 1199), ("Laptops", "Nova Book 15 Air", 899), ("Laptops", "Titan Gaming 17", 1899),
    ("Laptops", "Nova Book 13 Student", 549), ("Phones", "Orbit X12", 999), ("Phones", "Orbit X12 Mini", 749),
    ("Phones", "Orbit A5", 299), ("Phones", "Orbit A7 Plus", 419), ("Tablets", "Slate 11", 499),
    ("Tablets", "Slate Kids 8", 179), ("Audio", "Pulse Buds Pro", 199), ("Audio", "Pulse Buds Lite", 79),
    ("Audio", "Boom Speaker Max", 249), ("Audio", "Studio Headphones H9", 329), ("Wearables", "Pace Watch 4", 279),
    ("Wearables", "Pace Band 2", 69), ("Accessories", "65W USB-C Charger", 39), ("Accessories", "Power Bank 20000", 49),
    ("Accessories", "Wireless Mouse M3", 29), ("Accessories", "Mechanical Keyboard K8", 119),
    ("Smart Home", "Home Cam 360", 89), ("Smart Home", "Smart Plug Duo", 35), ("Smart Home", "Robot Vacuum R5", 399),
    ("Monitors", "View 27 QHD", 329), ("Monitors", "View 32 4K", 549), ("Gaming", "Arc Controller", 69),
    ("Gaming", "Arc Console S", 449), ("Networking", "Mesh WiFi 6 (3-pack)", 299),
]
FIRST = ["Ahmad", "Sara", "Omar", "Lina", "Yousef", "Huda", "Khaled", "Rana", "Faisal", "Noor", "Tariq", "Maya",
         "Hamza", "Dana", "Ali", "Reem", "Zaid", "Layla", "Sami", "Aya"]
LAST = ["Haddad", "Khoury", "Nasser", "Saleh", "Mansour", "Odeh", "Qasem", "Hijazi", "Barakat", "Zoubi"]
CITIES = ["Amman", "Irbid", "Zarqa", "Aqaba", "Riyadh", "Jeddah", "Dubai", "Doha", "Kuwait City", "Cairo"]
STATUSES = ["delivered"] * 70 + ["shipped"] * 12 + ["pending"] * 8 + ["cancelled"] * 5 + ["returned"] * 5
TICKETS = [
    ("Late delivery", "My order has not arrived after 9 days.", "high"),
    ("Refund request", "I returned the headphones two weeks ago and have no refund yet.", "high"),
    ("Warranty question", "Is the screen covered by warranty if it has dead pixels?", "medium"),
    ("Wrong item", "I received a Pulse Buds Lite instead of Pulse Buds Pro.", "urgent"),
    ("Invoice copy", "Please send me a tax invoice for my last order.", "low"),
    ("Installment plans", "Do you offer installments for the Titan Gaming 17?", "low"),
]


def seed(path: Path, now: datetime | None = None, n_customers: int = 120, n_orders: int = 650) -> None:
    rng = random.Random(42)
    now = now or datetime.now()
    with connect(path) as conn:
        if conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]:
            return  # already seeded
        for i, (cat, name, price) in enumerate(PRODUCTS, 1):
            conn.execute(
                "INSERT INTO products (id, sku, name, category, price, stock) VALUES (?,?,?,?,?,?)",
                (i, f"NV-{cat[:3].upper()}-{i:03d}", name, cat, price, rng.randint(0, 140)),
            )
        emails = []
        for i in range(1, n_customers + 1):
            first, last = rng.choice(FIRST), rng.choice(LAST)
            email = f"{first.lower()}.{last.lower()}{i}@example.com"
            emails.append(email)
            joined = now - timedelta(days=rng.randint(30, 700))
            conn.execute(
                "INSERT INTO customers (id, name, email, city, joined_at) VALUES (?,?,?,?,?)",
                (i, f"{first} {last}", email, rng.choice(CITIES), joined.date().isoformat()),
            )
        # Weights: cheap items sell more often.
        weights = [1 / (p[2] ** 0.5) for p in PRODUCTS]
        for oid in range(1, n_orders + 1):
            # Slight upward trend: recent days are more likely.
            days_ago = int(180 * (rng.random() ** 1.3))
            created = now - timedelta(days=days_ago, hours=rng.randint(0, 23), minutes=rng.randint(0, 59))
            status = rng.choice(STATUSES)
            if days_ago < 3 and status == "delivered":
                status = "pending"
            items = {}
            for _ in range(rng.choice([1, 1, 1, 2, 2, 3])):
                pid = rng.choices(range(1, len(PRODUCTS) + 1), weights=weights)[0]
                items[pid] = items.get(pid, 0) + rng.choice([1, 1, 1, 2])
            total = sum(PRODUCTS[pid - 1][2] * qty for pid, qty in items.items())
            conn.execute(
                "INSERT INTO orders (id, customer_id, status, created_at, total) VALUES (?,?,?,?,?)",
                (oid, rng.randint(1, n_customers), status, created.isoformat(timespec="seconds"), total),
            )
            conn.executemany(
                "INSERT INTO order_items (order_id, product_id, qty, unit_price) VALUES (?,?,?,?)",
                [(oid, pid, qty, PRODUCTS[pid - 1][2]) for pid, qty in items.items()],
            )
        for i in range(18):
            subject, body, prio = TICKETS[i % len(TICKETS)]
            created = now - timedelta(days=rng.randint(0, 20), hours=rng.randint(0, 23))
            conn.execute(
                "INSERT INTO tickets (customer_email, subject, body, priority, status, created_by, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (rng.choice(emails), subject, body, prio, rng.choice(["open", "open", "resolved"]), "seed",
                 created.isoformat(sep=" ", timespec="seconds")),
            )
