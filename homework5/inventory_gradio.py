"""Manager-facing Gradio UI for the existing inventory simulation."""

from datetime import date, timedelta
from decimal import Decimal
from html import escape
import hmac
import json
import os
import errno
from secrets import token_bytes
import socket
from threading import Lock
from urllib.parse import quote, unquote, urlsplit

import gradio as gr
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from inventory_agent import SCENARIOS, current_demo, new_thread_id, run_turn, thread_config
from inventory_service import InventoryService


SUGGESTIONS = (
    'Show products at risk of stockout.',
    'Analyze current inventory demand.',
    'Recommend a replenishment plan.',
    'Review supplier messages.',
    'Show current purchase orders.',
)
STATUS = {'Healthy': '🟢 Healthy', 'At risk': '🟠 At risk', 'Out of stock': '🔴 Out of stock'}
INVENTORY_COLUMNS = ['Product', 'SKU', 'On hand', 'On order', 'Position', 'Daily demand',
                     'Projected stockout', 'Unmet units this run', 'Status']
CSS = """
#inventory-workspace { max-width: 1540px; margin: auto; }
#inventory-chat { min-width: min(100%, 330px); }
#simulation-status .run-status { display: flex; flex-wrap: wrap; gap: 8px 24px; margin: 0; }
#simulation-status strong { margin-inline-start: 6px; }
#simulation-feedback .action-status:empty, #chat-feedback .action-status:empty { display: none; }
#simulation-feedback .action-status { border-inline-start: 3px solid var(--color-accent); padding: 6px 12px; }
#reset-simulation, #reset-simulation button {
    background: #b91c1c;
    border-color: #b91c1c;
    color: #fff;
}
#reset-simulation:is(button):hover:not(:disabled), #reset-simulation button:hover:not(:disabled) {
    background: #991b1b;
    border-color: #991b1b;
    color: #fff;
}
#reset-simulation:is(button):disabled, #reset-simulation button:disabled {
    opacity: 0.55;
}
#advance-simulation, #advance-simulation button {
    background: #0f766e;
    border-color: #0f766e;
    color: #fff;
}
#advance-simulation:is(button):hover:not(:disabled), #advance-simulation button:hover:not(:disabled) {
    background: #115e59;
    border-color: #115e59;
    color: #fff;
}
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap: 12px; }
.kpi { border: 1px solid var(--border-color-primary); border-radius: 10px; padding: 14px; }
.kpi strong { display: block; margin-top: 5px; font-size: 1.25rem; }
.budget-progress { display: block; width: 100%; accent-color: #0f766e; margin: 12px 0; }
.record { border: 1px solid var(--border-color-primary); border-radius: 10px; padding: 14px; margin-bottom: 10px; }
.record summary { cursor: pointer; overflow-wrap: anywhere; }
.record dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(115px, 1fr)); gap: 8px; }
.record dd { margin: 0; overflow-wrap: anywhere; }
.record pre { white-space: pre-wrap; overflow-wrap: anywhere; }
.record .evidence-text { white-space: pre-wrap; overflow-wrap: anywhere; margin: 6px 0; }
.record .failed { font-weight: 700; color: var(--error-text-color); }
#inventory-chat table { display: block; max-width: 100%; overflow-x: auto; }
"""


def read_dashboard(connection):
    """Read a consistent view through existing database objects."""
    with connection.transaction():
        connection.execute('set transaction isolation level repeatable read, read only')
        snapshot = connection.execute(
            'select public.inventory_planning_snapshot(null) as snapshot'
        ).fetchone()['snapshot']
        run_id = snapshot['state']['run_id']
        snapshot['total_unmet_demand'] = connection.execute("""
            select coalesce(sum(unmet_demand), 0) as total from inventory.sales_history
            where simulation_run_id = %s
        """, (run_id,)).fetchone()['total']
        orders = connection.execute("""
            select id, supplier, payload, total, created_on, sent_on, due_on, received_on,
                   cancelled_on, cancellation_reason
            from inventory.purchase_orders where run_id = %s order by created_on, id
        """, (run_id,)).fetchall()
        decisions = connection.execute("""
            select decided_on, details from inventory.agent_decisions
            where run_id = %s order by decided_on, id
        """, (run_id,)).fetchall()
    return snapshot, orders, decisions


