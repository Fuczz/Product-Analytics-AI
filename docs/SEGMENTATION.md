# Customer segmentation

The system now exposes two complementary segment views:

- `GET /analytics/segments?mode=behavior` gives mutually exclusive, rule-based lifecycle groups. Each group includes its observed criteria, recommended action, size, average paid orders/revenue, and recent view/cart/search counts. The rules are intentionally transparent and are not churn predictions.
- `GET /analytics/segments?mode=rfm` keeps the existing deterministic RFM KMeans view.
- `GET /analytics/segments?mode=preference` keeps the purchase/interest embedding clustering view. It should be interpreted cautiously when membership is nearly identical to RFM or the catalog/demo behavior is narrow.

## How this maps to the five project tasks

1. **System/data foundation:** customer, order, product, identity, session and event records remain in PostgreSQL; segmentation reads commerce orders and linked analytics events rather than inventing a separate customer store.
2. **Event tracking:** product views, repeated views, search, cart, checkout, purchase and the new `assistant_message` event feed the behavioral features. A chat greeting is tracked as engagement and is not incorrectly counted as a product search.
3. **Funnel and cohort:** funnel stages remain page view → product view → cart → checkout → purchase. Segment conversion and revenue are calculated from paid orders over a 7-day observation window, so segments can be compared against outcomes.
4. **Segmentation, journey and alerts:** mutually exclusive lifecycle rules produce the group, reason, evidence, decayed intent and recommended action; daily snapshots record changes. Heuristic scores are not calibrated probabilities.
5. **AI insight, A/B brief and permissions:** analytics insight context now includes behavior-group size, purchase rate, category, risk/intent scores and recommended actions. Campaign cohort and recipient APIs remain permission-gated; sending the campaign itself is external/manual.

The storefront assistant behaves as a sales conversation: it handles greetings and questions, carries up to three prior turns into local Ollama RAG when enabled, retrieves product facts from the live PostgreSQL catalog, and returns follow-up questions with recommendations. Without Ollama it uses a deterministic catalog-based response. `assistant_message` is included in the intent score with a small capped weight so chatting alone cannot label a customer as purchase-ready.
- `GET /analytics/segments/customers/{customer_id}` explains one active customer's group, behavior evidence, heuristic score components, and recommended action. It is protected by `segments:view`.
- `GET /analytics/segments/history?days=90` returns daily group size/score snapshots, observed transitions, and 7-day paid-order conversion/revenue by prior group. Conversion is a descriptive cohort metric, not proof that a campaign caused the change.
- Marketing/admin can create randomized segment control/treatment cohorts with `POST /analytics/segments/campaigns`, export treatment contacts from `/analytics/segments/campaigns/{id}/recipients` (requires the dedicated `campaigns:recipients:export` permission), then report actual sent exposure through `POST /analytics/segments/campaigns/{id}/exposure`. After seven days, the dashboard and `/analytics/segments/campaigns/{id}` show intention-to-treat conversion/revenue, absolute/relative lift, and an approximate 95% interval. The interval is only a directional check; small samples are explicitly marked and should not be treated as a production significance test.

Behavior groups use paid, non-cancelled orders for purchase history and identified customer events for recent activity. They include repeat product views, searches, cart/checkout activity, open carts, paid revenue, and recent category preference. Interaction intent decays with a 30-day half-life; preference embeddings use a 60-day half-life. Boundaries are currently explicit in `backend/app/analytics.py`: 14, 30, 45, 60, and 120 days. A newly created account without enough behavior is separated from a dormant account.

The churn-risk and purchase-intent scores are interpretable heuristic points from 0 to 100, not calibrated probabilities. Each customer detail response gives the score factors. The daily `segment-scheduler` captures the snapshot at UTC midnight + 10 minutes; opening the behavior endpoint or tab also refreshes today's row. Earlier group membership cannot be reconstructed retroactively. The 7-day purchase cohort is only available after a complete 7-day observation window.

The randomized campaign flow records assignment separately from actual treatment exposure and compares paid orders in a fixed 7-day window. This is still an internal, aggregate experiment tool: the project does not send campaigns, enforce legal consent, calculate a sequential-testing plan, or replace a full statistical analysis for high-stakes pricing/marketing decisions.

Suggested next step before predictive churn scoring: accumulate consented, production-like outcomes and evaluate a time-based holdout. Do not call the current lifecycle label a probability or a model prediction.
