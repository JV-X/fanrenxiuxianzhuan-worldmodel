import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from s4_gold_swarm_landmark import prepare_gold_swarm


class GoldSwarmLandmarkInputs(unittest.TestCase):
    def test_passes_the_existing_metal_inputs_and_checks_exact_glb_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            swarm = root / 'beasts/gold-insect-swarm'
            proof = swarm / 'unity-runtime-dust'
            proof.mkdir(parents=True)
            imports = root / 'imports'
            imports.mkdir()
            dig = lambda value: hashlib.sha256(value).hexdigest()
            original, receipt, contract = [], [], []
            for lod, count in enumerate((54, 36, 18)):
                name = f'Swarm_LOD{lod}.glb'
                payload = name.encode()
                (swarm / name).write_bytes(payload)
                sha = dig(payload)
                motions = [{'name': name} for name in ('gather', 'dash')]
                original.append(dict(lod=lod, count=count, sha256=sha, path=name,
                                     motions=[dict(motion, agents=[{}] * count) for motion in motions]))
                receipt.append(dict(lod=lod, count=count, sha256=sha, motions=motions))
                contract.append(dict(agentCount=count, swarmSha256=sha, swarmFile=name))
            input_bytes = json.dumps({'levels': original}).encode()
            (proof / 'inputs.json').write_bytes(input_bytes)
            verified = dict(passed=True, graphics='Metal', standalone=True, inputsSha256=dig(input_bytes), levels=receipt)
            (proof / 'player-result.json').write_text(json.dumps(verified))
            clips = [dict(name=name, durationSeconds=4, loop=True) for name in ('gather', 'dash')]
            (swarm / 'swarm.unity.json').write_text(json.dumps(dict(source_record='gold-insect-swarm-shape-ep105',
                                                                   levels=contract, clips=clips)))

            bound = prepare_gold_swarm(swarm, imports)
            self.assertEqual([level['count'] for level in bound['levels']], [54, 36, 18])
            for level, trusted in zip(bound['levels'], contract, strict=True):
                copied = imports / Path(level['path']).name
                self.assertEqual(dig(copied.read_bytes()), trusted['swarmSha256'])

            verified["inputsSha256"] = "another-build"
            (proof / "player-result.json").write_text(json.dumps(verified))
            with self.assertRaisesRegex(ValueError, "独立 Metal"):
                prepare_gold_swarm(swarm, imports)
            verified["inputsSha256"] = dig(input_bytes)
            (proof / "player-result.json").write_text(json.dumps(verified))

            (swarm / 'Swarm_LOD1.glb').write_bytes(b'replacement')
            with self.assertRaisesRegex(ValueError, 'LOD1'):
                prepare_gold_swarm(swarm, imports)


if __name__ == '__main__':
    unittest.main()
