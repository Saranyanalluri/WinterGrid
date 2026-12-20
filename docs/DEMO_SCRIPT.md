# Demo video and pitch script

Target length: **2 minutes 30 seconds**. Record on the local demo (`py -3.11 scripts/dev.py demo`) or on the deployed site. Use a 1280 × 800 browser window and a fresh start so the plan begins at version 1. All data is synthetic, so say so once.

A recorded, captioned version is in [media/wintergrid-demo.mp4](media/wintergrid-demo.mp4) (1 min 28 s, synthetic data). Record a voice-over version with this script if the hackathon wants narration.

## One-line pitch

> When a volunteer cancels, WinterGrid re-plans winter relief deliveries in seconds without losing a single blanket.

## 30-second pitch (for the submission form or the opening)

> Every winter, Delhi shelters run short of blankets while warehouses have stock promised elsewhere. Coordinators juggle spreadsheets and phone calls, and one cancelled volunteer can undo a plan. WinterGrid allocates scarce stock to the most urgent shelters first, routes volunteers around capacity and deadlines, and re-plans automatically when something changes, while keeping a record of every unit. On both synthetic critical-demand seeds, it covered all 10 critical shelters. The baselines had median urgency-weighted unmet demand of 36 to 40. The validated benchmark outputs had zero capacity or deadline violations.

## Video script

| Time | On screen | Say |
| --- | --- | --- |
| 0:00–0:15 | Command Center, signed out | "This is WinterGrid, a relief-delivery planner for winter shelters in Delhi. The data here is synthetic but realistic: 10 shelters, 2 warehouses and 5 volunteers." |
| 0:15–0:30 | **Sign in** → **Coordinator**. Point at the **Demo walkthrough** card | "A coordinator sees stock, demand and a guided next step. Nothing is planned yet." |
| 0:30–1:00 | **Delivery Plans** → **Critical and high** → **Review plan request** → **Confirm** → **Run or resume locally** | "I select the most urgent requests in one click. Google OR-Tools allocates the stock and builds the routes, and every route is checked independently." |
| 1:00–1:15 | Before/after table: covered units, weighted unmet demand, "Optimal · solver proof" | "All 47 urgent units are covered, weighted unmet demand drops from 486 to 258, and the allocation is mathematically proven optimal." |
| 1:15–1:35 | **Operations Map** | "Here are the routes: who collects from which warehouse and delivers to which shelter, in order." |
| 1:35–2:05 | **Disruption Center** → Volunteer unavailable → the assigned volunteer → **Review** → **Confirm** → **Run or resume locally** | "Now a volunteer cancels. WinterGrid re-plans only the affected work and publishes it atomically. Coverage stays the same, and nothing already collected is lost." |
| 2:05–2:20 | **Audit History**, then **Inventory** | "Every reservation, collection and delivery is recorded. Available, reserved, in transit and delivered always add up to what was received." |
| 2:20–2:30 | Back to the Command Center | "WinterGrid: every blanket, where it matters most." |

Pick the volunteer for the disruption from **Operations Map** or **Delivery Plans** (the volunteer on the current route), so the re-plan visibly changes the assignment.

## Numbers to quote (and where they come from)

| Claim | Source |
| --- | --- |
| All 10 critical shelters covered; simpler methods left 36–40 weighted unmet units | README benchmarks, critical-demand workload |
| 0 capacity or deadline violations in validated outputs | README benchmarks |
| Incremental re-planning published 18/18 times; full recomputation 0/18 | README disruption comparisons |
| About 1.9 s end-to-end planning for the small scenario | README benchmarks |
| 276 backend and 40 frontend tests pass | December 19 regression |
| About USD 3/month pilot cost | README cost estimate |

## Likely judge questions

| Question | Answer |
| --- | --- |
| Is the data real? | It's synthetic and labelled as such. The importer validates real data with provenance, so real sites can replace the fixture. |
| What is the accuracy? | It's an optimization system, not a prediction model. We measure correctness instead: proven-optimal allocation, zero rule violations, and all tests passing. |
| Does it scale? | It's benchmarked up to 200 shelters, 20 centers and 50 volunteers. Incremental re-planning keeps each change small. |
| Why no GPS tracking? | That's a privacy choice. Volunteers confirm collection and delivery instead, which also creates the custody record. |
| What does it cost to run? | About USD 3/month for the pilot on AWS serverless, with a USD 5 budget alert. |
