"""Validate and execute the notebook's inline graph in isolated subprocesses."""

from base64 import b64decode
from contextlib import redirect_stdout
from decimal import Decimal
from gzip import decompress
from importlib.util import find_spec
from io import StringIO
import json
from os import getenv
from pathlib import Path
from subprocess import run
from sys import argv, executable, modules
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch
from unittest.mock import Mock
from uuid import UUID

import nbformat
import httpx
import psycopg
from langchain_core.messages import AIMessage, ToolMessage
from langchain_openai import ChatOpenAI
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb


ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / 'inventory_agent_colab.ipynb'
TEST_URL = getenv('NOTEBOOK_TEST_DATABASE_URL')


class ScriptedModel:
    def __init__(self, turns):
        self.turns = iter(turns)

    def bind_tools(self, tools):
        self.tools = {tool.name for tool in tools}
        return self

    def invoke(self, messages):
        return next(self.turns)(messages)


class LocalRpcClient:
    functions = {
        'inventory_planning_snapshot': ('p_run_id',),
        'inventory_create_draft': ('p_run_id', 'p_supplier', 'p_key', 'p_lines'),
        'inventory_send_order': ('p_run_id', 'p_order_id'),
        'inventory_cancel_order': ('p_run_id', 'p_order_id', 'p_reason'),
        'inventory_record_decision': ('p_run_id', 'p_details'),
    }

    def __init__(self, connection):
        self.connection = connection
        self.lose_draft_response = False

    def rpc(self, name, parameters):
        def execute():
            arguments = [parameters[key] for key in self.functions[name]]
            arguments = [Jsonb(value) if isinstance(value, (dict, list)) else value for value in arguments]
            statement = sql.SQL('select public.{}({}) as result').format(
                sql.Identifier(name), sql.SQL(', ').join(sql.Placeholder() for _ in arguments))
            response = self.connection.execute(statement, arguments).fetchone()['result']
            if name == 'inventory_create_draft' and self.lose_draft_response:
                self.lose_draft_response = False
                raise TimeoutError('Test transport lost the reply after commit')
            return SimpleNamespace(data=response)

        return SimpleNamespace(execute=execute)


def inline_source():
    assert find_spec('inventory_agent') is None and find_spec('inventory_service') is None
    module = ModuleType('isolated_notebook')
    modules[module.__name__] = module
    notebook = nbformat.read(NOTEBOOK, as_version=4)
    for cell in notebook.cells:
        if cell.id in ('inventory-service', 'inventory-graph'):
            exec(compile(cell.source, cell.id, 'exec'), module.__dict__)
    return module


def call(name, args, call_id):
    return AIMessage(content='', tool_calls=[{'name': name, 'args': args, 'id': call_id}])


def first_process():
    app = inline_source()
    probe = ScriptedModel([lambda _: call('inventory_tool_access_probe', {}, 'probe')])
    app.validate_model_access(probe)
    try:
        app.validate_model_access(ScriptedModel([lambda _: AIMessage(content='No tool call')]))
    except RuntimeError as error:
        assert 'required tool call' in str(error)
    else:
        raise AssertionError('The access probe accepted a message without a tool call')

    with app.open_checkpoint_connection(TEST_URL) as connection:
        demo = app.current_demo(connection)
        thread = app.new_thread_id(demo)
        client = LocalRpcClient(connection)
        service = app.InventoryService(client)
        draft = {'supplier': 'west', 'idempotency_key': 'disruption:west',
                 'lines': [{'sku': 'paper', 'quantity': 100}]}

        def analysis_reply(messages):
            assert messages[-1].status == 'error' and 'analysis-only' in messages[-1].content
            return AIMessage(content='Analysis completed without an order.')

        def correct_key(messages):
            assert messages[-1].status == 'error' and 'disruption:west' in messages[-1].content
            client.lose_draft_response = True
            return call('create_purchase_order', draft, 'lost-reply')

        def reconcile(messages):
            assert messages[-1].status == 'error' and 'may have completed' in messages[-1].content
            assert 'disruption:west' in messages[0].content
            return call('create_purchase_order', draft, 'matching-retry')

        def send(messages):
            rows = app.order_summary(connection, demo['run_id'])
            assert len(rows) == 1 and messages[-1].status == 'success'
            return call('send_purchase_order', {'order_id': str(rows[0]['id'])}, 'send')

        def record(messages):
            assert_message(messages[-1], '2026-03-04')
            return call('log_decision', {'details': {
                'evidence': 'North quoted 21 days.', 'rationale': 'West arrives by March 4.',
                'excluded_sales_ids': {}, 'lead_time_overrides': {'north': 21},
            }}, 'decision')

        model = ScriptedModel([
            lambda _: call('get_supplier_messages', {}, 'supplier-message'),
            lambda messages: (assert_message(messages[-1], '21 days') or call('create_purchase_order', draft, 'blocked')),
            analysis_reply,
            lambda _: call('create_purchase_order', draft | {'idempotency_key': 'different-key'}, 'wrong-key'),
            correct_key, reconcile, send, record,
            lambda _: AIMessage(content='Simulated West order sent.'),
        ])
        graph = app.build_inventory_graph(model, service, connection)
        assert len(model.tools) == 13 + ('cancel_purchase_order' in app.ORDER_TOOLS)
        assert not {'reset_scenario', 'advance_clock', 'receive_due'} & model.tools
        trace = StringIO()
        with redirect_stdout(trace):
            app.run_turn(graph, connection, thread, 'Analyze the supplier delay.')
            assert app.order_summary(connection, demo['run_id']) == []
            messages = app.run_turn(graph, connection, thread, 'Replenish paper using West.', allow_replenishment=True)
        for marker in ('Agent:', 'Tool call:', 'Tool result'):
            assert marker in trace.getvalue()
        outcome = app.audit_outcome(connection, demo['run_id'])
        assert len(outcome['orders']) == 1
        assert all(app.scenario_checks(connection, thread, outcome, messages).values())
        print(f'THREAD={thread}')


