Generate one reusable domain workflow from the supplied benchmark materials. Return one JSON object with the following interface.

- `fields` maps top-level state field names to short strings describing type and meaning. Include the boolean `resolved`. The runner starts it at false and terminates when it is true. Other fields start unknown.
- `identity_field` is a declared string field that the runner collects from the customer before starting the workflow. `identity_label` describes the value, and `identity_prompt` is the question the runner can ask for it.
- `init_rules` is an array of strings for interpreting the opening message.
- `steps` is an ordered array of objects. Each has a unique string `name`, a string `goal`, an entry predicate `when`, a single public tool name or null in `tool` (null denotes a customer question), an array `writes` of declared field names, arrays of strings `rules` and `parse` for the local executor and observation reader, and a completion predicate `done`.
- A predicate is an array of alternatives. Each alternative is an array of conjunctive tests. A test is [field_name, "==" or "!=", scalar JSON literal]. Use [[]] for unconditional entry. Completion tests refer to fields in the current step's writes and require at least one test. The runner visits eligible steps in order and keeps a started step active until it completes.
