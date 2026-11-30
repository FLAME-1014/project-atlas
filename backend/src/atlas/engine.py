"""Deterministic Mesa engine for the Harbor Town research world.

The engine deliberately keeps resident policy local and data-oriented. Mesa
provides the model/agent lifecycle; this module remains the sole authority
that commits intentions to the world.
"""

from __future__ import annotations

import copy
import hashlib
import heapq
import itertools
import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

import mesa
import numpy as np
import orjson

SCENARIO_ID = "harbor_town_v001"
TREATMENTS = {"baseline", "food_shortage", "road_closure", "new_shop"}
DAY8_TICK = 169
DAY15_TICK = 337
_SCENARIO_PATH = Path(__file__).resolve().parents[3] / "scenarios" / SCENARIO_ID / "scenario.json"


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _bounded(value: float, low: float = 0, high: float = 100) -> int | float:
    return max(low, min(high, value))


class RNGStreams:
    """Named, order-independent random streams."""

    def __init__(self, seed: int):
        self.seed = int(seed)

    def random(self, tick: int, purpose: str, agent_id: str = "") -> random.Random:
        token = f"{self.seed}|{tick}|{purpose}|{agent_id}".encode()
        number = int.from_bytes(hashlib.blake2b(token, digest_size=16).digest(), "big")
        return random.Random(number)

    def choice(self, values: list[Any], tick: int, purpose: str, agent_id: str = "") -> Any:
        if not values:
            raise IndexError("choice from empty sequence")
        return self.random(tick, purpose, agent_id).choice(values)


class ResidentAgent(mesa.Agent):
    """A resident whose policy can only use its bounded observation."""

    def __init__(self, model: HarborModel, state: dict[str, Any]):
        super().__init__(model)
        self.unique_id = state["id"]
        self.state = state

    @property
    def resident_id(self) -> str:
        return self.state["id"]

    def observe(self) -> dict[str, Any]:
        location = self.state["location"]
        visible = []
        neighbors = self.model.neighbors(location)
        nearby_residents = sorted(
            resident_id
            for resident_id, resident in self.model.residents.items()
            if resident_id != self.resident_id
            and resident_id in self.state["relationships"]
            and resident["journey"] is None
            and (resident["location"] == location or resident["location"] in neighbors)
        )
        for business in self.model.businesses.values():
            if business["location"] == location or business["location"] in neighbors:
                visible.append(
                    {"id": business["id"], "location": business["location"], "price": business["price"],
                     "stock": business["stock"]}
                )
        return {
            "tick": self.model.tick,
            "location": location,
            "nearby_businesses": visible,
            "nearby_residents": nearby_residents,
            "hunger": self.state["hunger"],
            "fatigue": self.state["fatigue"],
            "social": self.state["social"],
            "economic": self.state["economic"],
            "memories": copy.deepcopy(self.state["memories"][-4:]),
            "relationships": {
                rid: copy.deepcopy(self.state["relationships"][rid]) for rid in nearby_residents
            },
        }

    def propose(self) -> dict[str, Any]:
        """Return one structured intention without mutating world state."""
        state = self.state
        if state["journey"] is not None:
            return {"type": "travel_continue", "actor": self.resident_id}
        hour = self.model.tick % 24
        if hour in {0, 1, 2, 3, 4, 5, 22, 23}:
            return {"type": "rest", "actor": self.resident_id, "target": state["home"]}
        if state["hunger"] >= 53:
            observation = self.observe()
            target = self.model.best_shop(self, observation["nearby_businesses"])
            if target:
                if state["location"] != target["location"]:
                    return {"type": "travel", "actor": self.resident_id, "target": target["location"],
                            "reason": "food"}
                return {"type": "buy_food", "actor": self.resident_id, "target": target["id"]}
        if self.model.is_work_hour() and state["job"]:
            job = self.model.jobs[state["job"]]
            if state["location"] != job["location"]:
                return {"type": "travel", "actor": self.resident_id, "target": job["location"],
                        "reason": "work"}
            return {"type": "work", "actor": self.resident_id, "target": state["job"]}
        if state["social"] >= 62:
            peer = self.model.social_target(self, self.observe()["nearby_residents"])
            if peer:
                return {"type": "socialize", "actor": self.resident_id, "target": peer["id"]}
        return {"type": "rest", "actor": self.resident_id, "target": state["location"]}


class BusinessAgent(mesa.Agent):
    """Mesa representation of a business; state changes are engine-owned."""

    def __init__(self, model: HarborModel, state: dict[str, Any]):
        super().__init__(model)
        self.unique_id = state["id"]
        self.state = state


