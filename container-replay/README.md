# PrideLogix warehouse replay

Open [index.html](index.html) in a modern browser. This single file includes the animation, controls and replay data. You can copy it to another computer and play it offline.

## Play a shift

1. Start with FCFS and press Play. One real second advances the warehouse clock by 15 minutes. A weekday takes 40 seconds and Saturday takes 32 seconds. With **Auto-next day** enabled, the player holds the closing summary for a second, advances through Day 60, then plays the same days in the comparison view.
2. Choose any day from the week groups. Drag the clock to a minute, use the arrow buttons to step between decision times, or select a block on the bay timeline. Space toggles playback when the play button or page has focus.
3. Select **Bounded A* vs DQN** to keep the day and clock in sync. **Next difference** visits the next decision with identical observation vectors and legal action masks but different selections. **Next choice** in FCFS visits the next interval with multiple permitted actions. The orange dots mark these moments. Both commands wrap to Day 1.
4. Open **60-day results** to compare totals and jump to any highlighted decision. A week has six operating days. **Decision log** records the queue before selection, legal options, selected actions, costs and rewards. Select a time in the log to replay it.

## Two examples to show a warehouse manager

- **Day 01 at 09:15.** Urgent C02 arrives at 09:10. A* keeps C01 in the bay. DQN pauses C01, begins setup for C02 and resumes C01 at 12:00. Both finish all three orders.
- **Day 43 at 10:45.** A* picks C01 after a tie in the search bounds. DQN picks C02. Both candidates look similar to the policies, but their realised workloads differ. DQN completes three orders that day and A* completes two. This is the only difference in daily completion counts between these two policies in the selected 60 days.

## Read the scene

Each container keeps the same colour and short ID across views for that day. The full ID is available by hovering over a container label. The sidebar uses expected arrival times until the actual gate event. An unannounced booking is a viewer-only placeholder. The policies receive booking details after disclosure. Actual arrivals can occur between decisions.

The bay and queue show the state after the current choice. A switch pauses the active job and starts setup for the other one. The minutes on the unloading label count productive time, including earlier segments. Artwork transitions add no simulated time. The bay is free only after closeout and the buffer. The full-day timeline includes later work for inspection.

The checked action is the recorded selection. Priority points and the waiting or paused time beside each candidate refer to the decision instant. The sidebar clock keeps running within each interval. The P50 shows a typical finish including closeout. The P90 bay release includes the buffer.

- FCFS keeps the active job and picks the earliest eligible arrival when the bay is free.
- Bounded A* uses disclosed bookings and median forecasts. Each bound is the lowest projected loss remaining for that first action when search stops, including the winning goal. Lower is better. Search order resolves ties.
- DQN uses the selected checkpoint's output for each permitted action. Higher Q-values are preferred. Bounds and Q-values have different meanings and scales.

## Data and verification

The source is the synthetic, interruption-enabled arm of `model/results/training/container-dispatch-v3/full-20261217`. The player uses the first 60 held-out operating days in protocol order. Days 1–48 come from seed 11401. Days 49–60 come from seed 11402, which restarts the dates at Monday 5 January 2026. The weeks are replay groups. All policies share identical demand and workload draws.

| Policy | Finished | Full days | Urgent finished | Mean wait | Switches | Operational cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| FCFS | 149/176 | 37 | 12/13 | 77.1 min | 0 | 19,151 |
| Bounded A* | 149/176 | 37 | 12/13 | 71.7 min | 5 | 19,571 |
| DQN | 150/176 | 38 | 12/13 | 69.0 min | 13 | 26,636 |

Mean wait runs from gate arrival to first unloading for started orders. Operational cost combines waiting, pausing, switching and unfinished splits in simulation units. Reward also accounts for missed orders. These findings describe this synthetic sample only.

### Optional rebuild

From the repository root with the study's Python dependencies and saved DQN checkpoint available, run the following command.

```sh
python -B container-replay/build.py
```

The exporter reads the experiment, verifies the ledger, results and checkpoint, then replays the original policy functions. It requires exact agreement with all 180 daily summaries and the 18 available first-week traces. It also checks the search diagnostics and DQN rankings against the original choices. Only `index.html` in this folder is regenerated. Edit the files under `src/` to change the player.

For the optional browser check, use Node.js with Playwright and Chromium available. Set `REPLAY_PLAYWRIGHT` and `REPLAY_BROWSER` to an existing module path and browser executable if required.

```sh
node container-replay/verify.cjs
```

The browser check covers the clock, arrivals, jumps, transitions, 6,960 rendered actions, queues, pause slots, 180 closings, 27 identical-input disagreements and six screen widths.
