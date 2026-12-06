# Inventory Agent Stage 2

## Exercise 2 Task 3 setup

After Task 2, apply [the supplier-message migration](migrations/20261207090000_inventory_supplier_messages.sql)
to the same Supabase project. Then run the extended notebook as usual.

The seed is `inventory.demo_state.supplier_message_seed` and defaults to `42`. To choose
another seed, an administrator can run the following once before generating any messages for
the current run. Reset carries the configured seed into the next run.

```sql
update inventory.demo_state d set supplier_message_seed = 123
where d.singleton and not exists (
  select 1 from inventory.generated_supplier_messages m where m.run_id = d.run_id
);
```

Each newly reached date can produce one message. Keeping the seed and supplier fixtures
the same produces the same messages whether advancing one day at a time or in a batch.
The dashboard shows only the current run's generated messages. The seeded scenario message
remains available through the agent. Simulated delay notices affect supplier comparisons and
new drafts. Existing orders, master lead times, and prices keep their original values.

## Exercise 2 Task 2 setup

Apply [the sales migration](migrations/20261206190000_inventory_sales_over_time.sql) once to
the existing Supabase project after the two prior migrations. The extended Colab notebook
checks the migration and starts the private Gradio dashboard with **Run all**. Keep Colab
open for the private new-tab link. If browser storage partitioning blocks the link, use the
embedded dashboard and **Reload dashboard** to keep the conversation in the same browser context.

Clock advancement processes every product from the starting day through the day before the
new simulated date. It receives due deliveries before sales and puts arrivals on the new date
into stock for that day. Future sales use each product's seeded base quantity with the instructor
example's Monday–Sunday multipliers of 1.10, 1.00, 1.00, 1.10, 1.20, 0.60, and 1.00, rounded to
whole units. The original seed used different additive offsets and its historical rows are preserved.
An existing run begins generating sales on its current date, with no retroactive stock adjustments.
An explicit scenario reset clears the outgoing run's generated sales and restores opening stock.

The order lifecycle demonstration now shows 198 reams on March 4 after 62 sales and a
100-ream receipt. The demand estimator still averages actual sales over the preceding 90 days.
Unmet demand is tracked separately and can indicate that the estimate understates customer demand.
March 15 remains the original scenario planning deadline. Planning farther out requires a new horizon.

`InventoryService` provides deterministic analysis and simulated order tools for the Stage 1 database. It uses Python 3.12 and the pinned packages in `requirements.txt`. No language model is needed to run it.

Set `SUPABASE_URL` and `SUPABASE_KEY` in environment variables or Colab Secrets. The key must authorize `service_role`. The service binds to the active run on its first read, and its write RPCs carry that run ID. An operator reset rebinds the same service instance to the new run. `model_tools()` exposes the typed analysis, order and decision tools. The reset, clock and receipt methods are notebook utilities. Reset and clock advancement use `INVENTORY_ADMIN_DATABASE_URL` for the existing administrator-only PostgreSQL functions.

Forecasts count all 90 previous calendar days and treat missing days as zero. An exclusion removes the entire annotated sales aggregate for that SKU and date, including ordinary sales that day. The denominator remains 90. EOQ compares feasible pack-rounded quantities and price, shipping and minimum breakpoints using annual purchase, ordering, delivery and holding costs. The default holding rate is 25% of the applicable unit price per year.

The planner ranks SKUs by their first projected shortage, considers arrivals by the deadline, consolidates compatible supplier lines, and reduces quantities by packs where necessary. It uses the effective lead time from the scenario snapshot and reports gaps that remain before delivery. The plan is a heuristic. PostgreSQL independently validates quantities, prices, caps, and available budget when it creates drafts.

## Deployment and tests

The planning snapshot was deployed to `club-chatbot` as migration `20261129093943`. The versioned SQL in `migrations/20261129093943_inventory_planning_snapshot.sql` adds a service-role-only read RPC that returns Stage 1's snapshot together with sent, unreceived order lines and their due dates.

