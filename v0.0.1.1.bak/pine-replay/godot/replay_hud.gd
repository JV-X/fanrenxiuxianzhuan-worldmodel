extends CanvasLayer

signal branch_requested(branch_id: String)
signal seek_requested(tick: int)
signal play_requested
signal comparison_requested
signal flight_requested
signal beast_requested
signal combat_requested
signal combat_phase_requested(phase: String)
signal source_requested(source_key: String)

const INK := Color("#f3ecda")
const MUTED := Color("#b7c3b7")

var title_label: Label
var situation_label: Label
var subject_label: Label
var time_label: Label
var play_button: Button
var seek_bar: HSlider
var branch_buttons := {}
var controls: PanelContainer
var checkpoints: HBoxContainer
var comparison_row: HBoxContainer
var comparison_button: Button
var comparison_available := false
var flight_button: Button
var flight_available := false
var flight_checkpoints: HBoxContainer
var combat_button: Button
var beast_button: Button
var beast_available := false
var beast_checkpoints: HBoxContainer
const BEAST_BRANCHES := ["wait", "strike", "visit"]
var combat_available := false
var combat_checkpoints: HBoxContainer
var combat_phase_buttons := {}
const PINE_BRANCHES := ["wet", "dry"]
const FLIGHT_BRANCHES := ["direct", "graze", "avoid"]
const COMBAT_BRANCHES := ["wait", "miss", "light", "heavy"]
var sources := {}


func setup() -> void:
	var frame := MarginContainer.new()
	add_child(frame)
	frame.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	for edge in ["left", "top", "right", "bottom"]:
		frame.add_theme_constant_override("margin_" + edge, 26)
	frame.theme = _theme()

	var layout := VBoxContainer.new()
	frame.add_child(layout)
	var title_panel := _panel(layout)
	title_panel.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	var title_box := _panel_contents(title_panel)
	title_label = _label(title_box, "松林对照回放", 26, INK)
	situation_label = _label(title_box, "", 16, MUTED)
	subject_label = _label(title_box, "", 16, INK)

	var spacer := Control.new()
	spacer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	spacer.size_flags_vertical = Control.SIZE_EXPAND_FILL
	layout.add_child(spacer)

	controls = _panel(layout)
	var player := _panel_contents(controls)
	var transport := HBoxContainer.new()
	transport.add_theme_constant_override("separation", 10)
	player.add_child(transport)

	play_button = _button(transport, "播放")
	play_button.custom_minimum_size.x = 88
	play_button.pressed.connect(func() -> void: play_requested.emit())

	var branches := ButtonGroup.new()
	for choice in [
		["wet", "雨后组"], ["dry", "干燥组"], ["direct", "直穿"], ["graze", "擦边"], ["avoid", "爬升绕开"],
		["wait", "停手"], ["miss", "瞄偏"], ["light", "轻击"], ["heavy", "重击"],
		["strike", "打断灵狐"], ["visit", "打断后越岭"]
	]:
		var button := _button(transport, choice[1])
		var branch: String = choice[0]
		button.toggle_mode = true
		button.button_group = branches
		button.pressed.connect(func() -> void: branch_requested.emit(branch))
		button.visible = branch in PINE_BRANCHES
		branch_buttons[branch] = button

	time_label = _label(transport, "", 16, INK)
	time_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	time_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	time_label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER

	seek_bar = HSlider.new()
	seek_bar.step = 1
	seek_bar.custom_minimum_size.y = 20
	seek_bar.focus_mode = Control.FOCUS_NONE
	seek_bar.value_changed.connect(func(value: float) -> void: seek_requested.emit(roundi(value)))
	player.add_child(seek_bar)

	checkpoints = HBoxContainer.new()
	checkpoints.add_theme_constant_override("separation", 8)
	player.add_child(checkpoints)
	flight_checkpoints = HBoxContainer.new()
	flight_checkpoints.add_theme_constant_override("separation", 8)
	player.add_child(flight_checkpoints)
	flight_checkpoints.hide()
	combat_checkpoints = HBoxContainer.new()
	combat_checkpoints.add_theme_constant_override("separation", 8)
	player.add_child(combat_checkpoints)
	combat_checkpoints.hide()
	var timing_group := ButtonGroup.new()
	for choice in [["charge", "蓄火时出剑"], ["cast", "喷火时出剑"]]:
		var button := _button(combat_checkpoints, choice[1])
		var phase: String = choice[0]
		button.toggle_mode = true
		button.button_group = timing_group
		button.pressed.connect(func() -> void: combat_phase_requested.emit(phase))
		combat_phase_buttons[phase] = button
	var strike := _button(combat_checkpoints, "跳到出剑")
	strike.pressed.connect(func() -> void: seek_requested.emit(84 if combat_phase_buttons["cast"].button_pressed else 48))
	var aftermath := _button(combat_checkpoints, "查看后果")
	aftermath.pressed.connect(func() -> void: seek_requested.emit(154))
	beast_checkpoints = HBoxContainer.new()
	beast_checkpoints.add_theme_constant_override("separation", 8)
	player.add_child(beast_checkpoints)
	beast_checkpoints.hide()
	comparison_row = HBoxContainer.new()
	comparison_row.add_theme_constant_override("separation", 8)
	player.add_child(comparison_row)
	comparison_row.hide()
	comparison_button = _button(comparison_row, "F 留出对照")
	comparison_button.name = "ComparisonButton"
	comparison_button.hide()
	comparison_button.pressed.connect(func() -> void: comparison_requested.emit())
	flight_button = _button(comparison_row, "御剑避火")
	flight_button.name = "FlightButton"
	flight_button.hide()
	flight_button.pressed.connect(func() -> void: flight_requested.emit())
	combat_button = _button(comparison_row, "剑气对照")
	combat_button.name = "CombatButton"
	combat_button.hide()
	combat_button.pressed.connect(func() -> void: combat_requested.emit())
	beast_button = _button(comparison_row, "双灵兽回访")
	beast_button.name = "BeastButton"
	beast_button.hide()
	beast_button.pressed.connect(func() -> void: beast_requested.emit())

	var source_group := ButtonGroup.new()
	for choice in [["branches", "参考模拟器"], ["model_branches", "自训 F"]]:
		var button := _button(comparison_row, choice[1])
		var key: String = choice[0]
		button.name = "ModelButton" if key == "model_branches" else "ReferenceButton"
		button.toggle_mode = true
		button.button_group = source_group
		button.pressed.connect(func() -> void: source_requested.emit(key))
		sources[key] = button
	show_comparison(false)


