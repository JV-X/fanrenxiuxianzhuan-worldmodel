"""查询由已结算的法宝、剑阵、风雷翅和虫群身份生成的外显。"""


def _equipment_visibility(request, inputs):
    first, second, projection = inputs["blades"]
    wings, array, swarm, target = (inputs[key] for key in ("wings", "array", "swarm", "target"))
    initial = request(op="start", **inputs["start"])["snapshot"]
    owner = "m2:player"
    events = [{"event_id": "equipped-owner", "kind": "spawn_creature", "identity": owner,
               "region": initial["current_chunk"]}]
    for index, identity in enumerate((wings, array, first, second, swarm)):
        events.extend([
            {"event_id": f"equipped-item-{index}", "kind": "spawn_item", "identity": identity,
             "region": initial["current_chunk"]},
            {"event_id": f"equipped-owner-{index}", "kind": "transfer_item", "identity": identity, "holder": owner},
        ])
    request(op="step", m2_events=events)

    def action(kind, **fields):
        return {"kind": kind, "actor": owner, **fields}

    def signals():
        return request(op="m2_state", domain="signals")["scene"].get("equipment", {})

    unmounted = signals()
    mounted_frame = request(op="step", m2_actions=[
        action("equip_relic", item=wings), action("equip_relic", item=array), action("form_sword_array", item=array),
        action("split_swarm", swarm=swarm, group="home", new_group="scout", count=5),
        action("attach_swarm", swarm=swarm, group="scout", target=target),
    ])["snapshot"]
    mounted = signals()
    removed_frame = request(op="step", m2_actions=[
        action("damage_relic", item=first, amount=1), action("damage_relic", item=wings, amount=1),
        action("detach_relic", item=array), action("recall_swarm", swarm=swarm, group="scout", losses=2),
    ])["snapshot"]
    removed = signals()
    swarm_state = request(op="m2_state", domain="relics")["scene"]["swarms"][swarm]["groups"]
    mounted_items = mounted.get("mounts", {})
    physical = {entity["id"]: entity for entity in mounted_frame["entities"]}
    return {
        "equipment_unmounted_absent": unmounted.get("mounts") == {} and unmounted.get("sword_arrays") == {},
        "equipment_mounts_match_entities": set(mounted_items) == {array, wings} and all(
            mounted_items[item]["parent"] == physical[item]["attached_to"] == "player"
            and mounted_items[item]["position"] == physical[item]["pos"] for item in (array, wings)
        ),
        "equipment_wings_match_real_item": mounted_items.get(wings, {}).get("kind") == "wind_thunder_wings",
        "equipment_array_excludes_projection": mounted.get("sword_arrays", {}).get(array, {}).get("swords") == [first, second]
        and request(op="m2_identity", identity=projection)["state"] is None,
        "equipment_swarm_tracks_group_identity": mounted.get("swarms", {}).get(swarm) == {
            "holder": owner, "count": 11, "groups": {"home": {"count": 6, "target": None},
                                                       "scout": {"count": 5, "target": target}},
        },
        "equipment_removes_mounts_same_tick": all(item["applied"] for item in removed_frame["m2_results"])
        and removed.get("mounts") == {} and removed.get("sword_arrays") == {},
        "equipment_swarm_after_losses": removed.get("swarms", {}).get(swarm) == {
            "holder": owner, "count": 9, "groups": swarm_state,
        } and swarm_state == {"home": {"count": 9, "target": None}},
    }


SCENARIOS = {"equipment_visibility": _equipment_visibility}

COMPLETE_RULE_CRITERIA = {"R12-08": {"equipment_visibility": (
    ("equipment_unmounted_absent", "eq", True), ("equipment_mounts_match_entities", "eq", True),
    ("equipment_wings_match_real_item", "eq", True), ("equipment_array_excludes_projection", "eq", True),
    ("equipment_swarm_tracks_group_identity", "eq", True), ("equipment_removes_mounts_same_tick", "eq", True),
    ("equipment_swarm_after_losses", "eq", True),
)}}