def inventory_rows(snapshot):
    today = date.fromisoformat(snapshot['state']['simulated_date'])
    deadline = date.fromisoformat(snapshot['state']['deadline'])
    unmet = {}
    for sale in snapshot['sales_history']:
        sku = sale['sku']
        unmet[sku] = unmet.get(sku, 0) + sale.get('unmet_demand', 0)
    rows = []
    for product in snapshot['products']:
        sku = product['sku']
        demand = InventoryService._demand(snapshot, sku)
        receipts = InventoryService._receipts(snapshot, sku, today)
        stockout = InventoryService._stockout(today, product['on_hand'], demand['units'], receipts)
        status = 'Healthy'
        if product['on_hand'] == 0:
            status = 'Out of stock'
        elif stockout and stockout <= deadline:
            status = 'At risk'
        rows.append([product['name'], sku, product['on_hand'], product['on_order'],
                     product['on_hand'] + product['on_order'], round(float(demand['daily_demand']), 2),
                     stockout.isoformat() if stockout else '', unmet.get(sku, 0), STATUS[status]])
    return rows


def filter_inventory(rows, search, status):
    query = (search or '').strip().casefold()
    return [row for row in rows if (not query or any(query in cell.casefold() for cell in row[:2]))
            and (status == 'All products' or row[-1] == STATUS.get(status))]


def order_rows(snapshot, orders):
    suppliers = {supplier['code']: supplier['name'] for supplier in snapshot['suppliers']}
    return [[str(order['id']), suppliers.get(order['supplier'], order['supplier']),
             ', '.join(f"{line['sku']} × {line['quantity']}" for line in order['payload']),
             f"${order['total']:,.2f}", str(order['created_on']), str(order['sent_on'] or ''),
             str(order['due_on'] or ''),
             'Cancelled' if order.get('cancelled_on') else
             'Received' if order['received_on'] else 'Sent' if order['sent_on'] else 'Draft']
            for order in orders]


def evidence_html(value, redact):
    if isinstance(value, dict) and value:
        return '<dl>' + ''.join(
            f'<div><dt><strong>{escape(redact(key.replace("_", " ").capitalize()))}</strong></dt>'
            f'<dd>{evidence_html(item, redact)}</dd></div>' for key, item in value.items()
        ) + '</dl>'
    if isinstance(value, list) and value:
        return '<ul>' + ''.join(f'<li>{evidence_html(item, redact)}</li>' for item in value) + '</ul>'
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return f'<div class="evidence-text">{escape(redact(text))}</div>'


def recorded_evidence(raw):
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return raw


def render_records(orders, activity, decisions):
    order_cards, tool_cards, decision_cards = [], [], []
    for order_id, supplier, products, total, created, sent, expected, status in orders:
        dates = dict(Created=created, Sent=sent or 'Pending', Expected=expected or 'Pending')
        order_cards.append(
            f'<article class="record"><strong>{escape(supplier)} · {escape(status)} · {escape(total)}</strong>'
            f'<p>{escape(products)}</p>{evidence_html(dates, str)}'
            f'<details><summary>Order {escape(order_id[:8])}… · show full ID</summary>'
            f'<code>{escape(order_id)}</code></details></article>'
        )
    for name, description, outcome, result, arguments in activity:
        style = ' class="failed"' if outcome == 'Failed' else ''
        tool_cards.append(
            f'<details class="record"><summary>{escape(name)} · <span{style}>{escape(outcome)}</span></summary>'
            f'<p>{escape(description)}</p>'
            f'<h4>Input</h4>{evidence_html(recorded_evidence(arguments), str)}'
            f'<h4>Result</h4>{evidence_html(recorded_evidence(result), str)}'
            f'<details><summary>Original input and result</summary><pre>{escape(arguments)}</pre>'
            f'<pre>{escape(result)}</pre></details></details>'
        )
    for when, record in decisions:
        decision_cards.append(
            f'<article class="record"><strong>Decision · {escape(when)}</strong>'
            f'{evidence_html(recorded_evidence(record), str)}'
            f'<details><summary>Original decision record</summary><pre>{escape(record)}</pre></details></article>'
        )
    return (''.join(order_cards) or '<p>No purchase orders for this run.</p>',
            ''.join(tool_cards) or '<p>No tool activity in this conversation yet.</p>',
            ''.join(decision_cards) or '<p>No decisions recorded for this run.</p>')