class HarborModel(mesa.Model):
    """Mesa model containing stable resident and business agents."""

    def __init__(self, seed: int, config: dict[str, Any], state: dict[str, Any] | None = None):
        super().__init__(rng=np.random.default_rng(seed))
        self.seed = int(seed)
        self.config = config
        self.tick = int(state.get("tick", 0) if state else 0)
        self.rngs = RNGStreams(seed)
        self.residents: dict[str, dict[str, Any]] = {}
        self.businesses: dict[str, dict[str, Any]] = {}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []
        self.last_events: list[dict[str, Any]] = []
        self.event_counter = 0
        self.roads_open: dict[str, bool] = {}
        self._graph_cache: dict[str, list[str]] | None = None
        self._road_weight_cache: dict[tuple[str, str], int] = {}
        self._route_cache: dict[tuple[str, str], tuple[str, ...] | None] = {}
        self.counters = {
            "sales_units": 0,
            "commute_hours": 0,
            "new_shop_sales": 0,
            "eaten_units": 0,
            "wages_paid": 0,
            "social_interactions": 0,
        }
        self.accounting: dict[str, int] = {}
        self.intentions: list[dict[str, Any]] = []
        if state:
            self._restore_state(state)
        else:
            self._initialize()

    def _initialize(self) -> None:
        self.roads_open = {road["id"]: True for road in self.config["roads"]}
        job_specs = self.config["jobs"]
        locations = self.config["locations"]
        for index in range(50):
            rid = f"resident_{index + 1:03d}"
            rng = self.rngs.random(0, "resident-initial", rid)
            home = locations[index % 3]["id"] if index % 3 < 2 else locations[3 + index % 3]["id"]
            if index % 3 == 0:
                home = "north_homes"
            elif index % 3 == 1:
                home = "south_homes"
            else:
                home = "town_park"
            cash = 650 + rng.randrange(0, 700)
            employed = index < 43
            job_kind = job_specs[index % len(job_specs)]["kind"] if employed else None
            job_id = f"job_{index + 1:03d}" if employed else None
            job_location = self.config["businesses"][index % 9]["location"] if employed else home
            self.residents[rid] = {
                "id": rid,
                "name": f"Resident {index + 1:03d}",
                "location": home,
                "home": home,
                "job": job_id,
                "job_kind": job_kind,
                "activity": "resting",
                "cash": cash,
                "hunger": 22 + rng.randrange(0, 13),
                "fatigue": 16 + rng.randrange(0, 16),
                "social": 20 + rng.randrange(0, 25),
                "economic": _bounded(100 - cash / 15, 0, 100),
                "traits": {"risk": rng.randrange(20, 81), "outgoing": rng.randrange(20, 81)},
                "skills": {"service": rng.randrange(30, 91), "craft": rng.randrange(30, 91)},
                "memories": [],
                "relationships": {},
                "inventory": {"food": 0},
                "journey": None,
            }
            if employed:
                self.jobs[job_id] = {
                    "id": job_id, "title": next(x["title"] for x in job_specs if x["kind"] == job_kind),
                    "kind": job_kind, "wage": next(x["wage"] for x in job_specs if x["kind"] == job_kind),
                    "employee": rid, "location": job_location, "business_id": self.config["businesses"][index % 9]["id"],
                }
        # Directed relationships are sparse, reproducible, and never expose private state.
        ids = sorted(self.residents)
        for index, rid in enumerate(ids):
            for offset in (1, 7):
                other = ids[(index + offset) % len(ids)]
                rng = self.rngs.random(0, "relationship-initial", f"{rid}:{other}")
                self.residents[rid]["relationships"][other] = {
                    "trust": 35 + rng.randrange(0, 36), "familiarity": 20 + rng.randrange(0, 31),
                    "affinity": 25 + rng.randrange(0, 31), "respect": 30 + rng.randrange(0, 31),
                    "last_interaction_at": 0,
                }
        econ = self.config["economy"]
        for spec in self.config["businesses"]:
            initial_stock = int(econ["initial_shop_stock"]) if spec["kind"] in {"grocer", "cafe"} else 0
            self.businesses[spec["id"]] = {
                **spec, "cash": 5000, "stock": initial_stock,
                "price": int(self.config["economy"]["base_food_price"]), "sales_units": 0, "active": True,
            }
        self.accounting = {
            "initial_cash": sum(x["cash"] for x in self.residents.values()) + 9 * 5000
                + int(econ["entrant_reserve_cash"]) + int(econ["supplier_initial_cash"]),
            "initial_stock": sum(item["stock"] for item in self.businesses.values()) + int(econ["supplier_stock"])
                + int(econ["entrant_reserve_stock"]),
            "initial_supplier_cash": int(econ["supplier_initial_cash"]),
            "supplier_cash": int(econ["supplier_initial_cash"]),
            "supplier_stock": int(econ["supplier_stock"]),
            "entrant_reserve_stock": int(econ["entrant_reserve_stock"]),
            "entrant_reserve_cash": int(econ["entrant_reserve_cash"]),
        }
        self._register_agents()

    def _register_agents(self) -> None:
        for agent in list(self.agents):
            agent.remove()
        self.resident_agents: dict[str, ResidentAgent] = {}
        for state in self.residents.values():
            state.setdefault("journey", None)
            self.resident_agents[state["id"]] = ResidentAgent(self, state)
        for state in self.businesses.values():
            BusinessAgent(self, state)

    def _restore_state(self, state: dict[str, Any]) -> None:
        self.tick = int(state["tick"])
        self.residents = copy.deepcopy(state["residents"])
        self.businesses = copy.deepcopy(state["businesses"])
        self.jobs = copy.deepcopy(state["jobs"])
        self.roads_open = copy.deepcopy(state["roads_open"])
        self._graph_cache = None
        self._road_weight_cache = {}
        self._route_cache = {}
        self.events = copy.deepcopy(state.get("events", []))
        self.last_events = []
        self.event_counter = int(state["event_counter"])
        self.counters = copy.deepcopy(state["counters"])
        self.accounting = copy.deepcopy(state["accounting"])
        self._register_agents()

    def state_dict(self) -> dict[str, Any]:
        return {
            "tick": self.tick, "residents": self.residents, "businesses": self.businesses,
            "jobs": self.jobs, "roads_open": self.roads_open, "events": self.events[-256:],
            "event_counter": self.event_counter, "counters": self.counters, "accounting": self.accounting,
        }

    def road_specs(self) -> dict[str, dict[str, Any]]:
        return {road["id"]: road for road in self.config["roads"]}

    def neighbors(self, location: str) -> list[str]:
        self._build_route_cache()
        return self._graph_cache.get(location, []) if self._graph_cache is not None else []

    def _build_route_cache(self) -> None:
        if self._graph_cache is not None:
            return
        adjacency: dict[str, list[str]] = {location["id"]: [] for location in self.config["locations"]}
        self._road_weight_cache = {}
        for road in self.config["roads"]:
            if self.roads_open.get(road["id"], True):
                target, source, hours = road["source"], road["target"], int(road["hours"])
                adjacency[source].append(target)
                adjacency[target].append(source)
                self._road_weight_cache[(source, target)] = hours
                self._road_weight_cache[(target, source)] = hours
        self._graph_cache = {location: sorted(neighbors) for location, neighbors in adjacency.items()}
        self._route_cache.clear()

    def route(self, source: str, target: str) -> list[str] | None:
        if source == target:
            return [source]
        self._build_route_cache()
        key = (source, target)
        if key in self._route_cache:
            cached = self._route_cache[key]
            return list(cached) if cached is not None else None
        queue = [(0, source)]
        distances = {source: 0}
        previous: dict[str, str | None] = {source: None}
        while queue:
            current_distance, current = heapq.heappop(queue)
            if current_distance != distances[current]:
                continue
            if current == target:
                path = [target]
                while previous[path[-1]] is not None:
                    path.append(previous[path[-1]])  # type: ignore[arg-type]
                result = tuple(reversed(path))
                self._route_cache[key] = result
                return list(result)
            for nxt in self._graph_cache.get(current, []):
                candidate_distance = current_distance + self._road_weight_cache[(current, nxt)]
                if candidate_distance >= distances.get(nxt, 10**9):
                    continue
                distances[nxt] = candidate_distance
                previous[nxt] = current
                heapq.heappush(queue, (candidate_distance, nxt))
        self._route_cache[key] = None
        self._route_cache[(target, source)] = None
        return None

    def distance(self, source: str, target: str) -> int:
        path = self.route(source, target)
        return 99 if path is None else len(path) - 1

    def route_hours(self, source: str, target: str) -> int | None:
        path = self.route(source, target)
        if path is None:
            return None
        self._build_route_cache()
        return sum(self._road_weight_cache[(first, second)] for first, second in itertools.pairwise(path))

    def is_work_hour(self) -> bool:
        return 8 <= (self.tick % 24) <= 16 and (self.tick // 24) % 7 < 5

    def best_shop(
        self, agent: ResidentAgent, visible_businesses: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        visible_ids = {shop["id"] for shop in visible_businesses}
        options = [
            shop for shop in self.businesses.values()
            if shop["id"] in visible_ids and shop["active"] and shop["stock"] > 0
            and self.route(agent.state["location"], shop["location"])
        ]
        if not options:
            return None
        relationships = agent.state["relationships"]
        return min(
            options,
            key=lambda shop: (
                shop["price"] + self.distance(agent.state["location"], shop["location"]) * 14
                - int(relationships.get(shop.get("owner", ""), {}).get("trust", 0)),
                shop["id"],
            ),
        )

    def social_target(
        self, agent: ResidentAgent, visible_residents: list[str] | None = None
    ) -> dict[str, Any] | None:
        visible_ids = set(visible_residents if visible_residents is not None else agent.observe()["nearby_residents"])
        peers = [
            {"id": resident["id"], "location": resident["location"]} for resident in self.residents.values()
            if resident["id"] != agent.resident_id
            and resident["id"] in agent.state["relationships"]
            and resident["id"] in visible_ids and resident["journey"] is None
            and resident["location"] == agent.state["location"]
        ]
        if not peers:
            return None
        relations = agent.state["relationships"]
        return max(
            peers,
            key=lambda peer: (
                relations[peer["id"]]["trust"] * 0.35
                + relations[peer["id"]]["affinity"] * 0.30
                + relations[peer["id"]]["familiarity"] * 0.2
                + relations[peer["id"]]["respect"] * 0.15
                - self.distance(agent.state["location"], peer["location"]) * 8,
                peer["id"],
            ),
        )

    def _start_journey(self, resident: dict[str, Any], target: str, reason: str) -> bool:
        path = self.route(resident["location"], target)
        if path is None:
            return False
        if len(path) == 1:
            return True
        edges = []
        for source, destination in itertools.pairwise(path):
            hours = self._road_weight_cache[(source, destination)]
            edges.append({"location": destination, "hours": hours})
        resident["journey"] = {
            "destination": target, "reason": reason,
            "remaining": edges[0]["hours"], "edges": edges,
        }
        self._consume_journey_hour(resident)
        return True

    def _continue_journey(self, resident: dict[str, Any]) -> None:
        self._consume_journey_hour(resident)

    def _consume_journey_hour(self, resident: dict[str, Any]) -> None:
        journey = resident["journey"]
        if journey is None:
            return
        journey["remaining"] -= 1
        self.counters["commute_hours"] += 1
        if journey["remaining"] <= 0:
            edge = journey["edges"].pop(0)
            resident["location"] = edge["location"]
            if journey["edges"]:
                journey["remaining"] = journey["edges"][0]["hours"]
            else:
                resident["location"] = journey["destination"]
                resident["journey"] = None
                resident["activity"] = "arrived"
                self.emit(
                    "resident_arrived", resident["id"], resident["location"],
                    f"{resident['name']} arrives at {resident['location']}.",
                    {"reason": journey["reason"]},
                )
                return
        resident["activity"] = "travelling"

    def emit(self, kind: str, actor: str | None, location: str | None, summary: str,
             data: dict[str, Any] | None = None) -> dict[str, Any]:
        self.event_counter += 1
        event = {
            "id": f"event_{self.event_counter:08d}", "tick": self.tick, "kind": kind, "actor": actor,
            "location": location, "summary": summary, "data": data or {},
        }
        self.events.append(event)
        if len(self.events) > 256:
            del self.events[:-256]
        self.last_events.append(event)
        self._distribute_memory(event)
        return event

    def _distribute_memory(self, event: dict[str, Any]) -> None:
        actor = event["actor"]
        for resident in self.residents.values():
            visible = resident["id"] == actor or (
                resident["journey"] is None and event["location"] is not None and (
                    resident["location"] == event["location"] or event["location"] in self.neighbors(resident["location"])
                )
            )
            if not visible:
                continue
            memory = {
                "event_id": event["id"], "tick": event["tick"], "summary": event["summary"],
                "source": "direct" if resident["id"] == actor else "observed",
            }
            resident["memories"].append(memory)
            resident["memories"] = resident["memories"][-12:]

    def update_needs(self) -> None:
        for resident in self.residents.values():
            resident["hunger"] = int(_bounded(resident["hunger"] + 2, 0, 100))
            resident["fatigue"] = int(_bounded(resident["fatigue"] + (1 if self.is_work_hour() else 0), 0, 100))
            resident["social"] = int(_bounded(resident["social"] + 1, 0, 100))
            resident["economic"] = int(_bounded(100 - resident["cash"] / 15, 0, 100))

    def apply_intervention(self) -> None:
        active = DAY8_TICK <= self.tick < DAY15_TICK
        for road in self.config["roads"]:
            if road["id"] == "artery_port_market":
                desired = not (active and self.treatment == "road_closure")
                if self.roads_open.get(road["id"]) != desired:
                    self.roads_open[road["id"]] = desired
                    self._graph_cache = None
                    self._route_cache.clear()
        if self.tick == DAY8_TICK and self.treatment == "road_closure":
            self.emit("road_closure_started", None, "port_gate", "The port-market artery is closed.",
                      {"road_id": "artery_port_market", "until_tick": DAY15_TICK})
        if self.tick == DAY15_TICK and self.treatment == "road_closure":
            self.emit("road_closure_ended", None, "port_gate", "The port-market artery reopens.", {})
        if self.tick == DAY8_TICK and self.treatment == "food_shortage":
            quota = self.config["economy"]["shortage_restock"]
            self.emit("supply_shortage_started", None, "dock", f"Deliveries are capped at {quota} units per shop.",
                      {"units_per_shop": quota, "until_tick": DAY15_TICK})
        if self.tick == DAY15_TICK and self.treatment == "food_shortage":
            self.emit("supply_shortage_ended", None, "dock", "Food deliveries return to normal.", {})
        if self.tick == DAY8_TICK and self.treatment == "new_shop":
            econ = self.accounting
            if econ["entrant_reserve_cash"] < 2000 or econ["entrant_reserve_stock"] < 40:
                raise RuntimeError("entrant reserve is insufficient")
            econ["entrant_reserve_cash"] -= 2000
            econ["entrant_reserve_stock"] -= 40
            self.businesses["business_010"] = {
                "id": "business_010", "name": "Tideway Foods", "location": "south_market",
                "kind": "grocer", "cash": 2000, "stock": 40, "price": 210, "sales_units": 0, "active": True,
            }
            BusinessAgent(self, self.businesses["business_010"])
            self.emit("business_opened", "business_010", "south_market", "Tideway Foods opens.",
                      {"source": "entrant_reserve"})

    def restock(self) -> None:
        if self.tick % 24 != 6:
            return
        econ = self.config["economy"]
        quota = int(econ["shortage_restock"] if self.treatment == "food_shortage"
                    and DAY8_TICK <= self.tick < DAY15_TICK else econ["daily_restock"])
        remaining = int(econ["supplier_daily_capacity"])
        for business in sorted(self.businesses.values(), key=lambda item: item["id"]):
            if not business["active"] or business["kind"] not in {"grocer", "cafe"}:
                continue
            affordable = business["cash"] // int(econ["wholesale_price"])
            amount = min(
                remaining, quota, max(0, econ["initial_shop_stock"] - business["stock"]),
                self.accounting["supplier_stock"], affordable,
            )
            if amount:
                remaining -= amount
                payment = amount * int(econ["wholesale_price"])
                business["cash"] -= payment
                self.accounting["supplier_cash"] += payment
                business["stock"] += amount
                self.accounting["supplier_stock"] -= amount
                self.emit("inventory_changed", business["id"], business["location"],
                          f"{business['name']} receives {amount} food units.",
                          {
                              "delta": amount, "source": "external_supplier",
                              "payment": payment, "supplier_cash": self.accounting["supplier_cash"],
                          })

    def execute(self, intention: dict[str, Any]) -> None:
        rid = intention["actor"]
        resident = self.residents[rid]
        kind = intention["type"]
        if resident["journey"] is not None and kind != "travel_continue":
            self._reject_action(resident, kind, "resident_is_travelling", target=intention.get("target"))
            return
        if kind == "travel":
            if not self._start_journey(resident, intention["target"], intention.get("reason", "local")):
                resident["activity"] = "stranded"
                self._reject_action(resident, kind, "route_unavailable", target=intention["target"])
                return
            resident["fatigue"] = int(_bounded(resident["fatigue"] + 3))
            return
        if kind == "travel_continue":
            if resident["journey"] is None:
                self._reject_action(resident, kind, "no_active_journey")
                return
            self._continue_journey(resident)
            resident["fatigue"] = int(_bounded(resident["fatigue"] + 1))
            return
        if kind == "rest":
            resident["activity"] = "resting"
            resident["fatigue"] = int(_bounded(resident["fatigue"] - 8))
            resident["social"] = int(_bounded(resident["social"] + 1))
            return
        if kind == "work":
            job = self.jobs.get(intention["target"])
            if (
                job is None
                or job["employee"] != rid
                or job["location"] != resident["location"]
                or not self.is_work_hour()
            ):
                self._reject_action(resident, "work", "job_or_location_invalid", target=intention["target"])
                return
            resident["activity"] = "working"
            resident["fatigue"] = int(_bounded(resident["fatigue"] + 3))
            self.emit("work_completed", rid, resident["location"], f"{resident['name']} works an hour.",
                      {"job_id": intention["target"]})
            return
        if kind == "buy_food":
            shop = self.businesses.get(intention["target"])
            if shop is None or not shop["active"] or shop["kind"] not in {"grocer", "cafe"} or shop["stock"] <= 0:
                self._reject_action(resident, "buy_food", "shop_missing_or_out_of_stock", target=intention["target"])
                return
            if shop["location"] != resident["location"]:
                self._reject_action(resident, "buy_food", "shop_not_reachable_or_visible", business_id=shop["id"])
                return
            price = int(shop["price"])
            if resident["cash"] < price:
                resident["activity"] = "food_insecure"
                self._reject_action(resident, "buy_food", "insufficient_cash", business_id=shop["id"], price=price)
                return
            resident["cash"] -= price
            shop["cash"] += price
            shop["stock"] -= 1
            shop["sales_units"] += 1
            self.counters["sales_units"] += 1
            self.counters["eaten_units"] += 1
            if shop["id"] == "business_010":
                self.counters["new_shop_sales"] += 1
            resident["hunger"] = int(_bounded(resident["hunger"] - 35))
            resident["activity"] = "eating"
            self.emit("item_purchased", rid, shop["location"], f"{resident['name']} buys and eats food.",
                      {"business_id": shop["id"], "units": 1, "price": price, "item": "food"})
            return
        if kind == "socialize":
            peer = self.residents.get(intention["target"])
            visible = self.resident_agents[rid].observe()["nearby_residents"]
            if peer is None or peer["id"] not in visible or peer["location"] != resident["location"]:
                self._reject_action(resident, "socialize", "resident_not_locally_visible", target=intention["target"])
                return
            if peer:
                self.counters["social_interactions"] += 1
                resident["social"] = int(_bounded(resident["social"] - 20))
                peer["social"] = int(_bounded(peer["social"] - 12))
                rel = resident["relationships"].setdefault(peer["id"], {
                    "trust": 20, "familiarity": 0, "affinity": 20, "respect": 20, "last_interaction_at": self.tick,
                })
                rel["trust"] = int(_bounded(rel["trust"] + 2))
                rel["familiarity"] = int(_bounded(rel["familiarity"] + 3))
                rel["last_interaction_at"] = self.tick
                self.emit("relationship_changed", rid, resident["location"],
                          f"{resident['name']} talks with {peer['name']}.",
                          {"target": peer["id"], "trust_delta": 2})
            return
        self._reject_action(resident, kind, "unsupported_action")

    def _reject_action(self, resident: dict[str, Any], action: str, reason: str, **details: Any) -> None:
        self.emit(
            "action_rejected", resident["id"], resident["location"],
            f"{resident['name']} could not perform {action}.",
            {"reason": reason, "action": action, **details},
        )

    def pay_daily_wages(self) -> None:
        if self.tick % 24 != 18:
            return
        for job in sorted(self.jobs.values(), key=lambda item: item["id"]):
            employee = self.residents[job["employee"]]
            business = self.businesses[job["business_id"]]
            amount = min(job["wage"], business["cash"])
            if amount:
                business["cash"] -= amount
                employee["cash"] += amount
                self.counters["wages_paid"] += amount
                self.emit("wage_paid", employee["id"], job["location"], f"{employee['name']} receives daily pay.",
                          {"business_id": business["id"], "amount": amount, "job_id": job["id"]})

    def advance(self) -> list[dict[str, Any]]:
        self.tick += 1
        self.last_events = []
        self.apply_intervention()
        self.update_needs()
        self.restock()
        self.intentions = [self.resident_agents[rid].propose() for rid in sorted(self.residents)]
        # Two-phase conflict resolution: all intentions exist before any stock/cash changes.
        grouped = defaultdict(list)
        for intention in self.intentions:
            grouped[intention["type"]].append(intention)
        for kind in ("travel_continue", "travel", "work", "buy_food", "socialize", "rest"):
            for intention in grouped.get(kind, []):
                self.execute(intention)
        self.pay_daily_wages()
        self._update_prices()
        self.validate()
        return copy.deepcopy(self.last_events)

    def step(self) -> None:
        """Mesa scheduler entry point; Engine.step exposes the event list."""
        self.advance()

    def _update_prices(self) -> None:
        econ = self.config["economy"]
        for business in self.businesses.values():
            if not business["active"] or business["kind"] not in {"grocer", "cafe"}:
                continue
            demand = business["sales_units"] / max(1, self.tick + 1)
            stock_pressure = min(1.0, business["stock"] / max(1, econ["initial_shop_stock"]))
            change = 1 + econ["price_demand_alpha"] * min(1, demand) - econ["price_stock_beta"] * stock_pressure
            business["price"] = int(_bounded(round(econ["base_food_price"] * change),
                                             econ["min_price"], econ["max_price"]))

    def validate(self) -> None:
        for resident in self.residents.values():
            if resident["cash"] < 0 or any(not 0 <= resident[name] <= 100
                                           for name in ("hunger", "fatigue", "social", "economic")):
                raise RuntimeError("resident invariant failed")
        for business in self.businesses.values():
            if business["cash"] < 0 or business["stock"] < 0:
                raise RuntimeError("business invariant failed")
            if business["kind"] == "repair" and business["stock"] != 0:
                raise RuntimeError("repair shop holds food stock")
        if any(value < 0 for value in self.accounting.values()):
            raise RuntimeError("negative balance in supplier or entrant account")
        visible_cash = sum(x["cash"] for x in self.residents.values()) + self.accounting["supplier_cash"] + sum(
            x["cash"] for x in self.businesses.values() if x["active"]
        )
        if visible_cash + self.accounting["entrant_reserve_cash"] != self.accounting["initial_cash"]:
            raise RuntimeError("cash conservation invariant failed")
        active_stock = sum(x["stock"] for x in self.businesses.values() if x["active"])
        physical = active_stock + self.accounting["supplier_stock"] + self.accounting["entrant_reserve_stock"]
        if physical + self.counters["eaten_units"] != self.accounting["initial_stock"]:
            raise RuntimeError("stock conservation invariant failed")


class Engine:
    """Public contract facade around :class:`HarborModel`."""

    VERSION = "0.1.0"

    def __init__(self, model: HarborModel, seed: int, scenario_id: str, treatment: str, config: dict[str, Any]):
        self.model = model
        self.seed = int(seed)
        self.scenario_id = scenario_id
        self.treatment = treatment
        self.config = config

    @classmethod
    def new(cls, seed: int, scenario_id: str = SCENARIO_ID, treatment: str = "baseline",
            *, config: dict[str, Any] | None = None) -> Engine:
        if scenario_id != SCENARIO_ID:
            raise ValueError(f"unknown scenario: {scenario_id}")
        if treatment not in TREATMENTS:
            raise ValueError(f"unknown treatment: {treatment}")
        if config is None:
            if not _SCENARIO_PATH.exists():
                raise ValueError(f"scenario data missing: {_SCENARIO_PATH}")
            config = json.loads(_SCENARIO_PATH.read_text(encoding="utf-8"))
        else:
            config = copy.deepcopy(config)
        config["scenario_id"] = scenario_id
        model = HarborModel(int(seed), config)
        engine = cls(model, int(seed), scenario_id, treatment, config)
        model.treatment = treatment
        return engine

    @classmethod
    def restore(cls, snapshot: dict[str, Any]) -> Engine:
        required = {"seed", "scenario_id", "treatment", "tick", "config", "state"}
        if not required <= snapshot.keys():
            raise ValueError("snapshot is missing continuation state")
        if snapshot["scenario_id"] != SCENARIO_ID or snapshot["treatment"] not in TREATMENTS:
            raise ValueError("snapshot has unsupported scenario or treatment")
        config = copy.deepcopy(snapshot["config"])
        model = HarborModel(int(snapshot["seed"]), config, snapshot["state"])
        engine = cls(model, int(snapshot["seed"]), snapshot["scenario_id"], snapshot["treatment"], config)
        model.treatment = snapshot["treatment"]
        if model.tick != int(snapshot["tick"]):
            raise ValueError("snapshot tick does not match state")
        return engine

    @property
    def tick(self) -> int:
        return self.model.tick

    def step(self) -> list[dict[str, Any]]:
        return self.model.advance()

    def snapshot(self) -> dict[str, Any]:
        return copy.deepcopy(self._snapshot_fields())

    def snapshot_bytes(self, *, exclude: str | None = None) -> bytes:
        fields = self._snapshot_fields()
        if exclude:
            fields.pop(exclude, None)
        return orjson.dumps(fields)

    def _snapshot_fields(self) -> dict[str, Any]:
        return {
            "schema_version": "atlas-engine-0.1",
            "scenario_version": self.config.get("schema_version", self.scenario_id),
            "rules_version": self.config.get("rules_version", "0.1.0"),
            "engine_version": "0.1.0",
            "policy_version": self.config.get("policy_version", "rules-v1"),
            "seed": self.seed, "scenario_id": self.scenario_id, "treatment": self.treatment,
            "tick": self.tick, "config": self.config, "state": self.model.state_dict(),
        }

    def core_digest(self) -> str:
        state = self.model.state_dict()
        canonical = {
            "tick": state["tick"], "residents": state["residents"], "businesses": state["businesses"],
            "jobs": state["jobs"], "roads_open": state["roads_open"], "counters": state["counters"],
            "accounting": state["accounting"],
        }
        return hashlib.sha256(_canonical(canonical).encode()).hexdigest()

    def metrics(self) -> dict[str, Any]:
        residents = list(self.model.residents.values())
        businesses = [x for x in self.model.businesses.values() if x["active"]]
        def mean(field):
            return round(sum(resident[field] for resident in residents) / len(residents), 3)

        employed = sum(1 for x in residents if x["job"])
        return {
            "tick": self.tick, "scenario_id": self.scenario_id, "treatment": self.treatment,
            "population": len(residents), "businesses": len(businesses),
            "employment_rate": round(employed / len(residents), 4), "mean_hunger": mean("hunger"),
            "mean_fatigue": mean("fatigue"), "mean_social": mean("social"), "mean_economic": mean("economic"),
            "mean_price": round(
                sum(x["price"] for x in businesses if x["kind"] in {"grocer", "cafe"})
                / max(1, sum(1 for x in businesses if x["kind"] in {"grocer", "cafe"})),
                3,
            ),
            "shop_stock": sum(x["stock"] for x in businesses), "sales_units": self.model.counters["sales_units"],
            "commute_hours": self.model.counters["commute_hours"],
            "new_shop_sales": self.model.counters["new_shop_sales"],
            "total_cash": sum(x["cash"] for x in residents) + sum(x["cash"] for x in businesses)
                + self.model.accounting["supplier_cash"] + self.model.accounting["entrant_reserve_cash"],
            "eaten_units": self.model.counters["eaten_units"], "supplier_stock": self.model.accounting["supplier_stock"],
            "social_interactions": self.model.counters["social_interactions"],
        }

    def world_view(self) -> dict[str, Any]:
        return {
            "tick": self.tick, "districts": copy.deepcopy(self.config["districts"]),
            "locations": copy.deepcopy(self.config["locations"]),
            "roads": [
                {"source": r["source"], "target": r["target"],
                 "open": self.model.roads_open.get(r["id"], True), "id": r["id"]}
                for r in self.config["roads"]
            ],
            "businesses": [
                {"id": x["id"], "name": x["name"], "location": x["location"], "cash": x["cash"],
                 "stock": x["stock"], "price": x["price"]}
                for x in self.model.businesses.values() if x["active"]
            ],
            "supplier_stock": self.model.accounting["supplier_stock"],
        }

    def agent_views(self) -> list[dict[str, Any]]:
        result = []
        for resident in sorted(self.model.residents.values(), key=lambda x: x["id"]):
            job = self.model.jobs.get(resident["job"]) if resident["job"] else None
            result.append({
                "id": resident["id"], "name": resident["name"], "location": resident["location"],
                "home": resident["home"], "job": job["title"] if job else "Unemployed",
                "activity": resident["activity"], "cash": resident["cash"], "hunger": resident["hunger"],
                "fatigue": resident["fatigue"], "social": resident["social"], "economic": resident["economic"],
                "memories": copy.deepcopy(resident["memories"]),
                "relationships": [
                    {"target": target, "trust": relation["trust"]}
                    for target, relation in sorted(resident["relationships"].items())
                ],
            })
        return result

