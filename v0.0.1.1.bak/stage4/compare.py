"""离线生成 F 首轮开发对照的指标与浏览器回放。"""

import argparse
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
from statistics import mean

from stage2.simulator import RULES_VERSION, TICK_RATE, fingerprint, run


CHECK_TICKS = (24, 120, 240)
CONTROLLED_BRANCHES = ("stop", "light", "heavy")
FOCUS_ENTITIES = ("han-li", "fox-1")
PLAYBACK_EVENTS = frozenset({
    "spell_cast", "spell_hit", "spell_miss", "beast_phase", "entity_death",
    "fire_started", "fire_ended", "fire_contact", "fire_contact_ended",
})
EVENT_CHECKS = ("hit_targets", "hit_timings", "interruptions", "hit_and_interrupt")
SCOPE = "首轮 F 开发验收"


def _roll_out(model, initial, actions, ticks, *, hide_actions=False):
    from .runtime import roll_out

    return roll_out(model, initial, actions, ticks, hide_actions=hide_actions)


def _project(replay, ticks):
    snapshots = []
    for tick, snapshot in enumerate(replay["snapshots"]):
        if snapshot["tick"] != tick:
            raise ValueError(f"回放第 {tick} 步对应快照步号 {snapshot['tick']}")
        entities = snapshot["entities"]
        snapshots.append({"tick": tick, "entities": {
            key: {
                "injury": round(float(entities[key]["injury"]), 6),
                "phase": entities[key]["phase"],
                "position": [round(float(axis), 6) for axis in entities[key]["position"]],
                "alive": bool(entities[key]["alive"]),
            }
            for key in FOCUS_ENTITIES
        }})
    if len(snapshots) != ticks + 1:
        raise ValueError(f"回放应包含 0 至 {ticks} 步的全部快照")
    return {
        "snapshots": snapshots,
        "events": [{key: event[key] for key in ("kind", "tick", "entity_ids", "details")}
                   for event in replay["events"] if event["kind"] in PLAYBACK_EVENTS],
    }


def _hits(replay):
    return [event for event in replay["events"] if event["kind"] == "spell_hit"]


def _hit_keys(hits):
    return [(event["tick"], event["details"]["target"], bool(event["details"]["interrupted"]))
            for event in hits]


def _first_hit_damage_error(reference_hits, predicted_hits):
    if not reference_hits or not predicted_hits:
        return None
    expected, actual = reference_hits[0]["details"], predicted_hits[0]["details"]
    if expected["target"] == actual["target"] and expected.get("damage") is not None and actual.get("damage") is not None:
        return round(abs(expected["damage"] - actual["damage"]), 6)
    return None


def _metrics(reference, predicted, checkpoints):
    reference_hits, predicted_hits = _hits(reference), _hits(predicted)
    expected, actual = _hit_keys(reference_hits), _hit_keys(predicted_hits)
    return {
        "hit_targets": [target for _, target, _ in expected] == [target for _, target, _ in actual],
        "hit_timings": [(tick, target) for tick, target, _ in expected] == [(tick, target) for tick, target, _ in actual],
        "interruptions": [(tick, target) for tick, target, yes in expected if yes]
        == [(tick, target) for tick, target, yes in actual if yes],
        "hit_and_interrupt": expected == actual,
        "interruptions_on_reference_hits": {"matches": sum((Counter(expected) & Counter(actual)).values()),
                                            "total": len(expected)},
        "first_hit_damage_error": _first_hit_damage_error(reference_hits, predicted_hits),
        "checkpoints": {
            str(tick): {
                key: {
                    "injury_error": round(abs(ref["injury"] - pred["injury"]), 6),
                    "phase_match": ref["phase"] == pred["phase"],
                    "alive_match": ref["alive"] == pred["alive"],
                }
                for key, ref in reference["snapshots"][tick]["entities"].items()
                for pred in [predicted["snapshots"][tick]["entities"][key]]
            }
            for tick in checkpoints
        },
    }


def _direction(delta):
    if abs(delta) <= 0.000001:
        return 0
    return 1 if delta > 0 else -1


def _signature(replay, before_tick):
    return (replay["snapshots"][:before_tick], [event for event in replay["events"] if event["tick"] < before_tick])