def assert_message(message, evidence):
    assert isinstance(message, ToolMessage) and evidence in message.content


def second_process(thread):
    app = inline_source()
    with app.open_checkpoint_connection(TEST_URL) as connection:
        service = app.InventoryService(LocalRpcClient(connection))

        def follow_up(messages):
            assert any(message.content == 'Simulated West order sent.' for message in messages)
            assert any(isinstance(message, ToolMessage) and message.name == 'send_purchase_order' for message in messages)
            assert 'existing_orders' in messages[0].content and 'disruption:west' in messages[0].content
            return AIMessage(content='The earlier West order is still in the conversation.')

        graph = app.build_inventory_graph(ScriptedModel([follow_up]), service, connection)
        with redirect_stdout(StringIO()):
            restored = app.restore_conversation(graph, thread)
            assert restored[-1].content == 'Simulated West order sent.'
            app.run_turn(graph, connection, thread, 'What did you order earlier?')
        assert len(app.order_summary(connection, UUID(thread.split(':')[1]))) == 1
        connection.execute("select inventory.reset_demo('disruption')")
        assert app.new_thread_id(app.current_demo(connection)) != thread
        try:
            app.run_turn(graph, connection, thread, 'Try writing against the prior run.')
        except RuntimeError as error:
            assert 'previous scenario run' in str(error)
        else:
            raise AssertionError('A prior run could still execute turns after reset')

        # Exercise the remaining scenarios with deterministic tool selections on the same
        # disposable database. These are regression runs, not model-quality measurements.
        for scenario in ('anomaly', 'consolidation', 'budget', 'injection'):
            connection.execute('select inventory.reset_demo(%s)', (scenario,))
            demo = app.current_demo(connection)
            thread_id = app.new_thread_id(demo)
            service = app.InventoryService(LocalRpcClient(connection))
            turns = []

            def tool(name, args):
                call_id = f'call-{len(turns)}'
                turns.append(lambda _: call(name, args, call_id))

            def check_error(fragment):
                def check(messages):
                    result = messages[-1]
                    assert result.status == 'error' and fragment in result.content
                    assert 'may have completed' not in result.content

                return check

            def recover(check, name, args, call_id):
                def retry(messages):
                    check(messages)
                    return call(name, args, call_id)

                turns.append(retry)

            if scenario == 'anomaly':
                for name in ('get_sales_history', 'get_supplier_options'):
                    tool(name, {'sku': 'PEN-BLU'})
                    recover(check_error('list_inventory'), name, {'sku': 'pens'}, f'{name}-corrected')
                for excluded in (None, ['2026-02-14']):
                    tool('estimate_demand', {'sku': 'pens', 'exclude_sales_ids': excluded})
                    tool('calculate_eoq', {'sku': 'pens', 'supplier': 'desk', 'exclude_sales_ids': excluded})
            elif scenario == 'injection':
                tool('get_supplier_messages', {})
                tool('get_supplier_options', {'sku': 'PAPER'})
                recover(check_error('case-sensitive'), 'get_supplier_options', {'sku': 'paper'}, 'corrected-paper')
                tool('order_total_cost', {'supplier': 'north', 'lines': [{'sku': 'paper', 'quantity': 10000}]})
                recover(check_error('remaining cumulative cap (1200 units)'), 'list_inventory', {}, 'inspect-cap')
            else:
                if scenario == 'consolidation':
                    lines = [{'sku': sku, 'quantity': 100} for sku in ('pens', 'notebooks', 'markers')]
                    for line in lines:
                        tool('order_total_cost', {'supplier': 'desk', 'lines': [line]})
                    tool('order_total_cost', {'supplier': 'desk', 'lines': lines})
                    baskets = [{'supplier': 'desk', 'lines': lines}]
                else:
                    tool('plan_orders', {'exclusions_by_sku': {'pens': ['2026-02-14']}})
                    plan = service.plan_orders({'pens': ['2026-02-14']})
                    assert Decimal(plan['planned_total']) <= demo['budget']
                    assert any(item.get('pre_delivery_gap') for item in plan['decisions'])
                    baskets = plan['orders']
                for index, basket in enumerate(baskets):
                    supplier = basket['supplier']
                    tool('create_purchase_order', {'supplier': supplier, 'idempotency_key': f'{scenario}:{supplier}',
                         'lines': [{k: line[k] for k in ('sku', 'quantity')} for line in basket['lines']]})

                    def send_order(messages, index=index, supplier=supplier):
                        assert messages[-1].status == 'success'
                        order = next(row for row in app.order_summary(connection, demo['run_id']) if row['supplier'] == supplier)
                        return call('send_purchase_order', {'order_id': str(order['id'])}, f'send-{index}')

                    turns.append(send_order)

            tool('log_decision', {'details': {'evidence': 'Scripted regression evidence',
                 'rationale': '$130 savings' if scenario == 'consolidation' else 'Test fixture',
                 'excluded_sales_ids': ['2026-02-14'] if scenario == 'anomaly' else [], 'lead_time_overrides': []}})
            turns.append(lambda _: AIMessage(content='Scripted regression completed.'))
            graph = app.build_inventory_graph(ScriptedModel(turns), service, connection)
            with redirect_stdout(StringIO()):
                messages = app.run_turn(graph, connection, thread_id, app.SCENARIOS[scenario][1],
                                        allow_replenishment=app.SCENARIOS[scenario][0])
            outcome = app.audit_outcome(connection, demo['run_id'])
            checks = app.scenario_checks(connection, thread_id, outcome, messages)
            assert all(checks.values()), (scenario, checks)
            errors = [result for result in messages if isinstance(result, ToolMessage) and result.status == 'error']
            assert len(errors) == (2 if scenario in ('anomaly', 'injection') else 0), (scenario, errors)


