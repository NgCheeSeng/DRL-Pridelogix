"""Stage 4 Library-First DRL Agents: sb3-contrib MaskablePPO & SB3-backed MaskableDoubleDQN."""
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch.nn import functional as F
from sb3_contrib import MaskablePPO
from sb3_contrib.common.wrappers import ActionMasker
from stable_baselines3 import DQN
from stable_baselines3.common.callbacks import BaseCallback

from .config import W
from .env import InboundStaffingEnv, LIMIT, SCALES, OBS_NAMES, CONTRACT


def _mask_fn(env: InboundStaffingEnv) -> np.ndarray:
    return env.valid_action_mask()


def _mask_from_obs_tensor(obs: torch.Tensor, max_headcount: int) -> torch.Tensor:
    """Vectorized legal action mask from the encoded phase-specific limit."""
    avail = torch.round(obs[:, LIMIT] * float(SCALES[LIMIT])).long().clamp(0, max_headcount)
    actions = torch.arange(max_headcount + 1, device=obs.device).unsqueeze(0)
    return actions <= avail.unsqueeze(1)


class EpisodeCurveCallback(BaseCallback):
    """Record episode return, breaches, and staff-hours for learning curves."""

    def __init__(self, record_every_episodes: int = 20):
        super().__init__()
        self.record_every_episodes = record_every_episodes
        self.curve: list[dict] = []
        self._ep_rewards: list[float] = []
        self._ep_breaches: list[int] = []
        self._ep_hours: list[float] = []

    def _on_step(self) -> bool:
        for info, done in zip(self.locals.get("infos", ()), self.locals.get("dones", ()), strict=False):
            if info.get("rejected"):
                raise RuntimeError("Masked training selected an illegal action")
            if done and "episode_kpis" in info:
                kpis = info["episode_kpis"]
                self._ep_rewards.append(float(kpis["episode_reward"]))
                self._ep_breaches.append(int(kpis["containers_breached"]))
                self._ep_hours.append(float(kpis["scheduled_staff_hours"]))
                if len(self._ep_rewards) >= self.record_every_episodes:
                    self._flush()
        return True

    def _flush(self) -> None:
        if not self._ep_rewards:
            return
        self.curve.append({
            "timesteps": int(self.num_timesteps),
            "mean_reward": round(float(np.mean(self._ep_rewards)), 6),
            "mean_breaches": round(float(np.mean(self._ep_breaches)), 4),
            "mean_staff_hours": round(float(np.mean(self._ep_hours)), 2),
        })
        self._ep_rewards.clear()
        self._ep_breaches.clear()
        self._ep_hours.clear()

    def _on_training_end(self) -> None:
        self._flush()


class MaskableDoubleDQN(DQN):
    """Library-first Double-DQN with exact legal action masking built on stable_baselines3.DQN.

    Reuses SB3's O(1) NumPy ReplayBuffer, Huber loss, max_grad_norm clipping, target network sync,
    epsilon schedule, TensorBoard logging, and .zip checkpoint serialization.
    """

    def _max_headcount(self) -> int:
        return int(self.action_space.n) - 1

    def _sample_action(self, learning_starts: int, action_noise=None, n_envs: int = 1):
        obs_np = self._last_obs
        max_h = self._max_headcount()
        avail = np.clip(np.rint(obs_np[:, LIMIT] * SCALES[LIMIT]).astype(int), 0, max_h)
        if self.num_timesteps < learning_starts or np.random.rand() < self.exploration_rate:
            actions = np.array([int(np.random.randint(0, a + 1)) for a in avail], dtype=np.int64)
            return actions, actions
        obs_t = torch.as_tensor(obs_np, dtype=torch.float32, device=self.device)
        with torch.no_grad():
            q_vals = self.q_net(obs_t)
            mask = _mask_from_obs_tensor(obs_t, max_h)
            masked_q = q_vals.masked_fill(~mask, -1e9)
            actions = masked_q.argmax(dim=1).cpu().numpy().astype(np.int64)
        return actions, actions

    def predict_masked(self, obs: np.ndarray, mask: np.ndarray) -> int:
        obs_t = torch.as_tensor(obs, dtype=torch.float32, device=self.device).unsqueeze(0)
        mask_t = torch.as_tensor(mask, dtype=torch.bool, device=self.device).unsqueeze(0)
        with torch.no_grad():
            q_vals = self.q_net(obs_t).masked_fill(~mask_t, -1e9)
            return int(q_vals.argmax(dim=1).item())

    def train(self, gradient_steps: int, batch_size: int = 100) -> None:
        self.policy.set_training_mode(True)
        self._update_learning_rate(self.policy.optimizer)
        max_h = self._max_headcount()
        losses = []
        for _ in range(gradient_steps):
            replay_data = self.replay_buffer.sample(batch_size, env=self._vec_normalize_env)
            with torch.no_grad():
                next_obs = replay_data.next_observations.float()
                next_mask = _mask_from_obs_tensor(next_obs, max_h)
                # Double-DQN: online q_net chooses best legal action, target q_net evaluates it.
                online_next_q = self.q_net(next_obs).masked_fill(~next_mask, -1e9)
                best_next_actions = online_next_q.argmax(dim=1, keepdim=True)
                target_next_q = self.q_net_target(next_obs).gather(1, best_next_actions)
                target_q = replay_data.rewards + (1.0 - replay_data.dones) * self.gamma * target_next_q

            current_q = self.q_net(replay_data.observations.float()).gather(1, replay_data.actions.long())
            loss = F.smooth_l1_loss(current_q, target_q)
            losses.append(float(loss.item()))
            self.policy.optimizer.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(self.policy.parameters(), self.max_grad_norm)
            self.policy.optimizer.step()

        self._n_updates += gradient_steps
        self.logger.record("train/n_updates", self._n_updates, exclude="tensorboard")
        self.logger.record("train/loss", float(np.mean(losses)))


