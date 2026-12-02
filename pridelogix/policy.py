import json
import re
from pathlib import Path

from .scheduler import MAX_ACTIONS, OBSERVATION_SIZES


MODEL_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")


class ModelPolicy:
    def __init__(self, name, model, feature_version):
        self.name = name
        self.model = model
        self.feature_version = feature_version

    def choose(self, observation):
        import numpy as np

        action, _ = self.model.predict(np.asarray(observation, dtype=np.float32), deterministic=True)
        return int(action.item())


def available_policies(root: Path) -> list[str]:
    return ["astar", *sorted(path.stem for path in root.glob("*.json")
                             if path.stem != "astar" and MODEL_NAME.fullmatch(path.stem)
                             and path.with_suffix(".zip").is_file())]


def load_policy(root: Path, name: str) -> ModelPolicy | None:
    if name == "astar":
        return None
    if not MODEL_NAME.fullmatch(name):
        raise ValueError("Use an installed policy name")
    manifest_path = root / f"{name}.json"
    archive_path = root / f"{name}.zip"
    if any(path.resolve().parent != root.resolve() for path in (manifest_path, archive_path)):
        raise ValueError("Policy files must be inside the model directory")
    try:
        manifest = json.loads(manifest_path.read_text())
        version = manifest.get("feature_version") if isinstance(manifest, dict) else None
        if type(version) is not int or version not in OBSERVATION_SIZES:
            raise ValueError("Incompatible feature version")
        size = OBSERVATION_SIZES[version]
        from stable_baselines3 import DQN, PPO

        algorithm = {"dqn": DQN, "ppo": PPO}.get(manifest.get("algorithm"))
        if algorithm is None:
            raise ValueError("Use a PPO or DQN checkpoint")
        model = algorithm.load(archive_path, device="cpu", print_system_info=False)
        if model.observation_space.shape != (size,) or getattr(model.action_space, "n", 0) != MAX_ACTIONS:
            raise ValueError("Checkpoint spaces do not match the scheduling engine")
        policy = ModelPolicy(name, model, version)
        if not 0 <= policy.choose([0.0] * size) < MAX_ACTIONS:
            raise ValueError("Checkpoint failed its inference check")
        return policy
    except Exception as error:
        raise ValueError(f"Could not activate {name!r}: {error}") from error
