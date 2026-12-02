SEEDS = (11, 12, 13, 14, 15)
STEPS = 100_352
LEARNING_RATE = 0.0005
GAMMA = 0.99
NETWORK = (64, 64)
BENCHMARK_ASTAR_LIMIT = 128
VALIDATION_SEED = 400_000_001
TEST_SEED_OFFSET = 600_000_000

HYPERPARAMETERS = {
    "ppo": {"n_steps": 256, "batch_size": 64, "n_epochs": 5, "clip_range": 0.2,
            "gae_lambda": 0.95, "ent_coef": 0.01, "vf_coef": 0.5},
    "dqn": {"buffer_size": 40_000, "learning_starts": 1_024, "batch_size": 64,
            "target_update_interval": 768, "train_freq": 4, "gradient_steps": 1,
            "exploration_fraction": 0.40, "exploration_initial_eps": 1.0,
            "exploration_final_eps": 0.06, "tau": 1.0},
}
