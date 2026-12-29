# 🏙️ Dubai Urban Agent Command

**Verifiable Multi-Agent Orchestration Across Power (DEWA), Roads (Salik) & Transit (RTA Metro) with Dual-ROI Optimization and Mandatory UAE Pass Governance**

[![Python 3.11+](https://shields.io)](https://python.org)
[![Next.js](https://shields.io)](https://nextjs.org)
[![LangGraph](https://shields.io)](https://github.io)
[![Cryptography](https://shields.io)](https://cryptography.io)

---

## 🎯 Overview & Strategic Alignment

When compound urban surges strike—such as a major **Dubai Marina waterfront event colliding with a 46°C summer heatwave**—siloed single-agency workflows react too slowly, risking transformer overloads and highway gridlock while static day-before toll hikes penalize local businesses.

**Dubai Urban Agent Command** replaces slow cross-agency phone chains with a **3-second neuro-symbolic control loop** aligned with Dubai's strategic roadmap:
* **Dubai Economic Agenda (D33):** Protects urban productivity and retail continuity while advancing Digital Dubai's **AI Integration Matrix**.
* **Dubai 2040 Urban Master Plan & Net-Zero 2050:** Promotes transit-oriented 20-minute communities by pairing dynamic road pricing with instant RTA Metro frequency boosts and district cooling load-shifts.
* **Sovereign Human-on-the-Loop (HOTL) Governance:** Zero physical or economic switches execute without mandatory **UAE Pass** human authorization and **Ed25519** cryptographic provenance.

---

## 🧠 Neuro-Symbolic Four-Agent Architecture

Only the **Negotiation Agent** uses an LLM to weigh socio-economic trade-offs; perception, forecasting, and civic guardrails run in deterministic Python so hallucinations can never bypass safety limits.

```text
Live Telemetry (2.5s Ambient Pulse)
       │
       ▼
[1. Telemetry Agent] ──(Ed25519 Receipt)──► Detects >85% DEWA Load or >80% Salik Congestion
       │
       ▼
[2. Forecasting Agent] ──(Ed25519 Receipt)─► Projects 60-Min Thermal Trip & Corridor Spillover
       │
       ▼
[3. Negotiation Agent] ──(Ed25519 Receipt)─► LLM (OpenAI / Claude) + 12-Policy Deterministic Fallback
       │                                     Optimizes Business ROI (AED) + Societal ROI (tCO₂ & Mins)
       ▼
[4. Guardrail Agent] ──(Ed25519 Receipt)───► Classifies Risk Tier (ELEVATED_RISK vs. WITHIN_SAFE_BOUNDS)
       │
       ▼
[Mandatory UAE Pass Gate] ─────────────────► LangGraph Checkpoint Pause + Bidirectional Human Sliders
       │
       ▼
[5. Actuation Agent] ──(Ed25519 Receipt)───► 5-Tick Smoothstep Recovery (Red → Amber → Green)
```

### Key Capabilities
* **Live Ambient Digital Twin (`AmbientTwin`):** Streams realistic bounded telemetry fluctuations (`2.5s` interval) across **Dubai Marina**, **Business Bay**, and **Downtown Dubai** in `NOMINAL` mode.
* **Dual-ROI Engine (`roi_metrics.py`):** Computes real-time **Business ROI** (avoided DEWA peak-grid penalties above 85% + net dynamic Salik revenue) alongside **Societal ROI** (avoided `tCO₂` + commuter minutes saved).
* **Bidirectional Human-on-the-Loop Sliders:** Duty directors can moderate any proposed lever up or down within engineering bounds (`6–12 AED` Salik toll, `0–40%` Metro headway cut, `0–45%` district cooling load-shift) with live what-if ROI previews before signing via **UAE Pass**.
* **Tamper-Proof Cryptographic Audit Trail (`signer.py`):** Every A2A handoff and human decision generates a W3C-style JSON-LD receipt (`Ed25519Signature2020`) with a SHA-256 payload hash—verifiable live in the UI and exportable as an offline JSON compliance bundle.

---

## 📁 Repository Structure

```text
urban_planner/
├── backend/
│   ├── app/
│   │   ├── main.py                  # FastAPI server + Server-Sent Events (SSE) stream
│   │   ├── crypto/
│   │   │   └── signer.py            # Ed25519 key registry & JSON-LD receipt signing/verification
│   │   ├── simulation/
│   │   │   ├── dubai_grid.py        # Multi-zone DEWA, Salik & RTA Metro state simulator
│   │   │   ├── roi_metrics.py       # Real-time Business (AED) & Societal (tCO₂/Mins) ROI math
│   │   │   └── ambient.py           # Safe bounded random-walk telemetry pulse in NOMINAL mode
│   │   ├── agents/
│   │   │   ├── state.py             # LangGraph TypedDict state & receipt schema
│   │   │   ├── nodes.py             # Telemetry, Forecasting, Negotiation, Guardrail & Actuation nodes
│   │   │   └── graph.py             # LangGraph StateGraph with mandatory HOTL interrupt checkpoint
│   │   └── data/
│   │       └── dubai_pulse_seed.csv # Seed telemetry across 3 Dubai zones & 6 daily time windows
│   └── requirements.txt
├── frontend/
│   └── src/
│       ├── app/page.tsx             # Tactical Command Center dashboard
│       └── components/
│           ├── DubaiMap.tsx         # Zero-config interactive SVG Dubai tactical radar map
│           ├── ROIScorecard.tsx     # Live Business & Societal ROI + Peak DEWA Load header
│           ├── ReceiptStream.tsx    # Live Ed25519 receipt audit feed + JSON compliance export
│           ├── UAEPassModal.tsx     # Mandatory HOTL approval modal with bidirectional sliders
│           └── DemoControlBar.tsx   # Trigger crisis, verify signatures & reset controls
├── Dubai_Urban_Agent_Command_Pitch.pptx       # 13-slide executive pitch deck
├── Dubai_Urban_Agent_Command_Full_Pitch.mp4   # Narrated pitch & live demo walkthrough video
└── README.md
```

---

## 🚀 Quickstart (Run Locally in 3 Minutes)

### Prerequisites
* **Python 3.11+**
* **Node.js 18+** and `npm`
* *(Optional)* An **OpenAI** or **Anthropic** API key (works 100% offline out-of-the-box with `MOCK_LLM=true` using the built-in 12-policy deterministic optimizer).

### 1. Clone the Repository
```bash
git clone https://github.com<your-username>/<your-repo-name>.git
cd <your-repo-name>
```

### 2. Start the FastAPI Backend (`Port 8000`)
```bash
cd backend
python -m venv venv

# Windows PowerShell:
.\venv\Scripts\Activate.ps1
# macOS / Linux:
# source venv/bin/activate

pip install -r requirements.txt
```

Create a `backend/.env` file (or copy from your local config):
```env
# Set MOCK_LLM=false and add a key for live LLM negotiation, or keep MOCK_LLM=true for instant offline demo
MOCK_LLM=true
OPENAI_API_KEY=your_openai_key_here
OPENAI_MODEL=gpt-4o-mini
```

Run the backend server:
```bash
uvicorn app.main:app --port 8000
```

### 3. Start the Next.js Command Center (`Port 3000`)
Open a second terminal in the repository root:
```bash
cd frontend
npm install
npm run dev
```

Open **[http://localhost:3000](http://localhost:3000)** in a desktop browser (`≥1024px` width to view the full side-by-side map and cryptographic audit terminal).

---

## 🎮 Interactive Demo Walkthrough

1. **Observe Live Baseline (`NOMINAL`):** Confirm the pulsing green `LIVE STREAM · 2.5s` badge and smooth telemetry drift across Dubai Marina, Business Bay, and Downtown Dubai.
2. **Trigger Compound Crisis:** Click **`Trigger: Marina Event + 46°C Heatwave`**. Watch DEWA peak load jump to **94%**, zones turn Crimson Red (`#EF4444`), 4 signed JSON-LD receipts appear on the right, and the **UAE Pass Authorization Modal** open automatically.
3. **Human-on-the-Loop Moderation:** Drag the **Dynamic Salik Toll** slider down from `12.0 AED` to `9.5 AED`—observe the live Dual-ROI recalculation and `Human Moderated` badge.
4. **Sign & Actuate:** Click **`Approve & Sign via UAE Pass`**. Watch the corridors transition smoothly from Red → Amber → Green (`RESOLVED`), realizing **~AED 183k Business ROI**, **28.9 tCO₂ avoided**, and **132k commuter minutes saved**.
5. **Cryptographic Audit & Export:** Click **`Verify All Ed25519 Signatures`** (`6/6 A2A Receipts Cryptographically Verified`) and **`Export Audit Log`** to download the offline JSON-LD compliance bundle.

---

## 🏭 Production Migration Path

| Layer | Prototype Implementation | Production Dubai Deployment |
| :--- | :--- | :--- |
| **Telemetry & Forecasting** | Seed CSV + `AmbientTwin` + physics thermal margins | Live Kafka/REST streams from **DEWA SCADA**, **RTA Salik/GTFS-Realtime**, **NCM Weather**, **TimescaleDB**, and **XGBoost / ST-GNN** models |
| **Actuation & Sunset** | In-memory 5-tick recovery + manual Reset button | Direct M2M APIs to **Salik Tariff/VMS**, **Driverless Metro ATS**, **Empower/Tabreed OpenADR**, plus automated 30-min Green TTL step-down |
| **Identity & Audit** | Ephemeral/PEM Ed25519 keys + simulated modal | Agency-isolated **HSM / Cloud KMS**, official **UAE Pass Signing API**, and append-only **PostgreSQL WORM** audit ledger |
| **LLM & Mapping** | OpenAI/Claude + custom SVG tactical map | Sovereign UAE-hosted LLM (**Jais / Falcon**) + **Deck.gl / Esri ArcGIS Enterprise** with Makani GIS polygons |

---

## 📄 Pitch Assets Included
* **`Dubai_Urban_Agent_Command_Pitch.pptx`:** 13-slide executive presentation covering Dubai D33/2040 alignment, per-agent architecture & security guarantees, production migration complexity, Phase 2 urban levers, and 14 anticipated Judge Q&As.
* **`Dubai_Urban_Agent_Command_Full_Pitch.mp4`:** Full narrated walkthrough combining presentation visuals and live dashboard capture.
