# 🛡️ SentinelStream — Real-Time Fraud & Anomaly Radar

**SentinelStream** is a live demo of how a payment company can spot fraud as it happens. Built with **Python**, **FastAPI**, **WebSockets**, and **River**, it generates a stream of simulated card transactions, scores each one for fraud risk in sub-millisecond time, and streams the results to a live Security Operations Center (SOC) dashboard. Anything suspicious can be routed to a **Human-in-the-Loop (HITL)** review queue where an analyst can approve or block it.

It combines three layers of detection:

- **Stateful streaming rules** (impossible travel, 60s card-testing bursts, unrecognized devices, statistical spend outliers)
- **Online machine learning** (`river.anomaly.HalfSpaceTrees`), which scores and learns incrementally from every transaction (`score_one` → `learn_one`) without batch retraining
- **Concept drift detection** (`river.drift.ADWIN`), which detects when overall customer spending patterns shift

Every decision includes plain-English reasons and engineered feature telemetry (XAI) so you can see *why* a transaction was flagged.

---

## ⚙️ How It Works

```text
 simulator.py                 app.py                    engine.py
 ┌────────────┐   queue   ┌────────────┐  process() ┌──────────────┐
 │ fake       │ ────────► │ consumer   │ ─────────► │ scores each  │
 │ customers  │           │ loop       │ ◄───────── │ transaction  │
 │ + attacks  │           └─────┬──────┘  verdict   └──────────────┘
 └────────────┘                 │
                                │ WebSocket (/ws)
                    ┌───────────┴────────────┐
                    ▼                        ▼
             index.html                 review.html
             main dashboard             human review queue
```

1. **Producer (`simulator.py`)**: Places simulated global transactions onto an async queue (`asyncio.Queue`).
2. **Consumer (`app.py`)**: Pulls each transaction off the queue and passes it to the scoring engine.
3. **Engine (`engine.py`)**: Computes stateful features, runs online ML + ADWIN drift detection, and returns a risk score (`0–100`), decision (`APPROVE`, `REVIEW`, `BLOCK`), and human-readable reasons.
4. **Broadcast**: The scored event and live system metrics are pushed over `/ws` to all connected browsers.
5. **Human-in-the-Loop**: If the decision is `REVIEW`, a background task simulates an automated 2FA SMS challenge to the customer while placing the case in the `/review` analyst queue.

---

## 📁 Project Structure

```text
sentinel_stream/
├── app.py             # FastAPI server, async queue pipeline, WebSocket, API & SMS simulation
├── engine.py          # Fraud scoring engine (rules + Welford stats + HalfSpaceTrees + ADWIN)
├── models.py          # Pydantic schemas shared across modules
├── simulator.py       # Multi-city customer profiles, normal traffic & attack injector
├── requirements.txt   # Python dependencies
└── static/
    ├── index.html     # Main live SOC dashboard (Tailwind + Chart.js)
    └── review.html    # Human-in-the-loop review queue with analyst login & overrides
```

> `app.py` expects the two HTML files inside a `static/` directory, so keep that layout intact.

---

## 🚀 Quick Start

**Requirements:** Python 3.10+ and an internet connection (the frontend loads Tailwind CSS and Chart.js from CDNs).

```bash
# 1. (Optional) Create a virtual environment
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Run the server
python app.py
```

Open in your browser:

| Page | URL |
| :--- | :--- |
| **Main SOC Dashboard** | http://localhost:8000 |
| **Human Review Queue** | http://localhost:8000/review |

**Demo Reviewer Credentials** (for `/review`):
- ID `1` / password `1`
- ID `2` / password `2`
- ID `3` / password `3`

---

## 🎮 Try It: A 2-Minute Demo

1. **Watch normal traffic.** Green `APPROVE` rows scroll by across 7 global cities. Use the **Rate** slider (`0.5–15 tx/s`) to adjust speed, or **Pause** to freeze the stream.
2. **Click ⚡ Inject Impossible Travel.** A customer buys something in their home city, then `0.35s` later buys expensive electronics across the globe. Expect a red `BLOCK` row showing the Haversine distance and implied speed (`> 900 km/h`).
3. **Click 🕵️ Inject Account Takeover.** An unrecognized device makes a `$2,800–$6,500` purchase in `Crypto`, `Luxury`, or `Electronics`. Expect a `BLOCK`.
4. **Click 💳 Inject Card-Testing Burst.** Six `$1.00–$4.99` purchases fire in under a second. Expect the later ones to trigger the 60s velocity detector and land in amber `REVIEW`.
5. **Inspect Explainability (XAI).** Click any row in the live table to pin it in the **Decision Explainability** panel and inspect its ML score, Z-score, 60s velocity, geo-speed, and triggered rules.
6. **Click 📈 Toggle Concept Drift (4.5x Surge).** Normal customer spending jumps `4.5×`. Legitimate purchases briefly look anomalous until **ADWIN** fires the Concept Drift alert banner and the online model + baselines adapt.
7. **Click 👨‍💻 Human Review**, log in, expand a `REVIEW` case, and click **Force Approve** or **Force Block**. Your reviewer ID is stamped onto the ticket, and the main dashboard updates instantaneously via WebSockets.

