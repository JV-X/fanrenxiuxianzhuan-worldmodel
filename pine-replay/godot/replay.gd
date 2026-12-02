extends Node

const ReplayRecord = preload("res://replay_record.gd")
const COMPARISON_PATH := "res://data/pine_f_comparison.json"
const COMBAT_PATH := "res://data/combat_f_comparison.json"
const BEAST_PATH := "res://data/beast_f_comparison.json"
const FLIGHT_PATH := "res://data/flight_f_comparison.json"

@export_file("*.json") var replay_path := "res://data/pine_replay.json"

@onready var view = $MountainView
@onready var hud = $HUD

var current_tick := 0
var branch_id := "wet"
var tick_rate := 24
var last_tick := 0
var position_in_ticks := 0.0
var playing := false
var record: Dictionary
var original_record: Dictionary
var comparison_record: Dictionary
var flight_record: Dictionary
var combat_record: Dictionary
var beast_record: Dictionary
var beast_active := false
var combat_active := false
var combat_phase := "charge"
var pine_last_tick := 0
var pine_position := 0.0
var comparison_active := false
var flight_active := false
var pine_branch := "wet"
var pine_source := "branches"
var source_key := "branches"


func _ready() -> void:
	hud.setup()
	original_record = ReplayRecord.read(replay_path)
	record = original_record
	if record.is_empty():
		hud.show_error()
		return

	tick_rate = int(record["tick_rate"])
	last_tick = record["branches"]["wet"]["snapshots"].size() - 1
	pine_last_tick = last_tick
	view.build(record["initial"])
	hud.configure(last_tick, tick_rate)
	hud.branch_requested.connect(set_branch)
	hud.seek_requested.connect(seek_tick)
	hud.play_requested.connect(_toggle_play)
	if replay_path == "res://data/pine_replay.json":
		comparison_record = ReplayRecord.read(COMPARISON_PATH)
		if _compatible_comparison():
			hud.comparison_requested.connect(_toggle_comparison)
			hud.set_comparison_available()
		flight_record = ReplayRecord.read_flight(FLIGHT_PATH)
		if _compatible_record(flight_record, "direct"):
			view.build_flight(flight_record["fire"])
			hud.flight_requested.connect(_toggle_flight)
			hud.set_flight_available()
		combat_record = ReplayRecord.read_combat(COMBAT_PATH)
		if not combat_record.is_empty() and combat_record["tick_rate"] == tick_rate and _same_scenery(combat_record["initial"]):
			view.build_combat(combat_record["fire"])
			hud.combat_requested.connect(_toggle_combat)
			hud.combat_phase_requested.connect(_set_combat_phase)
			hud.set_combat_available()
		beast_record = ReplayRecord.read_beasts(BEAST_PATH)
		if not beast_record.is_empty() and _same_scenery(beast_record["initial"], ["pine-1"]):
			view.build_beasts()
			hud.beast_requested.connect(_toggle_beasts)
			hud.set_beast_available()
		hud.source_requested.connect(_select_source)
	_show_frame()


func is_ready_to_play() -> bool:
	return not record.is_empty()


func active_snapshot() -> Dictionary:
	return _active_frames()[current_tick]


func seek_tick(tick: int) -> void:
	if not is_ready_to_play():
		return
	playing = false
	position_in_ticks = float(clampi(tick, 0, last_tick))
	_show_frame()


func set_branch(requested: String) -> void:
	if is_ready_to_play() and record["branches"].has(_branch_key(requested)):
		branch_id = requested
		_update_flight_path()
		_show_frame(true)


func _branch_key(branch: String) -> String:
	return combat_phase + "_" + branch if combat_active else branch


func _active_frames() -> Array:
	return record[source_key][_branch_key(branch_id)]["snapshots"]


func _toggle_combat() -> void:
	if flight_active or beast_active:
		return
	combat_active = not combat_active
	playing = false
	if combat_active:
		pine_branch = branch_id
		pine_source = source_key
		pine_position = position_in_ticks
		combat_phase = "charge"
		branch_id = "wait"
		source_key = "branches"
		record = combat_record
		last_tick = _active_frames().size() - 1
		position_in_ticks = 0.0
	else:
		record = comparison_record if comparison_active else original_record
		branch_id = pine_branch
		source_key = pine_source
		last_tick = pine_last_tick
		position_in_ticks = pine_position
	view.set_combat_visible(combat_active)
	hud.show_combat(combat_active, comparison_active, last_tick)
	hud.show_combat_phase(combat_phase)
	hud.show_source(source_key)
	_show_frame(true)


func _toggle_beasts() -> void:
	if flight_active or combat_active:
		return
	beast_active = not beast_active
	playing = false
	if beast_active:
		pine_branch = branch_id
		pine_source = source_key
		pine_position = position_in_ticks
		branch_id = "wait"
		source_key = "branches"
		record = beast_record
		last_tick = _active_frames().size() - 1
		position_in_ticks = 0.0
	else:
		record = comparison_record if comparison_active else original_record
		branch_id = pine_branch
		source_key = pine_source
		last_tick = pine_last_tick
		position_in_ticks = pine_position
	view.set_beasts_visible(beast_active)
	hud.show_beasts(beast_active, comparison_active, last_tick)
	hud.show_source(source_key)
	_show_frame(true)