def overview(snapshot, inventory, orders, findings, redact):
    state = snapshot['state']
    budget = Decimal(str(state['budget']))
    used = Decimal(str(snapshot['budget_reserved']))
    percent = float(used / budget * 100) if budget else 0
    kpis = [
        ('Remaining budget', f"${budget - used:,.2f}"),
        ('Total budget', f"${budget:,.2f}"),
        ('Budget used', f"${used:,.2f}"),
        ('Open orders', sum(row[-1] in {'Draft', 'Sent'} for row in orders)),
        ('Out of stock', sum(row[-1] == STATUS['Out of stock'] for row in inventory)),
        ('At risk of stockout', sum(row[-1] == STATUS['At risk'] for row in inventory)),
        ('Unmet demand this run', snapshot.get('total_unmet_demand', 0)),
    ]
    cards = ''.join(f'<div class="kpi">{escape(label)}<strong>{escape(str(value))}</strong></div>'
                    for label, value in kpis)
    facts, forecasts = [], []
    for row in inventory:
        if row[-1] == STATUS['Out of stock']:
            facts.append(f'{row[0]} is out of stock.')
        if row[-1] == STATUS['At risk']:
            forecasts.append(f'{row[0]} is projected to run short on {row[6]}.')
    today = date.fromisoformat(state['simulated_date'])
    for sale in snapshot['sales_history']:
        if sale['annotation'] and today - timedelta(days=90) <= date.fromisoformat(sale['sale_date']) < today:
            facts.append(f"Annotated sale for {sale['sku']} on {sale['sale_date']}.")
    if budget - used <= 0:
        facts.append('No budget remains for new drafts.')
    if snapshot.get('supplier_message'):
        facts.append('A supplier message is available. Ask the agent to review its evidence and flag suspicious requests.')
    sections = []
    for heading, items, empty in (
        ('Database facts', facts, 'No inventory alerts.'),
        ('Stockout forecasts', forecasts, 'No additional stockouts projected by the scenario deadline.'),
    ):
        entries = ''.join(f'<li>{escape(redact(item))}</li>' for item in (items or [empty]))
        sections.append(f'<h3>{heading}</h3><ul>{entries}</ul>')
    suppliers = {supplier['code']: supplier['name'] for supplier in snapshot['suppliers']}
    messages = ''.join(
        f'<article class="record"><strong>{escape(suppliers.get(row["supplier"], row["supplier"]))} · '
        f'{escape(row["message_date"])}</strong><p class="evidence-text">{escape(redact(row["message"]))}</p></article>'
        for row in reversed(snapshot.get('generated_supplier_messages', []))
    )
    return (f'<div class="kpis">{cards}</div>'
            f'<progress class="budget-progress" aria-label="Budget used" value="{percent:.2f}" max="100"></progress>'
            f'<p>{percent:.1f}% of budget used</p><h2>Alerts</h2>{"".join(sections)}'
            '<h3>Recorded agent findings</h3>'
            + (''.join(f'<article class="record">{evidence_html(finding, redact)}</article>' for finding in findings)
               or '<p>No findings have been recorded for this run.</p>')
            + '<p>See Activity Log for the complete decision records and tool results.</p>'
            + '<h3>New supplier messages</h3><p>Unverified supplier information.</p>'
            + (messages or '<p>No generated supplier messages for this run.</p>'))


