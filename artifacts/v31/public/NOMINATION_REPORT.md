# Pyxis v3.1 M78 · Which choices have enough evidence to verify?

31 December 2026 · Development study · No new provider requests

**The clearest opportunity is a missing receiver, particularly in Furl.** The two policies disagree at 260 of 630 full-project production sites. Of those, 150 are abstentions and 110 have an alternative or an expansion. Only 17 of those 110 sites have an independently located instance in the immediate operand at the first trusted pass. In the library run that number drops to two. A candidate name alone cannot discharge the missing receiver.

## What the policy changed

Each cell below counts unique module and source-span keys before the seed pass. The same 630 keys are inspected with tests present and absent. They are paired observations. The 24 scans cover six projects, two input modes and two policies. No scan counts as a finished analysis. Source-level choices here describe the **sets** of selected symbols. They measure neither top-1 accuracy nor final admissions.

| Full project | Sites | Same singleton | L skips | L expands | L replaces | Selected sites with multiple L symbols | Physical IR site | Alternative with located instance | Alternative with two attribute loads |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| PyJWT | 4 | 0 | 2 | 0 | 2 | 0 | 4 | 0 | 0 |
| DiskCache | 103 | 45 | 15 | 0 | 43 | 0 | 99 | 16 | 28 |
| Arrow | 116 | 65 | 47 | 4 | 0 | 4 | 116 | 0 | 1 |
| WTForms | 97 | 74 | 9 | 7 | 7 | 8 | 97 | 0 | 3 |
| Furl | 47 | 15 | 9 | 0 | 23 | 0 | 47 | 1 | 20 |
| Mezzanine | 263 | 171 | 68 | 7 | 17 | 10 | 263 | 0 | 1 |
| **Total** | **630** | **370** | **150** | **18** | **92** | **22** | **626** | **17** | **53** |

P0 selects one symbol per full-project site. L selects 516 symbols across 480 sites. Of the remaining 150, 68 are in Mezzanine and 47 in Arrow. Of the 480 L selections, 370 agree as a singleton (77.08%), 18 add choices to the P0 selection and 92 exclude the P0 selection entirely. The 22 multi-symbol sets comprise eight pairs and 14 triples. Comparing only sites where the model selected something would hide 23.81% abstention.

| Before seed propagation | Full | Library |
|---|---:|---:|
| P0 selected sites | 630 | 625 |
| L selected sites | 480 | 479 |
| L symbols | 516 | 515 |
| Same singleton / neither selects | 370 / 0 | 370 / 5 |
| L skips a static selection | 150 | 146 |
| L expands / replaces | 18 / 92 | 18 / 91 |
| Different nonempty L sets with IR statements | 107 | 106 |
| Of those, base has a concrete allocation | 17 | 2 |
| Of those, two consecutive attribute loads | 53 | 52 |
| Located and source-verified statements | 626 | 626 |
| Initial callee slots with an open port | 572 | 570 |
| Initial callee slots with exact atoms | 51 | 6 |
| Initial callsites with a raw target | 41 | 3 |
| Locations in mixed frames | 4 | 2 |

The two operand predicates overlap. An open port can coexist with exact atoms. A verified source location establishes the address of a request, never the identity of its receiver. Three DiskCache generator expressions at lines 381, 486 and 1028 and a list comprehension at line 475 have no matching statement in the expected host. They account for three replacements and one abstention. No approximate address was substituted.

## First full-project experiment on package exports

Furl's package initializer imports public names from its same-named submodule. The class can therefore have the same short name as the submodule. Resolving that name only as a module prevents real allocations from reaching downstream method calls. An opt-in rule now checks the source definition, import sequence, export membership, source binding, importer and unmodified namespace. It contributes a positive class atom through the existing owned-write interface. Ambiguity and unsupported mutation cause refusal. The original open port and package tamper information remain available.

| Pyxis-LLM, full analysis, one run | Result |
|---|---:|
| Live owned package reads, each with two checked inputs | 161 |
| Reads whose result still carries an open port | 161 |
| Exact class invocations in statement storage | 161 |
| Distinct caller, callee, source-line triples in native and client views | 153 |
| Unique caller–callee pairs in their intersection | 31 |
| Direct proof-to-dispatch links in the existing link table | 0 |
| CPU seconds / elapsed solver seconds | 1,136.51 / 4,456.31 |
| Exhausted solver budget | No |

The 161 reads and the 161 invocations count different objects. The matching totals do not prove one-to-one causal links. The 153 triples collapse to 31 pairs and all refer to the same class. These are candidate supports. There is no controlled gain estimate in this single run. No provider-specific lift is credited. The experiment compares the same source and policy with the rule disabled and enabled, followed by static, routed and exhaustive descriptor verification. It keeps production, tests and library results separate.

## Reproduction and decision

* [Plan](POSITIVE_NOMINATION_PLAN.md) and [operands](nomination_sites.json) define the pre-seed audit. [Agreement](nomination_agreement.csv) and [counts](nomination_counts.csv) give all project and mode denominators.
* [Initial package check](package_preflight.json) preserves every supported site, graph coordinate, digest and run identifier in the small preflight. The trusted write remains reversible. Tests exercise withdrawal after late speculative evidence, ordinary imports and unsupported assignments.
* Run `python -m scripts.v31.fp_nominations` and `python -m scripts.v31.fp_package_preflight` to verify the public records offline. The matched performance analysis requires the completed paired runs.

**Decision** · Continue the bounded experiment. The first import result changes the availability of trusted operands. It does not justify scaling to unseen data.
