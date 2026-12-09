from typing import List, Literal, Optional
from pydantic import BaseModel


class Transaction(BaseModel):
    tx_id: str
    timestamp: float
    user_id: str
    merchant: str
    category: str
    amount: float
    city: str
    country: str
    lat: float
    lon: float
    device_id: str
    # Ground truth metadata from simulator (used solely to compute live Precision/Recall)
    is_simulated_fraud: bool = False
    attack_type: str = "normal"


class FeatureSignals(BaseModel):
    amount_zscore: float
    tx_velocity_60s: int
    geo_speed_kmh: float
    geo_distance_km: float
    new_device: bool
    ml_anomaly_score: float


class ScoredEvent(BaseModel):
    transaction: Transaction
    risk_score: float  # 0 to 100
    decision: Literal["APPROVE", "REVIEW", "BLOCK"]
    signals: FeatureSignals
    reasons: List[str]
    drift_detected: bool
    latency_ms: float
    reviewed_by: Optional[str] = None


class SystemMetrics(BaseModel):
    total_processed: int
    approved_count: int
    review_count: int
    blocked_count: int
    fraud_dollars_saved: float
    avg_latency_ms: float
    tps: float
    precision: float
    recall: float
    drift_alerts: int
    drift_mode_active: bool
    paused: bool
    target_tps: float