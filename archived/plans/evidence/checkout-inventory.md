# Windows checkout inventory

Historical record. Paths under `snapshot/` refer to the [verified external archive](../../v4-verification.md).

The Stage 1 read-only scan covered `D:\Projects\DRL-Pridelogix` on 14 December 2026. Git status showed 53 tracked files before this plan package, no staged or unstaged changes to tracked files, and the eight untracked files listed below. The worktree list showed one checkout. No stash entries or unreachable objects appeared. The live origin heads matched the local branch tips and the origin had no tags.

| References | Commit | Contents |
| --- | --- | --- |
| `HEAD`, `feat/inbound-model-stages`, `origin/feat/inbound-model-stages` | `fb5e7fe9bad12530f0834373948530a73a27c2f5` | Offline inbound study and the independent A* calendar demonstration |
| `main`, `origin/main`, `origin/HEAD` | `8a73b27dd8dd89cbf780d28e1427c02e92e76368` | Earlier warehouse scheduling demonstration |

No additional checkout matching the brief surfaced in the likely project directories, Codex worktrees, or local Git references. The adjacent `D:\Projects\DRL-Pridelogix-legacy` contains old plans, presentations, and a static mockup. Its launch configuration runs a static HTTP server.

## Existing local work

Paths are relative to the local `docs/` directory. The digest is the SHA-256 of the file as it was found.

| File | SHA-256 |
| --- | --- |
| `rl-training-workflow.html` | `750cad082d0555b880375c1be473a585a2a5694f0194b70bbeb84aee9c2b06d9` |
| `rl-training-workflow.visual-check.1440x900.dark.png` | `824e429e465d19faa7e02414ab8318b20738247d847f0befcc9c567849d9280c` |
| `rl-training-workflow.visual-check.1440x900.light.png` | `44ddd2cdc81e726f538e631874d6bfa1ffa578cff8726498825254fe93d46867` |
| `rl-training-workflow.visual-check.2048x1320.dark.png` | `2add636694b775718f86ffc53419a776d72c7091e85fecb6d4bd16c14c832a99` |
| `rl-training-workflow.visual-check.2048x1320.light.png` | `5cabc927c68e7c1e3560ab34bf21c5b1ad9b8f943bab910f7ceb87c0d8bfb62a` |
| `rl-training-workflow.visual-check.html` | `adb4777abdcf1807d79c0991b255d52f83dc754d89689f28ecc0785480af076b` |
| `rl-training-workflow.visual-check.json` | `f9b27f7b4a9192414847bd648b61647ca0fbed8bd3ea639cff69487b90d5cb80` |
| `rl-training-workflow.workflow.json` | `4414df014673670fc262bfa469353cfb1cdafe631c8b57d8cc1810282bf12276` |

## Retained study

The [model guide](../../../model/README.md), experiment source (`snapshot/model/experiment.py`) and study index (`snapshot/model/plans/README.md`) preserve the assumptions, policy settings, scenario seeds and evaluation workflow for these results.

| Evidence | Retained files |
| --- | --- |
| Simulation | Summary (`snapshot/model/results/simulation-summary.json`), monthly totals (`snapshot/model/results/simulation-monthly.csv`), calendar audit (`snapshot/model/results/calendar-audit.csv`), dispatch trace (`snapshot/model/results/dispatch-trace.csv`) |
| Baselines | Dispatch (`snapshot/model/results/stage3-baselines.csv`), booking (`snapshot/model/results/stage4-booking-baselines.csv`) |
| Training | Progress (`snapshot/model/results/training-progress.csv`), learning curves (`snapshot/model/results/learning-curves.png`), summary (`snapshot/model/results/training-summary.json`) |
| Validation | Selection (`snapshot/model/results/validation-selection.csv`), streams (`snapshot/model/results/validation-streams.csv`) |
| Held-out evaluation | Summary (`snapshot/model/results/benchmark-summary.csv`), streams (`snapshot/model/results/heldout-streams.csv`) |

The training report records both algorithms in dispatch and joint phases, each with seeds 11–15. The validation report identifies these four selected policy IDs. These are report entries, with no local policy archives available to hash.

