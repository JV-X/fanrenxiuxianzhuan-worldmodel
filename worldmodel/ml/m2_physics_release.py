"""保持抛射物和破片的碰撞历史可复演。"""

from math import hypot

from worldmodel.ml.m2_physics_candidate import PhysicsCandidate, _controlled_inputs, _medium_inputs
from worldmodel.ml.model_stage_b import CHANNELS, Response, StageB
from worldmodel.schema.world_state import ZERO_VECTOR
from worldmodel.sim import stage_b_physics as physics
from worldmodel.sim.geometry import add, scale, subtract


def _fragment_response(entity, surface, floor, wind, mass, immersion, released):
    air = ZERO_VECTOR if released else physics._air_acceleration(entity, wind, mass)
    grip = physics._friction(entity, floor)
    water, flow = ZERO_VECTOR, ZERO_VECTOR
    if immersion > 0.:
        buoyancy, coupling, depth_fraction = physics._water_coefficients(entity, surface, mass, immersion)
        flow = (surface.water_flow[0] * depth_fraction, 0., surface.water_flow[1] * depth_fraction)
        water = add(scale(subtract(flow, entity.vel), coupling), (0., buoyancy, 0.))
    return Response(grip, air, water, flow)


class ReleasePhysics(PhysicsCandidate):
    def __call__(self, world, context):
        tick = world.tick
        candidate = StageB(lambda rows: self._predict(_medium_inputs(rows), tick)[:, :len(CHANNELS)])

        def batch_response(requests):
            results = [None] * len(requests)
            learned = []
            for index, request in enumerate(requests):
                kind = request[0].kind
                if kind in {'projectile', 'debris'} or kind.endswith('_fragment'):
                    results[index] = _fragment_response(*request)
                else:
                    learned.append((index, request))
            values = candidate.responses(request for _, request in learned)
            for (index, _), response in zip(learned, values, strict=True):
                results[index] = response
            return results

        def controlled_response(current, target, budget, conditions):
            delta = subtract(target, current)
            requested = hypot(*delta)
            if not requested:
                return target
            learned = float(self._predict((_controlled_inputs(current, conditions),), tick)[0, -1])
            distance = min(requested, budget, max(0., learned))
            return add(current, scale(delta, distance / requested))

        physics.step(world, context, batch_response=batch_response, controlled_response=controlled_response,
                     read_only_response=True)
