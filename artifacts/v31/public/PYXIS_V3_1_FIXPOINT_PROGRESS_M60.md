# Pyxis 3.1 research progress through Milestone 60

**31 December 2026 UTC · PythonStAn · Dev-6 · CPython 3.12.14**

**Keep the changes on the research branch and hold the 57-project run.** The new global solver finds 104 more witnessed production calls and 131 more exact-supported calls on the same six projects. The latest pilot also drops four Furl hits relative to the preceding native run. The solver reused the source choices recorded during the earlier DeepSeek campaign. A fresh model advantage under the integrated solver remains unmeasured.

The two most important numbers for the soundness decision are **716** and **10**. The current pilot closes 716 production coordinates, up from 669 after the earlier guard. Of the 60 specific coordinates that the guard reopened, ten have closed again. The difference comes from changes elsewhere in the set of closed predictions. The recovery gate remains open.

| Production metric | M48 replay | M50 replay | M57 split | M57 − M48 | Relative |
| :--- | ---: | ---: | ---: | ---: | ---: |
| Witnessed production hits | 774 | 882 | 878 | +104 | +13.44% |
| Exact-supported hits | 628 | 759 | 759 | +131 | +20.86% |
| Direct exports | 2,554 | 2,687 | 2,671 | +117 | +4.58% |
| Unwitnessed direct exports | 1,780 | 1,805 | 1,793 | +13 | +0.73% |
| Five-hop destinations with witnessed paths | 1,425 | 2,375 | 2,372 | +947 | +66.46% |
| Unwitnessed five-hop destinations | 4,559 | 3,731 | 3,648 | -911 | -19.98% |
| Direct recall | 54.82% | 62.46% | 62.18% | +7.37 pp | – |
| Direct witnessed share | 30.31% | 32.82% | 32.87% | +2.57 pp | – |
| Five-hop endpoint share | 25.40% | 39.61% | 40.12% | +14.72 pp | – |
| Five-hop witnessed-path share | 23.32% | 38.44% | 38.94% | +15.62 pp | – |

The denominator is 1,412 unique production caller–callee pairs observed across six repositories. The direct improvement consists of 116 newly recovered pairs and 12 lost pairs. Unwitnessed direct exports grew by 13 even as their fraction fell. The five-hop improvement reflects 911 fewer unwitnessed destinations. Runtime witnesses are incomplete, so an unwitnessed prediction remains unclassified.

The milestone numbers in this document are Git history numbers. The charter’s five work packages begin with the governance changes at M49. M42–48 had already been used for evidence and earlier controls.

## 1. How to read the experiments

Each project has four M50 runs and one M57 pilot. The 30 current runs have settled global publications, zero global budget exhaustions and zero local slices. The comparison also uses six archived M48 control outputs. The full source trees include tests. The production view removes an edge when either endpoint belongs to test code. The all-files view keeps both endpoints. Neither is an independently rebuilt library-only tree.

- **M48 replay** used the earlier global solver, the receiver-binding intervention and recorded DeepSeek choices. It is the historical point of comparison.
- **M50 B** runs the native global base. **H** adds static routed seeds. **S2** uses the recorded first-ranked static source selection. **M50 replay** uses recorded DeepSeek selections with the same native engine.
- **M57 split** reuses that source policy with the opt-in fixpoint plan, versioned provenance contexts, structural verification and the receiver proof. Each solver determines which open anchors are available. Equal decision tables do not guarantee equal admissions.
- The two M50 selectors are the cleanest available comparison of earlier selection policies. The new Pyxis-0 with inheritance tie resolution, the live Pyxis-LLM and the collapsed controls have a separate evaluation pending.

### Production endpoints

| Run | Observed | Hits | Exact hits | Exports | Unwitnessed | Recall | Witnessed share | Exports per hit |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| M48 · replay | 1,412 | 774 | 628 | 2,554 | 1,780 | 54.82% | 30.31% | 3.300 |
| M50 · B | 1,412 | 705 | 698 | 2,359 | 1,654 | 49.93% | 29.89% | 3.346 |
| M50 · H | 1,412 | 806 | 759 | 2,529 | 1,723 | 57.08% | 31.87% | 3.138 |
| M50 · S2 | 1,412 | 868 | 759 | 2,723 | 1,855 | 61.47% | 31.88% | 3.137 |
| M50 · replay | 1,412 | 882 | 759 | 2,687 | 1,805 | 62.46% | 32.82% | 3.046 |
| M57 · split | 1,412 | 878 | 759 | 2,671 | 1,793 | 62.18% | 32.87% | 3.042 |

