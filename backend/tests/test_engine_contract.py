import copy

import pytest

from atlas.engine import Engine


def test_new_world_has_contract_shape_and_mesa_agents():
    engine = Engine.new(2026)
    assert engine.tick == 0
    assert len(engine.agent_views()) == 50
    assert len(engine.world_view()["businesses"]) == 9
    assert {district["id"] for district in engine.world_view()["districts"]} == {
        "port",
        "residential",
        "market",
    }
    assert engine.metrics()["population"] == 50


def test_step_is_deterministic_and_snapshot_restores():
    left = Engine.new(2026)
    right = Engine.new(2026)
    for _ in range(24):
        left.step()
        right.step()
    assert left.core_digest() == right.core_digest()
    restored = Engine.restore(left.snapshot())
    assert restored.core_digest() == left.core_digest()
    restored.step()
    left.step()
    assert restored.core_digest() == left.core_digest()


def test_snapshot_does_not_depend_on_mutable_config():
    engine = Engine.new(31)
    snapshot = engine.snapshot()
    frozen = copy.deepcopy(snapshot["config"])
    snapshot["config"]["economy"]["base_food_price"] = 1
    restored = Engine.restore(snapshot)
    assert restored.snapshot()["config"] != frozen
    assert restored.tick == 0


@pytest.mark.parametrize("treatment", ["baseline", "food_shortage", "road_closure", "new_shop"])
def test_supported_treatments_are_serializable(treatment):
    engine = Engine.new(5, treatment=treatment)
    for _ in range(2):
        events = engine.step()
        assert all({"id", "tick", "kind", "actor", "location", "summary", "data"} <= set(e) for e in events)
    assert engine.snapshot()["treatment"] == treatment


def test_invalid_arguments_are_rejected():
    with pytest.raises(ValueError):
        Engine.new(1, scenario_id="missing")
    with pytest.raises(ValueError):
        Engine.new(1, treatment="missing")
    with pytest.raises(ValueError):
        Engine.restore({"tick": 1})


def test_interventions_start_on_tick_169_and_preserve_pre_period_digest():
    baseline = Engine.new(2026)
    shortage = Engine.new(2026, treatment="food_shortage")
    closure = Engine.new(2026, treatment="road_closure")
    entrant = Engine.new(2026, treatment="new_shop")
    for _ in range(168):
        baseline.step()
        shortage.step()
        closure.step()
        entrant.step()
    assert len(entrant.world_view()["businesses"]) == 9
    assert baseline.core_digest() == shortage.core_digest() == closure.core_digest() == entrant.core_digest()
    entrant.step()
    closure.step()
    assert len(entrant.world_view()["businesses"]) == 10
    assert next(road for road in closure.world_view()["roads"] if road["id"] == "artery_port_market")["open"] is False
    assert entrant.metrics()["new_shop_sales"] >= 0


def test_accounting_conservation_and_observation_privacy():
    engine = Engine.new(77)
    initial = engine.snapshot()["state"]["accounting"]["initial_cash"]
    for _ in range(48):
        engine.step()
    metrics = engine.metrics()
    state = engine.snapshot()["state"]
    assert metrics["total_cash"] == initial
    assert state["accounting"]["initial_stock"] == (
        metrics["shop_stock"] + state["accounting"]["supplier_stock"]
        + state["accounting"]["entrant_reserve_stock"] + metrics["eaten_units"]
    )
    observed = engine.model.resident_agents["resident_001"].observe()
    assert observed["tick"] == engine.tick
    assert "businesses" not in observed
    assert "total_cash" not in observed
    assert len(observed["memories"]) <= 4


def test_stock_replenishment_is_a_paid_conservation_preserving_supplier_trade():
    engine = Engine.new(77)
    model = engine.model
    shop = model.businesses["business_001"]
    previously_held = shop["stock"]
    shop["stock"] = 0
    model.accounting["supplier_stock"] += previously_held
    cash_before = shop["cash"]
    supplier_stock_before = model.accounting["supplier_stock"]
    supplier_cash_before = model.accounting["supplier_cash"]
    model.tick = 6

    model.restock()
    model.validate()

    assert shop["stock"] > 0
    assert cash_before - shop["cash"] == (supplier_stock_before - model.accounting["supplier_stock"]) * model.config["economy"]["wholesale_price"]
    assert model.accounting["supplier_cash"] - supplier_cash_before == cash_before - shop["cash"]


def test_non_food_businesses_do_not_receive_food_inventory():
    model = Engine.new(81).model
    repair_shops = [business for business in model.businesses.values() if business["kind"] == "repair"]

    assert repair_shops
    assert all(business["stock"] == 0 for business in repair_shops)
    model.validate()