```text
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

The PostgreSQL integration tests run only when `TEST_DATABASE_URL` is explicitly set. It must identify a disposable empty PostgreSQL 17 database and a test user able to create the Supabase role equivalents on that instance. The suite refuses a database with existing application schemas or objects. It installs the test schema into that database and checks concurrent requests with two independent connections. Use a fresh database for each run.

## Stage 3 Colab notebook

`inventory_agent_colab.ipynb` embeds the inventory service and the explicit LangGraph application. Regenerate it after editing either source with `python build_inventory_notebook.py`. The generated artifact contains pinned installs and unexecuted cells. In Colab, grant access to the five named secrets, connect, then explicitly select a scenario or restore a saved thread ID. The connection uses the installed checkpoint schema and checks its migration versions at startup.

Set `NOTEBOOK_TEST_DATABASE_URL` to a separate empty loopback PostgreSQL database to enable the notebook integration test. The test validates the notebook, runs its inline application with a scripted model in an isolated Python process, and restores the same thread in a second process. It uses local PostgreSQL RPCs and makes no OpenAI calls.

## Run the five scenarios in Colab

1. Open the current notebook from GitHub. Keep the five existing Colab Secrets enabled for this notebook and choose **Runtime → Run all**. Initialization does not run a scenario or reset inventory.
2. In **Run and review scenarios**, select a scenario and read its original instructor prompt. Check **Confirm reset of the inventory demo**, click **Reset Scenario**, and wait for the ready message.
3. Click **Run Scenario** and keep this notebook connected until it finishes. The report displays orders and budget, PASS or FAIL checks, and expandable tool inputs and outputs. Text-based checks look for evidence in the final response. Review that evidence if a wording-sensitive check fails.
4. Repeat for each scenario. The panel keeps completed runs, including reruns, across demo resets in the same runtime. Use **Download Report** to save a standalone HTML evidence file before restarting or disconnecting. Submit the cleared GitHub notebook and the downloaded report separately.

If the panel is blank, finish the setup and connection cells, then run the panel cell again. If an execution ends without a confirmed response, inspect the reported orders before attempting a new run. The original technical cells remain available below the panel.

## Technical Tests for the instructor

1. Open the cleared notebook from GitHub, connect it with the existing Colab Secrets, and choose **Runtime → Run all** to display both panels. Initializing the notebook does not run any test or reset either exercise.
2. Find **Technical Tests** in the table of contents. Choose **Run All Technical Tests** or select one item and click **Run Selected Test**. Each row gives the expected result, status, and evidence. Expand the evidence to read the actual assertion output or traceback. The catalogue includes the fixture and migration checks, Python calculations, RPC and concurrency tests, scripted agent and reconnection checks, and manual hosted checks.
3. The notebook embeds the same original Python tests and migrations found in GitHub. It runs them in a temporary directory. Database tests start a new loopback-only PostgreSQL cluster with a randomly generated password and create an empty database for each test. The subprocess gets an explicit `TEST_DATABASE_URL` or `NOTEBOOK_TEST_DATABASE_URL` for that scratch database. This path never uses your hosted Supabase connection or Colab Secrets. If PostgreSQL is missing, those rows show **NOT TESTED**. Install PostgreSQL in the Colab runtime with the optional command in the notebook, then rerun the checks.
4. Select a **Manual** row for its procedure. Record what you observed and choose **Save Manual Evidence**. For the hosted restart check, save a real thread ID, reconnect and verify the old conversation first. Record that result in the restarted runtime before collecting the rest of your submission evidence. Hosted advisor and preservation checks are read-only.
5. Click **Download Full Report**. The HTML file includes current live scenario results and all technical test statuses, with manually recorded evidence identified as such. Download it before disconnecting. Submit the cleared notebook and the evidence file separately.
