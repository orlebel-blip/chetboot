# Exercise 2 — Task 1: Gradio Inventory Management UI

Extend the existing Exercise 1 inventory agent with a professional, user-friendly Gradio interface designed for an inventory manager.

The interface should provide a complete overview of the simulation and allow the manager to interact with the existing AI agent without touching code.

## 1. Project preparation

- Continue working in the existing Exercise 1 repository and Supabase project.
- Inspect the existing implementation before making changes.
- Verify that all previous Exercise 1 changes and tests are complete.
- Create a separate Git branch named `exercise-2`.
- Save this complete prompt as `prompts/05_gradio_ui.md`.
- Complete Task 1 only.

## 2. UI/UX design

Create a clean, modern, professional, and responsive interface in English.

Use consistent typography, spacing, alignment, colors, and component styles.

Organize the interface into four main tabs:

- Overview
- Inventory
- Purchase Orders
- Activity Log

Keep the AI chat accessible alongside the main information wherever practical.

Separate simulation controls from regular inventory management information.

Use clear visual hierarchy and meaningful status colors. Avoid unnecessary visual clutter and excessive decoration.

## 3. Overview dashboard

Display the following key performance indicators:

- Current simulated date.
- Current scenario.
- Remaining budget.
- Total budget.
- Budget used, including a visual progress indicator.
- Number of open purchase orders.
- Number of products currently out of stock.
- Number of products at risk of stockout.

Include an alerts section highlighting relevant issues, such as:

- Expected stock shortages.
- Supplier delivery delays.
- Unusual sales events.
- Suspicious supplier messages.
- Budget constraints.

All displayed information must come from actual database records, existing deterministic calculations, or recorded agent findings.

Do not hardcode scenario outcomes or reveal expected answers before the agent has analyzed the evidence.

Clearly distinguish confirmed facts from forecasts and agent findings.

## 4. AI chat interface

Allow the manager to communicate with the existing inventory agent using natural language.

Reuse the existing functions:

- `open_agent`
- `new_thread_id`
- `turn_config`
- `run_turn`

Use the same LangGraph graph, tools, business logic, and Supabase database as the notebook.

Do not create a separate agent.

Provide suggested requests, such as:

- Show products at risk of stockout.
- Analyze current inventory demand.
- Recommend a replenishment plan.
- Review supplier messages.
- Show current purchase orders.

Suggested requests must not automatically execute purchase orders.

While the agent is processing a request, display a clear loading indicator and, where supported, actual tool execution progress.

Do not display fabricated progress steps or private model reasoning.

Prevent duplicate submissions and conflicting simulation actions while a request is being processed.

## 5. Conversation persistence

Reloading the browser page must restore the same conversation.

Persist the thread ID using an appropriate browser persistence mechanism and restore conversation history from the existing PostgreSQL checkpointer.

Do not rely solely on temporary Gradio session state.

Do not generate a new thread ID on every page reload.

Prevent accidental conversation sharing between unrelated browser sessions.

## 6. Inventory tab

Display a readable inventory table containing:

- Product name.
- SKU.
- On-hand quantity.
- On-order quantity.
- Inventory position.
- Average daily demand.
- Predicted stockout date.
- Inventory status.

Use clear status indicators:

- Green: healthy inventory.
- Orange: at risk of stockout.
- Red: currently out of stock.

Define and document the criteria for these statuses using existing inventory calculations and the simulated date.

Provide search, filtering, and sorting where practical.

Reuse existing deterministic calculations. Do not introduce new forecasting logic or change the existing formulas.

Clearly indicate whether demand calculations include or exclude annotated sales anomalies.

## 7. Purchase Orders tab

Display all purchase orders belonging to the current simulation run.

Include:

- Order ID.
- Supplier.
- Products and quantities.
- Total order cost.
- Creation date.
- Sent date.
- Expected delivery date.
- Current status.

Clearly distinguish draft, sent, and received orders.

