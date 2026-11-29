-- Pending review. Apply only after explicit approval.
create function public.inventory_planning_snapshot(p_run_id uuid)
returns jsonb
language sql stable security invoker set search_path = '' as $$
  select public.inventory_snapshot(d.run_id) || jsonb_build_object(
    'receipts', (
      select coalesce(jsonb_agg(jsonb_build_object(
        'sku', l.sku, 'due_on', o.due_on, 'quantity', l.quantity
      ) order by o.due_on, l.sku, o.id), '[]'::jsonb)
      from inventory.purchase_orders o
      join inventory.po_lines l on l.order_id = o.id
      where o.run_id = d.run_id and o.sent_on is not null and o.received_on is null
    )
  )
  from inventory.demo_state d
  where p_run_id is null or d.run_id = p_run_id;
$$;

revoke all on function public.inventory_planning_snapshot(uuid)
  from public, anon, authenticated, service_role;
grant execute on function public.inventory_planning_snapshot(uuid) to service_role;
