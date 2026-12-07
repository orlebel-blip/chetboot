-- Keep order run references valid when the singleton moves to the next run.
create table inventory.simulation_runs (run_id uuid primary key);
alter table inventory.simulation_runs enable row level security;
revoke all on inventory.simulation_runs from public, anon, authenticated, service_role;
insert into inventory.simulation_runs (run_id) select run_id from inventory.demo_state;
alter table inventory.purchase_orders
  drop constraint purchase_orders_run_id_fkey,
  add constraint purchase_orders_run_id_fkey
    foreign key (run_id) references inventory.simulation_runs (run_id);

-- Preserve order identity, original dates, and lines for cancellation audits.
alter table inventory.purchase_orders
  add column cancelled_on date,
  add column cancellation_reason text,
  add constraint purchase_order_cancellation_consistent check (
    (cancelled_on is null and cancellation_reason is null) or
    (cancelled_on is not null and received_on is null and cancelled_on >= coalesce(sent_on, created_on)
      and cancellation_reason is not null and length(btrim(cancellation_reason)) between 1 and 1000)
  );

create or replace function public.inventory_snapshot(p_run_id uuid)
returns jsonb language sql stable security invoker set search_path = '' as $$
  select jsonb_build_object(
    'state', to_jsonb(d) - 'singleton',
    'products', (select jsonb_agg(to_jsonb(p) || jsonb_build_object('on_hand', s.on_hand, 'on_order',
      (select coalesce(sum(l.quantity), 0) from inventory.po_lines l
       join inventory.purchase_orders o on o.id = l.order_id
       where l.sku = p.sku and o.run_id = d.run_id and o.sent_on is not null and o.received_on is null and o.cancelled_on is null))
      order by p.sku) from inventory.products p join inventory.stock s using (sku) where p.sku = any(d.active_skus)),
    'suppliers', (select jsonb_agg(to_jsonb(s) order by s.code) from inventory.suppliers s),
    'offers', (select jsonb_agg(to_jsonb(o) || jsonb_build_object('effective_lead_days',
      case when d.scenario = 'disruption' and o.supplier = 'north' and o.sku = 'paper' then 21 else s.lead_days end)
      order by o.supplier, o.sku) from inventory.supplier_products o join inventory.suppliers s on s.code = o.supplier
      where o.sku = any(d.active_skus)),
    'price_breaks', (select coalesce(jsonb_agg(to_jsonb(b) order by b.supplier, b.sku, b.min_qty),'[]')
      from inventory.price_breaks b where b.sku = any(d.active_skus)),
    'sales_history', (select jsonb_agg(to_jsonb(h) order by h.sku, h.sale_date)
      from inventory.sales_history h where h.sku = any(d.active_skus)),
    'supplier_message', (select to_jsonb(m) from inventory.supplier_messages m where m.scenario = d.scenario),
    'budget_reserved', (select coalesce(sum(o.total), 0) from inventory.purchase_orders o where o.run_id = d.run_id and o.cancelled_on is null),
    'reserved_quantities', (select coalesce(jsonb_object_agg(t.sku,t.quantity),'{}') from
      (select l.sku, sum(l.quantity) quantity from inventory.po_lines l
       join inventory.purchase_orders o on o.id=l.order_id where o.run_id=d.run_id and o.cancelled_on is null group by l.sku) t)
  ) from inventory.demo_state d where p_run_id is null or d.run_id = p_run_id;
$$;

create or replace function public.inventory_planning_snapshot(p_run_id uuid)
returns jsonb
language sql stable security invoker set search_path = '' as $$
  select base.data || jsonb_build_object(
    'offers', (select coalesce(jsonb_agg(o.offer || jsonb_build_object('effective_lead_days',
      greatest((o.offer->>'effective_lead_days')::integer, inventory.latest_supplier_delay(d.run_id, o.offer->>'supplier')))
      order by o.position), '[]'::jsonb)
      from jsonb_array_elements(base.data->'offers') with ordinality as o(offer, position)),
    'generated_supplier_messages', (
      select coalesce(jsonb_agg(to_jsonb(m) - 'run_id' order by m.message_date), '[]'::jsonb)
      from inventory.generated_supplier_messages m where m.run_id = d.run_id
    ),
    'receipts', (
      select coalesce(jsonb_agg(jsonb_build_object(
        'sku', l.sku, 'due_on', o.due_on, 'quantity', l.quantity
      ) order by o.due_on, l.sku, o.id), '[]'::jsonb)
      from inventory.purchase_orders o
      join inventory.po_lines l on l.order_id = o.id
      where o.run_id = d.run_id and o.sent_on is not null and o.received_on is null and o.cancelled_on is null
    )
  )
  from inventory.demo_state d cross join lateral (select public.inventory_snapshot(d.run_id) as data) base
  where p_run_id is null or d.run_id = p_run_id;
