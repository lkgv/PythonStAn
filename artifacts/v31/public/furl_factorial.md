# Furl dispatch and the overlap of supported destinations

Choosing Fragment.remove on line 1402 added one observed direct edge in the global reversals. In each direction the count of supported indirect production destinations stayed fixed with all eligible receiver requests on. Suppressing the method request at line 997 in one original static run left 16 destinations, only one fewer. This led us to inspect the two other setter requests. Both selectors had proposed all three methods.

For this post-hoc diagnostic we made a graph prediction using existing coarse global results, adding or removing the three setter links and the chosen Fragment.remove link in a copy of the supported graph. It predicts the number of distinct destinations up to five supported hops from furl.remove, excluding itself and destinations it called directly in the observations. These predictions were recorded before running the additional 24 experiments. They use development-set graph labels for explanation and are never sent to the selector, scheduler or solver.

| Requested receivers F P Q | Static background, static choice | Static background, model choice | Model background, static choice | Model background, model choice |
|---|---:|---:|---:|---:|
| 000 | 3 | 17 | 19 | 20 |
| 001 | 8 | 17 | 19 | 20 |
| 010 | 12 | 17 | 19 | 20 |
| 011 | 16 | 17 | 19 | 20 |
| 100 | 14 | 17 | 20 | 20 |
| 101 | 16 | 17 | 20 | 20 |
| 110 | 16 | 17 | 20 | 20 |
| 111 | 17 | 17 | 20 | 20 |

F, P and Q are ordinary optional method-binding requests on calls to Fragment.load, Path.load and Query.load from the associated composition interface's setter. A zero preserves the original proposal and only omits the adapter's receiver request. Gates remain active in every run. Both selector backgrounds apply all the ordinary coarse requests at unrelated sites. Each cell uses a fresh solve with no local refinement or reuses the identical global treatment. Verify identical accepted offers across all receiver masks and exactly one changed decision across target choices.

The two backgrounds times two choices times eight masks give 32 direct analyzer runs. Eight cells (011 and 111) come from the original global analyses and two earlier interventions. At the time of this design the four 111 results and the original static 011 result were known. Keep the prospective 24 separate. Record all deviations in the actual destination set, other graph rows and type output. Include direct coverage, volume, exact support and reachable counts in both project views. No dynamic evidence is available here for type inclusion. Negative reachability results must include the count of remaining negative decisions.

This is a controlled development case. Shared graph edges can come from incompatible program contexts. An observed path score cannot certify feasibility, reachability of a concrete sink or universal preference for a selector.
