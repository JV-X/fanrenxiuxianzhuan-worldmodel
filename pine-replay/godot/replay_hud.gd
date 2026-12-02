extends CanvasLayer

signal branch_requested(branch_id: String)
signal seek_requested(tick: int)
signal play_requested
signal comparison_requested
signal source_requested(source_key: String)

const INK := Color("#f3ecda")
const MUTED := Color("#b7c3b7")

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
	_label(title_box, "松林对照回放", 26, INK)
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
	for choice in [["wet", "雨后组"], ["dry", "干燥组"]]:
		var button := _button(transport, choice[1])
		var branch: String = choice[0]
		button.toggle_mode = true
		button.button_group = branches
		button.pressed.connect(func() -> void: branch_requested.emit(branch))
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
	comparison_row = HBoxContainer.new()
	comparison_row.add_theme_constant_override("separation", 8)
	player.add_child(comparison_row)
	comparison_row.hide()
	comparison_button = _button(comparison_row, "F 留出对照")
	comparison_button.name = "ComparisonButton"
	comparison_button.pressed.connect(func() -> void: comparison_requested.emit())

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
	comparison_row.show()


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
	for checkpoint in [[6.0, "岭上观雨"], [14.5, "灵狐喷火"], [36.0, "折返看焦痕"]]:
		var tick := roundi(float(checkpoint[0]) * tick_rate)
		if tick <= last_tick:
			var button := _button(checkpoints, checkpoint[1])
			button.pressed.connect(func() -> void: seek_requested.emit(tick))


func show_error() -> void:
	situation_label.text = "无法加载回放记录，请重新生成数据。"
	subject_label.hide()
	controls.hide()


func show_snapshot(
	snapshot: Dictionary, region_name: String, branch_id: String,
	tick: int, last_tick: int, tick_rate: int, playing: bool
) -> void:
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
