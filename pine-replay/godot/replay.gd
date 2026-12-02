extends Node

const ReplayRecord = preload("res://replay_record.gd")
const COMPARISON_PATH := "res://data/pine_f_comparison.json"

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
var comparison_active := false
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
	view.build(record["initial"])
	hud.configure(last_tick, tick_rate)
	hud.branch_requested.connect(set_branch)
	hud.seek_requested.connect(seek_tick)
	hud.play_requested.connect(_toggle_play)
	if replay_path == "res://data/pine_replay.json":
		comparison_record = ReplayRecord.read(COMPARISON_PATH)
		if _compatible_comparison():
			hud.comparison_requested.connect(_toggle_comparison)
			hud.source_requested.connect(_select_source)
			hud.set_comparison_available()
	_show_frame()


func is_ready_to_play() -> bool:
	return not record.is_empty()


func active_snapshot() -> Dictionary:
	return record[source_key][branch_id]["snapshots"][current_tick]


func seek_tick(tick: int) -> void:
	if not is_ready_to_play():
		return
	playing = false
	position_in_ticks = float(clampi(tick, 0, last_tick))
	_show_frame()


func set_branch(requested: String) -> void:
	if is_ready_to_play() and record["branches"].has(requested):
		branch_id = requested
		_show_frame(true)


func _compatible_comparison() -> bool:
	return (
		comparison_record.has("model_branches")
		and comparison_record["initial"] == original_record["initial"]
		and comparison_record["tick_rate"] == tick_rate
		and comparison_record["branches"]["wet"]["snapshots"].size() == last_tick + 1
	)


func _toggle_comparison() -> void:
	comparison_active = not comparison_active
	record = comparison_record if comparison_active else original_record
	source_key = "branches"
	hud.show_comparison(comparison_active)
	_show_frame(true)


func _select_source(key: String) -> void:
	if comparison_active and record.has(key):
		source_key = key
		hud.show_source(key)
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
			set_branch("wet")
		KEY_2:
			set_branch("dry")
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
	var frames: Array = record[source_key][branch_id]["snapshots"]
	var snapshot: Dictionary = frames[current_tick]
	var following: Dictionary = frames[mini(current_tick + 1, last_tick)]
	var fraction := position_in_ticks - current_tick
	view.apply_snapshot(snapshot, following, fraction, position_in_ticks / tick_rate)
	if refresh_hud or previous_tick != current_tick or not playing:
		var region: String = snapshot["entities"]["han-li"]["region_id"]
		var region_name: String = record["initial"]["regions"][region]["name"]
		hud.show_snapshot(snapshot, region_name, branch_id, current_tick, last_tick, tick_rate, playing)
