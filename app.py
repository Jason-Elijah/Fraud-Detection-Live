import asyncio
import random
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Set

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel

from engine import FraudDetectionEngine
from models import SystemMetrics
from simulator import StreamSimulator

STATIC_DIR = Path(__file__).parent / "static"

tx_queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
engine = FraudDetectionEngine()
simulator = StreamSimulator(tx_queue)
connected_clients: Set[WebSocket] = set()
event_cache = {}


def get_metrics() -> SystemMetrics:
    precision, recall = engine.precision_recall()
    return SystemMetrics(
        total_processed=engine.total_processed,
        approved_count=engine.approved_count,
        review_count=engine.review_count,
        blocked_count=engine.blocked_count,
        fraud_dollars_saved=round(engine.fraud_dollars_saved, 2),
        avg_latency_ms=engine.avg_latency_ms(),
        tps=engine.current_tps(),
        precision=precision,
        recall=recall,
        drift_alerts=engine.drift_alerts,
        drift_mode_active=simulator.drift_mode,
        paused=simulator.paused,
        target_tps=simulator.target_tps,
    )


async def broadcast(payload: dict) -> None:
    stale = []
    for ws in connected_clients:
        try:
            await ws.send_json(payload)
        except Exception:
            stale.append(ws)
    for ws in stale:
        connected_clients.discard(ws)


async def stream_consumer() -> None:
    while True:
        tx = await tx_queue.get()
        scored = engine.process(tx)
        
        # Save to cache
        event_cache[tx.tx_id] = scored 
        
        # --- NEW: Trigger the automated SMS simulation ---
        if scored.decision == "REVIEW":
            asyncio.create_task(simulate_sms_response(tx.tx_id))
        # ------------------------------------------------
        
        metrics = get_metrics()
        await broadcast(
            {
                "type": "event",
                "event": scored.model_dump(),
                "metrics": metrics.model_dump(),
            }
        )
        tx_queue.task_done()

async def simulate_sms_response(tx_id: str):
    # Wait a random amount of time (between 10 and 60 seconds)
    # (I put 10 seconds instead of a full minute so you don't get bored testing!)
    delay = random.randint(10, 60)
    await asyncio.sleep(delay)
    
    if tx_id in event_cache:
        event = event_cache[tx_id]
        
        # --- THE PROTECTION GUARD ---
        # If the human reviewer has already clicked "Force Approve" or "Force Block",
        # the bot wakes up, sees the human's signature, and goes back to sleep.
        if event.reviewed_by is not None:
            return
            
        # 85% chance the user says "1 (Approve)", 15% chance they say "2 (Not me)"
        action = "APPROVE" if random.random() < 0.85 else "BLOCK"
        
        # Update the decision in memory
        event.decision = action
        
        # Broadcast the update to the review page and main dashboard
        await broadcast({
            "type": "update",
            "event": event.model_dump(),
            "metrics": get_metrics().model_dump()
        })


@asynccontextmanager
async def lifespan(app: FastAPI):
    producer_task = asyncio.create_task(simulator.run())
    consumer_task = asyncio.create_task(stream_consumer())
    yield
    producer_task.cancel()
    consumer_task.cancel()


app = FastAPI(title="SentinelStream", lifespan=lifespan)


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    connected_clients.add(ws)
    try:
        await ws.send_json({"type": "metrics", "metrics": get_metrics().model_dump()})
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        connected_clients.discard(ws)


@app.post("/api/inject/{attack_type}")
async def inject_attack(attack_type: str):
    if attack_type not in ("impossible_travel", "card_testing", "account_takeover"):
        return {"status": "invalid attack type"}
    asyncio.create_task(simulator.inject_attack(attack_type))
    return {"status": "injected", "attack_type": attack_type}


@app.post("/api/drift")
async def toggle_drift():
    simulator.drift_mode = not simulator.drift_mode
    await broadcast({"type": "metrics", "metrics": get_metrics().model_dump()})
    return {"drift_mode_active": simulator.drift_mode}


@app.post("/api/pause")
async def toggle_pause():
    simulator.paused = not simulator.paused
    await broadcast({"type": "metrics", "metrics": get_metrics().model_dump()})
    return {"paused": simulator.paused}


class SpeedPayload(BaseModel):
    tps: float


@app.post("/api/speed")
async def set_speed(body: SpeedPayload):
    simulator.target_tps = max(0.5, min(15.0, body.tps))
    await broadcast({"type": "metrics", "metrics": get_metrics().model_dump()})
    return {"target_tps": simulator.target_tps}

# 1. Serve the new review page
@app.get("/review")
async def review_page():
    return FileResponse(STATIC_DIR / "review.html")

# 2. Handle the human's decision
class ReviewDecision(BaseModel):
    tx_id: str
    action: str # "APPROVE" or "BLOCK"

@app.get("/api/pending_reviews")
async def get_pending_reviews():
    # Look through our cache and find anything still stuck in REVIEW
    pending = [ev.model_dump() for ev in event_cache.values() if ev.risk_score >= 40]
    # Return the newest ones first
    pending.reverse()
    return pending

@app.post("/api/resolve_review")
async def resolve_review(payload: ReviewDecision):
    if payload.tx_id in event_cache:
        event = event_cache[payload.tx_id]
        
        # Update the decision
        event.decision = payload.action 
        
        # Broadcast the updated event to ALL connected clients
        await broadcast({
            "type": "update",
            "event": event.model_dump(),
            "metrics": get_metrics().model_dump()
        })
        return {"status": "success"}
    return {"status": "not found"}

class ManualOverride(BaseModel):
    tx_id: str
    action: str
    reviewer_id: str

@app.post("/api/manual_override")
async def manual_override(payload: ManualOverride):
    if payload.tx_id in event_cache:
        event = event_cache[payload.tx_id]
        # Update decision and stamp the reviewer's digital signature
        event.decision = payload.action
        event.reviewed_by = payload.reviewer_id 
        
        await broadcast({
            "type": "update",
            "event": event.model_dump(),
            "metrics": get_metrics().model_dump()
        })
        return {"status": "success"}
    return {"status": "not found"}

if __name__ == "__main__":
    import uvicorn
    
    # Add these print statements!
    print("\n" + "="*50)
    print("🚀 MAIN DASHBOARD:  http://localhost:8000")
    print("👨‍💻 HUMAN REVIEW:  http://localhost:8000/review")
    print("="*50 + "\n")
    
    uvicorn.run("app:app", host="0.0.0.0", port=8000, reload=False)