def test_market_price_and_total_cash_metrics_include_only_relevant_conserved_state():
    engine = Engine.new(127)
    food = [business for business in engine.model.businesses.values() if business["kind"] in {"grocer", "cafe"}]
    repairs = [business for business in engine.model.businesses.values() if business["kind"] == "repair"]
    for business in food:
        business["price"] = 240
    for business in repairs:
        business["price"] = 900

    metrics = engine.metrics()
    total_cash = sum(business["cash"] for business in engine.model.businesses.values())
    total_cash += sum(resident["cash"] for resident in engine.model.residents.values())
    total_cash += engine.model.accounting["supplier_cash"] + engine.model.accounting["entrant_reserve_cash"]

    assert metrics["mean_price"] == 240
    assert metrics["total_cash"] == total_cash


def test_low_food_stock_keeps_price_within_configured_floor():
    model = Engine.new(135).model
    shop = model.businesses["business_001"]
    shop["stock"] = 1
    shop["sales_units"] = 10_000
    model.tick = 8
    model._update_prices()

    assert shop["price"] >= model.config["economy"]["min_price"]


def test_supplier_daily_delivery_respects_the_scenario_capacity():
    model = Engine.new(142).model
    model.tick = 6
    for business in model.businesses.values():
        model.accounting["supplier_stock"] += business["stock"]
        business["stock"] = 0
    shop_stock_before = sum(business["stock"] for business in model.businesses.values())
    supplier_cash_before = model.accounting["supplier_cash"]
    shops_cash_before = sum(business["cash"] for business in model.businesses.values())

    model.restock()

    delivery = sum(business["stock"] for business in model.businesses.values()) - shop_stock_before
    assert delivery == model.config["economy"]["supplier_daily_capacity"] == 60
    assert model.accounting["supplier_cash"] - supplier_cash_before == 60 * 140
    assert shops_cash_before - sum(shop["cash"] for shop in model.businesses.values()) == 60 * 140
    assert sum(event["data"]["payment"] for event in model.last_events) == 60 * 140
    model.validate()


def test_resident_shop_search_is_limited_to_locally_visible_businesses():
    engine = Engine.new(77)
    resident = engine.model.resident_agents["resident_001"]
    resident.state["location"] = "north_homes"
    observation = resident.observe()

    assert {shop["id"] for shop in observation["nearby_businesses"]} == {
        "business_001",
        "business_002",
        "business_003",
        "business_008",
    }


def test_resident_cannot_buy_from_an_adjacent_shop_before_completing_the_route():
    engine = Engine.new(91)
    resident = engine.model.residents["resident_001"]
    resident["location"] = "north_homes"
    shop = engine.model.businesses["business_001"]
    resident["cash"] = 500
    before_stock = shop["stock"]
    before_cash = resident["cash"]

    engine.model.execute({"type": "buy_food", "actor": resident["id"], "target": shop["id"]})

    assert shop["stock"] == before_stock
    assert resident["cash"] == before_cash
    assert engine.model.last_events[-1]["kind"] == "action_rejected"


def test_high_trust_local_relationship_changes_actual_social_target():
    engine = Engine.new(18)
    actor = engine.model.residents["resident_001"]
    preferred = engine.model.residents["resident_002"]
    rejected = engine.model.residents["resident_003"]
    actor["location"] = preferred["location"] = rejected["location"] = "town_park"
    actor["relationships"][preferred["id"]].update(trust=90, familiarity=80, affinity=85, respect=80)
    actor["relationships"][rejected["id"]] = {
        "trust": 10,
        "familiarity": 20,
        "affinity": 15,
        "respect": 20,
        "last_interaction_at": 0,
    }
    actor["relationships"][rejected["id"]].update(trust=10, familiarity=20, affinity=15, respect=20)

    selected = engine.model.social_target(engine.model.resident_agents["resident_001"])

    assert selected["id"] == preferred["id"]
    assert "memories" not in selected and "relationships" not in selected


def test_social_activity_cannot_happen_mid_journey():
    engine = Engine.new(27)
    model = engine.model
    actor = model.residents["resident_001"]
    peer = model.residents["resident_002"]
    actor["location"] = peer["location"] = "north_homes"
    before = model.counters["social_interactions"]
    model.execute({"type": "travel", "actor": actor["id"], "target": "market_square", "reason": "work"})
    model.execute({"type": "socialize", "actor": actor["id"], "target": peer["id"]})

    assert model.counters["social_interactions"] == before
    assert model.last_events[-1]["kind"] == "action_rejected"


