# Pyxis 3.1 M71 · Where selection helps

31 December 2026 · [630 call expressions](coupled_choices.json) · [Counts and subsets](coupled_choices.csv) · [Request lock](fixpoint_requests.json) · [Normalized decisions](fixpoint_decisions.json)

**DeepSeek found a witnessed target at 288 of 337 executed expressions, compared with 229 for the static policy.** The difference is +59 sites, or +17.51 percentage points. DiskCache and Furl account for 53 of those 59 net gains. The other four projects gain six together. These are upstream selections. A graph gain also requires a usable native anchor, admission, propagation and a caller–callee pair that was missing from the control. VerifyGate requires independent proof before exact support.

## 1. What was measured

The denominator comes from the 630 locked production call expressions. The annotated original and the stripped copy are parsed and compared after applying the same annotation stripper. Each call is linked by all four original coordinates. This locates 50 extended expressions missing from an older map that only retained the inner start position. The original bytecode observers are independent CPython profile and monitoring runs. Their twelve recorded digests match the earlier position study. Only passing phases enter the primary join. A caller or line match alone is insufficient.

The two observers agree on all 419 observed site–callee combinations in this panel. There are 337 sites with at least one target, including 40 with more than one, and 293 sites without any observed target. The latter provide no evidence of correctness or error. Top-20 means the original menu, up to 20 entries. The first-ranked option comes from its original score order. P0 uses the inherited-implementation count to break ties. The prompt displays an opaque ID sort. L1 denotes the first element of the validated model array, and L-set denotes any of up to three validated targets. The prompt requests a set, so L1 is an order diagnostic.

| Project | Requests | Observed sites | Menu has hit | Rank 1 | P0 | L1 | L-set | L-set gains / losses vs P0 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PyJWT | 4 | 3 | 3 | 0 | 0 | 2 | 2 | 2 / 0 |
| DiskCache | 103 | 82 | 82 | 48 | 48 | 78 | 78 | 34 / 4 |
| Arrow | 116 | 43 | 43 | 25 | 33 | 33 | 36 | 3 / 0 |
| WTForms | 97 | 92 | 74 | 64 | 64 | 64 | 65 | 5 / 4 |
| Furl | 47 | 39 | 37 | 15 | 15 | 38 | 38 | 23 / 0 |
| Mezzanine | 263 | 78 | 78 | 69 | 69 | 67 | 69 | 3 / 3 |
| **Dev-6** | **630** | **337** | **317** | **221** | **229** | **282** | **288** | **70 / 11** |
| Original anchors | 426 | 160 | 158 | 109 | 117 | 138 | 143 | 29 / 3 |
| Other three | 204 | 177 | 159 | 112 | 112 | 144 | 145 | 41 / 8 |
| Excluding Arrow | 514 | 294 | 274 | 196 | 196 | 249 | 252 | 67 / 11 |

At-least-one target recall is 94.07% for the menu, 67.95% for P0, 83.68% for L1 and 85.46% for L-set. The model gains over P0 in five projects and ties in one. The exact paired two-sided sign test on the five non-ties gives p = 0.0625. Leaving out one project yields +29 to +59 net sites. The six projects are development data. Results should not be extrapolated to unseen repositories.

## 2. Where the 20 menu misses come from

| Project | Missed expressions | Target absent from the displayed menu | L-set recovered |
| :--- | ---: | :--- | ---: |
| WTForms | 15 | tests.conftest.DummyField.gettext | 0 |
| WTForms | 2 | tests.conftest.DummyField.ngettext | 0 |
| WTForms | 1 | tests.common.DummyPostData.getlist | 0 |
| Furl | 1 | furl.furl.Query.load | 1 |
| Furl | 1 | furl.furl.Path.load | 1 |

WTForms tests supply objects with the expected translation and collection protocols. Their implementations live in fixtures. Production package indexing cannot make them production methods. Furl dispatches to component-specific loaders. DeepSeek returns both off-menu loader names. A third off-menu match is the WTForms fixture method tests.test_csrf.DummyCSRF.generate_csrf_token at a site where the menu already contains another witnessed target. The library-only policy suppresses any set that names an excluded symbol.

The menu covers 375 of 419 site–target combinations (89.50%). The model selects 516 target atoms, of which 300 are witnessed (58.14%). Among the 351 model selections made at sites with observations, 300 match (85.47%). Both figures are trace shares with different denominators. The 216 unmatched selections include ones on unexecuted paths. Complete observed target coverage occurs at 298 sites in the menu and 260 in the model sets.

## 3. First-answer agreement and order effects

| Subset | Nonempty replies | Agrees with rank 1 | Agrees with P0 | Agrees with first displayed |
| :--- | ---: | ---: | ---: | ---: |
| All | 480 | 365 (76.04%) | 384 (80.00%) | 319 (66.46%) |
| Single option | 266 | 266 | 266 | 266 |
| Two or more options | 214 | 99 (46.26%) | 118 (55.14%) | 53 (24.77%) |
| P0 differs from display | 167 | 77 | 95 | 30 |

The two orderings disagree at 222 of the 630 expressions. There is no randomized order intervention in this panel. Agreement can reflect shared name and receiver evidence. A causal estimate of position bias needs a separate matched order experiment.

| Comparison where the indicated choice misses but a menu alternative is observed | Eligible sites | Model answered | First returned hit | Any returned hit |
| :--- | ---: | ---: | ---: | ---: |
| Original rank 1 | 96 | 88 | 70 (72.92%) | 76 (79.17%) |
| P0 | 88 | 80 | 62 (70.45%) | 68 (77.27%) |
| Display first | 112 | 105 | 84 (75.00%) | 90 (80.36%) |

The percentages include declines and invalid sets as misses. Restricting to accepted singleton answers yields 68/80 on the original rank-one errors and 61/73 on P0 errors. The two Furl recoveries absent from the menu are outside this conditional slice.

## 4. Polymorphism and abstention

Of 630 decisions, 458 are singletons, eight pairs and fourteen triples. The other 150 include 104 explicit declines and 46 rejected responses. The model gives a compatible answer on 324 of 337 observed sites, of which 288 include a witnessed target. Of the 22 multi-target groups, 16 have direct observations. All 16 cover a witnessed target, compared with ten when retaining only the first element. Additional elements contribute 18 observed site–target pairs. The selection still misses some feasible alternatives.

Only two of the 104 explicit declines have expression witnesses, and one loses a P0 match. Eleven of 46 rejections have witnesses and four lose a P0 match. The remaining six losses occur among accepted sets. Missing observations alone do not prove that a refusal was correct. The explicit-refusal refill control in the solver matrix is the downstream test.

## 5. Reproduction

Run `python -m scripts.v31.fp_dev_menu` from a clean checkout with CPython 3.12. The check validates every question, offer list, static choice, displayed first ID and normalized decision, then rebuilds both observer summaries. To rejoin raw positions, stage the signed project inputs, masked trees and position captures, then run `python -m scripts.v31.fp_dev_menu --record POSITION_FOLDER`. This command writes the measurement files and performs no model calls. The public evidence contains the site IDs and matched target sets. The source and observer archives are separate.