def message_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return '\n'.join(part if isinstance(part, str) else part['text']
                         for part in content
                         if isinstance(part, str) or (isinstance(part, dict) and part.get('type') == 'text'
                                                      and isinstance(part.get('text'), str)))
    return ''


def activity_rows(messages, descriptions, redact):
    calls = {}
    activity = []
    for message in messages:
        if isinstance(message, AIMessage):
            for call in message.tool_calls:
                name = call['name']
                calls[call['id']] = [name, descriptions.get(name, 'Agent requested this tool.'), 'Requested', '',
                                     json.dumps(call['args'], indent=2, default=str)]
                activity.append(calls[call['id']])
        elif isinstance(message, ToolMessage):
            row = calls.get(message.tool_call_id)
            if row is None:
                row = [message.name or 'Tool', 'Agent tool result', '', '', '']
                activity.append(row)
            row[2:4] = ['Failed' if message.status == 'error' else 'Succeeded', message_text(message.content)]
    return [[redact(cell) for cell in row] for row in activity]


class ManagerSession:
    def __init__(self, connection, inventory, graph, admin_url, secret_values=()):
        self.connection = connection
        self.inventory = inventory
        self.graph = graph
        self.admin_url = admin_url
        self.lock = Lock()
        self.signing_key = token_bytes(32)
        secrets = set(filter(None, (*secret_values, admin_url)))
        if admin_url:
            password = urlsplit(admin_url).password
            if password:
                secrets.update((password, unquote(password)))
        self.redactions = sorted(secrets | {quote(value, safe='') for value in secrets}, key=len, reverse=True)
        self.descriptions = {
            tool.name: tool.description.removeprefix('Read-only. ').split('. ')[0].rstrip('.') + '.'
            for tool in inventory.model_tools()
        }

    def redact(self, text):
        for secret in self.redactions:
            text = text.replace(secret, '[redacted]')
        return text

    def sign(self, thread):
        mac = hmac.digest(self.signing_key, thread.encode(), 'sha256').hex()
        return f'{thread}.{mac}'

    def conversation(self, saved, demo):
        if isinstance(saved, str) and len(saved) < 180 and saved.count('.') == 1 and saved.isascii():
            thread, _ = saved.split('.')
            if hmac.compare_digest(saved, self.sign(thread)):
                thread_config(thread)
                if thread.split(':')[:2] == [demo['scenario'], str(demo['run_id'])]:
                    return thread
        return new_thread_id(demo)

    def snapshot(self, saved):
        snapshot, orders, decisions = read_dashboard(self.connection)
        thread = self.conversation(saved, snapshot['state'])
        messages = self.graph.get_state(thread_config(thread)).values.get('messages', [])
        chat = [{'role': 'user' if isinstance(msg, HumanMessage) else 'assistant',
                 'content': self.redact(message_text(msg.content))}
                for msg in messages if isinstance(msg, HumanMessage) or
                (isinstance(msg, AIMessage) and not msg.tool_calls and message_text(msg.content))]
        inventory = inventory_rows(snapshot)
        cancellations = [
            [str(order['cancelled_on']), self.redact(json.dumps({
                'event': 'Purchase order cancelled', 'order_id': str(order['id']),
                'supplier': order['supplier'], 'reason': order['cancellation_reason'],
            }))]
            for order in orders if order.get('cancelled_on')
        ]
        orders = order_rows(snapshot, orders)
        findings = []
        for row in decisions:
            details = row['details']
            if isinstance(details, dict):
                finding = {field: details[field] for field in ('rationale', 'lead_time_overrides', 'excluded_sales_ids')
                           if details.get(field)}
                if finding:
                    findings.append(finding)
        decisions = [[str(row['decided_on']), self.redact(json.dumps(row['details'], indent=2, default=str))]
                     for row in decisions]
        return (self.sign(thread), chat, overview(snapshot, inventory, orders, findings[-4:], self.redact),
                inventory, orders, activity_rows(messages, self.descriptions, self.redact),
                sorted(decisions + cancellations, key=lambda row: row[0]),
                snapshot['state'])

    def send(self, saved, prompt, allow_replenishment, progress):
        demo = current_demo(self.connection)
        thread = self.conversation(saved, demo)
        if saved != self.sign(thread):
            return self.sign(thread), 'The active run changed. Review the refreshed dashboard before sending.'
        if not prompt.strip():
            return saved, 'Enter a request.'
        progress(0, desc='Agent is processing your request')

        def on_message(message):
            if isinstance(message, AIMessage) and message.tool_calls:
                names = ', '.join(self.redact(call['name']) for call in message.tool_calls)
                progress(None, desc=f'Tools requested: {names}')
            elif isinstance(message, ToolMessage):
                outcome = 'failed' if message.status == 'error' else 'completed'
                progress(None, desc=f'{self.redact(message.name or "Tool")} {outcome}')

        try:
            run_turn(self.graph, self.connection, thread, self.redact(prompt.strip()),
                     allow_replenishment=allow_replenishment, on_message=on_message, show=False)
        except Exception:
            return saved, 'The turn ended without a confirmed final response. Review orders and activity before retrying.'
        return saved, 'Response ready.'

    def reset(self, saved, scenario, confirmed):
        if not confirmed or scenario not in SCENARIOS:
            return 'Choose a scenario and confirm the reset.'
        thread = self.conversation(saved, current_demo(self.connection))
        if saved != self.sign(thread):
            return 'The active run changed. Review the refreshed dashboard before resetting.'
        self.inventory.reset_scenario(scenario, admin_database_url=self.admin_url)
        return 'Scenario reset. A new conversation is ready.'

    def advance(self, saved, days):
        if type(days) not in (int, float) or days <= 0 or days % 1:
            return 'Enter a positive whole number of days.'
        thread = self.conversation(saved, current_demo(self.connection))
        if saved != self.sign(thread):
            return 'The active run changed. Review the dashboard before advancing the clock.'
        summary = self.inventory.advance_sales_clock(int(days), admin_database_url=self.admin_url)
        return (f"Clock advanced to {summary['simulated_date']}. Orders received: {summary['orders_received']}. "
                f"Units sold: {summary['units_sold']}. Unmet demand: {summary['unmet_demand']} units.")


