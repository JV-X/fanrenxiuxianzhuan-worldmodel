extends SceneTree

var failures := 0


func _initialize() -> void:
	call_deferred("_run")


func _check(condition: bool, message: String) -> void:
	if not condition:
		failures += 1
		push_error(message)


func _run() -> void:
	if not ResourceLoader.exists("res://main.tscn"):
		_check(false, "回放主场景缺失")
		quit(failures)
		return

	var scene := load("res://main.tscn") as PackedScene
	var replay = scene.instantiate()
	root.add_child(replay)
	if not replay.is_ready_to_play():
		_check(false, "有效记录无法载入")
		quit(failures)
		return

	var hud = replay.get_node("HUD")
	hud.play_button.pressed.emit()
	await create_timer(0.30).timeout
	_check(replay.current_tick > 0, "播放按钮未推进世界记录")
	hud.play_button.pressed.emit()
	var paused_tick: int = replay.current_tick
	await create_timer(0.12).timeout
	_check(replay.current_tick == paused_tick, "暂停后回放仍在前进")
	hud.checkpoints.get_child(0).pressed.emit()
	_check(replay.current_tick == 144, "岭上观雨按钮未跳到第 6 秒")

	var view = replay.get_node("MountainView")
	var target = view.get_node("TargetPine")
	var target_id: int = target.get_instance_id()

	_check(view.get_node("Rain").visible, "雨后组越岭时没有显示松谷雨幕")
	_check(replay.active_snapshot()["entities"]["han-li"]["region_id"] == "ridge", "第一趟没有飞到山脊")
	var ridge_position: Vector3 = view.get_node("Camera").position
	hud.branch_buttons["dry"].pressed.emit()
	_check(replay.current_tick == 144, "切换分支时回放进度改变")
	_check(not view.get_node("Rain").visible, "干燥组沿用了雨幕")
	_check(view.get_node("Camera").position.is_equal_approx(ridge_position), "同一步切换改变了镜头位置")

	hud.seek_bar.value = 348
	var canopy: StandardMaterial3D = target.get_node("Foliage0").material_override
	var dry_boughs: Color = canopy.albedo_color
	var dry_roughness: float = canopy.roughness
	_check(view.get_node("FireStream").visible, "干燥组没有显示灵狐喷火")
	_check(view.get_node("TreeFire").visible, "干燥组没有显示松木着火")
	replay.set_branch("wet")
	_check(view.get_node("FireStream").visible, "雨后组没有显示同一次喷火")
	_check(not view.get_node("TreeFire").visible, "雨后湿松误显示为着火")
	_check(not view.get_node("Rain").visible, "收雨后仍显示雨幕")
	_check(replay.active_snapshot()["entities"]["pine-1"]["moisture"] > 0.8, "停雨后的松木湿度丢失")

	_check(canopy.albedo_color != dry_boughs and canopy.roughness < dry_roughness, "松枝没有呈现湿度变化")
	replay.set_branch("dry")
	_check(canopy.albedo_color == dry_boughs and canopy.roughness == dry_roughness, "切回干燥组后松枝未恢复")
	replay.seek_tick(624)
	_check(replay.active_snapshot()["entities"]["han-li"]["region_id"] == "ridge", "第二趟没有飞到山脊")
	replay.seek_tick(864)
	_check(replay.active_snapshot()["entities"]["han-li"]["region_id"] == "pine_valley", "折返后没有回到松谷")
	_check(target.get_node("Scorch").visible, "折返后焦痕丢失")
	_check(target.get_instance_id() == target_id, "切换或折返时重建了目标松树")
	_check(not view.get_node("TreeFire").visible, "熄灭后仍显示松木着火")

	hud.seek_bar.value = hud.seek_bar.max_value
	hud.play_button.pressed.emit()
	_check(replay.current_tick == 0, "播完后重播没有回到开局")
	_check(not target.get_node("Scorch").visible, "回到开局后仍显示后来的焦痕")
	replay.queue_free()

	_check_rejected(scene, "res://data/missing.json", "缺失记录")

	var data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://data/pine_replay.json"))
	var bad_path := "user://replay-test-%d.json" % OS.get_process_id()
	data["branches"]["dry"]["snapshots"][10]["tick"] = 12
	_write_record(bad_path, data)
	_check_rejected(scene, bad_path, "两组步号错位的记录")
	data["branches"]["dry"]["snapshots"][10]["tick"] = 10
	data["branches"]["dry"]["snapshots"][10]["entities"].erase("pine-1")
	_write_record(bad_path, data)
	_check_rejected(scene, bad_path, "缺少松树状态的记录")
	data["initial"] = {}
	_write_record(bad_path, data)
	_check_rejected(scene, bad_path, "初态为空的记录")
	DirAccess.remove_absolute(bad_path)

	_check_f_comparison(scene)
	_check_flight_comparison(scene)
	_check_combat_comparison(scene)
	_check_beast_comparison(scene)

	if failures == 0:
		print("Godot 回放集成测试通过")
	quit(failures)