---

## 🧠 How a Transaction Is Scored

The final risk score is the **sum** of the active signals below, clamped to `0–100`:

| Signal | Triggers When | Risk Added |
| :--- | :--- | :--- |
| **Impossible travel** | `> 100 km` from user's last location at implied speed `> 900 km/h` | `+58` |
| **High-velocity burst** | `5+` transactions by the user in `60s` | `+45` |
| **Elevated velocity** | `3–4` transactions by the user in `60s` | `+18` |
| **Spend anomaly** | Amount is `> 4.5σ` above the user's rolling baseline | `+35` |
| **Unusual amount** | Amount is `2.8σ–4.5σ` above the user's rolling baseline | `+18` |
| **Unrecognized device** | Device ID not previously seen for this user (after ≥1 known device) | `+20` |
| **High-risk category on new device** | New device **and** category is `Crypto`, `Luxury`, or `Electronics` **and** amount `> $1,000` | `+22` extra |
| **Online ML outlier** | Half-Space Trees score `> 0.62` adds `(score − 0.55) × 65`; otherwise adds `score × 15` | Variable |

### Decision Thresholds

| Risk Score | Decision | Dashboard Color |
| :--- | :--- | :--- |
| `< 40` | `APPROVE` | Green |
| `40–69.9` | `REVIEW` | Amber |
| `≥ 70` | `BLOCK` | Red |

### Engineering Details Worth Knowing