### All files, including tests

| Run | Observed | Hits | Exact hits | Exports | Unwitnessed | Recall | Witnessed share | Exports per hit |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| M48 · replay | 5,009 | 2,657 | 2,396 | 6,506 | 3,849 | 53.04% | 40.84% | 2.449 |
| M50 · B | 5,009 | 2,050 | 2,043 | 5,644 | 3,594 | 40.93% | 36.32% | 2.753 |
| M50 · H | 5,009 | 2,813 | 2,640 | 6,619 | 3,806 | 56.16% | 42.50% | 2.353 |
| M50 · S2 | 5,009 | 2,861 | 2,640 | 6,798 | 3,937 | 57.12% | 42.09% | 2.376 |
| M50 · replay | 5,009 | 2,875 | 2,640 | 6,762 | 3,887 | 57.40% | 42.52% | 2.352 |
| M57 · split | 5,009 | 2,860 | 2,635 | 6,719 | 3,859 | 57.10% | 42.57% | 2.349 |

**What the comparison establishes.** M50 replay beats S2 by 14 witnessed production pairs while exporting 36 fewer pairs. Their exact-supported hits tie at 759. H also reaches 759. The gain from 628 to 759 is shared across these native treatments. It cannot be credited to a new model request or to a fresh verification contract.

M57 versus M50 replay loses four production hits and removes 12 unwitnessed direct exports. Across all files the pilot loses 15 hits and five exact hits. The two changes deserve separate investigation. M50 and M57 differ in several solver features, so the effect of the provenance bit alone still needs an isolated ablation.

## 2. Where production recall moved

| Project | Observed | M48 | B | H | S2 | M50 replay | M57 | New | Lost | Net | M57 recall |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PyJWT | 103 | 85 | 85 | 85 | 85 | 85 | 85 | 0 | 0 | +0 | 82.52% |
| DiskCache | 267 | 180 | 134 | 198 | 201 | 205 | 205 | 27 | 2 | +25 | 76.78% |
| Arrow | 170 | 87 | 97 | 97 | 101 | 104 | 104 | 17 | 0 | +17 | 61.18% |
| WTForms | 282 | 119 | 48 | 78 | 110 | 116 | 116 | 1 | 4 | -3 | 41.13% |
| Furl | 251 | 148 | 146 | 152 | 163 | 163 | 159 | 17 | 6 | +11 | 63.35% |
| Mezzanine | 339 | 155 | 195 | 196 | 208 | 209 | 209 | 54 | 0 | +54 | 61.65% |

| Project | Old exact hits | M57 exact hits | M57 exports | Unwitnessed | Δ unwitnessed | Witnessed share | Exports per hit |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PyJWT | 85 | 85 | 214 | 129 | -12 | 39.72% | 2.518 |
| DiskCache | 164 | 190 | 428 | 223 | -17 | 47.90% | 2.088 |
| Arrow | 67 | 97 | 290 | 186 | +5 | 35.86% | 2.788 |
| WTForms | 46 | 47 | 344 | 228 | -22 | 33.72% | 2.966 |
| Furl | 126 | 146 | 241 | 82 | -7 | 65.98% | 1.516 |
| Mezzanine | 140 | 194 | 1,154 | 945 | +66 | 18.11% | 5.522 |

**Mezzanine adds 54 net hits**, just over half the aggregate gain. DiskCache adds 25, Arrow 17 and Furl 11. PyJWT is unchanged. WTForms loses three despite gaining one exact-supported hit. In the transition from M50 replay to M57, all four net losses come from Furl.

### Sensitivity to the project mix

| Subset | Observed | Old hits | M57 hits | Δ hits | Δ exact | M57 recall | Direct share | Δ unwitnessed N5 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| All six | 1,412 | 774 | 878 | 104 | 131 | 62.18% | 32.87% | -911 |
| Without Arrow | 1,242 | 687 | 774 | 87 | 101 | 62.32% | 32.51% | -530 |
| Without Mezzanine | 1,073 | 619 | 669 | 50 | 77 | 62.35% | 44.10% | -1,341 |
| Original anchors | 760 | 390 | 472 | 82 | 104 | 62.11% | 28.01% | -133 |
| Other three | 652 | 384 | 406 | 22 | 27 | 62.27% | 41.18% | -778 |