$$;

create or replace function public.inventory_create_draft(p_run_id uuid, p_supplier text, p_key text, p_lines jsonb)
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
  state inventory.demo_state;
  supplier_row inventory.suppliers;
  existing inventory.purchase_orders;
  offer inventory.supplier_products;
  line jsonb;
  sku_code text;
  units integer;
  cap integer;
  price numeric;
  merchandise_total numeric := 0;
  shipping_cost numeric;
  payload jsonb;
  priced_lines jsonb := '[]';
  lead integer;
begin
  -- Write the state row as well as locking it so stricter transaction isolation levels
  -- cannot reserve budget using a stale snapshot.
  update inventory.demo_state set budget = budget where singleton returning * into state;
  if state.run_id is distinct from p_run_id then raise exception using message = 'invalid_run', errcode = '22023'; end if;
  if p_key is null or length(btrim(p_key)) not between 1 and 200
     or jsonb_typeof(p_lines) is distinct from 'array' then
    raise exception using message = 'invalid_order', errcode = '22023';
  end if;
  if jsonb_array_length(p_lines) not between 1 and 12 then
    raise exception using message = 'invalid_lines', errcode = '22023';
  end if;
  for line in select value from jsonb_array_elements(p_lines) loop
    if jsonb_typeof(line) <> 'object' or jsonb_typeof(line->'sku') is distinct from 'string'
       or jsonb_typeof(line->'quantity') is distinct from 'number' then
      raise exception using message = 'invalid_line', errcode = '22023';
    end if;
    if line - array['sku','quantity'] <> '{}'::jsonb
       or (line->>'quantity') !~ '^[1-9][0-9]{0,9}$' then
      raise exception using message = 'invalid_quantity_or_fields', errcode = '22023';
    end if;
  end loop;
  if (select count(distinct value->>'sku') from jsonb_array_elements(p_lines)) <> jsonb_array_length(p_lines) then
    raise exception using message = 'duplicate_sku', errcode = '22023';
  end if;
  select jsonb_agg(value order by value->>'sku') into payload from jsonb_array_elements(p_lines);
  select * into existing from inventory.purchase_orders where run_id = p_run_id and idempotency_key = p_key;
  if found then
    if existing.supplier is distinct from p_supplier or existing.payload <> payload then
      raise exception using message = 'idempotency_payload_changed', errcode = '22023';
    end if;
    return to_jsonb(existing);
  end if;
  select * into supplier_row from inventory.suppliers where code = p_supplier;
  if not found then raise exception using message = 'unknown_supplier', errcode = '22023'; end if;
  lead := supplier_row.lead_days;
  for line in select value from jsonb_array_elements(payload) loop
    sku_code := line->>'sku';
    if not sku_code = any(state.active_skus) then
      raise exception using message = 'inactive_sku', errcode = '22023';
    end if;
    select cumulative_cap into strict cap from inventory.products where sku = sku_code;
    if (line->>'quantity')::numeric > cap then
      raise exception using message = 'cumulative_cap_exceeded', errcode = '22023';
    end if;
    units := (line->>'quantity')::integer;
    select * into offer from inventory.supplier_products where supplier = p_supplier and sku = sku_code;
    if not found or units < offer.moq or mod(units, offer.pack) <> 0 then
      raise exception using message = 'unavailable_offer_or_invalid_pack_moq', errcode = '22023';
    end if;
    if units + (select coalesce(sum(l.quantity),0) from inventory.po_lines l
                join inventory.purchase_orders o on o.id = l.order_id
                where o.run_id = p_run_id and o.cancelled_on is null and l.sku = sku_code) > cap then
      raise exception using message = 'cumulative_cap_exceeded', errcode = '22023';
    end if;
    select coalesce((select unit_price from inventory.price_breaks
      where supplier = p_supplier and sku = sku_code and min_qty <= units
      order by min_qty desc limit 1), offer.unit_price) into price;
    merchandise_total := merchandise_total + units * price;
    priced_lines := priced_lines || jsonb_build_object('sku', sku_code, 'quantity', units, 'unit_price', price);
    if state.scenario = 'disruption' and p_supplier = 'north' and sku_code = 'paper' then lead := 21; end if;
  end loop;
  if merchandise_total < supplier_row.minimum_merchandise then
    raise exception using message = 'supplier_minimum_not_met', errcode = '22023';
  end if;
  shipping_cost := case when merchandise_total < supplier_row.free_shipping_at then supplier_row.shipping_fee else 0 end;
  if merchandise_total + supplier_row.order_fee + shipping_cost +
      (select coalesce(sum(total),0) from inventory.purchase_orders where run_id = p_run_id and cancelled_on is null) > state.budget then
    raise exception using message = 'budget_exceeded', errcode = '22023';
  end if;
  insert into inventory.purchase_orders(run_id,supplier,idempotency_key,payload,lead_days,merchandise,order_fee,shipping,created_on)
  values (p_run_id,p_supplier,p_key,payload,lead,merchandise_total,supplier_row.order_fee,shipping_cost,state.simulated_date)
  returning * into existing;
  insert into inventory.po_lines
  select existing.id, sku, quantity, unit_price
  from jsonb_to_recordset(priced_lines) as l(sku text, quantity integer, unit_price numeric);
  return to_jsonb(existing);
