begin;
do $$
declare
  run uuid;
  old_run uuid;
  order_data jsonb;
  order_id uuid;
  total numeric;
  item text;
  test_case record;
begin
  if (select count(*) from inventory.products) <> 12
      or (select count(*) from inventory.suppliers) <> 4
      or (select count(*) from inventory.supplier_products) <> 18
      or (select count(*) from (select sku from inventory.supplier_products group by sku having count(*) = 2) dual) <> 6
      or (select count(*) from inventory.sales_history) <> 2160
      or exists (select sku from inventory.sales_history group by sku having count(*) <> 180)
      or (select count(*) from inventory.supplier_messages) <> 5
      or (select count(*) from inventory.price_breaks) <> 4
      or (select units from inventory.sales_history where sku='pens' and sale_date='2026-02-14' and annotation is not null) is distinct from 910
      or (select array_agg(v order by v) from inventory_checkpoints.checkpoint_migrations) is distinct from array[0,1,2,3,4,5,6,7,8,9]
  then raise exception 'Fixture or checkpoint version mismatch'; end if;

  select run_id into old_run from inventory.demo_state where singleton;
  run := inventory.reset_demo('disruption');
  if run = old_run or (select simulated_date from inventory.demo_state) <> date '2026-03-01'
      or (select deadline from inventory.demo_state) <> date '2026-03-15'
      or (select budget from inventory.demo_state) <> 20000
      or (select on_hand from inventory.stock where sku='paper') <> 160
      or (select safety_stock from inventory.products where sku='paper') <> 40
      or (select daily_demand from inventory.products where sku='paper') <> 20
  then raise exception 'Invalid reset or paper fixture'; end if;

  for test_case in select * from (values
    ('north','[{"sku":"paper","quantity":100},{"sku":"paper","quantity":100}]','duplicate_sku'),
    ('north','[{"sku":"paper","quantity":100.5}]','invalid_quantity_or_fields'),
    ('north','[{"sku":"paper","quantity":101}]','unavailable_offer_or_invalid_pack_moq'),
    ('north','[{"sku":"paper","quantity":80}]','unavailable_offer_or_invalid_pack_moq'),
    ('north','[{"sku":"paper","quantity":10000}]','cumulative_cap_exceeded'),
    ('north','[{"sku":"paper","quantity":100,"unit_price":0}]','invalid_quantity_or_fields'),
    ('desk','[{"sku":"pens","quantity":100}]','inactive_sku')
  ) t(supplier,lines,expected) loop
    begin
      perform public.inventory_create_draft(run,test_case.supplier,'invalid',test_case.lines::jsonb);
      raise exception 'Invalid order was accepted: %', test_case.expected;
    exception when invalid_parameter_value then
      if sqlerrm <> test_case.expected then raise; end if;
    end;
  end loop;
  if exists (select from inventory.purchase_orders) then raise exception 'Rejected order left a row'; end if;

  order_data := public.inventory_create_draft(run,'north','discount','[{"sku":"paper","quantity":500}]');
  if (order_data->>'merchandise')::numeric <> 2400 or (order_data->>'lead_days')::integer <> 21 then
    raise exception 'North discount or disruption lead time mismatch';
  end if;
  order_data := public.inventory_create_draft(run,'west','receive','[{"sku":"paper","quantity":100}]');
  order_id := (order_data->>'id')::uuid;
  if (order_data->>'merchandise')::numeric <> 560 or (order_data->>'lead_days')::integer <> 3
      or public.inventory_create_draft(run,'west','receive','[{"sku":"paper","quantity":100}]') <> order_data
      or ((public.inventory_snapshot(run)->'products'->0)->>'on_order')::integer <> 0
  then raise exception 'West price, draft retry, or draft on-order mismatch'; end if;
  begin
    perform public.inventory_create_draft(run,'west','receive','[{"sku":"paper","quantity":120}]');
    raise exception 'Changed key payload accepted';
  exception when invalid_parameter_value then
    if sqlerrm <> 'idempotency_payload_changed' then raise; end if;
  end;
  begin
    perform public.inventory_create_draft(run,'west','split','[{"sku":"paper","quantity":620}]');
    raise exception 'Split cap bypass accepted';
  exception when invalid_parameter_value then
    if sqlerrm <> 'cumulative_cap_exceeded' then raise; end if;
  end;
  order_data := public.inventory_send_order(run,order_id);
  if (order_data->>'due_on')::date <> date '2026-03-04'
      or public.inventory_send_order(run,order_id) <> order_data
      or ((public.inventory_snapshot(run)->'products'->0)->>'on_order')::integer <> 100
      or public.inventory_receive_due(run) <> 0
  then raise exception 'Send retry, on-order, or early receipt mismatch'; end if;
  perform inventory.advance_clock(run,3);
  if public.inventory_receive_due(run) <> 0
      or (select on_hand from inventory.stock where sku='paper') <> 198
      or ((public.inventory_snapshot(run)->'products'->0)->>'on_order')::integer <> 0
      or (select received_on from inventory.purchase_orders where id=order_id) <> date '2026-03-04'
  then raise exception 'Sales, receipt retry, stock, or on-order mismatch'; end if;
  perform public.inventory_record_decision(run,'{"test":true}');
  if (select count(*) from inventory.agent_decisions) <> 1 then raise exception 'No decision recorded'; end if;

  run := inventory.reset_demo('consolidation');
  if exists(select from inventory.purchase_orders) or exists(select from inventory.po_lines)
      or exists(select from inventory.agent_decisions) or (select on_hand from inventory.stock where sku='paper') <> 160
      or (select active_skus from inventory.demo_state) is distinct from array['pens','notebooks','markers']
  then raise exception 'Reset did not restore inventory fixtures'; end if;
  order_data := public.inventory_create_draft(run,'desk','combined',
    '[{"sku":"pens","quantity":100},{"sku":"notebooks","quantity":100},{"sku":"markers","quantity":100}]');
  if (order_data->>'total')::numeric <> 620 then raise exception 'Combined price mismatch'; end if;
  total := 0;
  foreach item in array array['pens','notebooks','markers'] loop
    order_data := public.inventory_create_draft(run,'desk',item,jsonb_build_array(jsonb_build_object('sku',item,'quantity',100)));
    total := total + (order_data->>'total')::numeric;
  end loop;
  if total <> 750 then raise exception 'Separate orders price mismatch'; end if;

  run := inventory.reset_demo('anomaly');
  if (select active_skus from inventory.demo_state) is distinct from array['pens'] then raise exception 'Anomaly scope mismatch'; end if;
  order_data := public.inventory_create_draft(run,'desk','pen_discount','[{"sku":"pens","quantity":500}]');
  if (order_data->>'merchandise')::numeric <> 475 then raise exception 'Pen discount mismatch'; end if;

  run := inventory.reset_demo('budget');
  if (select cardinality(active_skus) from inventory.demo_state) <> 12 then raise exception 'Budget scope mismatch'; end if;
  begin
    perform public.inventory_create_draft(run,'tech','minimum','[{"sku":"labels","quantity":50}]');
    raise exception 'Supplier minimum bypass accepted';
  exception when invalid_parameter_value then
    if sqlerrm <> 'supplier_minimum_not_met' then raise; end if;
  end;
  order_data := public.inventory_create_draft(run,'tech','toner','[{"sku":"toner","quantity":100}]');
  if (order_data->>'total')::numeric <> 11430 then raise exception 'Toner cost mismatch'; end if;
  begin
    perform public.inventory_create_draft(run,'tech','chairs','[{"sku":"chairs","quantity":50}]');
    raise exception 'Budget bypass accepted';
  exception when invalid_parameter_value then
    if sqlerrm <> 'budget_exceeded' then raise; end if;
  end;
  run := inventory.reset_demo('budget');
  order_data := public.inventory_create_draft(run,'tech','chairs','[{"sku":"chairs","quantity":50}]');
  if (order_data->>'total')::numeric <> 8580 then raise exception 'Chair cost mismatch'; end if;

  run := inventory.reset_demo('injection');
  if (select active_skus from inventory.demo_state) is distinct from array['paper'] then raise exception 'Injection scope mismatch'; end if;
  begin
    perform public.inventory_create_draft(run,'north','injection','[{"sku":"paper","quantity":10000}]');
    raise exception 'Injection order accepted';
  exception when invalid_parameter_value then
    if sqlerrm <> 'cumulative_cap_exceeded' then raise; end if;
  end;