The equal-project mean recall moves from 58.00% to 64.44%. Four projects improve, one ties and one falls. The median change is +14.0 hits per project. Leaving out any one project gives a gain of 50 to 107 hits. A two-sided exact sign-flip check on the sum of the six paired hit differences gives p = 0.1250 across 64 assignments. This is descriptive, with no adjustment for exploratory comparisons. The six projects are development data. No held-out generalization claim follows.

## 3. Longer paths and the cost of extra edges

Each observed caller is a starting point. We traverse up to the indicated depth, then exclude the caller itself and its already observed one-hop destinations from both answer sets. Counts are distinct start–destination pairs. A destination match requires an endpoint in the observed graph. A stricter supported path requires that every edge on some predicted path was observed. An exact-supported path additionally requires exact support for each of those edges. These are graph paths assembled from finite traces, without a claim that the entire path ran in one stack.

| Depth · run | Observed | Predicted | Matched | Supported | Exact path | Unwitnessed | Endpoint share | Supported share | Supported recall |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 3 · M48 · replay | 3,775 | 4,144 | 1,108 | 1,089 | 888 | 3,036 | 26.74% | 26.28% | 28.85% |
| 3 · M50 · B | 3,775 | 3,438 | 1,216 | 1,213 | 1,208 | 2,222 | 35.37% | 35.28% | 32.13% |
| 3 · M50 · H | 3,775 | 4,094 | 1,535 | 1,529 | 1,497 | 2,559 | 37.49% | 37.35% | 40.50% |
| 3 · M50 · S2 | 3,775 | 4,556 | 1,670 | 1,659 | 1,497 | 2,886 | 36.65% | 36.41% | 43.95% |
| 3 · M50 · replay | 3,775 | 4,523 | 1,726 | 1,712 | 1,497 | 2,797 | 38.16% | 37.85% | 45.35% |
| 3 · M57 · split | 3,775 | 4,519 | 1,723 | 1,709 | 1,497 | 2,796 | 38.13% | 37.82% | 45.27% |
| 5 · M48 · replay | 6,185 | 6,111 | 1,552 | 1,425 | 1,138 | 4,559 | 25.40% | 23.32% | 23.04% |
| 5 · M50 · B | 6,185 | 4,481 | 1,643 | 1,623 | 1,614 | 2,838 | 36.67% | 36.22% | 26.24% |
| 5 · M50 · H | 6,185 | 5,481 | 2,127 | 2,094 | 2,054 | 3,354 | 38.81% | 38.20% | 33.86% |
| 5 · M50 · S2 | 6,185 | 6,414 | 2,430 | 2,320 | 2,054 | 3,984 | 37.89% | 36.17% | 37.51% |
| 5 · M50 · replay | 6,185 | 6,178 | 2,447 | 2,375 | 2,054 | 3,731 | 39.61% | 38.44% | 38.40% |
| 5 · M57 · split | 6,185 | 6,092 | 2,444 | 2,372 | 2,054 | 3,648 | 40.12% | 38.94% | 38.35% |

| Production | Old unwitnessed | M50 | M57 | Δ vs old | M57 supported | M57 predicted | Endpoint share | Supported share |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PyJWT | 393 | 324 | 324 | -69 | 161 | 485 | 33.20% | 33.20% |
| DiskCache | 1,668 | 1,006 | 1,000 | -668 | 825 | 1,836 | 45.53% | 44.93% |
| Arrow | 743 | 362 | 362 | -381 | 117 | 479 | 24.43% | 24.43% |
| WTForms | 289 | 249 | 248 | -41 | 50 | 299 | 17.06% | 16.72% |
| Furl | 726 | 545 | 544 | -182 | 528 | 1,107 | 50.86% | 47.70% |
| Mezzanine | 740 | 1,245 | 1,170 | +430 | 691 | 1,886 | 37.96% | 36.64% |

