Generate a reusable ToolSandbox workflow IR for the case where only the current request,
public tool signatures and the results of tool calls are available. Names can be
scrambled. The executor can bind a symbolic tool slot to the actual offered tools at
each turn. Design the working state, initialization, evidence accumulation, completion
criteria and response instructions for multi-step tasks. Include handling a missing
fact by asking the customer. Do not assume a particular scenario, tool name or answer.

Return one JSON object with workflow_ir and tools_ir. workflow_ir.families.visible_tools
has goal, state_fields (field names mapped to short type/meaning strings), init (rules),
sequence (one step with name "visible_action", type "VISIBLE_ACTION" and when "always";
the compiler appends RESPOND), and respond (string). tools_ir.VISIBLE_ACTION contains
goal, tool (use "$visible_tools" as the symbolic slot), args ({}), writes (field names),
parse (list of observation-to-state rules), and done (list of flat predicates such as
"task_state.complete == true"). Completion must be supported by observed tool results.
