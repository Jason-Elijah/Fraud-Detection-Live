import asyncio
import random
import time
import uuid
from dataclasses import dataclass
from typing import Dict, List, Tuple

from models import Transaction


@dataclass
class City:
    name: str
    country: str
    lat: float
    lon: float


CITIES: Dict[str, City] = {
    "Singapore": City("Singapore", "SG", 1.3521, 103.8198),
    "London": City("London", "UK", 51.5072, -0.1276),
    "New York": City("New York", "US", 40.7128, -74.0060),
    "Tokyo": City("Tokyo", "JP", 35.6762, 139.6503),
    "Sydney": City("Sydney", "AU", -33.8688, 151.2093),
    "Berlin": City("Berlin", "DE", 52.5200, 13.4050),
    "Toronto": City("Toronto", "CA", 43.6532, -79.3832),
}

MERCHANTS: Dict[str, List[str]] = {
    "Groceries": ["Cold Storage", "Whole Foods", "Tesco Express", "Meidi-Ya"],
    "Coffee": ["Starbucks", "Blue Bottle", "Flash Coffee", "Pret A Manger"],
    "Dining": ["Din Tai Fung", "Shake Shack", "Wagamama", "Nando's"],
    "Transport": ["Grab", "Uber", "TfL London", "Suica Rail"],
    "Retail": ["Uniqlo", "Apple Store", "Target", "Zara"],
    "Electronics": ["Best Buy", "Challenger", "B&H Photo"],
    "Luxury": ["Louis Vuitton", "Rolex Boutique", "Selfridges"],
    "Crypto": ["Coinbase Prime", "Kraken Direct", "MoonPay"],
}

USER_PROFILES = [
    {"user_id": "usr_alice", "city": "Singapore", "mean": 42.0, "std": 18.0, "device": "dev_iphone_881a"},
    {"user_id": "usr_marcus", "city": "New York", "mean": 68.0, "std": 25.0, "device": "dev_pixel_402b"},
    {"user_id": "usr_claire", "city": "London", "mean": 55.0, "std": 20.0, "device": "dev_mac_910c"},
    {"user_id": "usr_kenji", "city": "Tokyo", "mean": 38.0, "std": 15.0, "device": "dev_sony_114d"},
    {"user_id": "usr_elena", "city": "Berlin", "mean": 49.0, "std": 19.0, "device": "dev_iphone_553e"},
    {"user_id": "usr_liam", "city": "Sydney", "mean": 62.0, "std": 22.0, "device": "dev_samsung_772f"},
    {"user_id": "usr_priya", "city": "Toronto", "mean": 51.0, "std": 17.0, "device": "dev_iphone_309g"},
]


class StreamSimulator:
    def __init__(self, queue: asyncio.Queue) -> None:
        self.queue = queue
        self.target_tps: float = 3.0
        self.paused: bool = False
        self.drift_mode: bool = False

    def _jitter_coords(self, city: City) -> Tuple[float, float]:
        return (
            city.lat + random.uniform(-0.04, 0.04),
            city.lon + random.uniform(-0.04, 0.04),
        )

    def _make_normal_tx(self, profile: dict = None) -> Transaction:
        p = profile or random.choice(USER_PROFILES)
        city = CITIES[p["city"]]
        lat, lon = self._jitter_coords(city)

        category = random.choice(["Groceries", "Coffee", "Dining", "Transport", "Retail"])
        merchant = random.choice(MERCHANTS[category])

        # During Concept Drift mode, normal consumer spending shifts significantly upward
        multiplier = 4.5 if self.drift_mode else 1.0
        amount = max(2.50, random.gauss(p["mean"] * multiplier, p["std"] * multiplier))

        return Transaction(
            tx_id=f"tx_{uuid.uuid4().hex[:10]}",
            timestamp=time.time(),
            user_id=p["user_id"],
            merchant=merchant,
            category=category,
            amount=round(amount, 2),
            city=city.name,
            country=city.country,
            lat=lat,
            lon=lon,
            device_id=p["device"],
            is_simulated_fraud=False,
            attack_type="normal",
        )

    async def inject_attack(self, attack_type: str) -> None:
        profile = random.choice(USER_PROFILES)
        home_city = CITIES[profile["city"]]

        if attack_type == "impossible_travel":
            # Step 1: Legitimate purchase in home city
            tx1 = self._make_normal_tx(profile)
            await self.queue.put(tx1)
            await asyncio.sleep(0.35)

            # Step 2: Purchase thousands of km away seconds later
            far_cities = [c for name, c in CITIES.items() if name != home_city.name]
            target_city = random.choice(far_cities)
            tx2 = Transaction(
                tx_id=f"tx_{uuid.uuid4().hex[:10]}",
                timestamp=time.time(),
                user_id=profile["user_id"],
                merchant=random.choice(MERCHANTS["Electronics"]),
                category="Electronics",
                amount=round(random.uniform(950.0, 2400.0), 2),
                city=target_city.name,
                country=target_city.country,
                lat=target_city.lat,
                lon=target_city.lon,
                device_id=profile["device"],
                is_simulated_fraud=True,
                attack_type="impossible_travel",
            )
            await self.queue.put(tx2)

        elif attack_type == "card_testing":
            # Rapid micro-transaction burst to test stolen card validity
            for _ in range(6):
                tx = Transaction(
                    tx_id=f"tx_{uuid.uuid4().hex[:10]}",
                    timestamp=time.time(),
                    user_id=profile["user_id"],
                    merchant=random.choice(MERCHANTS["Retail"] + MERCHANTS["Coffee"]),
                    category="Retail",
                    amount=round(random.uniform(1.00, 4.99), 2),
                    city=home_city.name,
                    country=home_city.country,
                    lat=home_city.lat,
                    lon=home_city.lon,
                    device_id=profile["device"],
                    is_simulated_fraud=True,
                    attack_type="card_testing",
                )
                await self.queue.put(tx)
                await asyncio.sleep(0.12)

        elif attack_type == "account_takeover":
            # New unrecognized device + high-risk category + massive spend
            cat = random.choice(["Crypto", "Luxury", "Electronics"])
            tx = Transaction(
                tx_id=f"tx_{uuid.uuid4().hex[:10]}",
                timestamp=time.time(),
                user_id=profile["user_id"],
                merchant=random.choice(MERCHANTS[cat]),
                category=cat,
                amount=round(random.uniform(2800.0, 6500.0), 2),
                city=home_city.name,
                country=home_city.country,
                lat=home_city.lat,
                lon=home_city.lon,
                device_id=f"dev_unknown_{uuid.uuid4().hex[:4]}",
                is_simulated_fraud=True,
                attack_type="account_takeover",
            )
            await self.queue.put(tx)

    async def run(self) -> None:
        # Pre-seed 25 normal transactions rapidly on startup to warm up baselines
        for _ in range(25):
            await self.queue.put(self._make_normal_tx())

        while True:
            if not self.paused:
                # 3% organic background fraud rate so the stream stays interesting
                roll = random.random()
                if roll < 0.01:
                    asyncio.create_task(self.inject_attack("impossible_travel"))
                elif roll < 0.02:
                    asyncio.create_task(self.inject_attack("account_takeover"))
                elif roll < 0.025:
                    asyncio.create_task(self.inject_attack("card_testing"))
                else:
                    await self.queue.put(self._make_normal_tx())

            delay = 1.0 / max(0.5, self.target_tps)
            await asyncio.sleep(delay * random.uniform(0.75, 1.25))