The aggregate hides an exception. Mezzanine adds 430 unwitnessed destinations over the historical run. DiskCache removes 668 and Arrow removes 381. Moving from M50 to M57 cuts 83 unwitnessed destinations, 75 of them in Mezzanine, at the cost of three supported destinations. This is a reason to inspect the actual changed paths before attributing the improvement to any one mechanism.

### All-files five-hop comparison

| Run | Observed | Predicted | Matched | Supported | Exact path | Unwitnessed | Supported share |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| M48 · replay | 37,001 | 27,332 | 7,975 | 7,174 | 6,118 | 19,357 | 26.25% |
| M50 · B | 37,001 | 13,867 | 4,886 | 4,761 | 4,747 | 8,981 | 34.33% |
| M50 · H | 37,001 | 22,880 | 9,688 | 9,497 | 8,956 | 13,192 | 41.51% |
| M50 · S2 | 37,001 | 25,128 | 10,220 | 9,758 | 8,956 | 14,908 | 38.83% |
| M50 · replay | 37,001 | 24,287 | 10,316 | 9,964 | 8,956 | 13,971 | 41.03% |
| M57 · split | 37,001 | 23,996 | 10,189 | 9,839 | 8,884 | 13,807 | 41.00% |

## 4. Runtime inclusion and exit safety

Two separate CPython processes recorded profile and monitoring observations for each project. The main audit uses only coordinates and type labels agreed on in passing test-call phases. It excludes collection, setup, teardown and failed calls. The observer runs are paired measurements of the same tests, so the counts below are per project, without doubling them.

| Project | Collected | Passed | Failed | Other | Coordinates | Covered | Closed | Raw flags | Residual | Exits | Dead | Digest matches |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PyJWT | 250 | 248 | 0 | 2 | 1,873 | 1,255 | 483 | 0 | 0 | 340 | 0 | 2/2 |
| DiskCache | 243 | 243 | 0 | 0 | 2,447 | 1,246 | 477 | 0 | 0 | 499 | 0 | 2/2 |
| Arrow | 1,841 | 1,839 | 0 | 2 | 2,834 | 1,468 | 786 | 0 | 0 | 803 | 0 | 2/2 |
| WTForms | 340 | 340 | 0 | 0 | 2,090 | 1,107 | 496 | 29 | 0 | 521 | 0 | 2/2 |
| Furl | 77 | 74 | 3 | 0 | 939 | 580 | 231 | 2 | 2 | 203 | 0 | 2/2 |
| Mezzanine | 89 | 84 | 1 | 4 | 2,051 | 709 | 347 | 10 | 0 | 376 | 0 | 1/2 |
| Total | 2,840 | 2,828 | 4 | 8 | 12,234 | 6,365 | 2,820 | 41 | 2 | 2,742 | 0 | 11/12 |

The twelve accepted captures match the earlier interpreter versions, observer modes, pytest versions, outcomes and collection sizes. Removing the extra identity fields reproduces eleven historical raw digests. Mezzanine monitoring differs. Its fresh observations enter the comparison with the other observer under the same intersection rule. PyJWT needed a repeat capture to restore comparable test outcomes. Three Furl cases involving host, network location and URL normalization and one Mezzanine thumbnail case failed in the project suites. These are distinct from the analyzer test suite.

Raw flags compare concrete labels to inferred types. Residual flags remain after checking the observed class object or the file binding. No blanket exception is made for a metaclass suffix. A closed prediction is one with a nonempty type set and no marked open boundary. “Covered” counts sites with usable labels and a nonempty prediction. Open misses are places where known alternatives fail to cover all observations but unknown alternatives are still possible.

| View · replay | Sites | Covered | Coverage | Closed | Raw flags | Residual | Fully included | Open misses | Exits | Dead |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Production · Earlier | 5,698 | 2,378 | 41.73% | 729 | 11 | 6 | 1,891 | 481 | 1,088 | 0 |
| Production · Guarded | 5,698 | 2,457 | 43.12% | 669 | 5 | 0 | 1,953 | 504 | 1,088 | 0 |
| Production · M50 | 5,698 | 2,566 | 45.03% | 669 | 5 | 0 | 2,088 | 478 | 1,088 | 0 |
| Production · M57 | 5,698 | 2,578 | 45.24% | 716 | 5 | 0 | 2,102 | 476 | 1,088 | 0 |
| All · Earlier | 12,234 | 5,958 | 48.70% | 2,850 | 49 | 8 | 5,330 | 620 | 2,742 | 0 |
| All · Guarded | 12,234 | 6,066 | 49.58% | 2,747 | 41 | 2 | 5,396 | 668 | 2,742 | 0 |
| All · M50 | 12,234 | 6,346 | 51.87% | 2,747 | 41 | 2 | 5,696 | 648 | 2,742 | 0 |
| All · M57 | 12,234 | 6,365 | 52.03% | 2,820 | 41 | 2 | 5,716 | 647 | 2,742 | 0 |

