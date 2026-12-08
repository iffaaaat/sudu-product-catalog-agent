# Write-up

## a. How the scoring formula works

The `search_products` tool combines two search methods into one score for each product.

```
score = 0.6 × semantic + 0.4 × keyword
      + 0.3  if the whole query equals the product's code or name
      + 0.1  if both methods rank the product in their own top 5
```

The keyword score is the share of query words found in the product's name or code, after cleaning the text (for example, "6.0mm" becomes "6mm" and "wd40" matches "WD-40"). The semantic score uses OpenAI embeddings, which compare meaning rather than exact words. If the OpenAI call fails, search falls back to keyword only and auto-selects only a unique exact match.

Semantic search has the higher weight because keyword search cannot match synonyms. The exact match bonus makes a typed product code win over any fuzzy match. The agreement bonus is small, because two methods agreeing on a weak match is still weak evidence.

The main safety comes from the decision rule. A product is auto-selected only when its score is at least 0.75, it leads the second result by at least 0.15, and the query does not exactly match two or more products. Otherwise the tool returns the top 5 with `needs_clarification`, or `no_results` when nothing scores above 0.30. The lead over the second result matters most. For example, "hex bolt m12 50" leads its heavy duty version by only 0.029, so the agent asks instead of guessing.

The trade-off is more questions to the user in exchange for fewer wrong auto-selections. On the 20 test queries, 9 were auto-selected (all correct), 6 asked the user to choose, and 5 returned no results.

Auto-select could still go wrong in these cases.
- **A unique exact match on the wrong product.** "TORQMAX" matches both a leftover brand entry (P-0042, no specification) and the real torque wrench (P-0043), so the agent asks. If only the leftover entry matched, it would be selected automatically.
- **A query that leaves out the word that separates two versions**, such as the standard and heavy duty hex bolt, when one version leads by more than 0.15.
- **Discontinued or unpriced products are not excluded**, such as P-0008 and P-0053.

## b. What was checked in CatalogService

`CatalogService` was treated as a third-party API that cannot be changed. Its behaviour was checked with tests in `tests/test_catalog_contract.py`, and a hash test shows the starter kit files were not edited.

The following problems were found in the service.
1. **The category filter does nothing.** A search for "cable" in "Fasteners" returns cables.
2. **`get_product()` returns its own internal record**, so changing a returned product changes the catalog. The project's `CatalogClient` returns copies instead.
3. **`search_async` is not truly asynchronous.** It runs the normal blocking search, so the async tool in this project waits on the OpenAI call instead.
4. **Search results have no score**, so confidence had to be calculated separately.
5. **Legacy paging is broken.** Some offsets return the wrong page, and paging past the end never stops.

The data also has problems, including a code with a trailing space, the WD-40 product with its code and name swapped, two codes that look identical but one uses an en-dash, two different products with the same name, inconsistent category names, and missing prices and stock.

For the 2,000 character limit, only P-0061 (3,808 characters) is too long. Its description is shortened first, because it is the least useful part in a chat, and the result is marked as shortened. The fields needed for a decision (id, name, code, price, currency, unit and stock) are never removed. Tests check every product against the limit.

## c. Evaluation results

| Run | Top-1 | Failing queries |
|---|---|---|
| Baseline (`CatalogService.search`) | 10/20 | armoured cable 6mm, TORQMAX, wd40, elcb, hard hat with vents, rust loosener can, disposable hand protection, fluorescent worker jacket, spike arrestor for switchboard, dynabolt |
| Before tuning | 15/20 | TORQMAX, elcb, hard hat with vents, disposable hand protection, dynabolt |
| After tuning | **16/20** | TORQMAX, elcb, disposable hand protection, dynabolt |

The final version beats the baseline. Text cleaning fixed "armoured cable 6mm" and "wd40", and embeddings fixed three of the synonym queries.

**The tuning change.** In "hard hat with vents", the safety helmet had the best semantic score, but safety goggles ranked higher because "hard" appears in their description. The cause was that semantic scores sit in a narrow range (even unrelated products score about 0.23), while keyword scores use the full range from 0 to 1. The fix was to rescale the semantic score so 0.23 becomes 0 and 0.68 becomes 1. Both values came from the overall spread of scores, not from the correct answers.

Higher scores could have caused more wrong auto-selections, so auto-select accuracy was added to the evaluation, with a rule to reject the change if any wrong auto-selection appeared. None did. "hard hat with vents" was fixed, no other query got worse, and auto-selections went from 7 out of 7 correct to 9 out of 9 correct.

**The remaining failures.** "TORQMAX" ties with the leftover brand entry, so the agent asks the user. "elcb" and "dynabolt" are trade and brand terms the embedding model does not connect to the right products. For "disposable hand protection", the gloves lose to a safety helmet by 0.001.

**Limits.** Twenty queries is a small test set, and the tuning gain is a single query.

## d. What stops `add_to_shortlist` from using an invented product id

The model writes the tool's inputs itself, so by default nothing stops a made-up id. An id that does not exist is caught because the lookup fails. The real risk is an id that exists but was never shown to the user.

This is blocked in code. The agent keeps a list of every product id it has shown, and `add_to_shortlist` refuses any other id. The middleware also adds the current shortlist and shown ids to every model call, so the model copies ids from the current state rather than from memory.

Two gaps remain.
- **The model could pick the wrong product out of several that were shown**, for example the nylon cable gland instead of the brass one.
- **The model can change what the user typed.** In one test, "add -2" was sent to the tool as a quantity of 2 (`demos/03_error_handling_before_fix.md`). A prompt instruction now prevents this, but it is not guaranteed.

Testing with the real model showed the difference between fixes made in code and fixes made through prompt instructions.

| Problem found in real tests | Type of fix |
|---|---|
| Crash when two tools ran at the same time | code |
| Model hid some of the choices | code |
| Unknown id returned unrelated products | code |
| Real id that was never shown | code |
| Product added with an assumed quantity of 1 | prompt |
| Model chose a product for the user | prompt |
| "-2" changed to "2" | prompt |

A prompt instruction makes the model follow a rule most of the time, but only code can guarantee it.

## e. One improvement with more time

**A confirmation step before adding to the shortlist.** The agent would first show the exact product and quantity, for example "Add 5 × Cable Gland PG16 Brass (P-0018)?", and only add it after the user confirms. This closes both gaps from section d, because a wrong product or a changed quantity would be visible before anything is added. In a real ERP system, this is the difference between a quick correction in the chat and the wrong goods being shipped.