def _same_initial(reference, predicted):
    for key, ref in reference["entities"].items():
        actual = predicted["entities"][key]
        if ref["phase"] != actual["phase"] or ref["alive"] != actual["alive"]:
            return False
        if abs(ref["injury"] - actual["injury"]) > 0.000002:
            return False
        if any(abs(a - b) > 0.000003 for a, b in zip(ref["position"], actual["position"], strict=True)):
            return False
    return True


def _compare_branches(branches, sources, first_action_tick, checkpoints):
    results = {}
    initial = branches["stop"]["reference"]["snapshots"][0]
    reference_signs = {}
    for source in sources:
        stop = branches["stop"][source]
        prefix = _signature(stop, first_action_tick)
        directions = {}
        for tick in checkpoints:
            values = [branches[name][source]["snapshots"][tick]["entities"]["fox-1"]["injury"]
                      for name in CONTROLLED_BRANCHES]
            deltas = [round(second - first, 6) for first, second in zip(values, values[1:])]
            signs = [_direction(delta) for delta in deltas]
            if source == "reference":
                reference_signs[str(tick)] = signs
            directions[str(tick)] = {"deltas": deltas, "strictly_increasing": signs == [1, 1],
                                     "matches_reference": signs == reference_signs[str(tick)]}
        results[source] = {
            "pre_action_consistent": all(_signature(branch[source], first_action_tick) == prefix
                                         for branch in branches.values()),
            "initial_matches_reference": all(_same_initial(initial, branch[source]["snapshots"][0])
                                             for branch in branches.values()),
            "injury_direction": directions,
        }
    return results


def _count(values):
    return {"matches": sum(values), "total": len(values)}


def _summary(cases, sources, checkpoints):
    summary = {}
    branches = [branch for case in cases for branch in case["branches"].values()]
    casts = [branch for branch in branches if any(action["kind"] == "cast" for action in branch["actions"])]
    for source in sources:
        rows = [branch["metrics"][source] for branch in branches]
        cast_rows = [branch["metrics"][source] for branch in casts]
        by_tick = {}
        for tick in map(str, checkpoints):
            by_tick[tick] = {}
            for key in FOCUS_ENTITIES:
                readings = [row["checkpoints"][tick][key] for row in rows if tick in row["checkpoints"]]
                if readings:
                    errors = [sample["injury_error"] for sample in readings]
                    by_tick[tick][key] = {
                        "injury_mae": mean(errors), "injury_max_error": max(errors),
                        "phase": _count([sample["phase_match"] for sample in readings]),
                    }
        comparisons = [case["branch_comparison"][source] for case in cases]
        errors = [row["injury_error"] for branch in rows for frame in branch["checkpoints"].values()
                  for row in frame.values()]
        first_hit_damage = [row["first_hit_damage_error"] for row in rows if row["first_hit_damage_error"] is not None]
        interruptions = [row["interruptions_on_reference_hits"] for row in rows]
        summary[source] = {
            **{key: _count([row[key] for row in rows]) for key in EVENT_CHECKS},
            "cast_branches": {key: _count([row[key] for row in cast_rows]) for key in EVENT_CHECKS},
            "interruptions_on_reference_hits": {field: sum(row[field] for row in interruptions)
                                                for field in ("matches", "total")},
            "first_hit_damage": {"mae": mean(first_hit_damage) if first_hit_damage else None,
                                 "max_error": max(first_hit_damage, default=None), "total": len(first_hit_damage)},
            "injury_mae": mean(errors) if errors else None,
            "injury_max_error": max(errors, default=None),
            "by_tick": by_tick,
            "initial_matches_reference": _count([row["initial_matches_reference"] for row in comparisons]),
            "pre_action_consistent": _count([row["pre_action_consistent"] for row in comparisons]),
            "injury_direction": {tick: _count([row["injury_direction"][tick]["matches_reference"]
                                               for row in comparisons if tick in row["injury_direction"]])
                                 for tick in map(str, checkpoints)},
        }
    return summary


