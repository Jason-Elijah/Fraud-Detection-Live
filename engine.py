import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional, Set, Tuple

from river import anomaly, drift

from models import FeatureSignals, ScoredEvent, Transaction


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two coordinates in kilometers."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


@dataclass
class UserState:
    # Welford's online algorithm state for O(1) mean & std deviation
    tx_count: int = 0
    mean_amount: float = 0.0
    m2_amount: float = 0.0

    # Sliding window of recent timestamps (for 60s velocity checks)
    recent_timestamps: Deque[float] = field(default_factory=deque)

    # Last known geolocation for impossible-travel checks
    last_lat: Optional[float] = None
    last_lon: Optional[float] = None
    last_timestamp: Optional[float] = None
    last_city: Optional[str] = None

    # Known device fingerprints
    known_devices: Set[str] = field(default_factory=set)

    def update_amount_stats(self, amount: float) -> float:
        """Compute Z-score against prior history, then update Welford stats."""
        if self.tx_count >= 3:
            variance = self.m2_amount / (self.tx_count - 1)
            std = math.sqrt(max(variance, 1e-6))
            z_score = (amount - self.mean_amount) / max(std, 5.0)
        else:
            z_score = 0.0

        self.tx_count += 1
        delta = amount - self.mean_amount
        self.mean_amount += delta / self.tx_count
        delta2 = amount - self.mean_amount
        self.m2_amount += delta * delta2
        return z_score


