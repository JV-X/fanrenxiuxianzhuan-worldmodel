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


static func read_beasts(path: String) -> Dictionary:
	if not FileAccess.file_exists(path):
		return {}
	var data: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not data is Dictionary or data.get("schema_version") != 1:
		return {}
	var initial := _dictionary(data, "initial")
	if not _valid_initial(initial) or data.get("tick_rate") != 24:
		return {}
	var opening_beasts := _dictionary(initial, "beasts")
	for id in ["fox-1", "crow-1"]:
		var beast := _dictionary(opening_beasts, id)
		var entity := _dictionary(initial["entities"], id)
		if not _vector(beast.get("position"), 3) or entity.get("position") != beast["position"]:
			return {}
	var first: Dictionary = initial["entities"]["han-li"]
	var frame_count := 0
	for source in ["branches", "model_branches"]:
		var tracks := _dictionary(data, source)
		for branch in ["wait", "strike", "visit"]:
			var frames: Variant = _dictionary(tracks, branch).get("snapshots")
			if not frames is Array or frames.size() < 2 or (frame_count != 0 and frames.size() != frame_count):
				return {}
			frame_count = frames.size()
			for tick in frame_count:
				if not _valid_snapshot(frames[tick], tick) or not _valid_beast_frame(frames[tick]):
					return {}
			if frames[0]["entities"]["han-li"]["position"] != first["position"]:
				return {}
			if frames[0]["beasts"] != initial.get("beasts") or frames[0]["player_injury"] != first.get("injury"):
				return {}
	return data


static func _valid_beast_frame(frame: Dictionary) -> bool:
	var animals := _dictionary(frame, "beasts")
	for id in ["fox-1", "crow-1"]:
		var animal := _dictionary(animals, id)
		if not _vector(animal.get("position"), 3) or not _unit_interval(animal.get("injury")):
			return false
		if animal.get("phase") not in ["patrol", "charging", "casting", "recovering"]:
			return false
		var age: Variant = animal.get("phase_age")
		if not _number(animal.get("heading")) or absf(animal["heading"]) != 1.0 or not _number(age) or age < 0 or age != floorf(age):
			return false
	if not frame.get("away") is bool or not _unit_interval(frame.get("player_injury")):
		return false
	if not frame.get("hit") is bool or not frame.get("interrupted") is bool or not frame.has("sword_ray"):
		return false
	var ray: Variant = frame["sword_ray"]
	if ray == null:
		return not frame["hit"] and not frame["interrupted"]
	return ray is Array and ray.size() == 2 and _vector(ray[0], 3) and _vector(ray[1], 3) and ray[0] != ray[1]


static func read_combat(path: String) -> Dictionary:
	if not FileAccess.file_exists(path):
		return {}
	var record: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not record is Dictionary or record.get("schema_version") != 1:
		return {}
	var initial := _dictionary(record, "initial")
	var fire := _dictionary(record, "fire")
	if not _valid_initial(initial) or not _positive(record.get("tick_rate")):
		return {}
	if not _vector(fire.get("start"), 3) or not _vector(fire.get("end"), 3):
		return {}
	if fire["start"] == fire["end"] or not _positive(fire.get("radius")):
		return {}
	var player: Dictionary = initial["entities"]["han-li"]
	if not _unit_interval(player.get("injury")):
		return {}
	var frame_count := 0
	for source in ["branches", "model_branches"]:
		var tracks := _dictionary(record, source)
		for phase in ["charge", "cast"]:
			for branch in ["wait", "miss", "light", "heavy"]:
				var frames: Variant = _dictionary(tracks, phase + "_" + branch).get("snapshots")
				if not frames is Array or frames.size() < 2 or (frame_count and frames.size() != frame_count):
					return {}
				frame_count = frames.size()
				for tick in frame_count:
					if not _valid_snapshot(frames[tick], tick) or not _valid_combat_frame(frames[tick]):
						return {}
				if frames[0]["entities"]["han-li"]["position"] != player["position"] or frames[0]["combat"]["player_injury"] != player["injury"]:
					return {}
	return record


static func _valid_combat_frame(frame: Dictionary) -> bool:
	var combat := _dictionary(frame, "combat")
	if combat.get("phase") not in ["idle", "charging", "casting", "recovering", "interrupted"]:
		return false
	for field in ["fox_injury", "player_injury", "exposure"]:
		if not _unit_interval(combat.get(field)):
			return false
	if not combat.get("hit") is bool or not combat.get("interrupt") is bool or not combat.has("sword_ray"):
		return false
	var ray: Variant = combat["sword_ray"]
	if ray == null:
		return not combat["hit"] and not combat["interrupt"]
	return ray is Array and ray.size() == 2 and _vector(ray[0], 3) and _vector(ray[1], 3) and ray[0] != ray[1]


static func read_flight(path: String) -> Dictionary:
	if not FileAccess.file_exists(path):
		return {}
	var record: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not record is Dictionary or record.get("schema_version") != 1:
		return {}
	var fire := _dictionary(record, "fire")
	if not _vector(fire.get("start"), 3) or not _vector(fire.get("end"), 3):
		return {}
	if fire["start"] == fire["end"] or not _positive(fire.get("radius")) or not _positive(fire.get("effort")):
		return {}
	var rate: Variant = record.get("tick_rate")
	if not _positive(rate) or rate != floorf(rate) or not _valid_initial(_dictionary(record, "initial")):
		return {}
	var player: Dictionary = record["initial"]["entities"]["han-li"]
	if not _unit_interval(player.get("injury")):
		return {}
	var frame_count := 0
	for source in ["branches", "model_branches"]:
		var branches := _dictionary(record, source)
		for branch in ["direct", "graze", "avoid"]:
			var frames: Variant = _dictionary(branches, branch).get("snapshots")
			if not frames is Array or frames.size() < 2:
				return {}
			if frame_count > 0 and frames.size() != frame_count:
				return {}
			frame_count = frames.size()
			for tick in frame_count:
				var frame: Variant = frames[tick]
				if not frame is Dictionary or frame.get("tick") != tick or not _vector(frame.get("position"), 3):
					return {}
				if not _unit_interval(frame.get("injury")) or not _unit_interval(frame.get("exposure")):
					return {}
				if not frame.get("contact") is bool or not frame.get("casting") is bool:
					return {}
			if frames[0]["position"] != player["position"] or frames[0]["injury"] != player["injury"]:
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