end;
$$;

create or replace function public.inventory_send_order(p_run_id uuid, p_order_id uuid)
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare state inventory.demo_state; order_row inventory.purchase_orders;
begin
  select * into state from inventory.demo_state where singleton for update;
  if state.run_id is distinct from p_run_id then raise exception using message = 'invalid_run', errcode = '22023'; end if;
  select * into order_row from inventory.purchase_orders where id = p_order_id and run_id = p_run_id;
  if not found then raise exception using message = 'unknown_order', errcode = '22023'; end if;
  if order_row.cancelled_on is not null then
    raise exception using message = 'order_cancelled', errcode = '22023';
  end if;
  if order_row.sent_on is null then
    update inventory.purchase_orders set sent_on = state.simulated_date, due_on = state.simulated_date + lead_days
    where id = p_order_id returning * into order_row;
  end if;
  return to_jsonb(order_row);
end;
$$;

create or replace function public.inventory_receive_due(p_run_id uuid)
returns integer language plpgsql security invoker set search_path = '' as $$
declare state inventory.demo_state; received_count integer;
begin
  select * into state from inventory.demo_state where singleton for update;
  if state.run_id is distinct from p_run_id then raise exception using message = 'invalid_run', errcode = '22023'; end if;
  with received as (
    update inventory.purchase_orders set received_on = state.simulated_date
    where run_id = p_run_id and sent_on is not null and received_on is null and cancelled_on is null and due_on <= state.simulated_date
    returning id
  ), quantities as (
    select sku, sum(quantity) total from inventory.po_lines join received on order_id = received.id group by sku
  ), stock_update as (
    update inventory.stock s set on_hand = s.on_hand + q.total from quantities q where s.sku = q.sku
  )
  select count(*) into received_count from received;
  return received_count;
end;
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
  delete from inventory.po_lines l using inventory.purchase_orders o where l.order_id = o.id and o.run_id = old_run and o.cancelled_on is null;
  delete from inventory.purchase_orders where run_id = old_run and cancelled_on is null;
  update inventory.stock s set on_hand = p.opening_stock from inventory.products p where p.sku = s.sku;
  insert into inventory.simulation_runs (run_id) values (new_run);
  update inventory.demo_state set run_id = new_run, scenario = p_scenario, active_skus = skus,
    simulated_date = date '2026-03-01', deadline = date '2026-03-15', budget = 20000, currency = 'USD' where singleton;
  return new_run;
end;
$$;

create function public.inventory_cancel_order(p_run_id uuid, p_order_id uuid, p_reason text)
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
  state inventory.demo_state;
  order_row inventory.purchase_orders;
begin
  -- Serialize reservation changes with draft creation and all order lifecycle actions.
  update inventory.demo_state set budget = budget where singleton returning * into state;
  if state.run_id is distinct from p_run_id then raise exception using message = 'invalid_run', errcode = '22023'; end if;
  select * into order_row from inventory.purchase_orders where id = p_order_id and run_id = p_run_id;
  if not found then raise exception using message = 'unknown_order', errcode = '22023'; end if;
  if order_row.received_on is not null then
    raise exception using message = 'order_already_received', errcode = '22023';
  end if;
  if order_row.cancelled_on is not null then return to_jsonb(order_row); end if;
  if p_reason is null or length(btrim(p_reason)) not between 1 and 1000 then
    raise exception using message = 'invalid_cancellation_reason', errcode = '22023';
  end if;
  update inventory.purchase_orders
  set cancelled_on = state.simulated_date, cancellation_reason = btrim(p_reason)
  where id = p_order_id returning * into order_row;
  return to_jsonb(order_row);
end;
$$;

revoke all on function public.inventory_cancel_order(uuid,uuid,text) from public, anon, authenticated;
grant execute on function public.inventory_cancel_order(uuid,uuid,text) to service_role;