class FraudDetectionEngine:
    def __init__(self) -> None:
        self.users: Dict[str, UserState] = {}

        # Online ML: Half-Space Trees (Streaming Isolation Forest)
        # Expects features bounded in [0, 1]
        self.hst = anomaly.HalfSpaceTrees(
            n_trees=25,
            height=6,
            window_size=250,
            seed=42,
        )

        # Online Concept Drift Detector: ADWIN (Adaptive Windowing)
        self.adwin = drift.ADWIN(delta=0.002, clock=1)

        # Live operational & evaluation metrics
        self.total_processed = 0
        self.approved_count = 0
        self.review_count = 0
        self.blocked_count = 0
        self.fraud_dollars_saved = 0.0
        self.drift_alerts = 0
        self.latency_window: Deque[float] = deque(maxlen=100)
        self.event_timestamps: Deque[float] = deque(maxlen=200)

        # Confusion matrix against simulated ground truth
        self.tp = 0
        self.fp = 0
        self.tn = 0
        self.fn = 0

    def process(self, tx: Transaction) -> ScoredEvent:
        t0 = time.perf_counter()

        user = self.users.setdefault(tx.user_id, UserState())

        # 1. Sliding Window Velocity (last 60 seconds)
        cutoff = tx.timestamp - 60.0
        while user.recent_timestamps and user.recent_timestamps[0] < cutoff:
            user.recent_timestamps.popleft()
        user.recent_timestamps.append(tx.timestamp)
        velocity_60s = len(user.recent_timestamps)

        # 2. Geo-Velocity (Impossible Travel)
        geo_dist_km = 0.0
        geo_speed_kmh = 0.0
        prev_city = user.last_city
        if (
            user.last_lat is not None
            and user.last_lon is not None
            and user.last_timestamp is not None
        ):
            geo_dist_km = haversine_km(user.last_lat, user.last_lon, tx.lat, tx.lon)
            dt_hours = max((tx.timestamp - user.last_timestamp) / 3600.0, 1e-4)
            geo_speed_kmh = geo_dist_km / dt_hours

        # 3. Device Fingerprinting
        is_new_device = (
            len(user.known_devices) > 0 and tx.device_id not in user.known_devices
        )

        # 4. Online Z-Score (computed BEFORE updating stats if blatant anomaly)
        if user.tx_count >= 3:
            variance = user.m2_amount / (user.tx_count - 1)
            std = math.sqrt(max(variance, 1e-6))
            z_score = (tx.amount - user.mean_amount) / max(std, 10.0)
        else:
            z_score = 0.0

        # 5. Normalize features to [0, 1] for River HalfSpaceTrees
        ml_features = {
            "amount": min(1.0, tx.amount / 2500.0),
            "z_score": min(1.0, max(0.0, abs(z_score)) / 8.0),
            "velocity": min(1.0, velocity_60s / 10.0),
            "geo_speed": min(1.0, geo_speed_kmh / 1500.0),
            "new_device": 1.0 if is_new_device else 0.0,
        }

        raw_ml_score = float(self.hst.score_one(ml_features))
        # Smooth warm-up weight so initial cold-start trees don't over-fire
        warmup_factor = min(1.0, self.total_processed / 40.0)
        ml_score = raw_ml_score * warmup_factor

        # 6. Hybrid Risk Scoring + Explainability (XAI)
        risk = 0.0
        reasons: List[str] = []

        # Geo-velocity signal
        if geo_dist_km > 100.0 and geo_speed_kmh > 900.0:
            risk += 58.0
            reasons.append(
                f"Impossible Travel: {prev_city} → {tx.city} ({geo_dist_km:,.0f} km @ {geo_speed_kmh:,.0f} km/h)"
            )

        # Card-testing / velocity burst signal
        if velocity_60s >= 5:
            risk += 45.0
            reasons.append(f"High-Velocity Burst: {velocity_60s} tx in 60s")
        elif velocity_60s >= 3:
            risk += 18.0
            reasons.append(f"Elevated Velocity: {velocity_60s} tx in 60s")

        # Statistical spend outlier
        if z_score > 4.5:
            risk += 35.0
            reasons.append(f"Spend Anomaly: +{z_score:.1f}σ above user baseline")
        elif z_score > 2.8:
            risk += 18.0
            reasons.append(f"Unusual Amount: +{z_score:.1f}σ above user baseline")

        # Unknown device + elevated spend or high-risk category
        if is_new_device:
            risk += 20.0
            reasons.append(f"Unrecognized Device ({tx.device_id})")
            if tx.category in ("Crypto", "Luxury", "Electronics") and tx.amount > 1000:
                risk += 22.0
                reasons.append(f"High-Risk Category ({tx.category}) on new device")

        # Online ML contribution (HalfSpaceTrees)
        if ml_score > 0.62:
            ml_boost = (ml_score - 0.55) * 65.0
            risk += ml_boost
            reasons.append(f"Online ML Outlier (HST Score: {ml_score:.2f})")
        else:
            risk += ml_score * 15.0

        risk_score = round(min(100.0, max(0.0, risk)), 1)

        if risk_score >= 70.0:
            decision = "BLOCK"
            self.blocked_count += 1
            self.fraud_dollars_saved += tx.amount
        elif risk_score >= 40.0:
            decision = "REVIEW"
            self.review_count += 1
        else:
            decision = "APPROVE"
            self.approved_count += 1

        if not reasons:
            reasons.append("Within normal behavioral & statistical profile")

        # 7. Online Model Learning & State Update (Poisoning Guard!)
        # Only let the ML model & user baseline learn from non-blocked events
        drift_detected = False
        if decision != "BLOCK":
            self.hst.learn_one(ml_features)
            user.update_amount_stats(tx.amount)
            user.known_devices.add(tx.device_id)
            user.last_lat = tx.lat
            user.last_lon = tx.lon
            user.last_timestamp = tx.timestamp
            user.last_city = tx.city

            # Feed ADWIN to monitor macro distribution shift (Concept Drift)
            self.adwin.update(tx.amount)
            if self.adwin.drift_detected:
                drift_detected = True
                self.drift_alerts += 1

        # 8. Metrics & Latency Accounting
        self.total_processed += 1
        predicted_fraud = decision in ("BLOCK", "REVIEW")
        if predicted_fraud and tx.is_simulated_fraud:
            self.tp += 1
        elif predicted_fraud and not tx.is_simulated_fraud:
            self.fp += 1
        elif not predicted_fraud and tx.is_simulated_fraud:
            self.fn += 1
        else:
            self.tn += 1

        latency_ms = (time.perf_counter() - t0) * 1000.0
        self.latency_window.append(latency_ms)
        self.event_timestamps.append(time.time())

        return ScoredEvent(
            transaction=tx,
            risk_score=risk_score,
            decision=decision,
            signals=FeatureSignals(
                amount_zscore=round(z_score, 2),
                tx_velocity_60s=velocity_60s,
                geo_speed_kmh=round(geo_speed_kmh, 1),
                geo_distance_km=round(geo_dist_km, 1),
                new_device=is_new_device,
                ml_anomaly_score=round(ml_score, 3),
            ),
            reasons=reasons,
            drift_detected=drift_detected,
            latency_ms=round(latency_ms, 3),
        )

    def current_tps(self) -> float:
        now = time.time()
        recent = [t for t in self.event_timestamps if now - t <= 3.0]
        return round(len(recent) / 3.0, 1)

    def precision_recall(self) -> Tuple[float, float]:
        precision = self.tp / (self.tp + self.fp) if (self.tp + self.fp) > 0 else 1.0
        recall = self.tp / (self.tp + self.fn) if (self.tp + self.fn) > 0 else 1.0
        return round(precision * 100, 1), round(recall * 100, 1)

    def avg_latency_ms(self) -> float:
        if not self.latency_window:
            return 0.0
        return round(sum(self.latency_window) / len(self.latency_window), 3)