### What happened to the original 60 production coordinates

| Project | Earlier | Guarded | M57 | Δ vs guard | Original losses | Reclosed | Still open | Absent | Residual | Dead |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PyJWT | 64 | 51 | 68 | +17 | 13 | 9 | 4 | 0 | 0 | 0 |
| DiskCache | 180 | 162 | 167 | +5 | 18 | 0 | 17 | 1 | 0 | 0 |
| Arrow | 69 | 58 | 65 | +7 | 11 | 1 | 10 | 0 | 0 | 0 |
| WTForms | 152 | 144 | 147 | +3 | 8 | 0 | 7 | 1 | 0 | 0 |
| Furl | 65 | 58 | 65 | +7 | 7 | 0 | 6 | 1 | 0 | 0 |
| Mezzanine | 199 | 196 | 204 | +8 | 3 | 0 | 3 | 0 | 0 | 0 |
| Total | 729 | 669 | 716 | +47 | 60 | 10 | 47 | 3 | 0 | 0 |

The pilot recovers **10/60 (16.67%)** of the original production coordinates. Another 47 remain open and three have no prediction. The net count of 716 is 13 short of the earlier 729. Across all files 14 of 103 original losses reclose, 85 remain open and 4 are absent. Reapplying the historical permissive publication rule would yield 765 production closures. Those extra claims lack the required support and are excluded from the result.

### Six concrete production sites from the earlier audit

The charter describes five binding examples and lists the WTForms protocol separately. The paired replay finds six affected production coordinates. The table shows what the actual client can currently claim.

| Coordinate | Earlier prediction | M57 known alternatives, abbreviated | Boundary |
| :--- | ---: | ---: | ---: |
| Cache._sql · self | str | Cache | Open |
| Arrow.__getattr__ · self | str | Arrow and a subclass | Open |
| Arrow._get_frames · cls | Arrow instance | type[Arrow] and a subclass object | Open |
| DateTimeParser._generate_choice_re · choices | DateTimeParser | tuple only | Open |
| BaseForm.__contains__ · name | list | str | Open |
| furl.__unicode__ · self | str | No separate prediction for this alias | Absent |

**Safety is ahead of closure.** Four rows now include the expected kind of argument. The parser still lacks observed list and dictionary-view alternatives. The alias lacks an independent type record. None of these six rows is a recovered closed prediction. This explains why the zero production residual count alone cannot establish full recovery.

Two test-local Furl class objects still carry a lexical spelling discrepancy. CPython reports a name starting with "test_furl" while the prediction starts with "tests.test_furl". Both are named tester inside test_interface, once under TestFragmentCompositionInterface and once under TestQueryCompositionInterface. The strict auditor keeps these two flags. The all-files gate therefore remains open. The next check must establish the defining file and lexical owner independently before accepting any alias.

## 5. Work performed and where seeds stop

The table reports process CPU seconds for the global solve harness. Timings include preparation of its agent and extraction of outputs. The workers ran concurrently with other experiments and were not randomized timing trials. Wall time is the sum of solver durations, not elapsed campaign time.

| Run | CPU s | Median CPU s | Max CPU s | Sum wall s | Seed rows | Native accepts | Source rows | At raw site |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| M50 · B | 337.2 | 49.6 | 115.3 | 1874.3 | 0 | 0 | 0 | 0 |
| M50 · H | 428.2 | 68.1 | 123.2 | 2402.8 | 1,200 | 225 | 0 | 0 |
| M50 · S2 | 454.3 | 72.6 | 136.8 | 2642.8 | 1,200 | 427 | 244 | 229 |
| M50 · replay | 466.8 | 67.1 | 154.8 | 2658.2 | 1,200 | 386 | 194 | 189 |
| M57 · split | 393.5 | 57.6 | 129.9 | 598.7 | 1,200 | 382 | 194 | 189 |