def evaluate(model, cases, *, untrained=None, include_last_state=False):
    """从同一初态独立生成参考、已训、未训与屏蔽动作的十秒轨迹。"""
    if untrained is None:
        from .model import DynamicsF

        untrained = DynamicsF()
        untrained.eval()
    variants = {"trained": (model, False), "untrained": (untrained, False), "masked": (model, True)}
    results = []
    for case in cases:
        initial, ticks = case["initial"], case["duration_ticks"]
        checkpoints = [tick for tick in CHECK_TICKS if tick <= ticks]
        actions_by_branch = case["branches"]
        if not all(name in actions_by_branch for name in CONTROLLED_BRANCHES):
            raise ValueError(f"用例 {case['id']} 需要停手、轻击、重击分支")
        first_action_tick = min((action["tick"] for actions in actions_by_branch.values() for action in actions),
                                default=ticks + 1)
        branches = {}
        for name, actions in actions_by_branch.items():
            full = {"reference": run(initial, actions, ticks)}
            for source, (weights, hidden) in variants.items():
                full[source] = _roll_out(weights, deepcopy(initial), deepcopy(actions), ticks, hide_actions=hidden)
            branch = {source: _project(replay, ticks) for source, replay in full.items()}
            branch["actions"] = actions
            branch["metrics"] = {source: _metrics(branch["reference"], branch[source], checkpoints)
                                 for source in variants}
            if include_last_state:
                branch["last_states"] = {source: replay["snapshots"][-1] for source, replay in full.items()}
            branches[name] = branch
        results.append({
            "id": case["id"], "initial_state_id": fingerprint(initial), "duration_ticks": ticks,
            "initial_fox_phase": initial["entities"]["fox-1"]["phase"], "first_action_tick": first_action_tick,
            "branches": branches,
            "branch_comparison": _compare_branches(branches, ("reference", *variants), first_action_tick, checkpoints),
            "masked_matches_stop": {name: branch["masked"] == branches["stop"]["trained"]
                                    for name, branch in branches.items()},
        })
    reference_miss_count = sum(event["kind"] == "spell_miss" for case in results for branch in case["branches"].values()
                               for event in branch["reference"]["events"])
    return {"scope": SCOPE, "reference_rules_version": RULES_VERSION, "reference_miss_count": reference_miss_count,
            "tick_rate": TICK_RATE, "check_ticks": list(CHECK_TICKS), "cases": results,
            "summary": _summary(results, variants, CHECK_TICKS),
            "masked_matches_stop": _count([value for case in results for value in case["masked_matches_stop"].values()])}


