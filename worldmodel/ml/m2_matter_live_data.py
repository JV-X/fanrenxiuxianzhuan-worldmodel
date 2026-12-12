"""补采同一步的物件接触，光、雨和空气来自真实气象步。"""

from random import Random

from worldmodel.ml import m2_matter_candidate as contact_model
from worldmodel.ml.matter_features import contact_state
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.protocol import StepContext
from worldmodel.schema.world_state import Entity, WorldState
from worldmodel.sim import stage_a_environment as air, stage_c_matter as matter


RECIPE_ID = "matter-simultaneous-contact-through-day-and-rain-v2"
SOURCES = (*contact_model.C_SOURCES, "ml/m2_matter_live_data.py",
           "sim/stage_a_environment.py", "sim/environment_geometry.py")


def configure(split, seed):
    layout, config = contact_model.configure_matter(split, seed)
    rng = Random(seed ^ 0x51C0)
    x, _, z = config["positions"][3]
    trials = []
    for phase in (.02, .21, .45, .71, .12, .35, .59, .84):
        offset_x, offset_z = rng.uniform(-1., 1.), rng.uniform(-1., 1.)
        locations = [[x + offset_x + dx, .5, z + offset_z] for dx in (-3., 0., 3.)]
        cover = [locations[0][0], 3.6, locations[0][2]] if len(trials) % 3 == 0 else None
        temperature = rng.uniform(-12., 35.)
        trials.append({
            "positions": locations, "roof": cover, "phase": phase + rng.uniform(-.025, .025),
            "temperature": temperature, "humidity": rng.uniform(.2, .85),
            "rain": rng.uniform(.12, .64) if len(trials) % 2 else 0.,
            "entities": [
                {"material": rng.choice(tuple(MATERIALS)), "temp": temperature + rng.uniform(-9., 8.),
                 "wetness": rng.choice((0., 0., rng.uniform(.05, .8)))}
                for _ in locations
            ],
        })
        config["positions"].extend(locations)
        if cover is not None:
            config["positions"].append(cover)
    config["ambient_trials"] = trials
    return layout + "-day-and-rain", config


def frames(key, configuration):
    observations = contact_model.matter_frames(key, configuration)
    group = len(observations)
    for trial in configuration["ambient_trials"]:
        world = WorldState(key, flat_ground=0.)
        world.tick = int(trial["phase"] * world.day_ticks) % world.day_ticks
        world.weather.rain = world.weather.rain_target = trial["rain"]
        for index, (position, settings) in enumerate(zip(trial["positions"], trial["entities"], strict=True)):
            world.add(Entity(f"contact-{index}", pos=tuple(position), static=True, **settings))
        if trial["roof"] is not None:
            world.add(Entity("roof", "rock", tuple(trial["roof"]), half=(2., .3, 1.2), static=True))
        for chunk in world.chunks.values():
            chunk.base_temp = trial["temperature"]
            chunk.base_humidity = trial["humidity"]
            chunk.temp.fill(chunk.base_temp)
            chunk.water_temp.fill(chunk.base_temp)
            chunk.humidity.fill(chunk.base_humidity)

        def settle(entities, contacts):
            for entity in entities:
                contact = contacts[entity.id]
                before = contact_state(entity)
                inputs = contact_model._contact_inputs(entity, contact)
                matter.settle_contacts((entity,), contacts)
                delta = tuple(after - prior for after, prior in zip(contact_state(entity), before, strict=True))
                observations.append(contact_model._row("contact", inputs, (*delta, contact.steam), group))

        for _ in range(32):
            group += 1
            world.tick += 1
            context = StepContext()
            air.step(world, context)
            matter.step(world, context, settle=settle)
    return observations
