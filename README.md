# factory-hidden-checks

Hidden checks for the factory harness's products. Kept OUTSIDE the harness and product repositories: builders
(the harness's stage loop and the models that build molds) never read this directory; only the gate
(`harness/gate.py`, the examiner side) runs it, in a subprocess, against a copy of a product.
Private GitHub repository later (the bot account has no access); readable to graders at submission.

* `runner.py <product_dir> <input.json>` prints a JSON report: every check that matches a rule, run against the
  product's engine with the values the MOLD says (not the product's own policy files); money checks run twice
  (same decision, same amounts, same idempotency keys = no new money on a resend); a rule -> checks coverage table.
* `checks/*.py`: each module has `CHECKS = [Check(...)]`; `about` is a regex matched against each rule's text.

## Generic-engine products (18 Dec)

* `<product_id>/v<version>.json`: cases written BEFORE the build by an examiner model that did not build the
  product's mold, reviewed by a second examiner model, committed here by `factory-examiner`
  (harness/examiner.py). Each case: a situation, a proposed plan, the outcome the shop's rules require
  (act / approval / person) and the money that moves. Data only: no model-written code runs.
* `runner.py` generic mode (`"engine": "generic"` in the input): runs the cases against the PRODUCT's
  `engine/plan.py` with the product's own `mold.json`; money cases twice; coverage = cases per rule that ran.
* Every mode: a rule is covered only by a check that ran (a check skipped for a missing mold field does not count).
