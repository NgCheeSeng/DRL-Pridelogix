# 2 · How the warehouse moves

Open at 08:00 Malaysia time. Close at 18:00 Monday through Friday and 16:00 Saturday. Sundays and configured closures have no service. Waiting and deadlines continue during closures.

Every gate time is exact. A vehicle arriving at 09:07 can first enter service at 09:15. New starts lie on the 15-minute grid. Each setup, unloading, check and put-away ends at its exact time. Continue an active job first after closing. One crew serves one cycle. Three parking spaces include active and empty containers. An outside queue advances in gate order after a space opens. Empty pickup occurs after both the cycle and the sampled one-to-four-hour lag from unloading. A lorry uses no parking space.

| Four-worker cycle in minutes | Low | Mode | High |
|---|---:|---:|---:|
| Loose 20 ft | 150 | 225 | 300 |
| Loose 40 ft | 270 | 390 | 510 |
| Loose high cube | 300 | 435 | 570 |
| Palletised container | 60 | 105 | 150 |
| Palletised lorry | 45 | 60 | 90 |
| Loose lorry | 75 | 105 | 150 |

Draw once. Setup takes 15% capped at 15 container minutes or 10 lorry minutes. Unloading takes 72% of the remaining reference work. Checking and put-away each take 14%. A productive minute uses `(workers / 4)^alpha` reference minutes. Setup uses real time. With zero staff work stops. The base exponent is 0.65.

Add one priority point per full minute waiting and 60 for a lorry. A container receives 120 points with less than 60 open minutes of projected slack or 240 once due. Use modal public estimates. Ties go to earlier gate, earlier submission and then ID. FCFS uses the same ties. Neither rule interrupts an active job. [Inspect the replay](../notebooks/02_warehouse_simulation.ipynb).
