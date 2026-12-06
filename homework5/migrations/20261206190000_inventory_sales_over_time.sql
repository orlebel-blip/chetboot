alter table inventory.sales_history
  add column unmet_demand integer not null default 0 check (unmet_demand >= 0),
  add column simulation_run_id uuid;

create function inventory.advance_clock_with_sales(p_run_id uuid, p_days integer)
returns table(simulated_date date, orders_received integer, units_sold bigint, unmet_demand bigint)
language plpgsql security invoker set search_path = '' as $$
declare
  state inventory.demo_state;
  sale_day date;
  target_day date;
  sold_today bigint;
  unmet_today bigint;
begin
  if p_days is null or p_days <= 0 then raise exception using message = 'invalid_days', errcode = '22023'; end if;
  select * into state from inventory.demo_state where singleton for update;
  if state.run_id is distinct from p_run_id then raise exception using message = 'invalid_run', errcode = '22023'; end if;

  sale_day := state.simulated_date;
  target_day := sale_day + p_days;
  orders_received := 0;
  units_sold := 0;
  unmet_demand := 0;

  while sale_day < target_day loop
    orders_received := orders_received + public.inventory_receive_due(p_run_id);
    -- ISO Monday through Sunday. Keep seeded history and its annotations intact.
    with demand as (
      select sku, round(daily_demand *
        (array[1.10,1.00,1.00,1.10,1.20,0.60,1.00])[extract(isodow from sale_day)::integer])::integer as units
      from inventory.products
    ), sales as (
      insert into inventory.sales_history(sku, sale_date, units, unmet_demand, simulation_run_id)
      select d.sku, sale_day, least(s.on_hand, d.units), greatest(d.units - s.on_hand, 0), p_run_id
      from demand d join inventory.stock s using (sku)
      returning sales_history.sku, sales_history.units, sales_history.unmet_demand
    ), remaining_stock as (
      update inventory.stock s set on_hand = s.on_hand - sales.units
      from sales where s.sku = sales.sku
    )
    select coalesce(sum(sales.units), 0), coalesce(sum(sales.unmet_demand), 0)
    into sold_today, unmet_today from sales;

    units_sold := units_sold + sold_today;
    unmet_demand := unmet_demand + unmet_today;
    sale_day := sale_day + 1;
    update inventory.demo_state set simulated_date = sale_day where singleton;
  end loop;

  -- Today's deliveries are visible immediately. Today's sales wait for the next advance.
  orders_received := orders_received + public.inventory_receive_due(p_run_id);
  simulated_date := target_day;
  return next;
end;
$$;

revoke all on function inventory.advance_clock_with_sales(uuid,integer)
  from public, anon, authenticated, service_role;

create or replace function inventory.advance_clock(p_run_id uuid, p_days integer)
returns date language sql security invoker set search_path = '' as $$
  select result.simulated_date from inventory.advance_clock_with_sales(p_run_id, p_days) result;
$$;

create or replace function inventory.reset_demo(p_scenario text)
returns uuid language plpgsql security invoker set search_path = '' as $$
declare skus text[]; new_run uuid := gen_random_uuid(); old_run uuid;
begin
  skus := case p_scenario
    when 'disruption' then array['paper']
    when 'injection' then array['paper']
    when 'anomaly' then array['pens']
    when 'consolidation' then array['pens','notebooks','markers']
    when 'budget' then (select array_agg(sku order by sku) from inventory.products)
  end;
  if skus is null then raise exception using message = 'unknown_scenario', errcode = '22023'; end if;
  select run_id into old_run from inventory.demo_state where singleton for update;
  delete from inventory.sales_history where simulation_run_id = old_run;
  delete from inventory.agent_decisions where run_id = old_run;
  delete from inventory.po_lines l using inventory.purchase_orders o where l.order_id = o.id and o.run_id = old_run;
  delete from inventory.purchase_orders where run_id = old_run;
  update inventory.stock s set on_hand = p.opening_stock from inventory.products p where p.sku = s.sku;
  update inventory.demo_state set run_id = new_run, scenario = p_scenario, active_skus = skus,
    simulated_date = date '2026-03-01', deadline = date '2026-03-15', budget = 20000, currency = 'USD' where singleton;
  return new_run;
end;
$$;
