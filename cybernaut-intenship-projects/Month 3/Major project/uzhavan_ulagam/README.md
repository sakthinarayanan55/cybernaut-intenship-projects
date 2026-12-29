# உழவன் உலகம் (Uzhavan Ulagam)

Direct farm-to-buyer vegetable marketplace, automatic expiry-to-waste sorting, animal farm feed requests, natural manure trading, and unified live transport tracking — built with **Django 5.2 LTS** (College SRS 12).

---

## Features
- **Direct Selling (Farmer & Buyer)**: Farmers list vegetables with Grade A/B/C, quantity in kg, **their own price per kg**, and optional real photo upload (compressed client-side & stored safely in PostgreSQL — zero server disk writes!). Buyers and other roles browse, filter (veg, grade, price, village, sort), toggle `₹/kg ↔ ₹/quintal`, and book stock atomically.
- **Auto-Expiry to Waste Store**: Tomato expires in **36 hours** (editable per vegetable in Django Admin). Unsold `available_qty_kg` moves automatically to `WasteLot` (idempotent, transaction-safe); sold/reserved stock is never moved. Backup daily cron at `/api/cron/expire/` secured by `CRON_SECRET`.
- **Waste Sorting & Animal Farms**: Waste Manager sorts lots as **Feed-safe** (selecting suitable animals: poultry/goat/cattle/duck) or **Compost only** (strictly blocked from animal feed on the server).
- **Natural Manure Market**: Animal Farm Owners list organic manure (cattle, poultry, goat, duck, vermicompost) with own price and optional photo upload. Farmers and other roles order it using the same stock/order/transport rules.
- **Unified Transport & Live Map**: One `Trip` model shared across vegetable, waste, and manure deliveries. Public **Transport Directory** (`/transport/`) shows all active transporters, demo contact numbers, vehicles, and live locations on a **bundled Leaflet + OpenStreetMap** map (with CARTO tile fallback). Private Trip page adds **Send Live GPS** and **`Simulate trip`** demo movement.
- **Bilingual (English + தமிழ்) & Dark Mode**: Every page has EN/தமிழ் switch (compiled `django.mo` committed for Vercel) and sun/moon Dark Mode toggle with zero white flash on load. Each section preserves its visual identity (**Market**: green/linen/black; **Waste**: dark green/black; **Animal Farm**: royal maroon/gold).
- **Security & Consistency**: Django auth + password hashing, CSRF, object-level authorization (`403` + audit log), `transaction.atomic()` + `select_for_update()`, idempotency keys against double clicks, DB CheckConstraints (no negative stock/price, exactly one Trip target), safe error pages (`403`, `404`, `500`), and fake demo data only.

---

## Local Setup

```powershell
cd uzhavan_ulagam
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt

# Copy .env.example -> .env and set values (or run locally with DJANGO_DEBUG=True)
copy .env.example .env
set DJANGO_DEBUG=True

python scripts/build_translations.py
python manage.py migrate
python manage.py seed_demo
python manage.py runserver
```

Open `http://127.0.0.1:8000`.

### Demo Logins (Password: `Demo@Uzhavan2026`)
| Role | Username | Demo Area | Demo Contact |
|---|---|---|---|
| Farmer | `farmer_kumar` | Thondamuthur Village | `98765-10001` |
| Farmer | `farmer_malar` | Pollachi North | `98765-10002` |
| Buyer | `buyer_karthik` | Gandhipuram Market | `98765-20001` |
| Buyer | `buyer_divya` | RS Puram Point | `98765-20002` |
| Transporter | `transporter_ravi` | Ukkadam Hub | `98765-30001` |
| Transporter | `transporter_siva` | Singanallur Hub | `98765-30002` |
| Waste Manager | `waste_selvam` | Vellalore Waste Store | `98765-40001` |
| Animal Farm (Cattle) | `farm_anitha` | Kinathukadavu Farm | `98765-50001` |
| Animal Farm (Poultry) | `farm_murugan` | Annur Poultry Point | `98765-50002` |
| Admin | `admin_uu` | Central Office | `98765-00001` |

---