def build_manager_ui(manager):
    def action_status(message):
        return f'<div class="action-status" role="status" aria-live="polite">{escape(message)}</div>'

    def inventory_view(stock, query, status):
        visible = filter_inventory(stock, query, status)
        empty = '' if visible else action_status('No products match. Clear the search or select All products.')
        return gr.update(value=visible, visible=bool(visible)), empty

    with gr.Blocks(title='Inventory Manager', analytics_enabled=False) as app:
        browser = gr.BrowserState()
        rows = gr.State([])
        with gr.Column(elem_id='inventory-workspace'):
            with gr.Row():
                gr.Markdown('# Inventory Manager')
                reload_dashboard = gr.Button('Reload dashboard', size='sm', scale=0)
            with gr.Group():
                gr.Markdown('## Simulation Controls')
                run_status = gr.HTML('Loading the active simulation…', elem_id='simulation-status')
                with gr.Row():
                    with gr.Column(min_width=260):
                        gr.Markdown('### Reset scenario\nStart a new run and clear the current demo state.')
                        scenario = gr.Dropdown(list(SCENARIOS), label='Scenario to load', value=None)
                        confirm = gr.Checkbox(label='Confirm reset of the inventory demo', value=False)
                        reset = gr.Button('Reset scenario', variant='stop', interactive=False, elem_id='reset-simulation')
                    with gr.Column(min_width=260):
                        gr.Markdown('### Advance clock\nReceive due orders and process sales through yesterday of the new date.')
                        days = gr.Number(value=1, label='Days to advance', minimum=1)
                        advance = gr.Button('Advance clock', variant='primary', interactive=False,
                                            elem_id='advance-simulation')
                loading = gr.HTML(action_status(''), elem_id='simulation-feedback')
            with gr.Row():
                with gr.Column(scale=3, min_width=310):
                    with gr.Tabs():
                        with gr.Tab('Overview'):
                            dashboard = gr.HTML()
                        with gr.Tab('Inventory'):
                            gr.Markdown('Demand estimates use actual sales, including annotated sales. '
                                        'Unmet demand is tracked separately. **Out of stock** means zero on hand. '
                                        '**At risk** means stock remains but a shortage is forecast by the simulated deadline. '
                                        '**Healthy** means neither condition applies. Forecast horizon is 366 days.')
                            with gr.Row():
                                search = gr.Textbox(label='Search by product or SKU')
                                status = gr.Dropdown(['All products', *STATUS], value='All products', label='Inventory status')
                            table = gr.Dataframe(headers=INVENTORY_COLUMNS, interactive=False,
                                                 datatype=['str', 'str', 'number', 'number', 'number', 'number', 'str', 'number', 'str'])
                            inventory_empty = gr.HTML()
                        with gr.Tab('Purchase Orders'):
                            orders = gr.HTML()
                        with gr.Tab('Activity Log'):
                            gr.Markdown('### Conversation tool activity\nEvents appear in execution order. '
                                        'Review later calls and the chat response for recovery after a failure.')
                            activity = gr.HTML()
                            gr.Markdown('### Recorded decisions and cancellations for the current run\nAgent findings may include '
                                        'supplier message warnings, excluded sales IDs and lead-time overrides.')
                            decisions = gr.HTML()
                with gr.Column(scale=2, min_width=310, elem_id='inventory-chat'):
                    chat = gr.Chatbot(label='Inventory assistant', height=430, sanitize_html=True,
                                      render_markdown=True, buttons=[],
                                      placeholder='Ask me about current inventory, incoming orders, or stockout risks.')
                    suggestions = gr.Dropdown(SUGGESTIONS, label='Suggested requests', value=None)
                    request = gr.Textbox(label='Your request', lines=2, max_length=4000)
                    ordering = gr.Checkbox(label='Allow simulated orders for this request', value=False,
                                           info='Enable only when your request authorizes placing or cancelling simulated orders.')
                    send = gr.Button('Send request', variant='primary', interactive=False)
                    chat_feedback = gr.HTML(action_status(''), elem_id='chat-feedback')

        outputs = [browser, chat, dashboard, rows, table, inventory_empty, orders, activity, decisions, run_status,
                   loading, chat_feedback, request, ordering, confirm, send, reset, advance]

        def perform(action, saved, query, status_value, prompt='', allow=False, choice=None,
                    confirmed=False, day_count=1, progress=gr.Progress()):
            def notices(message):
                status = action_status(message)
                empty = action_status('')
                return (empty, status) if action == 'send' else (status, empty)

            if not manager.lock.acquire(blocking=action == 'load'):
                return (*[gr.skip()] * 10, *notices('An operation is already running. Wait for it to finish.'),
                        *[gr.skip()] * 6)
            try:
                notice = ''
                try:
                    if action == 'send':
                        saved, notice = manager.send(saved, prompt, allow, progress)
                    elif action == 'reset':
                        notice = manager.reset(saved, choice, confirmed)
                    elif action == 'advance':
                        notice = manager.advance(saved, day_count)
                except Exception:
                    notice = 'The operation was not confirmed. Review the refreshed simulation before retrying.'
                feedback = gr.update(value='', interactive=True) if action == 'send' and notice == 'Response ready.' else gr.skip()
                permission = False if action in ('send', 'reset') else gr.skip()
                confirmation = False if action == 'reset' else gr.skip()
                try:
                    signed, history, summary, stock, pos, trace, log, state = manager.snapshot(saved)
                except Exception:
                    return (*[gr.skip()] * 10, *notices('Could not refresh the simulation. Reload the dashboard before continuing.'),
                            gr.skip(), False, False, gr.update(interactive=False),
                            gr.update(interactive=False), gr.update(interactive=False))
                current = ('<p class="run-status">'
                           f'<span>Current scenario<strong>{escape(state["scenario"].title())}</strong></span>'
                           f'<span>Simulated date<strong>{escape(state["simulated_date"])}</strong></span></p>')
                return (signed, history, summary, stock, *inventory_view(stock, query, status_value),
                        *render_records(pos, trace, log), current, *notices(notice), feedback, permission, confirmation,
                        gr.update(interactive=True), gr.update(interactive=True), gr.update(interactive=True))
            finally:
                manager.lock.release()

        common = [browser, search, status]

        def load(saved, query, status_value):
            return perform('load', saved, query, status_value)

        def submit(saved, query, status_value, prompt, allow, progress=gr.Progress()):
            return perform('send', saved, query, status_value, prompt=prompt or '', allow=allow, progress=progress)

        def reset_run(saved, query, status_value, choice, confirmed):
            return perform('reset', saved, query, status_value, choice=choice, confirmed=confirmed)

        def advance_run(saved, query, status_value, day_count):
            return perform('advance', saved, query, status_value, day_count=day_count)

        app.load(load, common, outputs, api_visibility='private', concurrency_limit=None)
        gr.on([send.click, request.submit], submit, [*common, request, ordering], outputs,
              api_visibility='private', trigger_mode='once', concurrency_limit=None, show_progress_on=[chat, chat_feedback])
        reset.click(reset_run, [*common, scenario, confirm], outputs, api_visibility='private', concurrency_limit=None)
        advance.click(advance_run, [*common, days], outputs, api_visibility='private', concurrency_limit=None)
        suggestions.input(lambda value: (value or '', False), suggestions, [request, ordering],
                          api_visibility='private', queue=False)
        gr.on([search.change, status.change], inventory_view, [rows, search, status], [table, inventory_empty],
              api_visibility='private', queue=False, trigger_mode='always_last')
        reload_dashboard.click(None, None, None, js='() => { window.location.reload(); }',
                               api_visibility='private', queue=False)
    return app.queue()


