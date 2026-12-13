"""在材质模型的连续变化之外保持相变、灭火和阵界规则。"""

from dataclasses import replace

from worldmodel.ml.m2_matter_candidate import MatterCandidate, _CONTACT_END, _contact_inputs
from worldmodel.ml.m2_water_native import release_water
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.units import DT
from worldmodel.sim import stage_c_matter as matter
from worldmodel.sim.m2_magic import reference_thermal
from worldmodel.sim.m2_relics import reference_blend_channels


class ReleaseMatter(MatterCandidate):
    def __init__(self, trace):
        super().__init__(trace)
        self._move_water = release_water()

    def __call__(self, world, context):
        heat_active = (any(entity.burning for entity in world.entities.values()) or bool(context.heat)
                       or any(action.kind in {'fire', 'lightning'} for action in context.actions))

        def settle(entities, contacts):
            learned = []
            for entity in entities:
                contact = contacts[entity.id]
                if entity.kind in {'debris', 'projectile'} or entity.kind.endswith('_fragment'):
                    matter.settle_contacts((entity,), contacts)
                    continue
                combustible = contact.material.ignition is not None
                if (contact.splash > 0. or contact.immersion > 0. or not contact.oxygen_available
                        or entity.temp > 100. or combustible and heat_active):
                    matter.settle_contacts((entity,), contacts)
                else:
                    learned.append(entity)
            if not learned:
                return
            rows = [_contact_inputs(entity, contacts[entity.id]) for entity in learned]
            estimates = self._predict('contact', rows, world.tick)[:, :_CONTACT_END]
            for entity, values in zip(learned, estimates, strict=True):
                contact = contacts[entity.id]
                combustible = contact.material.ignition is not None
                rain = contact.rain > 0.
                if rain:
                    passive_contact = replace(contact)
                    passive = replace(entity)
                    matter._apply_water(passive, passive_contact)
                    values = values.copy()
                    values[0] = passive.wetness - entity.wetness
                elif combustible:
                    conductivity = contact.material.conductivity
                    cooling = (.07 + .12 * conductivity / (1. + conductivity)) * DT
                    dry_temperature = entity.temp + (contact.air.temp - entity.temp) * cooling
                self._apply_contact(entity, contact, values)
                if rain:
                    # 实际落雨决定浸润，露天、檐下和洞内的相对次序保持一致。
                    entity.wetness = passive.wetness
                if combustible:
                    # 可燃物的被动换热在有无火源时保持一致。
                    entity.temp = passive.temp if rain else dry_temperature
                    if rain:
                        contact.steam = passive_contact.steam

        matter.step(world, context, settle=settle, move=self._move_water)

    def thermal(self, channel, target, power, medium_temp, tick):
        can_ignite = channel == 'fire' and target.fuel > 0. and MATERIALS[target.material].ignition is not None
        if target.material == 'metal' or target.burning or can_ignite:
            return reference_thermal(channel, target, power, medium_temp, tick)
        return super().thermal(channel, target, power, medium_temp, tick)

    @staticmethod
    def blend_channels(prior, active, tick):
        # 每道阵界只消耗其命中通道的剩余透过量。
        return reference_blend_channels(prior, active)