func _write_record(path: String, record: Dictionary) -> void:
	var output := FileAccess.open(path, FileAccess.WRITE)
	output.store_string(JSON.stringify(record))
	output.close()


func _check_rejected(scene: PackedScene, path: String, condition: String) -> void:
	var invalid = scene.instantiate()
	invalid.replay_path = path
	root.add_child(invalid)
	_check(not invalid.is_ready_to_play(), condition + "仍可播放")
	_check(invalid.get_node("HUD").situation_label.text.contains("无法加载"), condition + "没有提示")
	invalid.free()


func _check_f_comparison(scene: PackedScene) -> void:
	var replay = scene.instantiate()
	root.add_child(replay)
	var hud = replay.get_node("HUD")
	var comparison_button := hud.controls.find_child("ComparisonButton", true, false) as Button
	_check(comparison_button != null, "缺少 F 留出对照入口")
	if comparison_button == null:
		replay.free()
		return
	var model_button := hud.controls.find_child("ModelButton", true, false) as Button
	_check(model_button != null and not model_button.is_visible_in_tree(), "普通回放错误显示模型来源")
	replay.seek_tick(360)
	comparison_button.pressed.emit()
	_check(replay.current_tick == 360, "进入留出对照时改变了进度")
	_check(model_button != null and model_button.is_visible_in_tree(), "留出对照未显示模型来源")
	if model_button != null:
		hud.branch_buttons["dry"].pressed.emit()
		var camera := replay.get_node("MountainView/Camera") as Camera3D
		var position_before := camera.position
		var reference_heat: float = replay.active_snapshot()["entities"]["pine-1"]["heat"]
		var model_frame: Dictionary = replay.comparison_record["model_branches"]["dry"]["snapshots"][360]
		model_frame["entities"]["pine-1"]["heat"] = reference_heat + 10.0
		model_button.pressed.emit()
		_check(model_button.button_pressed, "模型来源按钮没有选中")
		_check(replay.current_tick == 360 and replay.branch_id == "dry", "切换模型来源改变了时间或干湿分支")
		_check(camera.position.is_equal_approx(position_before), "切换模型来源改变了镜头")
		_check(replay.active_snapshot()["entities"]["pine-1"]["burning"], "模型干燥组未显示燃烧")
		_check(replay.active_snapshot()["entities"]["pine-1"]["heat"] == reference_heat + 10.0, "模型模式误用了参考快照")
		_check(hud.subject_label.text.contains("蓄热 %.2f" % (reference_heat + 10.0)), "状态栏误用了参考快照")
		hud.branch_buttons["wet"].pressed.emit()
		_check(not replay.active_snapshot()["entities"]["pine-1"]["burning"], "模型雨后组误烧")
		_check(hud.subject_label.text.contains("蓄热"), "模型对照缺少蓄热状态")
	comparison_button.pressed.emit()
	_check(model_button == null or not model_button.is_visible_in_tree(), "回到普通回放后仍显示来源切换")
	replay.free()


func _check_flight_comparison(scene: PackedScene) -> void:
	var replay = scene.instantiate()
	root.add_child(replay)
	var hud = replay.get_node("HUD")
	var button := hud.controls.find_child("FlightButton", true, false) as Button
	_check(button != null, "缺少御剑避火入口")
	if button == null:
		replay.free()
		return
	button.pressed.emit()
	hud.seek_bar.value = 86
	var view = replay.get_node("MountainView")
	_check(replay.active_snapshot()["contact"], "直穿没有显示受火")
	_check(view.get_node("FlightAvatar/Contact").visible, "角色缺少受火提示")
	var direct_injury: float = replay.active_snapshot()["injury"]
	var camera := view.get_node("Camera") as Camera3D
	var viewpoint := camera.position
	hud.branch_buttons["graze"].pressed.emit()
	_check(replay.current_tick == 86 and camera.position == viewpoint, "路线切换改变了回放时刻或观察视角")
	_check(replay.active_snapshot()["contact"] and replay.active_snapshot()["injury"] < direct_injury, "擦边没有显示更轻的伤势")
	hud.branch_buttons["avoid"].pressed.emit()
	_check(not replay.active_snapshot()["contact"] and replay.active_snapshot()["injury"] == 0, "爬升绕开错误受伤")
	_check(not view.get_node("FlightAvatar/Contact").visible, "避开后保留了受火提示")

	var model_frame: Dictionary = replay.flight_record["model_branches"]["avoid"]["snapshots"][86]
	model_frame["injury"] = 0.25
	hud.sources["model_branches"].pressed.emit()
	_check(replay.current_tick == 86 and replay.branch_id == "avoid", "来源切换改变了路线或回放进度")
	_check(hud.subject_label.text.contains("25.0%"), "伤势面板没有读取模型轨迹")
	hud.branch_buttons["direct"].pressed.emit()
	replay.seek_tick(120)
	var after_fire: float = replay.active_snapshot()["injury"]
	replay.seek_tick(240)
	_check(replay.active_snapshot()["injury"] < after_fire, "离开火流后伤势没有恢复")
	replay.seek_tick(960)
	_check(replay.active_snapshot()["injury"] == 0, "恢复结束后伤势未归零")
	button.pressed.emit()
	_check(replay.branch_id == "wet" and replay.active_snapshot().has("entities"), "离开御剑回放后未回到松林")
	_check(not view.get_node("FlightAvatar").visible, "离开御剑回放后仍显示韩立模型")
	replay.free()


