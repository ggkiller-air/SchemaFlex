"""Half-duplex τ² adapter for an observation-driven ECA workflow."""
import json
import os
import uuid
from pathlib import Path

from pydantic import BaseModel, Field
from tau2.agent.llm_agent import LLMAgent
from tau2.environment.toolkit import MUTATES_STATE_ATTR, TOOL_TYPE_ATTR, ToolType
from tau2.data_model.message import AssistantMessage, MultiToolMessage, SystemMessage, ToolCall, ToolMessage, UserMessage
from tau2.utils.llm_utils import generate

from jsonschema import Draft202012Validator
from schemaflex import qwen_execution
from schemaflex.catalog_count import CatalogCount
from schemaflex.operation_draft import OperationDraft
from schemaflex.receipt_index import ReceiptIndex
from schemaflex.variant_join import VariantJoin
from schemaflex.eca import Workflow, selection_schema
from schemaflex.proposal import accepts_proposal, describe_proposal


EXTRACT = """Record only new information evidenced by the latest event. Use the previous exchange to interpret references.
Return one JSON object mapping writable fact names to {"value": JSON value, "quote": "exact short substring of the latest event"}.
Use the values described for each fact. Provide only relevant changes. A customer's question or request does not prove it was executed.
Use null to retract contradicted information. If the event supplies nothing new, output {}."""
SELECT = """Choose one eligible action that advances the customer's current request. Read the latest event and known facts.
Return JSON with "action" equal to its exact ID. For a call supply "arguments" with only the unbound tool arguments. Bound values are supplied by the runner.
For ask, reply or finish supply "message" with the actual customer-facing text. Use existing evidence, including recent results;
ask only for missing information, and claim success only when supported. If an operation failed, use its error to choose what to do next."""


