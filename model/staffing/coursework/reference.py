"""Load the immutable V4 PPO+ comparison policy from this research checkout."""
from model.staffing.config import ROOT
from model.staffing.policy import load_policy_bundle


def load_frozen_reference():
    return load_policy_bundle(ROOT / "model" / "artifacts" / "ppo-plus", selector="ppo-1")