func set_comparison_available() -> void:
	comparison_available = true
	comparison_button.show()
	comparison_row.show()


func set_flight_available() -> void:
	flight_available = true
	flight_button.show()
	comparison_row.show()


func show_flight(active: bool, pine_comparison: bool) -> void:
	title_label.text = "御剑避火与伤势" if active else "松林对照回放"
	flight_button.text = "回到松林" if active else "御剑避火"
	comparison_button.visible = not active and comparison_available
	combat_button.visible = not active and combat_available
	checkpoints.visible = not active
	flight_checkpoints.visible = active
	beast_button.visible = not active and beast_available
	_set_visible_branches(FLIGHT_BRANCHES if active else PINE_BRANCHES)
	for button in sources.values():
		button.visible = active or pine_comparison


func set_combat_available() -> void:
	combat_available = true
	combat_button.show()
	comparison_row.show()


func show_combat(active: bool, pine_comparison: bool, last_tick: int) -> void:
	title_label.text = "剑气命中与打断" if active else "松林对照回放"
	combat_button.text = "回到松林" if active else "剑气对照"
	flight_button.visible = not active and flight_available
	comparison_button.visible = not active and comparison_available
	checkpoints.visible = not active
	combat_checkpoints.visible = active
	beast_button.visible = not active and beast_available
	_set_visible_branches(COMBAT_BRANCHES if active else PINE_BRANCHES)
	seek_bar.set_value_no_signal(0)
	seek_bar.max_value = last_tick
	for button in sources.values():
		button.visible = active or pine_comparison


func set_beast_available() -> void:
	beast_available = true
	beast_button.show()
	comparison_row.show()


func show_beasts(active: bool, pine_comparison: bool, last_tick: int) -> void:
	title_label.text = "双灵兽与越岭回访" if active else "松林对照回放"
	beast_button.text = "回到松林" if active else "双灵兽回访"
	flight_button.visible = not active and flight_available
	combat_button.visible = not active and combat_available
	comparison_button.visible = not active and comparison_available
	checkpoints.visible = not active
	beast_checkpoints.visible = active
	_set_visible_branches(BEAST_BRANCHES if active else PINE_BRANCHES)
	seek_bar.set_value_no_signal(0)
	seek_bar.max_value = last_tick
	for button in sources.values():
		button.visible = active or pine_comparison