## Deploy on Vercel + Neon PostgreSQL
1. Push this folder (`uzhavan_ulagam/`) as a GitHub repository.
2. Import the repo in **Vercel** (Vercel natively detects `manage.py`, `wsgi.py`, runs `collectstatic`, and serves static files from its CDN).
3. Add **Neon PostgreSQL** from the **Vercel Marketplace** — this injects `DATABASE_URL` / `POSTGRES_URL`.
4. Set Environment Variables in Vercel Project Settings:
   - `DJANGO_DEBUG=False`
   - `DJANGO_SECRET_KEY=<long-random-secret>`
   - `DJANGO_ALLOWED_HOSTS=.vercel.app`
   - `DJANGO_CSRF_TRUSTED_ORIGINS=https://*.vercel.app`
   - `CRON_SECRET=<random-secret>` (used by `vercel.json` daily cron `/api/cron/expire/`)
5. Run migrations and seed once against Neon from your terminal:
   ```bash
   DATABASE_URL="postgresql://..." python manage.py migrate
   DATABASE_URL="postgresql://..." python manage.py seed_demo
   ```

---

## Running Automated Tests
```powershell
set DJANGO_DEBUG=True
python scripts/build_translations.py --check
python manage.py test tests -v 2
```
Latest verified run: **24/24 tests OK**, **522 Tamil entries verified**.

---

## Two-Browser Live Demo Script (3 Updates)
1. **Browser A**: Log in as `buyer_karthik`, open `/market/`, book `10 kg` from `farmer_kumar`'s Tomato listing. Note the live `Updated: HH:MM:SS` indicator.
2. **Browser B**: Log in as `farmer_kumar`, open `/market/orders/` — within 5–10s the alert badge increments. Click **Accept Order** → **Assign Transporter** (`TN-01-UU-1001`).
3. **Browser A + B**: Log in as `transporter_ravi`, open the Trip's **Live Map** and click **Simulate trip** (then **Mark Picked up → Start Transit → Mark Delivered**). Both browsers track status and truck marker updates every 5 seconds.

---

## Page / Route Map
- `/` — Landing page (hero search, KPIs, filter chips, `₹/kg ↔ ₹/quintal` toggle, 4-column photo cards)
- `/explore/` — Shared hub linking Market, Waste Store, Manure Market, and Transport
- `/login/`, `/register/`, `/logout/` — Split-screen auth & demo quick-fill
- `/dashboard/` — Role redirect to `/dashboard/farmer|buyer|transporter|waste-manager|farm-owner|admin/`
- `/market/` — Browse & filter vegetable listings
- `/market/listings/new/`, `/market/my-listings/`, `/market/listings/<id>/`, `/market/listings/<id>/edit/`, `/market/listings/<id>/delete/`
- `/market/orders/`, `/market/orders/<id>/`, `/market/orders/<id>/action/`, `/market/orders/<id>/review/`
- `/market/prices/` — Daily Market Price Board (live Min / Avg / Max CSS bar chart)
- `/market/meat-animals/` — Dedicated Meat, Eggs & Live Animals showcase
- `/irrigation/` — Strictly **Farmer-only** Land Area, Live Weather (Open-Meteo), Water Motors (ON/OFF), & Crop Cultivations
- `/payments/checkout/<tx_type>/<id>/`, `/payments/history/`, `/payments/invoices/`, `/payments/invoices/<id>/pdf/`
- `/reports/export/<farmer_sales|waste_lots|admin_revenue>/` — Role-scoped UTF-8 BOM CSV exports (Excel + Tamil friendly)
- `/waste/`, `/waste/lots/<id>/`, `/waste/requests/`, `/waste/requests/<id>/action/`
- `/waste/manure/`, `/waste/manure/new/`, `/waste/manure/<id>/`, `/waste/manure/orders/`, `/waste/manure/orders/<id>/action/`
- `/transport/` — Public Transport Directory + 4-slide Photo & Google Maps showcase + direct Vehicle Bookings
- `/transport/trips/`, `/transport/vehicles/add/`, `/transport/vehicles/<id>/book/`, `/transport/bookings/`
- `/profile/`, `/dashboard/admin/vendors/`, `/notifications/`, `/audit-logs/` (Admin), `/admin/` (Django Admin)
- `/api/poll/` (5s JSON polling + idempotent expiry), `/api/assistant/` (Uzhavan Mini AI EN/TA/Tanglish), `/api/cron/expire/` (daily Vercel Cron)