func _check_combat_comparison(scene: PackedScene) -> void:
	var replay = scene.instantiate()
	root.add_child(replay)
	var hud = replay.get_node("HUD")
	var button := hud.controls.find_child("CombatButton", true, false) as Button
	_check(button != null and button.is_visible_in_tree(), "缺少剑气回放入口")
	if button == null or not button.is_visible_in_tree():
		replay.free()
		return
	button.pressed.emit()
	hud.branch_buttons["light"].pressed.emit()
	replay.seek_tick(48)
	var view = replay.get_node("MountainView")
	_check(replay.active_snapshot()["combat"]["interrupt"], "轻击蓄火没有打断")
	_check(view.get_node("SwordRay").visible, "出剑帧没有剑气")
	hud.combat_phase_buttons["cast"].pressed.emit()
	_check(replay.branch_id == "light" and replay.current_tick == 48, "切换时机没有保留分支和进度")
	replay.seek_tick(84)
	_check(replay.active_snapshot()["combat"]["hit"], "喷火时轻击没有命中")
	_check(view.get_node("FireStream").visible, "未打断时火流消失")
	hud.branch_buttons["heavy"].pressed.emit()
	_check(not view.get_node("FireStream").visible, "打断时火流仍继续")
	var target_frame: Dictionary = replay.combat_record["model_branches"]["cast_heavy"]["snapshots"][84]
	target_frame["combat"]["fox_injury"] = 0.42
	hud.sources["model_branches"].pressed.emit()
	_check(hud.subject_label.text.contains("42.0%"), "剑气回放未读取模型来源")
	_check(replay.current_tick == 84, "切换模型来源时进度改变")
	replay.seek_tick(192)
	_check(not replay.active_snapshot()["entities"]["pine-1"]["scorched"], "重击打断后松树留下焦痕")
	hud.branch_buttons["wait"].pressed.emit()
	_check(replay.active_snapshot()["entities"]["pine-1"]["scorched"], "停手分支没有保存松树焦痕")
	button.pressed.emit()
	_check(not view.get_node("SwordRay").visible, "回到松林后仍显示剑气")
	replay.seek_tick(960)
	_check(replay.current_tick == 960, "回到松林后未恢复原时长")
	replay.free()

func _check_beast_comparison(scene: PackedScene) -> void:
	var replay = scene.instantiate()
	root.add_child(replay)
	var hud = replay.get_node("HUD")
	var button := hud.controls.find_child("BeastButton", true, false) as Button
	_check(button != null and button.is_visible_in_tree(), "缺少双灵兽回访入口")
	if button == null or not button.is_visible_in_tree():
		replay.free()
		return
	replay.seek_tick(300)
	button.pressed.emit()
	replay.seek_tick(132)
	var view = replay.get_node("MountainView")
	var crow = view.get_node("FireCrow")
	var fox = view.get_node("FireFox")
	var crow_before: Vector3 = crow.position
	hud.branch_buttons["strike"].pressed.emit()
	_check(replay.active_snapshot()["interrupted"], "没有读取打断事件")
	_check(not view.get_node("FireStream").visible, "灵狐被打断后仍在喷火")
	_check(view.get_node("TreeFire").visible, "打断已着火的松树也熄灭了")
	_check(crow.position == crow_before, "打断影响了离火鸦的位置")
	hud.branch_buttons["visit"].pressed.emit()
	replay.seek_tick(240)
	_check(not crow.visible and not fox.visible, "越岭后仍显示松谷灵兽")
	replay.seek_tick(960)
	_check(crow.visible and fox.visible and crow.position != crow_before, "回访未恢复原节点或位置未变")
	_check(view.get_node("TargetPine/Scorch").visible, "回访丢失原树焦痕")
	var frame: Dictionary = replay.beast_record["model_branches"]["visit"]["snapshots"][960]
	frame["beasts"]["fox-1"]["injury"] = 0.52
	hud.sources["model_branches"].pressed.emit()
	_check(replay.current_tick == 960 and hud.subject_label.text.contains("52.0%"), "模型来源或回访进度错误")
	button.pressed.emit()
	_check(replay.current_tick == 300 and not crow.visible, "退出时没有恢复松林状态")
	replay.free()