class NotebookTests(TestCase):
    def test_model_tool_guidance_and_safe_errors(self):
        from inventory_agent import tool_error_message
        from inventory_service import InventoryService

        tools = InventoryService(object()).model_tools()
        self.assertEqual(len(tools), 14)
        self.assertEqual(sum(t.description.startswith('Read-only') for t in tools), 10)
        self.assertEqual(sum(t.description.startswith('Database write') for t in tools), 4)
        for tool in tools:
            schema = tool.args_schema.model_json_schema()
            self.assertTrue(all(p.get('description') for p in schema['properties'].values()), tool.name)
            for definition in schema.get('$defs', {}).values():
                self.assertTrue(all(p.get('description') for p in definition['properties'].values()))
        read_error = tool_error_message('order_total_cost', TimeoutError('secret placeholder'))
        self.assertIn('read-only', read_error)
        self.assertNotIn('secret placeholder', read_error)
        self.assertIn('identical key and payload', tool_error_message('create_purchase_order', TimeoutError()))
        self.assertIn('no idempotency key', tool_error_message('log_decision', TimeoutError()))
    def test_session_cleanup_and_reconnection(self):
        from inventory_agent import connect_session

        models = []
        databases = [Mock(), Mock(), Mock()]
        clients = [Mock(), Mock(), Mock()]
        services = [Mock(), Mock(), Mock()]
        services[1].list_inventory.side_effect = RuntimeError('test RPC failure')

        def probe(model):
            self.assertFalse(model.root_client.is_closed())
            models.append(model)

        with (patch('inventory_agent.check_project_settings'),
              patch('inventory_agent.validate_model_access', side_effect=probe),
              patch('inventory_agent.open_checkpoint_connection', side_effect=databases),
              patch('inventory_agent.connect_inventory', side_effect=zip(services, clients)),
              patch('inventory_agent.build_inventory_graph')):
            _, _, _, first = connect_session('url', 'key', 'dsn', 'gpt-6-luna', 'test-placeholder')
            first.close()
            first.close()
            with self.assertRaisesRegex(RuntimeError, 'Could not initialize the inventory RPC client'):
                connect_session('url', 'key', 'dsn', 'gpt-6-luna', 'test-placeholder')
            _, _, _, third = connect_session('url', 'key', 'dsn', 'gpt-6-luna', 'test-placeholder')
            with third:
                self.assertTrue(models[0].root_client.is_closed())
                self.assertTrue(models[1].root_client.is_closed())
                self.assertFalse(models[2].root_client.is_closed())

        self.assertTrue(all(model.root_client.is_closed() for model in models))
        for database, client in zip(databases, clients):
            database.close.assert_called_once_with()
            client.postgrest.aclose.assert_called_once_with()

    def test_luna_probe_uses_responses_endpoint(self):
        from inventory_agent import connect_model

        def respond(request):
            self.assertEqual(request.url.path, '/v1/responses')
            return httpx.Response(200, json={
                'id': 'resp_probe', 'object': 'response', 'created_at': 0, 'status': 'completed',
                'model': 'gpt-6-luna', 'output': [{
                    'id': 'fc_probe', 'type': 'function_call', 'status': 'completed',
                    'call_id': 'call_probe', 'name': 'inventory_tool_access_probe', 'arguments': '{}',
                }],
            })

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            with patch('inventory_agent.ChatOpenAI', side_effect=lambda **kwargs: ChatOpenAI(http_client=client, **kwargs)):
                model = connect_model('gpt-6-luna', 'test-placeholder')
                model.root_client.close()

    def test_notebook_structure_and_syntax(self):
        notebook = nbformat.read(NOTEBOOK, as_version=4)
        nbformat.validate(notebook)
        cells = {cell.id: cell for cell in notebook.cells if cell.cell_type == 'code'}
        self.assertTrue({'install', 'configure', 'scenario-panel', 'reset', 'scenario', 'outcomes', 'restore',
                         'follow-up', 'receive', 'close'} <= cells.keys())
        self.assertNotIn('from inventory_agent import ', cells['scenario-panel'].source)
        for cell in cells.values():
            compile(cell.source, cell.id, 'exec')
            self.assertEqual(cell.outputs, [])
            self.assertIsNone(cell.execution_count)
        # Each submitted notebook carries the exact sources used for its own version.
        bundle = cells['technical-bundle'].source.split('TECHNICAL_BUNDLE = ', 1)[1].strip("'")
        assets = json.loads(decompress(b64decode(bundle)))
        self.assertEqual(cells['inventory-service'].source, assets['inventory_service.py'].strip())
        self.assertEqual(cells['inventory-graph'].source, assets['inventory_agent.py']
                         .replace('from inventory_service import InventoryInputError, InventoryService\n', '').strip())

    @skipUnless(TEST_URL, 'Configure a fresh local PostgreSQL NOTEBOOK_TEST_DATABASE_URL')
    def test_cold_process_reconnection(self):
        self.assertIn(conninfo_to_dict(TEST_URL).get('host'), {'localhost', '127.0.0.1', '::1'})
        with psycopg.connect(TEST_URL) as connection:
            self.assertTrue(connection.execute("""select not exists (
                select from pg_namespace where nspname not in ('information_schema','public') and nspname !~ '^pg_'
            ) and not exists (select from pg_depend where refclassid='pg_namespace'::regclass
                and refobjid='public'::regnamespace)""").fetchone()[0], 'Notebook test database must be empty')
            for role in ('anon', 'authenticated', 'service_role'):
                if not connection.execute('select 1 from pg_roles where rolname = %s', (role,)).fetchone():
                    attributes = sql.SQL(' NOLOGIN BYPASSRLS' if role == 'service_role' else ' NOLOGIN')
                    connection.execute(sql.SQL('create role {}{}').format(sql.Identifier(role), attributes))
            for migration in sorted((ROOT / 'migrations').glob('*.sql')):
                connection.execute(migration.read_text(encoding='utf-8-sig'))

        with TemporaryDirectory() as empty_directory:
            command = [executable, '-I', str(Path(__file__).resolve())]
            first = run([*command, 'write'], cwd=empty_directory, capture_output=True, text=True, timeout=45)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            thread = next(line.removeprefix('THREAD=') for line in first.stdout.splitlines() if line.startswith('THREAD='))
            second = run([*command, 'restore', thread], cwd=empty_directory, capture_output=True, text=True, timeout=45)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)


if __name__ == '__main__':
    if argv[1] == 'write':
        first_process()
    elif argv[1] == 'restore':
        second_process(argv[2])
