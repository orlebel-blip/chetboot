# Library Scout – Technical Specification

## 1. Mandatory preliminary review

Before implementing anything, locate and read the original assignment file:

`Homework-MCP-LangSmith-Library-Scout.docx`

The file is located in the current project folder.

Read the entire assignment in its original English wording, including the story, technical requirements, tips, trace analysis questions, submission instructions, and self-check checklist.

The lecturer's original assignment is the primary source of truth.

Compare the original assignment with this technical specification and independently evaluate our proposed design.

Do not automatically agree with our decisions. Identify any:

- Missing requirements.
- Incorrect interpretations.
- Contradictions.
- Technical limitations.
- Unnecessary complexity.
- Better or more efficient implementation approaches.

For each disagreement, briefly explain the issue, the relevant lecturer requirement, your recommended alternative, and its advantages and disadvantages.

Distinguish between explicit lecturer requirements, our proposed design decisions, and your recommendations.

Present your preliminary review in Hebrew, using concise explanations.

If the assignment file cannot be located or read, stop and inform me.

Review completed. Implementation approved. The user runs the notebook in Colab.

## 2. Token and cost efficiency

Token savings apply to Codex development only. Do not cap the agent's research to save API tokens.

During development:

- Read the original assignment once thoroughly.
- Inspect only relevant project files.
- Do not repeatedly scan the entire repository.
- Do not repeatedly read unchanged files.
- Do not perform unnecessary internet searches.
- Do not repeat the full specification in your responses.
- Keep explanations concise and focus on actual issues and decisions.
- Avoid unnecessary API calls, repeated executions, and redundant tests.
- Codex must not execute paid API calls.

During agent execution:

- Prefer focused MCP queries over large information requests.
- Avoid retrieving entire repositories or complete wiki contents.
- Request only information relevant to the user's question.
- Gather sufficient evidence for each requirement without a fixed result cap.
- Avoid duplicate tool calls when sufficient information is already available.
- Reuse relevant conversation context when appropriate, while verifying time-sensitive information when necessary.
- Stop calling tools once sufficient evidence has been collected.
- Use a reasonable graph recursion limit to prevent uncontrolled tool loops. Explain the proposed limit before implementation.
- Handle tool failures without uncontrolled retries.
- Do not send unnecessary information to the model.
- Keep completed reviews within the required 200-word limit.
- Preserve the required conversation history and original message objects.
- Do not introduce context summarization, message deletion, or additional memory mechanisms without approval.

Use LangSmith to inspect actual token consumption, execution time, tool usage, and cost.

Do not sacrifice correctness, required tests, source verification, or lecturer requirements merely to reduce token consumption.

Do not change the required model to a cheaper model.

## 3. Deliverables

After approval, create a dedicated assignment folder containing:

- `library_scout.ipynb` – Google Colab-ready notebook.
- `prompt.md` – the approved technical specification, including subsequent changes and their reasons.
- `traces.md` – public trace links and answers to the lecturer's questions A, B, C, and D.

Do not fabricate execution results, trace links, costs, or observations.

## 4. MCP servers and tool discovery

Install the MCP connector exactly as required by the lecturer:

`langchain[mcp]`

Use:

`from langchain.mcp import MCPAdapter`

Connect to the following hosted MCP servers.

### DeepWiki

`https://mcp.deepwiki.com/mcp`

No API key is required.

### Tavily

`Hosted Tavily MCP endpoint authenticated at runtime`

Before building the agent:

- Connect to both MCP servers.
- Discover the tools each server actually provides.
- Print each tool's name and the beginning of its description.
- Print the selected tools separately.
- Explain why each tool was selected or excluded.

Our proposed tools are:

**DeepWiki:**

- `read_wiki_structure`
- `ask_wiki_question`

**Tavily:**

- `tavily_search`
- `tavily_extract`

We propose excluding `read_wiki_contents` because retrieving the complete wiki may unnecessarily increase token consumption and cost.

We also propose excluding crawling, mapping, and extensive research tools because they appear unnecessary for short library reviews.

Verify these decisions against the actual available tools and their descriptions.

If you recommend a different selection, explain why and wait for approval.

All agent tools must come exclusively from these two MCP servers.

Do not implement custom tools.

## 5. Model and secrets

Use exactly:

`openai:gpt-6-luna`

Define the model name in one configuration variable.

Read the following secrets from Google Colab using `userdata.get`:

- `OPENAI_API_KEY`
- `TAVILY_API_KEY`
- `LANGSMITH_API_KEY`

Never hardcode, print, expose, or commit API keys.

Never print the authenticated Tavily URL because it contains the API key.

Ensure that secrets are not exposed through notebook outputs, error messages, logs, GitHub files, or shared LangSmith traces.

## 6. State

Our proposed State contains only:

```python
class State(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
```

The messages must preserve:

- User messages.
- Model responses.
- Tool calls.
- Tool results.
- Conversation history.