func show_beast_snapshot(snapshot: Dictionary) -> void:
	var animals: Dictionary = snapshot["beasts"]
	var fox: Dictionary = animals["fox-1"]
	var crow: Dictionary = animals["crow-1"]
	var phases := {"patrol": "巡游", "charging": "蓄火", "casting": "喷火", "recovering": "恢复"}
	var tree: Dictionary = snapshot["entities"]["pine-1"]
	var wood := "松树未燃"
	if tree["burning"]:
		wood = "松树燃烧"
	elif tree["scorched"]:
		wood = "松树留有焦痕"
	var player: Dictionary = snapshot["entities"]["han-li"]
	var location := "山脊" if player["region_id"] == "ridge" else "松谷"
	if snapshot["away"]:
		location += " · 松谷状态记录"
	situation_label.text = "%s  ·  %s" % [location, wood]
	subject_label.text = "灵狐 %s · 伤势 %.1f%%    离火鸦 %s · 伤势 %.1f%%" % [
		phases[fox["phase"]], float(fox["injury"]) * 100.0,
		phases[crow["phase"]], float(crow["injury"]) * 100.0,
	]


func show_combat_phase(phase: String) -> void:
	for key in combat_phase_buttons:
		combat_phase_buttons[key].set_pressed_no_signal(key == phase)


func _set_visible_branches(visible_branches: Array) -> void:
	for branch in branch_buttons:
		branch_buttons[branch].visible = branch in visible_branches


func show_comparison(active: bool) -> void:
	comparison_button.text = "回到原回放" if active else "F 留出对照"
	for button in sources.values():
		button.visible = active
	show_source("branches")


func show_source(key: String) -> void:
	for source in sources:
		sources[source].set_pressed_no_signal(source == key)


func configure(last_tick: int, tick_rate: int) -> void:
	seek_bar.max_value = last_tick
	_add_checkpoints(beast_checkpoints, [[5.5, "打断时刻"], [10.0, "越岭离屏"], [25.0, "离屏中"], [40.0, "折返松谷"]], 44 * tick_rate, tick_rate)
	_add_checkpoints(checkpoints, [[6.0, "岭上观雨"], [14.5, "灵狐喷火"], [36.0, "折返看焦痕"]], last_tick, tick_rate)
	_add_checkpoints(flight_checkpoints, [[0.0, "起点"], [3.58, "经过火流"], [5.0, "飞离火流"], [12.0, "伤势恢复"]], last_tick, tick_rate)


func _add_checkpoints(row: HBoxContainer, points: Array, last_tick: int, tick_rate: int) -> void:
	for checkpoint in points:
		var tick := roundi(float(checkpoint[0]) * tick_rate)
		if tick <= last_tick:
			var button := _button(row, checkpoint[1])
			button.pressed.connect(func() -> void: seek_requested.emit(tick))


func show_error() -> void:
	situation_label.text = "无法加载回放记录，请重新生成数据。"
	subject_label.hide()
	controls.hide()


func show_snapshot(snapshot: Dictionary, region_name: String) -> void:
	var entities: Dictionary = snapshot["entities"]
	var fox: Dictionary = entities["fox-1"]
	var tree: Dictionary = entities["pine-1"]
	var rain_state := "松谷降雨" if float(snapshot["weather"]["pine_valley"]) > 0 else "松谷无雨"
	var fox_labels := {"idle": "灵狐静候", "charging": "灵狐蓄火", "casting": "灵狐喷火", "recovering": "灵狐收招"}
	situation_label.text = "%s  ·  %s  ·  %s" % [region_name, rain_state, fox_labels[fox["phase"]]]
	var tree_state := "未起火"
	if tree["burning"]:
		tree_state = "正在燃烧"
	elif tree["scorched"]:
		tree_state = "已留焦痕"
	subject_label.text = "松树 pine-1  ·  湿度 %d%%  ·  %s" % [
		roundi(float(tree["moisture"]) * 100), tree_state
	]
	if tree.has("heat"):
		subject_label.text += "  ·  蓄热 %.2f" % float(tree["heat"])



