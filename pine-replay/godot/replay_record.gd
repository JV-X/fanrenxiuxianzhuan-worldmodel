extends RefCounted

const REGIONS := ["wetland", "pine_valley", "ridge"]
const FOX_PHASES := ["idle", "charging", "casting", "recovering"]


static func read(path: String) -> Dictionary:
	if not FileAccess.file_exists(path):
		return {}
	var record: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not record is Dictionary or record.get("schema_version") != 1:
		return {}
	var rate: Variant = record.get("tick_rate")
	if not _number(rate) or rate < 1 or rate != floorf(rate):
		return {}
	if not _valid_initial(_dictionary(record, "initial")):
		return {}

	var frame_count := _branch_length(_dictionary(record, "branches"))
	if frame_count == 0:
		return {}
	if record.has("model_branches") and _branch_length(_dictionary(record, "model_branches")) != frame_count:
		return {}
	return record


static func _branch_length(branches: Dictionary) -> int:
	var frame_count := 0
	for branch in ["wet", "dry"]:
		var frames: Variant = _dictionary(branches, branch).get("snapshots")
		if not frames is Array or frames.size() < 2:
			return 0
		if frame_count > 0 and frames.size() != frame_count:
			return 0
		for tick in frames.size():
			if not _valid_snapshot(frames[tick], tick):
				return 0
		frame_count = frames.size()
	return frame_count


static func _valid_initial(initial: Dictionary) -> bool:
	var terrain := _dictionary(initial, "terrain")
	if not _vector(terrain.get("origin_xz"), 2) or not _positive(terrain.get("spacing")):
		return false
	var heights: Variant = terrain.get("heights")
	if not heights is Array or heights.size() < 2 or not heights[0] is Array or heights[0].size() < 2:
		return false
	for row in heights:
		if not _vector(row, heights[0].size()):
			return false

	var lake := _dictionary(terrain, "lake")
	if not _vector(lake.get("position"), 3) or not _vector(lake.get("size_xz"), 2):
		return false
	if lake["size_xz"][0] <= 0 or lake["size_xz"][1] <= 0:
		return false

	var regions := _dictionary(initial, "regions")
	for region_id in REGIONS:
		var region := _dictionary(regions, region_id)
		if not region.get("name") is String or not _vector(region.get("x_range"), 2):
			return false

	var entities := _dictionary(initial, "entities")
	for entity_id in ["han-li", "fox-1", "pine-1"]:
		if not _vector(_dictionary(entities, entity_id).get("position"), 3):
			return false
	if not _positive(entities["pine-1"].get("height")):
		return false

	var forest: Variant = initial.get("forest")
	if not forest is Array:
		return false
	for tree in forest:
		if not tree is Dictionary or not _vector(tree.get("position"), 3):
			return false
		if not _positive(tree.get("height")) or not _unit_interval(tree.get("shade")):
			return false
	return true


static func _valid_snapshot(snapshot: Variant, tick: int) -> bool:
	if not snapshot is Dictionary or snapshot.get("tick") != tick:
		return false
	var weather := _dictionary(snapshot, "weather")
	for region_id in REGIONS:
		if not _unit_interval(weather.get(region_id)):
			return false

	var entities := _dictionary(snapshot, "entities")
	var player := _dictionary(entities, "han-li")
	if player.get("region_id") not in REGIONS:
		return false
	if not _vector(player.get("position"), 3) or not _vector(player.get("look_at"), 3):
		return false
	var fox := _dictionary(entities, "fox-1")
	if fox.get("phase") not in FOX_PHASES or not fox.has("fire_target_id"):
		return false
	if fox["fire_target_id"] != null and fox["fire_target_id"] != "pine-1":
		return false
	var tree := _dictionary(entities, "pine-1")
	if tree.has("heat") and (not _number(tree["heat"]) or tree["heat"] < 0):
		return false
	return _unit_interval(tree.get("moisture")) and tree.get("burning") is bool and tree.get("scorched") is bool


static func _dictionary(values: Dictionary, key: String) -> Dictionary:
	var value: Variant = values.get(key)
	return value if value is Dictionary else {}


static func _vector(values: Variant, width: int) -> bool:
	if not values is Array or values.size() != width:
		return false
	for value in values:
		if not _number(value):
			return false
	return true


static func _number(value: Variant) -> bool:
	return (value is float or value is int) and is_finite(float(value))


static func _positive(value: Variant) -> bool:
	return _number(value) and value > 0


static func _unit_interval(value: Variant) -> bool:
	return _number(value) and value >= 0 and value <= 1