Use `add_messages` as the reducer.

We propose a minimal State because repository details, license information, release information, and verdicts can be represented within the messages.

Do not introduce additional State fields unless technically necessary.

If you believe additional fields are required, explain why before implementation.

## 7. Graph architecture

Build an explicit LangGraph `StateGraph`.

Our proposed architecture contains two operational nodes:

- `agent` – asynchronous model node.
- `tools` – `ToolNode` containing the selected MCP tools.

The proposed graph is:

```mermaid
flowchart TD
    START --> agent
    agent -. tool calls .-> tools
    tools --> agent
    agent -. no tool calls .-> END
```

Use:

- `StateGraph`
- `START`
- `END`
- `ToolNode`
- `tools_condition`
- `InMemorySaver`

The model decides which tools to call.

Use `tools_condition` to route execution to the tools node when tool calls exist, or to END otherwise.

After tool execution, return to the agent node so that the model can evaluate the results and decide whether additional tools are necessary.

Do not create unnecessary separate nodes for repository discovery, license validation, security checks, verdict generation, or individual MCP servers.

Compile the graph with a checkpointer.

Use the same `thread_id` for follow-up questions and different thread IDs for independent conversations.

Our proposed checkpointer is `InMemorySaver`, because the assignment does not explicitly require persistence after restarting Colab.

Make the model node asynchronous.

Execute the graph using:

`await graph.ainvoke(...)`

Draw the actual compiled graph using:

`draw_mermaid_png()`

The generated graph must match the approved architectural sketch.

If you disagree with this architecture, explain your alternative before implementation.

## 8. System message and business rules

Define a clear and efficient system message implementing every requirement stated by Maya and Dan.

Include today's actual date dynamically in the system message so that the model can correctly interpret the last year.

### 8.1 Repository identification

Accept both:

- Repository identifiers in `owner/name` format.
- Library names without an owner.

When only a library name is provided, identify the appropriate repository using the available MCP tools.

Explicitly state which repository was selected.

Do not silently assume the repository identity when names are ambiguous.

### 8.2 Approved continuation and final decisions

These decisions take precedence over earlier proposals.

## Approved design

- Keep the minimal State containing only `messages` with `add_messages`.
- Keep the two operational nodes: `agent` and `tools`.
- Use `StateGraph`, `ToolNode`, `tools_condition`, and `InMemorySaver`.
- Keep the asynchronous model node and `await graph.ainvoke(...)`.
- Use exactly `openai:gpt-6-luna`.
- Use the lecturer's required `MCPAdapter` connector.
- Set `recursion_limit` to 25 for each invocation.
- Handle recursion-limit errors gracefully without automatic retries.
- Discover both MCP servers' actual tools before finalizing the selection.
- Keep the four proposed tools if their actual descriptions support our decisions.
- Use `read_wiki_structure` only when necessary.
- Exclude complete wiki retrieval, crawling, mapping, and extensive research tools unless a change is explicitly approved.

## Business rules

Every completed library review must cover:

1. Library purpose.
2. Architecture and main code components.
3. Latest release version and date, activity, relevant news, and security issues.
4. License.

Apply verdict rules in strict priority order:

- Avoid: disallowed license OR no release within the last year.
- Try first: allowed license and recent release, but version below 1.0 OR an unresolved security issue.
- Adopt: allowed license, recent release, version 1.0 or higher, and no unresolved security issue identified in the available evidence.

A verified Avoid condition overrides other conditions.

Do not confuse recent commits with recent releases.

Distinguish resolved vulnerabilities from unresolved vulnerabilities.

Do not treat the absence of search results as proof that no vulnerabilities exist.

If essential information cannot be verified, acknowledge uncertainty rather than inventing information or an unsupported verdict.

Every completed review must begin with its verdict, identify the selected repository, explain the verdict, contain no more than 200 words, and end with source links.

When only a library name is provided, identify the appropriate repository and explicitly state which repository was selected.

If DeepWiki cannot inspect a repository, perform a focused Tavily verification when appropriate. Do not assume that a repository is private or nonexistent merely because DeepWiki cannot access it.

Support follow-up questions using the same thread ID.

Politely refuse unrelated requests without unnecessary tool calls.

Do not modify repositories, open pull requests, or fix bugs.

Include today's actual date dynamically in the system message.

## LangSmith

Enable tracing for every execution under the exact project name `library-scout`.

Include thread IDs in tracing metadata.

Before paid calls, check or create the project and display its workspace ID. Use the key's workspace
or set WORKSPACE_ID for a multi-workspace key. Use the same redacting client for the explicit
LangChain tracer and tracing_context. Flush and check all six root run IDs in the project.
Report unconfirmed runs without repeating model calls.

Use LangSmith to inspect model calls, tool calls, arguments, results, execution order, parallel execution, duration, token usage, and cost.

Do not add technical tracing information to the 200-word library review.