class Dialogue(BaseModel):
    facts: dict = Field(default_factory=dict)
    recent: list = Field(default_factory=list)
    last_action: str = ""
    pending_tool: dict = Field(default_factory=dict)
    pending_proposal: dict | None = None
    verified_values: set[str] = Field(default_factory=set)
    rejected_proposal: dict | None = None
    submitted_write: dict | None = None
    rejected_writes: list[dict] = Field(default_factory=list)
    dispatch_issue: str = ""
    index_owner: str | None = None
    indexed_rows: dict = Field(default_factory=dict)
    index_attempts: set[str] = Field(default_factory=set)
    index_requests: dict = Field(default_factory=dict)
    variant_catalog: dict = Field(default_factory=dict)
    variant_attempts: set[str] = Field(default_factory=set)
    product_requests: dict = Field(default_factory=dict)
    count_probe: tuple = ()
    count_requests: dict = Field(default_factory=dict)
    count_answer: dict = Field(default_factory=dict)
    count_delivered: list[dict] = Field(default_factory=list)
    customer_requests: list[str] = Field(default_factory=list)
    focus_choice: dict = Field(default_factory=dict)
    focus_pending: bool = False
    suppress_reply_source: bool = False
    discovery_started: bool = False
    turn: int = 0


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class ECAAgent(LLMAgent):
    catalog_count = None
    draft = None
    focus_spec = None
    variant_join = None
    receipt_index = None
    discover_members = False
    use_qwen_profile = False
    block_refused_writes = False
    write_tools = frozenset()

    def __init__(self, tools, domain_policy, llm, llm_args=None):
        super().__init__(tools, domain_policy, llm, llm_args)
        profile = os.environ.get("SCHEMAFLEX_QWEN_EXECUTION")
        if profile and (profile not in qwen_execution.SUPPORTED_PROFILES or llm.split("/")[-1].lower() != "qwen3-8b"):
            raise ValueError(f"Unsupported execution profile for {llm}: {profile}")
        self.use_qwen_profile = bool(profile)
        self.block_refused_writes = profile == "grounded-v2"
        self.write_tools = {t.name for t in tools if getattr(t._func, MUTATES_STATE_ATTR, False)} if self.use_qwen_profile or os.environ.get("SCHEMAFLEX_RECEIPT_INDEX") else set()
        self.params = {t.name: t.params.model_json_schema() for t in tools}
        path = Path(os.environ["SCHEMAFLEX_SPEC_DIR"]) / "eca.json"
        spec = json.loads(path.read_text())
        self.flow = Workflow(spec, {k: v.get("properties", {}) for k, v in self.params.items()})

        mode = os.environ.get("SCHEMAFLEX_RECEIPT_INDEX")
        if mode:
            if mode not in ("observe", "discover"):
                raise ValueError(f"Unknown receipt index mode: {mode}")
            read_tools = {t.name for t in tools if getattr(t._func, TOOL_TYPE_ATTR, None) == ToolType.READ}
            self.receipt_index = ReceiptIndex(spec["receipt_index"], self.flow, read_tools)
            self.discover_members = mode == "discover"

        if os.environ.get("SCHEMAFLEX_ORDER_FOCUS") == "1":
            self.focus_spec = spec["order_focus"]
            if not self.discover_members or self.focus_spec["active_fact"] not in self.flow.facts:
                raise ValueError("Target selection requires discovery and an existing active ID")

        count_mode = os.environ.get("SCHEMAFLEX_CATALOG_COUNT")
        if count_mode in ("1", "grounded"):
            if not self.focus_spec:
                raise ValueError("The count experiment requires the frozen focus and discovery configuration")
            reads = {t.name for t in tools if getattr(t._func, TOOL_TYPE_ATTR, None) == ToolType.READ}
            self.catalog_count = CatalogCount(spec["catalog_count"], self.flow, reads, grounded=count_mode=="grounded")

        if os.environ.get("SCHEMAFLEX_DRAFT") == "1":
            if not self.use_qwen_profile:
                raise ValueError("Typed drafts require the exact-authorization execution profile")
            reads = {t.name for t in tools if getattr(t._func, TOOL_TYPE_ATTR, None) == ToolType.READ}
            self.draft = OperationDraft(spec["operation_draft"], self.flow, self.write_tools, reads)

        if os.environ.get("SCHEMAFLEX_VARIANT_JOIN") == "1":
            read_tools = {t.name for t in tools if getattr(t._func, TOOL_TYPE_ATTR, None) == ToolType.READ}
            self.variant_join = VariantJoin(spec["variant_join"], self.flow, read_tools)

    def index_scope(self, state):
        owner, members = self.receipt_index.scope(state.facts)
        if owner != state.index_owner:
            state.index_owner = owner
            state.indexed_rows.clear()
            state.index_attempts.clear()
            state.variant_catalog.clear()
            state.variant_attempts.clear()
            state.count_probe = ()
            state.count_answer.clear()
            state.count_requests.clear()
            state.count_delivered.clear()
            state.focus_choice.clear()
            state.focus_pending = True
            state.discovery_started = False
        return owner, members

    def choose_focus(self, state, members):
        # The actor can abstain or choose a verified, successfully observed account member.
        keys = [key for key in members if key in state.indexed_rows]
        if not keys:
            return {}
        choices = {"type": "object", "required": ["target", "request"], "additionalProperties": False,
                   "properties": {"target": {"type": "string", "enum": ["ABSTAIN", *keys]},
                                  "request": {"type": "string"}}}
        current = state.facts.get(self.focus_spec["active_fact"], {}).get("value")
        evidence = {"customer": state.customer_requests, "recent": state.recent,
                    "current": current, "receipts": self.receipt_index.view(state.indexed_rows, keys)}
        choice = self.ask_json(self.focus_spec["select"], evidence, "eca_focus", choices)
        if choice.get("target") not in ["ABSTAIN", *keys]:
            return {}
        return {"target": choice["target"], "request": str(choice.get("request", ""))[:300]}

    def get_init_state(self, message_history=None):
        state = Dialogue()
        for msg in message_history or []:
            if isinstance(msg, AssistantMessage):
                for call in msg.tool_calls or []:
                    state.pending_tool[call.id] = call.name
                self.remember(state, "assistant", msg.content or str(msg.tool_calls))
            else:
                self.observe(msg, state)
        return state

    @staticmethod
    def remember(state, role, text):
        state.recent.append([role, text[:1400]])
        state.recent = state.recent[-8:]

    def ask_json(self, instruction, payload, label, output_schema=None):
        opts = dict(self.llm_args)
        wrapped = output_schema is not None and self.llm == "openai/gpt-6.2-sol"
        if wrapped:
            # The remote API requires an object at the root of a strict JSON schema.
            for branch in output_schema.get("anyOf", [output_schema]):
                branch["properties"]["action"]["type"] = "string"
            output_schema = {"type": "object", "properties": {"decision": output_schema},
                             "required": ["decision"], "additionalProperties": False}
        if output_schema is not None:
            opts["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "eligible_action", "strict": True, "schema": output_schema}}
        if "qwen" in self.llm.lower():
            opts["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
        msg = generate(model=self.llm, messages=[
            SystemMessage(role="system", content=instruction),
            UserMessage(role="user", content=compact(payload)),
        ], call_name=label, **opts)
        raw = (msg.content or "").strip().removeprefix("```json").removesuffix("```").strip()
        try:
            result = json.loads(raw)
        except ValueError:
            return {}
        if wrapped and isinstance(result, dict):
            result = result.get("decision")
        return result if isinstance(result, dict) else {}

    @staticmethod
    def current(state):
        # Bound model context, retaining complete values for dispatch and guard evaluation.
        result = {}
        for key, record in state.facts.items():
            value = record["value"]
            raw = compact(value)
            result[key] = value if len(raw) <= 800 else raw[:800]
        return result

    def observe(self, message, state):
        if isinstance(message, ToolMessage):
            tool = state.pending_tool.pop(message.id, None)
            if not tool:
                raise ValueError("Unexpected tool response ID")
            events = {("error:" if message.error else "ok:") + tool}
            if self.catalog_count:
                request = state.count_requests.pop(message.id, None)
                if request and not message.error:
                    state.count_answer = self.catalog_count.count(message.content, request) or {}
                elif not message.error and tool in self.write_tools:
                    # Recheck availability if a write intervened before dissemination.
                    state.count_answer.clear()
                    state.count_probe = ()
            if self.variant_join:
                requested_product = state.product_requests.pop(message.id, None)
                if requested_product and not message.error:
                    try:
                        product = json.loads(message.content)
                    except (ValueError, TypeError):
                        product = {}
                    spec = self.variant_join.spec
                    if (isinstance(product, dict) and product.get(spec["product_key"]) == requested_product
                            and isinstance(product.get(spec["variants"]), dict)):
                        state.variant_catalog[requested_product] = product[spec["variants"]]
                elif tool in self.variant_join.writes and not message.error:
                    state.variant_catalog.clear()
                    state.variant_attempts.clear()
            if self.receipt_index:
                owner, members = self.index_scope(state)
                request = state.index_requests.pop(message.id, None)
                if request:
                    target, discovery = request
                    row = None if message.error else self.receipt_index.row(message.content, owner, members, target)
                    if row:
                        state.indexed_rows[row[0]] = row[1]
                    elif not message.error:
                        return "The lookup did not verify an object in the authenticated account."
                    if discovery:
                        if row and self.use_qwen_profile:
                            state.verified_values.update(qwen_execution.receipt_values(message.content))
                        return "Read-only discovery updated the account index. The active target is unchanged."
                elif tool in self.write_tools and not message.error:
                    state.focus_pending = True
                    row = self.receipt_index.row(message.content, owner, members)
                    if row:
                        state.indexed_rows[row[0]] = row[1]
                    else:
                        state.indexed_rows.clear()
            if self.block_refused_writes and state.submitted_write and state.submitted_write["call_id"] == message.id:
                submitted = state.submitted_write
                state.submitted_write = None
                if message.error:
                    state.rejected_writes.append({"tool": tool, "arguments": submitted["arguments"],
                                                  "reason": (message.content or "Tool rejected the change.")[:500]})
                else:
                    # The environment changed. A former rejection may no longer apply.
                    state.rejected_writes.clear()
            if self.use_qwen_profile and not message.error:
                state.verified_values.update(qwen_execution.receipt_values(message.content))
        else:
            events = {"user"}
            previous = self.flow.actions.get(state.last_action, {})
            if not state.suppress_reply_source and previous.get("kind") in ("ask", "reply", "finish"):
                events.add("reply:" + state.last_action)
        text = (message.content or "")[:10000]
        allowed = self.flow.writable(events)
        patch = {}
        if allowed and text:
            instruction = EXTRACT + (qwen_execution.EXTRACTION_RULES if self.use_qwen_profile else "")
            patch = self.ask_json(instruction, dict(event=sorted(events), recent=state.recent[-2:],
                known=self.current(state), writable=allowed, observation=text), "eca_observe")
        self.flow.ingest(state.facts, events, text, patch, state.turn,
                         tool_result=message.content if isinstance(message, ToolMessage) else None)
        self.remember(state, "/".join(sorted(events)), text)
        return text

    def generate_next_message(self, message, state):
        state.turn += 1
        messages = message.tool_messages if isinstance(message, MultiToolMessage) else [message]
        if self.use_qwen_profile and isinstance(message, UserMessage) and state.rejected_proposal:
            if qwen_execution.reopens_proposal(message.content):
                state.rejected_proposal = None
        proposal = state.pending_proposal
        state.pending_proposal = None
        accepted = bool(proposal and isinstance(message, UserMessage) and accepts_proposal(message.content))
        consent_verdict = "exact_yes" if accepted else None
        if self.use_qwen_profile and proposal and isinstance(message, UserMessage) and not accepted:
            if qwen_execution.eligible_for_consent_review(message.content, proposal["arguments"], exclude_followups=self.block_refused_writes):
                review = self.ask_json(qwen_execution.CONSENT_RULES, {"proposal": proposal, "reply": message.content},
                                       "eca_review_consent", qwen_execution.CONSENT_FORMAT)
                consent_verdict = review.get("verdict", "unclear")
                accepted = consent_verdict == "authorize_exact"
            elif qwen_execution.rejects_proposal(message.content):
                state.rejected_proposal = proposal
        observation = ""
        if accepted:
            observation = message.content
            self.remember(state, "user", observation)
        else:
            for part in messages:
                observation = self.observe(part, state)
        if (self.focus_spec or self.draft) and isinstance(message, UserMessage) and not accepted and message.content:
            state.customer_requests.append(message.content[:1600])
            if len(state.customer_requests) > 10:
                del state.customer_requests[1]
            state.focus_pending = True
        eligible = self.flow.eligible(state.facts)
        menu = {}
        for name, rule in eligible.items():
            entry = {"kind": rule["kind"], "instruction": rule["instruction"]}
            if rule["kind"] == "call":
                tool = rule["tool"]
                entry.update(tool=tool, parameters=self.params[tool].get("properties", {}),
                             required=self.params[tool].get("required", []), bound=rule.get("bind", {}))
            menu[name] = entry
        payload = dict(recent=state.recent, observation=observation, facts=self.current(state), actions=menu)
        instruction = SELECT
        if self.use_qwen_profile:
            instruction += qwen_execution.SELECTION_RULES
            payload.update(previously_rejected=state.rejected_proposal, previous_issue=state.dispatch_issue)
            if self.block_refused_writes:
                payload["tool_rejections"] = state.rejected_writes[-4:]
            state.dispatch_issue = ""
        discovery = False
        members = []
        if self.receipt_index:
            _, members = self.index_scope(state)
            payload["account_index"] = self.receipt_index.view(state.indexed_rows, members)
            instruction += (" The account index contains real receipts. Match the customer's item, shipping, status and payment "
                            "requirements across these records. To change the active order, inspect that exact order "
                            "before proposing its write. An address or payment from another order is only a source of parameters.")
            if (self.discover_members and state.discovery_started and not accepted and not isinstance(message, UserMessage)
                    and self.receipt_index.action in eligible):
                next_key = next((key for key in members[:8] if key not in state.index_attempts), None)
                discovery = next_key is not None
        focus_target = None
        if self.focus_spec and state.discovery_started and not discovery and not accepted:
            # Finish enumerating available orders before comparing. Reconsider on a new customer
            # turn or after a successful mutation; ordinary reads retain the previous selection.
            if state.focus_pending and self.receipt_index.action in eligible and state.indexed_rows:
                state.focus_choice = self.choose_focus(state, members)
                state.focus_pending = False
                selected = state.focus_choice.get("target")
                current = state.facts.get(self.focus_spec["active_fact"], {}).get("value")
                if selected in members and selected != current:
                    focus_target = selected
            payload.update(focus=state.focus_choice, customer_requests=state.customer_requests)
            instruction += " " + self.focus_spec["use"]
        if self.variant_join:
            items = self.variant_join.items(state.facts)
            user_text = " ".join(text for role, text in state.recent if "user" in role.split("/"))
            payload["replacement_choices"] = self.variant_join.view(items, state.variant_catalog, user_text)
            instruction += " Replacement choices show available item IDs grouped by the actual purchased item. Compare its options and prices to all customer requirements."
        count_request = None
        if self.catalog_count and (state.count_answer or state.count_delivered):
            payload["catalog_answers"] = {"to_deliver": state.count_answer, "already_delivered": state.count_delivered}
            instruction += (" A verified pending count will be included automatically in the next spoken reply. "
                            "Use the supplied totals and continue any other customer requests.")
        if (self.catalog_count and not accepted and not discovery and not state.count_answer
                and self.catalog_count.action in eligible):
            products = self.catalog_count.candidates(state.indexed_rows, members)
            context = (tuple(state.customer_requests), tuple(products))
            if products and state.count_probe != context:
                count_request = self.catalog_count.question(self, state, products)
                state.count_probe = context
        if discovery:
            answer = {"action": self.receipt_index.action, "arguments": {self.receipt_index.parameter: next_key}}
        elif count_request:
            answer = {"action": self.catalog_count.action,
                      "arguments": {self.catalog_count.spec["product_parameter"]: count_request["product"]}}
            # A foreground lookup displaced by this query is reconsidered on its return.
            if focus_target:
                state.focus_pending = True
                focus_target = None
        elif focus_target:
            answer = {"action": self.receipt_index.action, "arguments": {self.receipt_index.parameter: focus_target}}
        elif accepted and proposal["action"] in eligible:
            answer = {"action": proposal["action"], "arguments": proposal["arguments"]}
        else:
            accepted = False
            answer = self.ask_json(instruction, payload, "eca_select", selection_schema(menu)) if menu else {}
        action = answer.get("action")
        draft_kind = ""
        draft_rule = None
        if self.draft and isinstance(action, str) and action in eligible and action in self.draft.operations:
            operation = self.draft.operations[action]
            if accepted and proposal["tool"] == operation["tool"]:
                draft_rule = operation
                draft_kind = "confirmed"
            elif not accepted and all(f in state.facts for f in operation.get("bind", {}).values()):
                decision = self.draft.select(self, action, menu, state, payload.get("previous_issue", ""))
                draft_kind = decision.get("action", "")
                if draft_kind == "prepare_call":
                    draft_rule = operation
                    answer = decision
                elif draft_kind == "ask_customer":
                    answer = decision
                elif draft_kind in eligible and eligible[draft_kind].get("tool") in self.draft.reads:
                    action = draft_kind
                    answer = decision
        if self.variant_join and not accepted and action in self.variant_join.preparations and self.variant_join.lookup in eligible:
            proposed = answer.get("arguments", {})
            desired = self.variant_join.products_to_read(items, proposed if isinstance(proposed, dict) else {}, user_text)
            missing = next((pid for pid in desired if pid not in state.variant_attempts), None)
            if missing is not None:
                draft_rule = None
                action = self.variant_join.lookup
                answer = {"action": action, "arguments": {self.variant_join.spec["lookup_param"]: missing}}
        rule = (draft_rule or eligible.get(action)) if isinstance(action, str) else None
        reply = None
        if rule:
            if rule["kind"] == "call":
                proposed = answer.get("arguments", {})
                if isinstance(proposed, dict):
                    args = self.flow.arguments(rule, state.facts, proposed)
                    spec = self.params[rule["tool"]]
                    if set(args) <= spec.get("properties", {}).keys() and set(spec.get("required", [])) <= args.keys():
                        title = rule.get("confirm_before_call")
                        if self.use_qwen_profile and rule["tool"] in self.write_tools and not title:
                            title = rule["tool"].replace("_", " ")
                        candidate = {"action": action, "tool": rule["tool"], "arguments": args}
                        missing_ids = (qwen_execution.unverified_identifiers(args, state.verified_values)
                                       if title and self.use_qwen_profile else [])
                        refusal = next((old for old in state.rejected_writes if old["tool"] == rule["tool"]
                                        and old["arguments"] == args), None) if self.block_refused_writes else None
                        join_issue = (self.variant_join.validate(args, items, state.variant_catalog)
                                      if self.variant_join and rule["tool"] in self.variant_join.writes else "")
                        if join_issue:
                            state.dispatch_issue = join_issue
                            reply = AssistantMessage(role="assistant", content="I still need to verify that the replacement matches the requested item and is available.")
                        elif self.receipt_index and action == self.receipt_index.action and args.get(self.receipt_index.parameter) not in members:
                            state.dispatch_issue = "Select a verified identifier from the authenticated account."
                            reply = AssistantMessage(role="assistant", content="I need to identify the matching order in your account. Which item or order do you mean?")
                        elif title and refusal:
                            state.dispatch_issue = "The tool rejected this exact call: " + refusal["reason"]
                            reply = AssistantMessage(role="assistant", content="I could not make that change. "
                                + refusal["reason"].removeprefix("Error: ").strip() + ". Please provide corrected details.")
                        elif missing_ids:
                            state.dispatch_issue = "Verify these identifiers in a tool response first: " + ", ".join(missing_ids)
                            reply = AssistantMessage(role="assistant", content="I need to verify the details before I can propose that change.")
                        elif title and self.use_qwen_profile and candidate == state.rejected_proposal:
                            state.dispatch_issue = "The customer rejected these exact terms. Resolve the requested correction."
                            reply = AssistantMessage(role="assistant", content="I have kept the previous change on hold. Which detail should I use for the corrected change?")
                        elif title and not Draft202012Validator(spec).is_valid(args):
                            reply = AssistantMessage(role="assistant", content="Please clarify the details of the requested change.")
                        elif title and not (accepted and proposal["tool"] == rule["tool"] and proposal["arguments"] == args):
                            state.pending_proposal = candidate
                            state.rejected_proposal = None
                            reply = AssistantMessage(role="assistant", content=describe_proposal(title, args))
                        else:
                            call = ToolCall(id=uuid.uuid4().hex, name=rule["tool"], arguments=args)
                            state.pending_tool[call.id] = call.name
                            if count_request and action == self.catalog_count.action:
                                state.count_requests[call.id] = count_request
                            if self.variant_join and action == self.variant_join.lookup:
                                pid = args.get(self.variant_join.spec["lookup_param"])
                                if isinstance(pid, str):
                                    state.product_requests[call.id] = pid
                                    state.variant_attempts.add(pid)
                            if self.receipt_index and action == self.receipt_index.action:
                                target = args[self.receipt_index.parameter]
                                state.index_requests[call.id] = (target, discovery)
                                state.index_attempts.add(target)
                                state.discovery_started = True
                            if self.block_refused_writes and title:
                                state.submitted_write = {"call_id": call.id, "arguments": args}
                            reply = AssistantMessage(role="assistant", tool_calls=[call])
            elif isinstance(answer.get("message"), str) and answer["message"].strip():
                reply = AssistantMessage(role="assistant", content=answer["message"].strip())
        state.last_action = action if reply else ""
        state.suppress_reply_source = bool(draft_kind)
        if reply:
            protected_call = rule.get("confirm_before_call") or (self.use_qwen_profile and rule.get("tool") in self.write_tools)
            if not discovery and (not protected_call or reply.tool_calls):
                self.flow.clear(state.facts, rule.get("clear", []))
        else:
            reply = AssistantMessage(role="assistant", content="Could you clarify what you would like me to do?")
        count_report = None
        if self.catalog_count and state.count_answer and reply.content and not reply.tool_calls:
            count_report = state.count_answer
            reply.content = (f"There are {count_report['available']} {count_report['name']} variants "
                             f"currently available. " + reply.content)
            state.count_delivered.append(count_report)
            state.count_answer = {}
        summary = reply.content or compact({"tool": call.name, "arguments": call.arguments})
        if not discovery:
            self.remember(state, "assistant", summary)
        log = os.getenv("SCHEMAFLEX_STATE_LOG")
        if log:
            with open(log, "a") as stream:
                failure = None if state.last_action else ("invalid_selection" if menu else "no_eligible_action")
                stream.write(compact(dict(turn=state.turn, selected=state.last_action, eligible=list(menu), fallback=failure,
                                          dispatched=summary, facts=state.facts, pending_proposal=state.pending_proposal, consent_verdict=consent_verdict,
                                          dispatch_issue=state.dispatch_issue, discovery=discovery, count_query=count_request, count_report=count_report, draft=draft_kind, focus=state.focus_choice, focus_read=focus_target, indexed=list(state.indexed_rows))) + "\n")
        return reply, state


def create_eca_agent(tools, domain_policy, llm, llm_args=None, **kwargs):
    return ECAAgent(tools, domain_policy, llm, llm_args)
