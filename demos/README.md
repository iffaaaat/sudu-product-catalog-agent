# Demos

Real `gpt-4o-mini` runs (temperature 0) on the final code. Each `.md` is the
full transcript, including every tool call and its (shortened) result. Each
`.txt` is the script that produced it; re-run any of them with:

```bash
python -m catalog_agent.cli --script demos/01_ambiguous_search.txt --transcript demos/01_ambiguous_search.md
```

| Demo | Shows |
|---|---|
| [01 Ambiguous search](01_ambiguous_search.md) | `needs_clarification` → the agent lists all 5 choices the tool returned → user picks "the brass one" → `get_product_details(P-0018)` |
| [02 State across turns](02_state_across_turns.md) | Items added over several messages; hex bolts 5 + 3 merge into one line of 8; running total from state |
| [03 Error handling](03_error_handling.md) | Unknown id `P-9999` → `product_not_found`; quantity `-2` → `invalid_quantity` from the tool |
| [04 Bonus: batch](04_bonus_batch.md) | Two products in one message → parallel tool calls in one step; reducer merges 5+2 and 3+4 |

## Kept as evidence: a run before a fix

[03 before fix](03_error_handling_before_fix.md) is an earlier run of demo 3.
The user typed `add -2`, and the model **silently called the tool with
`quantity=2`**, so the tool's validation never saw the negative number. The
system prompt now tells the model to pass quantities exactly as written; the
tool validates. This is a soft guard (prompt), not a hard one.

Earlier runs also showed the model dropping clarification choices, adding a
product with an assumed quantity of 1, and a crash on parallel tool calls.
See the write-up for how each was fixed.