| Phase | PPO | DQN |
| --- | --- | --- |
| Dispatch | `dispatch-ppo-s13` | `dispatch-dqn-s11` |
| Joint | `joint-ppo-s14` | `joint-dqn-s12` |

The Windows code uses `model/results/training/inbound/` for runs and `model/models/inbound/` for policy exports. Both paths were absent. The original Windows study index still links to `model/models/inbound/ppo.zip` and `model/models/inbound/dqn.zip`. Both files were absent and Git ignores their parent export directory. Repair those two links in the implementation chat by labeling them as expected local outputs and retaining the links to available reports and reproduction instructions. The v3 and v5 standalone replay assets and the 57 checkpoint/manifest pairs described in the earlier audit were outside this checkout.

### Earlier warehouse demonstration archives

Git commit `8a73b27` retains ten checkpoint and metadata pairs under `models/` and six reports under `results/`. Commit `113f367` removed them from the inbound feature branch. Their metadata specifies feature version 1, the seeds below, and 16,000 training steps per run. The SHA-256 values below were computed directly from the archived Git blobs. The inbound study export paths have no entries in local ref history.

| Archived ZIP name under `models/` | SHA-256 from commit `8a73b27` |
| --- | --- |
| `dqn-s11.zip` | `1021bd3172b30b47a4440db72f5dbd4dcff381193e1c03362d62e975af937db4` |
| `dqn-s12.zip` | `92ad8e1fb071279966714c911d63b42dd6a12b63c21516dfebd51489c0da625e` |
| `dqn-s13.zip` | `5e55a4c100e7d871859e1433f636ce29c7c5434ec9fe56f87b7977cd281863a5` |
| `dqn-s14.zip` | `2fb1e70acf43faa7699cc1f14e02f6587779aa6a0f6dde6609b0f5d69e85ae42` |
| `dqn-s15.zip` | `4a26b6f19536ee19defc379121107e118fa2e2a672e31858c0fd39bd62df3842` |
| `ppo-s11.zip` | `1e9a003751227e81e2ab996b9ff18846ada920977ce1261a1fa53ad0f2711d42` |
| `ppo-s12.zip` | `e08b64b1a4544bf3408d4fe50920ab952d2a0b5cfc45d5a5ac5da6eaf4962b9c` |
| `ppo-s13.zip` | `1a7d63ba7e217f5c11cfcbbf3c4de7407f87e89e152c367698f0f1285b37db19` |
| `ppo-s14.zip` | `c4cef8c47a5c453793abb802bc8bf1dea6151f11821c47e13fd946da3a316a14` |
| `ppo-s15.zip` | `98077c2b46110df27808814315bdc529729cb1fb7d5fbab3a1f35d102d7cbd17` |

A bounded recovery check extracted the original source and the two seed-11 archive pairs into a temporary directory. With Torch 2.7.1 and Stable-Baselines3 2.6.0 on CPU, the version 1 loader accepted both checkpoints and their observation and action spaces. Each repeated deterministic inference on a zero observation produced action 0. Each repeated seed-42 synthetic scheduling run produced an identical complete result within that policy, with four assignments and one deferral. The check performed no training.

## Launchers and databases

| Component | Windows evidence |
| --- | --- |
| Native launcher | [Python CLI](../../../pridelogix/__main__.py) exposes `serve` and `seed-demo` separately. The [app factory](../../../website_deployment/web.py) defaults to `data/schedule.db` relative to the launch directory and honors `PRIDELOGIX_DB`. The default database and its parent directory were absent, and the environment had no PrideLogix override. |
| SQLite schema | The [Windows store](../../../website_deployment/store.py) defines `bookings`, `warehouse`, and `schedules`. The counts reported in the brief for the audited Mac database cannot be verified using this source. |
| Compose | [Compose](../../../compose.yaml) mounts named volume `warehouse_data` at `/var/lib/pridelogix`. The [image](../../../website_deployment/Dockerfile) sets the DB to `/var/lib/pridelogix/schedule.db`. |