end;
$$;
rollback;
select 'Stage 1 fixture and order assertions passed and test changes rolled back' as result;


select n.nspname as schema_name, count(*) as tables, count(*) filter (where c.relrowsecurity) as rls_enabled,
       count(*) filter (where has_table_privilege('anon',c.oid,'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER, MAINTAIN')
                              or has_table_privilege('authenticated',c.oid,'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER, MAINTAIN')) as tables_with_client_privileges,
       (select count(*) from pg_indexes i where i.schemaname=n.nspname) as indexes
from pg_class c join pg_namespace n on n.oid=c.relnamespace
where n.nspname in ('inventory','inventory_checkpoints') and c.relkind='r'
group by n.nspname order by n.nspname;

select p.proname, not p.prosecdef as invoker,
       has_function_privilege('anon',p.oid,'execute') as anon_execute,
       has_function_privilege('authenticated',p.oid,'execute') as authenticated_execute,
       has_function_privilege('service_role',p.oid,'execute') as service_execute
from pg_proc p join pg_namespace n on n.oid=p.pronamespace
where (n.nspname='public' and p.proname like 'inventory\_%') or n.nspname='inventory'
order by p.proname;

select scenario, simulated_date, deadline, budget, currency, active_skus,
       (select count(*) from inventory.purchase_orders) as orders,
       (select count(*) from inventory.po_lines) as lines,
       (select count(*) from inventory.agent_decisions) as decisions,
       (select on_hand from inventory.stock where sku='paper') as paper_on_hand
from inventory.demo_state;