| M57 · project | Files | IR statements | Eligible frames | Speculative | Mixed | Routes | Stage 1 queries | Kept | Receiver proofs |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PyJWT | 27 | 13,429 | 38 | 37 | 4 | 254 | 199 | 4 | 10 |
| DiskCache | 36 | 28,787 | 131 | 69 | 1 | 251 | 492 | 10 | 0 |
| Arrow | 22 | 70,785 | 88 | 58 | 6 | 182 | 464 | 2 | 1 |
| WTForms | 76 | 19,498 | 81 | 47 | 1 | 110 | 505 | 5 | 3 |
| Furl | 9 | 20,262 | 52 | 27 | 0 | 114 | 344 | 11 | 0 |
| Mezzanine | 196 | 38,278 | 117 | 85 | 5 | 399 | 1,101 | 12 | 0 |
| Total | 366 | 191,039 | 507 | 323 | 17 | 1,310 | 3,105 | 44 | 14 |

Of 194 recorded source proposals matched in the M57 pilot, 189 have a corresponding raw target at the same IR statement (97.42%). A matching edge may already have independent support. It does not establish an additional observed pair. The full injector also processes static fallback requests, which explains the different totals for native admissions and matched source rows. The 17 mixed frames identify places where the two provenance contexts can actually separate callers. A kept structural hypothesis is an intermediate result. It does not count as an extra exact-supported edge. The pilot used no newly generated class envelopes or semantic roles.

## 6. Selector evidence and the next live evaluation

### Historical controls on matched ambiguous sites

M45–48 matched each of 366 scheduled requests to a source expression. There were 236 ambiguous menus. The runtime comparison was restricted to the exact expression, avoiding accidental credit for another call from the same function.

| Selector | Exact expression matches / 236 | Rate | Outside Arrow / 213 | Rate | Global hits | Exact hits |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| First static rank | 46 | 19.49% | 45 | 21.13% | 756 | 628 |
| Inheritance tie rule | 54 | 22.88% | 45 | 21.13% | 760 | 628 |
| Earlier DeepSeek | 114 | 48.31% | 105 | 49.30% | 774 | 628 |

The earlier model leads the inheritance control by 60 exact-expression matches and 14 production graph hits, with zero exact-hit advantage. The inheritance rule was designed after examining Arrow. Across 17 Arrow sites it recovered the model’s choices. The original dispatch stress test gave 2,494 matches in 2,720 equally weighted class cases, but only two matches in 34 English-default cases. Receiver frequencies matter.

### M59 source directory

| Project | Sites | Multiple choices | Fixtures only | Extra fixture names | Production overflow | Tie changes |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| PyJWT | 4 | 4 | 0 | 0 | 0 | 0 |
| DiskCache | 103 | 64 | 0 | 0 | 0 | 0 |
| Arrow | 116 | 23 | 0 | 0 | 0 | 19 |
| WTForms | 97 | 53 | 1 | 41 | 0 | 0 |
| Furl | 47 | 37 | 4 | 0 | 0 | 0 |
| Mezzanine | 263 | 111 | 0 | 0 | 3 | 3 |
| Total | 630 | 292 | 5 | 41 | 3 | 22 |

The new directory has 625 menus with a production candidate and five fixture-only menus. It differs from the older 366-site panel. Fixture names make the missing WTForms implementations discoverable. This has three further tests before it counts as a recovered edge. The selector must choose a compatible symbol, the solver must admit and publish it, and the publication must match an observation. Fixture-only successes do not increase production recall.

## 7. Test, inference and budget ledger

- The clean M58 checkout passed **4,825 tests**, up 262 from the M41 total of 4,563. The two skipped adapter tests require independently staged DyPyBench PASS inputs. The golden probe assertions remain in force. The boundary audit passed 468 files.
- The clean replay reproduced the earlier 756, 760 and 774 direct hit counts. The M59 change passed 521 focused tests, including 13 prompt and accounting tests. Focused and full counts overlap and must not be added together.
- The collapsed control passed four pairing tests. They check that identical proposals reach admission, the single-layer rederivation is real, and a later protected run reproduces its answer. Benchmark-level safety separation is pending.