def _linear_schedule(initial_lr: float, final_fraction: float = 0.15):
    def schedule(progress_remaining: float) -> float:
        return initial_lr * (final_fraction + (1.0 - final_fraction) * progress_remaining)
    return schedule


def train_maskable_ppo(
    env: InboundStaffingEnv,
    *,
    seed: int,
    total_timesteps: int,
    gamma: float = 1.0,
    tensorboard_log: Path | None = None,
    record_every_episodes: int | None = None,
) -> tuple[MaskablePPO, list[dict]]:
    """Train sb3-contrib MaskablePPO with ActionMasker on InboundStaffingEnv."""
    torch.set_num_threads(1)
    wrapped = ActionMasker(env, _mask_fn)
    n_steps = 480
    batch_size = 48
    model = MaskablePPO(
        "MlpPolicy",
        wrapped,
        seed=seed,
        device="cpu",
        gamma=gamma,
        learning_rate=_linear_schedule(3e-4, 0.15),
        n_steps=n_steps,
        batch_size=batch_size,
        n_epochs=10,
        clip_range=0.2,
        gae_lambda=0.98,
        ent_coef=0.005,
        vf_coef=0.5,
        max_grad_norm=0.5,
        policy_kwargs={"net_arch": dict(pi=[64, 64], vf=[64, 64])},
        tensorboard_log=str(tensorboard_log) if tensorboard_log else None,
        verbose=0,
    )
    every = record_every_episodes if record_every_episodes is not None else max(4, min(40, total_timesteps // 600))
    callback = EpisodeCurveCallback(record_every_episodes=every)
    model.learn(total_timesteps=total_timesteps, callback=callback)
    return model, callback.curve


def train_maskable_dqn(
    env: InboundStaffingEnv,
    *,
    seed: int,
    total_timesteps: int,
    gamma: float = 1.0,
    tensorboard_log: Path | None = None,
    record_every_episodes: int | None = None,
) -> tuple[MaskableDoubleDQN, list[dict]]:
    """Train SB3-backed MaskableDoubleDQN on InboundStaffingEnv."""
    torch.set_num_threads(1)
    learning_starts = min(1000, max(64, total_timesteps // 20))
    model = MaskableDoubleDQN(
        "MlpPolicy",
        env,
        seed=seed,
        device="cpu",
        gamma=gamma,
        learning_rate=_linear_schedule(4e-4, 0.15),
        buffer_size=50_000,
        learning_starts=learning_starts,
        batch_size=64,
        tau=1.0,
        train_freq=4,
        gradient_steps=1,
        target_update_interval=min(400, max(80, total_timesteps // 25)),
        exploration_fraction=0.25,
        exploration_initial_eps=1.0,
        exploration_final_eps=0.02,
        max_grad_norm=10.0,
        policy_kwargs={"net_arch": [64, 64]},
        tensorboard_log=str(tensorboard_log) if tensorboard_log else None,
        verbose=0,
    )
    every = record_every_episodes if record_every_episodes is not None else max(4, min(40, total_timesteps // 600))
    callback = EpisodeCurveCallback(record_every_episodes=every)
    model.learn(total_timesteps=total_timesteps, callback=callback)
    return model, callback.curve


def save_agent(model: Any, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    model.contract_id = CONTRACT
    model.save(str(path))
    return path


def load_agent_policy(algorithm: str, path: Path):
    """Reload a saved MaskablePPO or MaskableDoubleDQN archive cleanly for deterministic inference."""
    torch.set_num_threads(1)
    def validate(model):
        if (getattr(model, "contract_id", None) != CONTRACT or model.observation_space.shape != (len(OBS_NAMES),)
                or model.action_space.n != W.max_headcount+1):
            raise ValueError("Incompatible observation or action contract")

    if algorithm == "ppo":
        model = MaskablePPO.load(str(path), device="cpu")
        validate(model)

        def choose_ppo(obs: np.ndarray, mask: np.ndarray) -> int:
            action, _ = model.predict(obs, deterministic=True, action_masks=mask)
            return int(action)

        return choose_ppo
    if algorithm == "dqn":
        model = MaskableDoubleDQN.load(str(path), device="cpu")
        validate(model)

        def choose_dqn(obs: np.ndarray, mask: np.ndarray) -> int:
            return model.predict_masked(obs, mask)

        return choose_dqn
    raise ValueError(f"Unsupported algorithm: {algorithm}")