def launch_manager(manager, *, port=7860, root_path=None):
    """Bind privately. Colab embeds this port through its authenticated kernel proxy."""
    app = build_manager_ui(manager)
    os.environ['GRADIO_RUN_HISTORY'] = 'False'
    app.launch(server_name='127.0.0.1', server_port=port, root_path=root_path, share=False, inline=False,
               prevent_thread_lock=True, show_error=False, quiet=True, css=CSS,
               head="""<meta http-equiv="Content-Security-Policy" content="img-src 'self' data: blob:">""",
               theme=gr.themes.Soft(primary_hue='teal', neutral_hue='slate'),
               ssr_mode=False, mcp_server=False, enable_monitoring=False, footer_links=[])
    return app


def launch_colab_manager(manager, proxy_origin):
    """Try loopback ports in order and resolve Colab's proxy for the port actually used."""
    for port in range(7860, 7880):
        with socket.socket() as probe:
            try:
                probe.bind(('127.0.0.1', port))
            except OSError as error:
                if error.errno not in (errno.EADDRINUSE, 10048):
                    raise
                continue
        try:
            return launch_manager(manager, port=port, root_path=proxy_origin(port)), port
        except OSError as error:
            if 'Cannot find empty port in range' not in str(error) and error.errno not in (errno.EADDRINUSE, 10048):
                raise
    raise RuntimeError('No free dashboard port between 7860 and 7879. Close an unused dashboard or restart the runtime.')