- **O(1) Per-User Baselines (Welford's Algorithm):** Rolling spend mean and variance are maintained in constant memory per user without storing transaction history. A user needs at least 3 prior non-blocked transactions before spend Z-scores apply.
- **Great-Circle Geo-Velocity:** Distance and travel speed use the Haversine formula between consecutive non-blocked transactions for a user.
- **Online ML (`HalfSpaceTrees`):** 25 trees of height 6 over a sliding window of 250 events, fed 5 features scaled to `[0, 1]` (`amount`, `z_score`, `velocity`, `geo_speed`, `new_device`).
- **Cold-Start Warm-Up:** ML contribution scales linearly over the first 40 transactions so untrained trees don't over-fire, and the simulator pre-seeds 25 normal events on startup.
- **Adversarial Poisoning Guard:** `BLOCK`ed transactions are *never* passed to `hst.learn_one()`, Welford stats, known devices, last location, or `ADWIN`—preventing attackers from poisoning baselines into treating fraud as normal.
- **Concept Drift (`ADWIN`):** Watches non-blocked transaction amounts and flags a drift alert when the macro distribution shifts.
- **Live Precision, Recall & Savings:** Compares engine verdicts (`REVIEW` + `BLOCK` treated as predicted fraud) against the simulator's ground-truth `is_simulated_fraud` flag. **Dollars saved** sums all `BLOCK`ed transaction amounts.

---

## 👨‍💻 The Human Review & SMS Flow

When the engine returns `REVIEW`:

1. The case appears on `/review` with status `⏳ SMS Sent - Awaiting Reply`.
2. An async background task (`simulate_sms_response`) waits `10–60s` and simulates the customer replying to a 2FA text: **85%** reply approve (`APPROVE`), **15%** reply "not me" (`BLOCK`).
3. At any time, a human reviewer can expand a card and click **Force Approve** or **Force Block**, stamping `reviewed_by` with their reviewer ID.
4. **Race-Condition Guard:** When the SMS task wakes up, it checks `if event.reviewed_by is not None` and stands down so the automated bot never overwrites a human decision.
5. Every state change broadcasts an `update` message over `/ws`, keeping `/review` and the main dashboard synchronized.

*(Note: The **📎 Attach Call Transcript** button is a UI placeholder that shows a confirmation alert without uploading a file.)*

---

## 📄 File Reference

| File | Responsibility |
| :--- | :--- |
| **`simulator.py`** | Defines 7 global cities, 8 merchant categories, and 7 user personas. Generates normal traffic (~2.5% organic background attacks) and on-demand injections: `impossible_travel` (home tx → distant `$950–$2,400` electronics tx `0.35s` later), `card_testing` (six `$1.00–$4.99` txs `0.12s` apart), and `account_takeover` (`$2,800–$6,500` high-risk tx on an unknown device). Supports pause, rate (`0.5–15 tx/s`), and `4.5×` drift mode. |
| **`engine.py`** | `FraudDetectionEngine.process()` converts a `Transaction` into a `ScoredEvent`, computing signals, risk score, XAI reasons, model updates, latency, throughput, and live precision/recall. |
| **`models.py`** | Pydantic schemas: `Transaction`, `FeatureSignals`, `ScoredEvent` (including `reviewed_by`), and `SystemMetrics`. |
| **`app.py`** | FastAPI server managing the lifespan producer/consumer tasks, WebSocket broadcast pool, in-memory `event_cache`, SMS simulator, and REST endpoints. |
| **`static/index.html`** | Main SOC dashboard: KPI cards, attack injector toolbar, live 60-event risk chart, 40-row live table, and XAI inspector. |
| **`static/review.html`** | Reviewer login overlay, pending review queue, expandable manual override controls, and backlog loader. |

---

## 🔌 API & WebSocket Reference

| Method | Path | Purpose |
| :--- | :--- | :--- |
| `GET` | `/` | Main SOC dashboard (`static/index.html`) |
| `GET` | `/review` | Human review queue (`static/review.html`) |
| `WS` | `/ws` | Real-time stream of events, updates, and metrics |
| `POST` | `/api/inject/{attack_type}` | Inject `impossible_travel`, `card_testing`, or `account_takeover` |
| `POST` | `/api/drift` | Toggle `4.5×` concept-drift spending surge |
| `POST` | `/api/pause` | Pause or resume the transaction stream |
| `POST` | `/api/speed` | Set target rate: `{"tps": 5}` (clamped to `0.5–15.0`) |
| `GET` | `/api/pending_reviews` | List cached events with `risk_score >= 40` (newest first) |
| `POST` | `/api/manual_override` | Human decision: `{"tx_id": "...", "action": "APPROVE" \| "BLOCK", "reviewer_id": "1"}` |
| `POST` | `/api/resolve_review` | Programmatic resolution without stamping `reviewed_by` (unused by UI) |

**WebSocket JSON Payloads** (all include a `metrics` object):
- `metrics`: Sent on initial connection and after control changes (`pause`, `drift`, `speed`).
- `event`: A newly scored transaction from the stream.
- `update`: A decision update on an existing transaction (SMS reply or manual override).

---

## ⚠️ Known Limitations

This is a single-process portfolio/demo application, not production banking software:

1. **Client-side demo login:** Reviewer accounts (`1`/`1`, `2`/`2`, `3`/`3`) are hard-coded in `review.html`, and `/api/manual_override` has no server-side auth checks.
2. **KPI counters do not recalculate on overrides:** When an SMS reply or reviewer overrides a transaction, the row and card update across UIs, but aggregate KPI counters (approved/review/blocked counts, `$ saved`, precision/recall) continue to reflect the engine's initial verdict.
3. **Duplicate cards/sockets in `review.html`:** The bottom of `review.html` calls `loadBacklog(); connectWS();` on page load *and* again inside `login()`, creating duplicate cards and two WebSocket connections. Removing those two final lines fixes it.
4. **Backlog includes already-blocked events:** `/api/pending_reviews` filters by `risk_score >= 40`, so `BLOCK`ed (`70+`) events also appear in the review backlog rather than only `REVIEW` (`40–69.9`) events.
5. **Hard-coded `ws://` in `review.html`:** Unlike `index.html` (which switches to `wss://` on HTTPS), `review.html` hard-codes `ws://` and will fail over HTTPS.
6. **In-memory state only:** Restarting resets all models, user baselines, and `event_cache` (which grows unbounded while running).
7. **CDN dependency:** Requires internet access to load Tailwind CSS and Chart.js.

---

## 📈 Production Scaling Roadmap

To evolve SentinelStream into a distributed production architecture:
- **Durable Event Bus:** Replace the in-process `asyncio.Queue` with **Apache Kafka** or **Redpanda**.
- **Shared Feature Store & Cache:** Externalize `UserState` (Welford stats, sliding windows, last coordinates) and `event_cache` into **Redis** so multiple stateless scoring workers can scale horizontally.
- **Persistent Audit Trail & Auth:** Store analyst overrides, call transcripts, and JWT/RBAC session data in **PostgreSQL**.
- **Real 2FA Webhooks:** Replace `simulate_sms_response` with an async webhook integration (e.g., **Twilio**) to handle real customer SMS confirmations.

---

## 🛠️ Tech Stack

- **Backend:** Python, FastAPI, Uvicorn, Pydantic, `asyncio`
- **Streaming ML & Drift:** [River](https://riverml.xyz) (`HalfSpaceTrees`, `ADWIN`)
- **Frontend:** Vanilla HTML/JavaScript, Tailwind CSS, Chart.js
- **Transport:** WebSockets (live stream) & REST (controls/overrides)