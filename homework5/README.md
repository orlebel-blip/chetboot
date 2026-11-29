# Inventory Agent Stage 2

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