func show_flight_snapshot(snapshot: Dictionary) -> void:
	var contact := "正在受火" if snapshot["contact"] else "当前未受火"
	var casting := "灵狐喷火" if snapshot["casting"] else "当前无火流"
	situation_label.text = "%s  ·  %s" % [casting, contact]
	subject_label.text = "韩立伤势 %.1f%%  ·  受火程度 %.0f%%" % [
		float(snapshot["injury"]) * 100.0, float(snapshot["exposure"]) * 100.0
	]


func show_combat_snapshot(snapshot: Dictionary, shot: Dictionary) -> void:
	var state: Dictionary = snapshot["combat"]
	var phases := {"idle": "灵狐静候", "charging": "灵狐蓄火", "casting": "灵狐喷火", "recovering": "灵狐收招", "interrupted": "灵狐施法中断"}
	var result := "尚未出剑"
	if not shot.is_empty():
		var attack: Dictionary = shot["result"]
		result = "命中并打断" if attack["interrupt"] else ("命中" if attack["hit"] else "剑气落空")
	var tree: Dictionary = snapshot["entities"]["pine-1"]
	var wood := "松树未燃"
	if tree["burning"]:
		wood = "松树燃烧"
	elif tree["scorched"]:
		wood = "松树留有焦痕"
	situation_label.text = "%s  ·  %s  ·  %s" % [phases[state["phase"]], result, wood]
	subject_label.text = "灵狐伤势 %.1f%%  ·  韩立伤势 %.1f%%" % [
		float(state["fox_injury"]) * 100.0, float(state["player_injury"]) * 100.0
	]


func show_transport(branch_id: String, tick: int, last_tick: int, tick_rate: int, playing: bool) -> void:
	seek_bar.set_value_no_signal(tick)
	time_label.text = "%s / %s" % [_clock(float(tick) / tick_rate), _clock(float(last_tick) / tick_rate)]
	play_button.text = "暂停" if playing else ("重播" if tick == last_tick else "播放")
	for branch in branch_buttons:
		branch_buttons[branch].set_pressed_no_signal(branch == branch_id)


func _clock(seconds: float) -> String:
	return "%02d:%05.2f" % [floori(seconds / 60.0), fmod(seconds, 60.0)]


func _panel(parent: Control) -> PanelContainer:
	var panel := PanelContainer.new()
	panel.add_theme_stylebox_override("panel", _box(Color(0.060, 0.096, 0.085, 0.94), Color("#4a6153")))
	parent.add_child(panel)
	return panel


func _panel_contents(panel: PanelContainer) -> VBoxContainer:
	var inset := MarginContainer.new()
	for edge in ["left", "top", "right", "bottom"]:
		inset.add_theme_constant_override("margin_" + edge, 14)
	panel.add_child(inset)
	var contents := VBoxContainer.new()
	contents.add_theme_constant_override("separation", 6)
	inset.add_child(contents)
	return contents


func _label(parent: Control, text: String, size: int, color: Color) -> Label:
	var label := Label.new()
	label.text = text
	label.add_theme_font_size_override("font_size", size)
	label.add_theme_color_override("font_color", color)
	parent.add_child(label)
	return label


func _button(parent: Control, text: String) -> Button:
	var button := Button.new()
	button.text = text
	button.focus_mode = Control.FOCUS_NONE
	button.custom_minimum_size.y = 32
	parent.add_child(button)
	return button


func _theme() -> Theme:
	var theme := Theme.new()
	var font := SystemFont.new()
	font.font_names = PackedStringArray(["PingFang SC", "Hiragino Sans GB", "Noto Sans CJK SC"])
	theme.default_font = font
	theme.default_font_size = 16
	for state in ["font_color", "font_hover_color", "font_pressed_color", "font_focus_color"]:
		theme.set_color(state, "Button", INK)
	theme.set_stylebox("normal", "Button", _box(Color("#22352e"), Color("#4c6557")))
	theme.set_stylebox("hover", "Button", _box(Color("#2e483d"), Color("#7f9888")))
	theme.set_stylebox("pressed", "Button", _box(Color("#4f5b38"), Color("#ddba75")))
	theme.set_stylebox("hover_pressed", "Button", _box(Color("#526241"), Color("#ddba75")))
	return theme


func _box(fill: Color, outline: Color) -> StyleBoxFlat:
	var box := StyleBoxFlat.new()
	box.bg_color = fill
	box.border_color = outline
	box.set_border_width_all(1)
	box.set_corner_radius_all(9)
	box.content_margin_left = 12
	box.content_margin_right = 12
	return box