func _set_combat_phase(phase: String) -> void:
	if combat_active and phase in ["charge", "cast"]:
		combat_phase = phase
		hud.show_combat_phase(phase)
		_show_frame(true)


func _compatible_comparison() -> bool:
	return (
		comparison_record.has("model_branches")
		and comparison_record["initial"] == original_record["initial"]
		and _compatible_record(comparison_record, "wet")
	)


func _compatible_record(candidate: Dictionary, first_branch: String) -> bool:
	return (
		not candidate.is_empty()
		and _same_scenery(candidate["initial"])
		and candidate["tick_rate"] == tick_rate
		and candidate["branches"][first_branch]["snapshots"].size() == last_tick + 1
	)


func _same_scenery(candidate: Dictionary, fixed_entities: Array = ["fox-1", "pine-1"]) -> bool:
	var initial: Dictionary = original_record["initial"]
	for key in ["terrain", "regions", "forest"]:
		if candidate[key] != initial[key]:
			return false
	for id in fixed_entities:
		if candidate["entities"][id] != initial["entities"][id]:
			return false
	return true


func _toggle_comparison() -> void:
	if flight_active or combat_active or beast_active:
		return
	comparison_active = not comparison_active
	record = comparison_record if comparison_active else original_record
	source_key = "branches"
	hud.show_comparison(comparison_active)
	_show_frame(true)


func _toggle_flight() -> void:
	if combat_active or beast_active:
		return
	flight_active = not flight_active
	if flight_active:
		pine_branch = branch_id
		pine_source = source_key
		branch_id = "direct"
		source_key = "branches"
		record = flight_record
	else:
		branch_id = pine_branch
		source_key = pine_source
		record = comparison_record if comparison_active else original_record
	view.set_flight_visible(flight_active)
	hud.show_flight(flight_active, comparison_active)
	hud.show_source(source_key)
	_update_flight_path()
	_show_frame(true)


func _update_flight_path() -> void:
	if flight_active:
		view.set_flight_path(record[source_key][branch_id]["snapshots"])


func _select_source(key: String) -> void:
	if (comparison_active or flight_active or combat_active or beast_active) and key in ["branches", "model_branches"] and record.has(key):
		source_key = key
		hud.show_source(key)
		_update_flight_path()
		_show_frame(true)


func _process(delta: float) -> void:
	if playing:
		position_in_ticks = minf(position_in_ticks + delta * tick_rate, last_tick)
		playing = position_in_ticks < last_tick
		_show_frame()


func _unhandled_key_input(event: InputEvent) -> void:
	if not event is InputEventKey or not event.is_pressed() or event.is_echo():
		return
	match event.keycode:
		KEY_SPACE:
			_toggle_play()
		KEY_1:
			set_branch("wait" if combat_active or beast_active else ("direct" if flight_active else "wet"))
		KEY_2:
			set_branch("strike" if beast_active else ("miss" if combat_active else ("graze" if flight_active else "dry")))
		KEY_3:
			set_branch("visit" if beast_active else ("light" if combat_active else "avoid"))
		KEY_4:
			if combat_active:
				set_branch("heavy")
		KEY_R:
			seek_tick(0)
		_:
			return
	get_viewport().set_input_as_handled()


func _toggle_play() -> void:
	if not is_ready_to_play():
		return
	if position_in_ticks >= last_tick:
		position_in_ticks = 0.0
	playing = not playing
	_show_frame(true)


func _show_frame(refresh_hud: bool = false) -> void:
	var previous_tick := current_tick
	current_tick = floori(position_in_ticks)
	var frames := _active_frames()
	var snapshot: Dictionary = frames[current_tick]
	var following: Dictionary = frames[mini(current_tick + 1, last_tick)]
	var fraction := position_in_ticks - current_tick
	var refresh := refresh_hud or previous_tick != current_tick or not playing
	if beast_active:
		view.apply_beast_snapshot(snapshot, following, fraction, position_in_ticks / tick_rate, _last_shot(frames))
		if refresh:
			hud.show_beast_snapshot(snapshot)
	elif combat_active:
		var shot := _last_shot(frames)
		view.apply_combat_snapshot(snapshot, following, fraction, position_in_ticks / tick_rate, shot)
		if refresh:
			hud.show_combat_snapshot(snapshot, shot)
	elif flight_active:
		view.apply_flight_snapshot(snapshot, following, fraction, position_in_ticks / tick_rate)
		if refresh:
			hud.show_flight_snapshot(snapshot)
	else:
		view.apply_snapshot(snapshot, following, fraction, position_in_ticks / tick_rate)
		if refresh:
			var region: String = snapshot["entities"]["han-li"]["region_id"]
			var region_name: String = record["initial"]["regions"][region]["name"]
			hud.show_snapshot(snapshot, region_name)
	if refresh:
		hud.show_transport(branch_id, current_tick, last_tick, tick_rate, playing)


func _last_shot(frames: Array) -> Dictionary:
	for tick in range(current_tick, -1, -1):
		var combat: Dictionary = frames[tick] if beast_active else frames[tick]["combat"]
		if combat["sword_ray"] != null:
			return {"result": combat, "age": current_tick - tick}
	return {}