_HTML = r'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>剑气对照回放</title>
<style>
:root {color-scheme: dark; --bg:#151b19; --panel:#202825; --edge:#36413c;
  --ink:#e9eee8; --muted:#b3beb5; --ref:#8dd6af; --f:#f3b885; --cursor:#f7e3ad;}
* {box-sizing:border-box;}
body {margin:0; background:var(--bg); color:var(--ink);
  font:15px/1.5 "PingFang SC","Microsoft YaHei",system-ui,sans-serif;}
main {max-width:1080px; margin:auto; padding:35px 28px 52px;}
h1,h2,h3,p {margin:0;}
h1 {font-size:clamp(30px,6vw,51px); font-weight:650; letter-spacing:.035em; line-height:1.1;}
h2 {font-size:18px; font-weight:650;}
h3 {font-size:15px; font-weight:650;}
header {display:flex; justify-content:space-between; gap:20px; align-items:end;
  border-bottom:1px solid var(--edge); padding-bottom:23px; margin-bottom:24px;}
header p {color:var(--muted); margin-top:9px;}
.controls {display:flex; flex-wrap:wrap; align-items:end; gap:12px 22px; margin-bottom:16px;}
.controls label, legend {display:block; margin-bottom:5px; color:var(--muted); font-size:12px;}
fieldset {margin:0; padding:0; border:0; min-width:0;}
button,select {font:inherit; color:inherit; background:#27322c; border:1px solid var(--edge);
  border-radius:6px; min-height:38px; padding:6px 11px; cursor:pointer;}
button:hover,select:hover {border-color:#778980;}
button[aria-pressed=true] {color:#13201a; background:var(--ref); border-color:var(--ref);}
:focus-visible {outline:2px solid var(--cursor); outline-offset:3px;}
#branches {display:flex; flex-wrap:wrap; gap:5px;}
.panel {background:var(--panel); border:1px solid var(--edge); border-radius:11px; padding:16px 19px;}
.transport,.chart-caption {display:flex; align-items:center; gap:10px; flex-wrap:wrap;}
#timeline {flex:1; min-width:90px; accent-color:var(--cursor); cursor:pointer;}
#play {min-width:66px;}
#clock {min-width:135px; text-align:right; font-variant-numeric:tabular-nums;}
#jump {display:flex; flex-wrap:wrap; gap:5px; margin-top:10px;}
#jump button {font-size:12px; min-height:30px; padding:4px 8px;}
#jump button:first-child {border-color:#7d6746;}
.chart-caption {margin-top:18px; justify-content:space-between;}
.chart-legend {font-size:12px;}
.ref-text {color:var(--ref);}
.f-text {color:var(--f);}
canvas {display:block; width:100%; height:128px; cursor:pointer;}
.comparison {display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px; margin-top:12px;}
.entity {display:grid; grid-template-columns:1fr auto; gap:3px 10px; align-items:baseline; margin-top:12px;}
.entity small {color:var(--muted);}
.entity strong {font-size:23px; font-variant-numeric:tabular-nums; font-weight:650;}
.state-bar {height:4px; grid-column:1/-1; width:100%; background:#36413c; overflow:hidden; border-radius:3px;}
.state-bar span {display:block; height:100%; background:currentColor;}
.events {border-top:1px solid var(--edge); margin-top:15px; padding-top:12px;}
.events h3 {margin-bottom:6px;}
.events ul {list-style:none; padding:0; margin:0; max-height:145px; overflow:auto;}
.events button {display:flex; width:100%; text-align:left; gap:9px; min-height:30px; margin:0 0 4px;
  background:transparent; color:var(--ink); font-size:13px;}
.events button[aria-current=true] {border-color:var(--cursor); background:#35362a;}
.events button span:first-child {flex:0 0 57px; color:var(--muted); font-variant-numeric:tabular-nums;}
.empty {color:var(--muted);}
#aggregate {margin-top:20px; overflow:auto;}
#aggregate table {width:100%; border-collapse:collapse; font-variant-numeric:tabular-nums;}
#aggregate th,#aggregate td {text-align:left; white-space:nowrap; padding:6px 12px 6px 0;}
#aggregate th {color:var(--muted); font-size:12px; font-weight:500;}
#aggregate td {border-top:1px solid var(--edge);}
@media (max-width:630px) {main {padding:23px 14px 32px;} header {display:block;} header p {margin-top:6px;}
  .panel {padding:12px;} .comparison {gap:7px;} .entity strong {font-size:19px;}
  .entity {gap:2px 4px;} .events button {flex-wrap:wrap; gap:1px 5px;} #clock {min-width:0; text-align:left;}
  #aggregate th,#aggregate td {white-space:normal; padding-right:6px; font-size:12px;}}
</style>
</head>
<body>
<main>
  <header><div><h1>剑气对照回放</h1><p>首轮 F 开发验收</p></div><p id="sample-count"></p></header>
  <p id="empty" class="empty" hidden>这份报告没有可回放的用例。</p>
  <div id="replay" hidden>
  <div class="controls">
    <div><label for="case">场景</label><select id="case"></select></div>
    <fieldset><legend>同一初态的剑气操作</legend><div id="branches"></div></fieldset>
    <div><label for="source">预测来源</label><select id="source">
      <option value="trained">已训练 F</option><option value="untrained">未训练 F</option>
      <option value="masked">屏蔽动作的 F</option>
    </select></div>
  </div>
  <section class="panel" aria-label="时间轴与伤势曲线">
    <div class="transport">
      <button id="play" type="button">播放</button>
      <input id="timeline" type="range" min="0" value="0" step="1" aria-label="时间轴">
      <output id="clock" for="timeline"></output>
    </div>
    <div id="jump" aria-label="跳转到关键时刻"></div>
    <div class="chart-caption">
      <h2 id="chart-title">灵狐伤势</h2>
      <div class="chart-legend"><span class="ref-text">━━ 参考规则</span>　<span class="f-text">┄┄ 当前预测</span></div>
      <div><label for="entity">伤势曲线</label>
      <select id="entity"><option value="fox-1">灵狐</option><option value="han-li">韩立</option></select></div>
    </div>
    <canvas id="chart" aria-label="参考与预测的伤势时间序列；可通过时间轴选择时刻"></canvas>
  </section>
  <div id="comparison" class="comparison"></div>
  </div>
  <section id="aggregate" aria-label="全组统计"></section>
  <noscript>启用浏览器的 JavaScript 后即可播放。</noscript>
</main>
<script type="application/json" id="replay-data">__REPLAY_JSON__</script>
<script>
'use strict';
const $ = id => document.getElementById(id);
const report = JSON.parse($('replay-data').textContent);
const phases = {idle:'待机', charging:'蓄火', casting:'喷火', recovering:'收势', patrol:'巡游', dead:'死亡'};
const names = {'fox-1':'赤焰灵狐', 'fox-2':'第二只灵狐', 'han-li':'韩立', 'pine-1':'松树', 'pine-2':'第二棵松树',
  'crow-1':'离火鸦', 'crow-2':'第二只离火鸦', 'mo-jiao':'墨蛟', 'nangong-wan':'南宫婉', 'zi-ling':'紫灵'};
const labels = {stop:'停手', light:'轻击', heavy:'重击', miss:'瞄偏', reference:'参考规则', trained:'已训练 F',
  untrained:'未训练 F', masked:'屏蔽动作的 F'};
const entities = ['fox-1','han-li'];
const timeline = $('timeline');
const chart = $('chart');
let selected, branchName = 'heavy', source = 'trained', tick = 0, playback = 0, panels = [];
const seconds = tick => (tick / report.tick_rate).toFixed(2) + ' 秒';
const percent = value => (100 * value).toFixed(1) + '%';
const actor = id => names[id] ?? id ?? '未知对象';
const phaseText = phase => phases[phase] ?? phase;
const button = (label, callback) => {
  const node = el('button', label);
  node.type = 'button';
  node.addEventListener('click', callback);
  return node;
};
function el(tag, text = '', css = '') {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = css;
  return node;
}
function eventText({kind, details, entity_ids}) {
  const target = actor(details.target ?? entity_ids[0]);
  const animal = actor(details.source ?? entity_ids[0]);
  if (kind === 'spell_cast') return `${animal}发出剑气`;
  if (kind === 'spell_hit') {
    const damage = details.damage == null ? '' : ` · 伤势 +${(100 * details.damage).toFixed(1)} 点`;
    return `剑气命中${target}${damage}${details.interrupted ? ' · 打断施法' : ''}`;
  }
  if (kind === 'spell_miss') return '剑气未命中';
  if (kind === 'beast_phase') return `${target}进入${phaseText(details.phase)}`;
  if (kind === 'entity_death') return `${actor(details.target_id ?? entity_ids[0])}死亡`;
  if (kind === 'fire_started') return `${animal}开始喷火`;
  if (kind === 'fire_ended') return `${animal}结束喷火`;
  if (kind === 'fire_contact') return `${target}接触${animal}的火流`;
  if (kind === 'fire_contact_ended') return `${target}离开${animal}的火流`;
  return kind;
}
function makePanel(key, track) {
  const color = key === 'reference' ? 'ref-text' : 'f-text';
  const node = el('section', '', 'panel');
  node.append(el('h2', labels[key], color));
  const readings = entities.map(id => {
    const entity = el('div', '', 'entity');
    const title = el('div');
    const phase = el('small');
    title.append(el('h3', actor(id)), phase);
    const damage = el('strong', '', color);
    const bar = el('div', '', `state-bar ${color}`);
    const fill = el('span');
    bar.append(fill);
    bar.setAttribute('aria-hidden', 'true');
    entity.append(title, damage, bar);
    node.append(entity);
    return {id, phase, damage, fill};
  });
  const log = el('div', '', 'events');
  log.append(el('h3', '事件时间轴'));
  const list = el('ul');
  const events = [];
  for (const event of track.events) {
    if (!event.kind.startsWith('spell_') && !event.entity_ids.some(id => entities.includes(id))) continue;
    const entry = el('li');
    const jump = button('', () => {pause(); seek(event.tick);});
    jump.append(el('span', seconds(event.tick)), el('span', eventText(event)));
    entry.append(jump);
    list.append(entry);
    events.push({tick:event.tick, node:jump});
  }
  log.append(events.length ? list : el('p', '未记录剑气与焦点角色事件', 'empty'));
  node.append(log);
  return {node, track, readings, events};
}
function updatePanels() {
  for (const {track, readings, events} of panels) {
    const state = track.snapshots[tick].entities;
    for (const {id, phase, damage, fill} of readings) {
      const reading = state[id];
      phase.textContent = reading.alive ? phaseText(reading.phase) : '死亡';
      damage.textContent = percent(reading.injury);
      fill.style.width = `${Math.max(0, Math.min(100, 100 * reading.injury))}%`;
    }
    for (const event of events) event.node.setAttribute('aria-current', String(event.tick === tick));
  }
}
function draw() {
  if (!panels.length || chart.clientWidth === 0) return;
  const width = chart.clientWidth, height = chart.clientHeight;
  const ratio = window.devicePixelRatio || 1;
  if (chart.width !== Math.round(width * ratio) || chart.height !== Math.round(height * ratio)) {
    chart.width = Math.round(width * ratio);
    chart.height = Math.round(height * ratio);
  }
  const ctx = chart.getContext('2d');
  ctx.setTransform(ratio,0,0,ratio,0,0);
  ctx.clearRect(0,0,width,height);
  const left = 42, right = width - 10, top = 10, bottom = height - 12;
  const entity = $('entity').value;
  const tracks = panels.map(({track}) => track.snapshots.map(s => s.entities[entity].injury));
  const injuries = Object.values(selected.branches).flatMap(branch =>
    ['reference',source].flatMap(key => branch[key].snapshots.map(s => s.entities[entity].injury)));
  const max = Math.max(0.1, Math.ceil(Math.max(...injuries) * 10) / 10);
  const x = step => left + (right-left) * step / Math.max(1, selected.duration_ticks);
  const y = value => bottom - (bottom-top) * value/max;
  function line(x1,y1,x2,y2,color) {
    ctx.strokeStyle = color;
    ctx.beginPath(); ctx.moveTo(x1,y1); ctx.lineTo(x2,y2); ctx.stroke();
  }
  ctx.font = '12px system-ui';
  ctx.lineWidth = 1;
  for (const value of [0, max/2, max]) {
    line(left,y(value),right,y(value),'#48534d');
    ctx.fillStyle = '#aab6ac';
    ctx.fillText(Math.round(value * 100) + '%',1,y(value)+4);
  }
  tracks.forEach((values,index) => {
    ctx.setLineDash(index ? [5,4] : []);
    ctx.strokeStyle = index ? '#f3b885' : '#8dd6af';
    ctx.lineWidth = 2;
    ctx.beginPath();
    values.forEach((value,step) => step ? ctx.lineTo(x(step),y(value)) : ctx.moveTo(x(step),y(value)));
    ctx.stroke();
  });
  ctx.setLineDash([]);
  ctx.lineWidth = 1;
  line(x(tick), top, x(tick), bottom, '#f7e3ad');
}
function seek(step) {
  tick = Math.max(0, Math.min(selected.duration_ticks, step));
  timeline.value = tick;
  timeline.setAttribute('aria-valuetext', `${seconds(tick)} · 第 ${tick} 步`);
  $('clock').textContent = `${seconds(tick)} · 第 ${tick} 步`;
  updatePanels();
  draw();
}
function renderCase() {
  const branch = selected.branches[branchName];
  timeline.max = selected.duration_ticks;
  $('branches').replaceChildren(...Object.keys(selected.branches).map(name => {
    const item = button(labels[name] ?? name, () => {
      branchName = name;
      renderCase();
      $('branches').querySelector('[aria-pressed=true]').focus();
    });
    item.setAttribute('aria-pressed', String(name === branchName));
    return item;
  }));
  const steps = report.check_ticks.filter(step => step <= selected.duration_ticks);
  const jump = steps.map(step => button(seconds(step), () => {pause(); seek(step);}));
  if (selected.first_action_tick <= selected.duration_ticks) {
    const step = selected.first_action_tick;
    const label = branch.actions.length ? '出剑时刻' : '对照出剑时刻';
    jump.unshift(button(`${label} · ${seconds(step)}`, () => {pause(); seek(step);}));
  }
  $('jump').replaceChildren(...jump);
  panels = ['reference',source].map(key => makePanel(key,branch[key]));
  $('comparison').replaceChildren(...panels.map(panel => panel.node));
  seek(tick);
}
function pause() {
  clearInterval(playback);
  playback = 0;
  $('play').textContent = '播放';
}
function play() {
  if (playback) {pause(); return;}
  if (tick >= selected.duration_ticks) seek(0);
  const startTick = tick;
  const startTime = performance.now();
  $('play').textContent = '暂停';
  playback = setInterval(() => {
    seek(startTick + Math.floor((performance.now() - startTime) * report.tick_rate/1000));
    if (tick >= selected.duration_ticks) pause();
  }, 1000/report.tick_rate);
}
function aggregate() {
  const table = el('table');
  const headings = el('tr');
  for (const label of ['预测来源','命中对象吻合','命中及打断吻合','平均伤势误差','出剑前各支一致']) {
    const heading = el('th',label);
    heading.scope = 'col';
    headings.append(heading);
  }
  const head = el('thead');
  head.append(headings);
  const body = el('tbody');
  const score = value => `${value.matches} / ${value.total}`;
  for (const [key,row] of Object.entries(report.summary)) {
    const line = el('tr');
    const error = row.injury_mae === null ? '—' : `${(100 * row.injury_mae).toFixed(2)} 个百分点`;
    for (const value of [labels[key], score(row.cast_branches.hit_targets),
                         score(row.cast_branches.hit_and_interrupt), error,
                         score(row.pre_action_consistent)]) line.append(el('td',value));
    body.append(line);
  }
  table.append(head,body);
  const note = el('p', `命中统计包含出剑分支。参考落空 ${report.reference_miss_count} 次。`, 'empty');
  $('aggregate').append(el('h2','全组对照'), table, note);
}
$('sample-count').textContent = `${report.cases.length} 个初态 · 每秒 ${report.tick_rate} 步`;
if (report.cases.length) {
  $('replay').hidden = false;
  report.cases.forEach((item,index) => {
    const option = el('option', `${index + 1} · ${phaseText(item.initial_fox_phase)}开局`);
    option.value = index;
    $('case').append(option);
  });
  selected = report.cases[0];
  $('case').addEventListener('change', () => {
    pause();
    selected = report.cases[Number($('case').value)];
    if (!selected.branches[branchName]) branchName = 'heavy';
    renderCase();
  });
  $('source').addEventListener('change', () => {source = $('source').value; renderCase();});
  $('entity').addEventListener('change', () => {
    $('chart-title').textContent = `${$('entity').selectedOptions[0].textContent}伤势`;
    draw();
  });
  $('play').addEventListener('click', play);
  timeline.addEventListener('input', () => {pause(); seek(Number(timeline.value));});
  chart.addEventListener('click', event => {
    pause();
    const x = event.clientX - chart.getBoundingClientRect().left - 42;
    seek(Math.round(x * selected.duration_ticks / (chart.clientWidth - 52)));
  });
  window.addEventListener('resize', draw);
  renderCase();
  aggregate();
} else {
  $('empty').hidden = false;
}
</script>
</body>
</html>
'''


def _json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def render_html(report):
    """把完整对照嵌进单个离线可打开的 HTML。"""
    embedded = _json(report).replace("<", "\\u003c")
    return _HTML.replace("__REPLAY_JSON__", embedded, 1)


def main():
    from hashlib import sha256

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("weights", type=Path, help="F 模型权重")
    parser.add_argument("out_dir", type=Path, help="评测 JSON 与 HTML 回放目录")
    parser.add_argument("--count", type=int, default=4, help="同初态分支组数量")
    parser.add_argument("--split", choices=("demo", "dev"), default="demo", help="开发对照用例来源")
    parser.add_argument("--seed", type=int, default=240, help="用例生成种子")
    parser.add_argument("--include-miss", action="store_true", help="附加同一初态的瞄偏分支")
    parser.add_argument("--include-last-state", action="store_true", help="把各来源未经裁剪的末步快照附到报告")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count 须为正整数")

    import mlx.core as mx

    from .combat import combat_cases
    from .model import DynamicsF

    model = DynamicsF.load(args.weights)
    mx.random.seed(0)
    untrained = DynamicsF()
    untrained.eval()
    mx.eval(untrained.parameters())
    cases = combat_cases(args.split, args.count, args.seed, include_miss=args.include_miss)
    report = evaluate(model, cases, untrained=untrained,
                      include_last_state=args.include_last_state)
    report.update(split=args.split, seed=args.seed, include_miss=args.include_miss,
                  weights_sha256=sha256(args.weights.read_bytes()).hexdigest(),
                  untrained_seed=0)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "evaluation.json").write_text(_json(report) + "\n", encoding="utf-8")
    (args.out_dir / "comparison.html").write_text(render_html(report), encoding="utf-8")
    print(f"{SCOPE}共 {len(report['cases'])} 组，已生成 evaluation.json 与 comparison.html")


if __name__ == "__main__":
    main()