For consolidated orders, display the individual order lines without incorrectly duplicating the total order cost.

Refresh the table after each relevant operation.

## 8. Activity Log tab

Display the actual recorded activities of the agent, including:

- Tool names.
- Human-readable descriptions of tool actions.
- Successful and failed tool calls.
- Relevant tool results.
- Recorded decisions and their rationale.
- Excluded sales records.
- Supplier lead-time overrides.
- Recovery from failed tool calls, where applicable.

Use actual execution traces and decision logs.

Do not invent tool calls, results, or explanations.

Do not expose private model reasoning, credentials, sensitive connection information, or internal secrets.

## 9. Human-only simulation controls

Provide a clearly separated simulation control panel containing:

- A dropdown for selecting one of the five existing scenarios.
- A reset scenario button.
- A confirmation step before resetting.
- An input for the number of days to advance.
- An advance clock button.

Reuse the existing scenario reset and clock advancement functions.

After resetting a scenario, initialize the correct conversation context for the new run and refresh all displayed information.

After advancing the clock, refresh inventory, orders, budget, and the simulated date.

Reset and clock advancement must remain human-only operations and must never be exposed as model-facing tools.

## 10. Automatic updates

Refresh all relevant UI components after:

- Each agent response.
- A scenario reset.
- Clock advancement.
- Browser reload.

The UI must accurately reflect the current database state.

Avoid unnecessary LLM calls when refreshing dashboard information. Use existing deterministic functions and authorized database operations.

## 11. Security and existing constraints

Strictly preserve all original instructor requirements.

- Preserve all 13 existing model-facing tools.
- Preserve the existing LangGraph architecture.
- Do not change business logic or calculation formulas.
- Do not change budget limits, quantity caps, or validation rules.
- Preserve idempotency and conversation persistence.
- Never give the model arbitrary SQL access.
- Never expose reset or clock advancement as model-facing tools.
- Read credentials exclusively from Colab Secrets or environment variables.
- Never request credentials through the UI.
- Never expose credentials in browser state, logs, URLs, notebook outputs, or error messages.
- Keep the interface private by default.
- Do not modify or delete data from previous assignments.
- Do not modify existing migrations.

If a database change is genuinely necessary, explain why and implement it as a new migration.

Prefer reusing existing functions and database operations over introducing unnecessary infrastructure.

## 12. Testing and validation

Add appropriate automated tests and verify every instructor acceptance criterion.

Specifically verify that:

- The Gradio chat uses the existing agent.
- Browser reload restores the same conversation.
- Scenario reset works correctly.
- Clock advancement works correctly.
- Reset and clock advancement are not model-facing tools.
- The simulated date, remaining budget, and current-run orders are accurate.
- Dashboard information refreshes correctly.
- No credentials are exposed.
- Existing Exercise 1 functionality remains intact.
- The additional inventory and activity information reflects actual data.

Run:

`python -m pytest -q`

Regenerate the Colab notebook using the existing generation workflow and validate it.

Test the actual Gradio interface in the authenticated Colab runtime.

Clearly distinguish automated test results from live browser verification.

Do not mark untested requirements as passed.

## 13. Final report

Provide:

- A summary of the implementation.
- Files created or modified.
- UI screenshots.
- Design and architecture decisions.
- Automated test results.
- Notebook validation results.
- Evidence for every instructor acceptance criterion.
- Any remaining limitations or issues.

Also answer the instructor's discussion questions:

1. Why should reset and clock advancement remain human controls rather than model-facing tools?
2. What should the page display while the agent is still calling tools?

The additional dashboard, inventory, alerts, and activity log features are usability enhancements. Implement them only using existing capabilities without introducing new business logic or interfering with future exercise tasks. If an enhancement requires a substantial architectural or database change, report it before proceeding.

Complete Task 1 only. Do not start Task 2.

Present the completed implementation and test results for my review before committing or pushing.