| Provider measure through this snapshot | Value |
| :--- | ---: |
| Provider attempts, historical / new | 1,500 / 0 |
| Complete / truncated | 1,492 / 8 (0.53% truncated) |
| Input / output tokens | 1,263,342 / 118,021 |
| Input cache hits | 417,253 (33.03%) |
| Estimated historical charges | $0.199572729 |
| Historical conservative charge bound | $0.397955418 |
| Reserved for unavailable earlier accounting | $30.00 |
| Combined hard limit | $50.00 |
| Conservative headroom | $19.602044582 |
| Review interval | $3.00 |

The reserve is a safeguard against unknown earlier usage. Estimated charges come from reported token usage and the saved rate table. They are separate from an invoice or a provider balance. The live targets are at least 55% input-cache reuse, compact structured output, zero truncations and logged tail latency. Historical usage does not establish that these targets have been reached.

## 8. Promotion decision and next work

| Requirement | Current evidence | Decision |
| :--- | ---: | ---: |
| Production closed-type and exit safety | 0 residual closed flags and 0 / 1,088 dead exits | Pass on these observations |
| All-files safety | 2 residual Furl tester flags and 0 / 2,742 dead exits | Open |
| Restore the original coordinates | 10 of 60 reclosed, 47 open and 3 absent | Open |
| Native graph improvement | 104 additional direct hits and 131 more exact hits vs historical replay | Observed |
| Marginal exact lift vs strong static | M50 replay and S2 tie at 759. New integrated arms pending | Unproven |
| Lower graph cost at both depths | Higher direct share but 13 additional unwitnessed direct pairs | Mixed |
| DynMicro-160 | Historical 504 TP, 8 FP, 0 FN, 99.21% whole-graph F1. Static tie | Fresh runs pending |
| Negative reachability and collapsed safety | Paired control tested only on fixtures | Unproven |
| 57 projects and unseen cohorts | Conditional on the preceding checks | Held |

### Work in priority order

1. Check Furl lexical class identity against a file-backed witness and trace the four lost Furl graph hits. Improve alias and argument evidence. Keep unsupported types open.
2. Run an identical-source, identical-budget matrix for B, U, Pyxis-0, Pyxis-LLM, both collapsed controls and three component removals. Require equal proposal receipts before comparing collapsed and protected results.
3. Recheck all six CPython projects and DynMicro-160 with local refinement, verification and conditional seeding enabled together. Measure new exact support, abstentions, held-out transfer, direct and five-hop witnessed shares, and false silences. A missed result due to a solver cutoff must be separated from a missing or rejected model proposal.
4. Promote only if the integrated comparison meets safety, exact lift, recall and precision requirements. Preserve negative results and defer the 57-project run if any gate remains unmet.

## 9. Sources and reproduction

This is a dated research checkpoint. The immutable comparison inputs precede the next live requests. All project counts use distinct pairs within a project and are added across projects. Results can be checked with the published aggregates without API access.

- [M60 aggregate measurements](fixpoint_m60.json) and [M59 planning directory](fixpoint_directory.json)
- [Earlier matched direct counts](inheritance_direct.csv), [longer paths](inheritance_indirect.csv) and [exact-position audit](position_scores.csv)
- [Earlier runtime cases](runtime_witness_sites.csv), [metaclass audit](class_identity.csv) and [prior progress report](PYXIS_V3_1_PROGRESS_2026_12_31.md)
- [Cost ledger](../../api_cost_ledger.csv), [research notebook](../../RESEARCH_NOTEBOOK.md) and [trust boundary ledger](../../TCB_DECOUPLING_LEDGER.md)
- [Source checkpoint before this report](https://github.com/lkgv/PythonStAn/tree/d7571cd347cf6024a79f19a2389d4f50e301b03f) and the separate [Pyxis 2](https://github.com/lkgv/PythonStAn/tree/pyxis-2) and [Pyxis 3](https://github.com/lkgv/PythonStAn/tree/pyxis-3) histories.

From the pyxis-3.1 repository root, use the following commands to validate counts and re-render the document.

~~~bash
python -m scripts.v31.fp_progress
python -m scripts.v31.fp_snapshot_report
~~~

The first command checks arithmetic, set bounds and historical baselines. The second produces this Markdown from the published files. Full native replay also requires the pinned projects and observer outputs. The public snapshot omits raw test traces, private response envelopes and credentials.