def test_road_configuration_controls_journey_time_and_reroute():
    engine = Engine.new(55)
    model = engine.model
    agent = model.residents["resident_001"]
    agent["location"] = "port_gate"
    assert model.route("port_gate", "market_square") == ["port_gate", "market_square"]

    model.roads_open["artery_port_market"] = False
    model._graph_cache = None
    model._route_cache.clear()
    assert model.route("port_gate", "market_square") == ["port_gate", "north_homes", "market_square"]

    model.roads_open["artery_port_market"] = True
    model._graph_cache = None
    model._route_cache.clear()
    intention = {"type": "travel", "actor": "resident_001", "target": "market_square", "reason": "work"}
    model.execute(intention)
    assert agent["location"] == "port_gate"
    assert agent["journey"]["remaining"] == 1
    model.tick += 1
    model.execute({"type": "travel_continue", "actor": "resident_001"})
    assert agent["location"] == "market_square"
    assert agent["journey"] is None
    assert model.counters["commute_hours"] == 2

    fresh = Engine.new(56)
    route = fresh.model.route("port_gate", "market_square")
    journey_agent = fresh.model.residents["resident_001"]
    journey_agent["location"] = "port_gate"
    fresh.model.execute({"type": "travel", "actor": "resident_001", "target": "market_square", "reason": "work"})
    restored = Engine.restore(fresh.snapshot())
    assert restored.model.residents["resident_001"]["location"] == "port_gate"
    restored.model.tick += 1
    restored.model.execute({"type": "travel_continue", "actor": "resident_001"})
    assert restored.model.residents["resident_001"]["location"] == "market_square"
    assert restored.model.residents["resident_001"]["journey"] is None
    assert route == ["port_gate", "market_square"]


def test_hour_scheduler_finishes_persisted_multihour_journey():
    engine = Engine.new(55)
    actor = engine.model.residents["resident_001"]
    actor["location"] = "port_gate"
    engine.model.execute({"type": "travel", "actor": actor["id"], "target": "market_square"})
    restored = Engine.restore(engine.snapshot())
    restored.step()
    arrived = restored.model.residents[actor["id"]]
    assert (arrived["location"], arrived["journey"]) == ("market_square", None)


def test_travelling_target_cannot_socialize_and_rejections_leave_accounts_unchanged():
    model = Engine.new(40).model
    actor, peer = (model.residents[name] for name in ("resident_001", "resident_002"))
    actor["location"] = peer["location"] = "port_gate"
    model.execute({"type": "travel", "actor": peer["id"], "target": "market_square"})
    relationship = copy.deepcopy(actor["relationships"][peer["id"]])
    model.execute({"type": "socialize", "actor": actor["id"], "target": peer["id"]})
    assert model.last_events[-1]["kind"] == "action_rejected"
    assert actor["relationships"][peer["id"]] == relationship
    shop = model.businesses["business_002"]
    before = (shop["cash"], shop["stock"], peer["cash"], model.counters.copy())
    model.execute({"type": "buy_food", "actor": peer["id"], "target": shop["id"]})
    assert model.last_events[-1]["data"]["reason"] == "resident_is_travelling"
    assert (shop["cash"], shop["stock"], peer["cash"], model.counters) == before
    model.validate()


def test_observation_and_profile_do_not_include_a_peers_private_context():
    engine = Engine.new(72)
    actor, peer = (engine.model.resident_agents[key] for key in ("resident_001", "resident_002"))
    peer.state["location"] = actor.state["location"]
    peer.state["memories"].append({"event_id": "private", "tick": 0, "summary": "peer-only memory"})
    peer.state["relationships"][actor.resident_id] = {"trust": 99, "private_note": "peer-only relationship"}
    observed = actor.observe()
    profile = next(resident for resident in engine.agent_views() if resident["id"] == actor.resident_id)
    assert peer.resident_id in observed["nearby_residents"]
    assert "peer-only" not in repr((observed, profile))
    observed["relationships"][peer.resident_id]["trust"] = -10
    assert actor.state["relationships"][peer.resident_id]["trust"] >= 0


def test_unreachable_travel_is_audited_and_actor_stays_put():
    model = Engine.new(19).model
    actor = model.residents["resident_001"]
    model.execute({"type": "travel", "actor": actor["id"], "target": "missing"})
    assert (actor["location"], actor["journey"]) == ("north_homes", None)
    assert model.last_events[-1]["kind"] == "action_rejected"


def test_snapshot_restores_the_same_future_through_intervention():
    engine = Engine.new(2093, treatment="road_closure")
    for _ in range(152):
        engine.step()
    restored = Engine.restore(engine.snapshot())
    for _ in range(48):
        assert restored.step() == engine.step()
        assert restored.core_digest() == engine.core_digest()
