# WinterGrid video transcript

Narrated walkthrough, 2 min 56 s, synthetic data. Video: [media/wintergrid-demo.mp4](media/wintergrid-demo.mp4) · Subtitles: [media/wintergrid-demo.srt](media/wintergrid-demo.srt).

The AWS section describes the serverless design in `infra/template.json` and the P15 runbook. The hosted pilot is pending deployment.

## YouTube chapters

0:00 Intro
0:05 About the project
0:23 Live walkthrough
1:28 Tech stack & architecture
1:38 How we use AWS
2:14 Results
2:29 Learning & growth
2:49 Closing

## Transcript


**Intro**

[0:01] This is WinterGrid: relief logistics for Delhi's winter night shelters.


**About the project**

[0:06] Shelters need blankets and winter kits, fast. But stock is scarce, volunteers are limited, and one cancellation can undo a plan.

[0:16] WinterGrid serves coordinators who plan deliveries, shelter staff who report needs, and volunteers who deliver.


**Live walkthrough**

[0:23] Each role gets its own secure view. All demo data is synthetic.

[0:29] The Command Center shows ten shelters, five volunteers, and 194 units of stock.

[0:36] One click selects the most urgent requests.

[0:40] Google OR-Tools allocates the stock, critical shelters first, then builds routes within capacity, time windows and shifts.

[0:48] All 47 urgent units are covered, and the allocation is proven optimal.

[0:54] The map shows every route, from warehouse to shelter.

[0:58] Shelters track what is requested, allocated and delivered.

[1:02] Volunteers follow their stops on their phone, and confirm each pickup and delivery.

[1:08] Now, a volunteer cancels.

[1:11] WinterGrid re-plans only the affected work, atomically.

[1:15] The route moves to another volunteer. Coverage stays at 47, and nothing collected is lost.

[1:23] Every reservation and delivery is audited, so inventory always adds up.


**Tech stack & architecture**

[1:28] The backend is Python, with FastAPI and OR-Tools. The frontend is React and TypeScript, with Vite, Tailwind and Leaflet maps.


**How we use AWS**

[1:38] On AWS, the backend is serverless, defined as code in one SAM template.

[1:43] Amplify hosts the app. Cognito signs users in, and API Gateway checks every token.

[1:50] The API runs on Lambda, from an ECR container image, with DynamoDB transactions keeping stock consistent.

[1:57] EventBridge sends planning jobs to a separate solver Lambda, so optimization never blocks the API.

[2:03] A recovery Lambda retries stalled jobs, SQS catches failures, and CloudWatch and SNS alert the operator.

[2:11] All for about three dollars a month.


**Results**

[2:14] In benchmarks, WinterGrid covered all ten critical shelters, where simpler methods left critical demand unmet.

[2:21] Zero capacity or deadline violations, 18 of 18 re-plans published, and 316 tests passing.


**Learning & growth**

[2:30] Our lesson: relief logistics is less about the shortest route, and more about what happens when plans change.

[2:37] DynamoDB's transaction limit led us to incremental re-planning, which proved faster and safer.

[2:43] Next: a pilot with real shelter data, and SMS updates for volunteers.


**Closing**

[2:49] WinterGrid. Every blanket, where it matters most.