Print `message.text` instead of raw message content. Preserve original message objects in the State.

Never expose API keys or authenticated Tavily URLs in code, outputs, errors, logs, or public traces.

## Testing and token efficiency

Initially prepare only the five mandatory test conversations, consisting of six graph invocations:

1. Public repository `langchain-ai/langgraph`.
2. Follow-up comparison with CrewAI in the same thread.
3. Library name only: `httpx`.
4. A real library with a disallowed license.
5. A private or nonexistent repository.
6. An unrelated pizza restaurant question.

Use five distinct thread IDs, with the review and its follow-up sharing the same thread.

Do not execute additional paid tests without my approval.

Maintain research quality:

- Prefer focused MCP queries.
- Avoid retrieving entire wiki contents.
- Avoid duplicate tool calls.
- Reuse relevant conversation context.
- Stop tool execution when sufficient evidence is available.
- Avoid unnecessary retries.
- Do not repeatedly execute successful tests.
- Do not repeatedly scan or read unchanged project files.
- Keep your responses concise.
- Do not change the required model or compromise lecturer requirements to reduce costs.

## Deliverables

Create the approved assignment structure containing:

- `library_scout.ipynb`
- `prompt.md`
- `traces.md`

The notebook must be Google Colab-ready and include actual tool discovery, selected tools and their justification, the compiled graph visualization using `draw_mermaid_png()`, and the mandatory test conversations.

Save the approved technical specification in `prompt.md`, including subsequent changes and their reasons.

Prepare `traces.md` with placeholders for three public trace links and answers A, B, C, and D.

Section D must describe a real prompt improvement based on an actual LangSmith trace. Do not fabricate observations, results, costs, or trace links.

Read secrets from Colab Secrets:

- `OPENAI_API_KEY`
- `TAVILY_API_KEY`
- `LANGSMITH_API_KEY`

Do not add Gradio, Supabase, databases, custom tools, or unrelated features.


## Implementation authority and constraints

The lecturer's original assignment remains the primary source of truth. Preliminary review is complete.
Implementation and the three focused fixes are approved. Stop and consult the user before resolving
any new contradiction, compatibility issue, missing requirement or architectural change.
Never silently substitute a library, connector, model or graph component. Consult before changing tools.
Colab Run all must automatically run, display and trace all six requests without manual confirmation. Report changes and limitations concisely in Hebrew.

Use DeepWiki for repository knowledge, architecture and license evidence. Use Tavily for
repository discovery, current releases, news, security and targeted page verification.
Read both live catalogs before selection. Match server and tool identity, check input shapes
and display actual descriptions, schemas and selection rationales. Do not use model calls to choose tools. Stop on mismatches or catalog changes.
Keep the approved graph, message objects, model, memory, limit, policy and six invocations unchanged.

## Acceptance and revision history

- Colab discovery identified DeepWiki's focused repository Q&A tool as `ask_wiki_question`.
  Use that advertised name for selection and repository/question input validation.
- Display the compiled graph in a dedicated cell after discovery and before the paid suite,
  so its routing can be checked before model calls.

Print both catalogs before selection. Render the compiled graph and save outputs after authorized execution.
For submission verify public GitHub and Colab access, three signed-out trace links and all six answers.
Keep the submission free of secrets. Do not commit or push without explicit approval.

- Dan's Try first rule covers immature versions and unresolved vulnerabilities while preserving Maya's exclusions.
- Raise the step limit from 12 to 25 after the first Colab review reached the limit.
- Remove the three-result cap because the token-saving instruction applies to Codex.
- Add workspace and trace delivery checks after the project was missing from LangSmith.
- Verify inaccessible repositories via Tavily because missing wiki coverage is inconclusive.
- Restrict initial testing to the mandatory cases to control cost. Use ansible/ansible for the license case.
- Remove the manual execution gate so Run all completes the required suite after automatic validation.
- Filter trace copies including metadata, events and errors to reduce credential exposure while retaining
  thread IDs, timings, usage, arguments, results and error status. Inspect private traces before sharing.
- Replace keyword-only selection with input checks and human review to detect incompatible tools.
- Restore implementation authority and source responsibilities omitted from the earlier draft.
- To resolve ambiguous bare names, compare registry and documentation source links with GitHub.
  For httpx, verify encode/httpx against PyPI and official HTTPX documentation, explain the
  selection after the verdict and complete the review. Ask only if evidence remains ambiguous.
- In response to reported empty searches, drop restrictive terms or switch sources instead of
  repeating equivalent queries. Use tavily_extract on known authoritative URLs when snippets
  fall short. State remaining uncertainty because missing results cannot establish absence.

For A, report server and tool order, concurrency, slowest step and duration, total tokens and cost.
For B, inspect the first model input and show where the shared thread is visible.
For C, document the actual result, error status and reason, and next model action.
For D, document a real prompt change motivated by trace-only evidence. Never invent links or data.
