# Study B supplement for the All-9 Scan comparison

The earlier [286-cell design](scale3_s6b_design.json) includes Scan only for the three scale projects. A later request calls for the corresponding All-9 comparison. This supplement adds exactly 12 previously unmeasured treatments. It leaves that registration, the solver and the original result tables intact.

* Run one Scan treatment per Dev-6 project for each of the full and library builds, at K = 200. Reuse the corresponding Study B unassisted B schedule baseline byte for byte. B copies do not count as new treatments.
* Use the original Stage 1 bounds. Keep L's seeds, roles and non-property requests. Replace property directions with the existing static enumeration switch. Use only cached answers. No new requests, cost or holdouts.
* The adapter extends the validation allowlist for Scan and supplies a separate finite manifest. All solver code, policy builders, host alignment, type measurement and scoring definitions stay fixed. Each cell starts a new interpreter.
* Join the 12 Scan runs to the original six panel Scan results and their matched L arms. Verify proposal equality outside property directions, timing, independent score reproduction and paired differences before computing totals.
* Use the library production view for the primary comparison. Report full production and all-files results separately. Count repeated checks and distinct sites separately. Count final two-hop writes by proof owner. Include contract CPU, graph exports, witnessed hits and Joint, including gross gains and losses. Keep masked-project truths and request bodies private.
* The supplemental comparison is exploratory. It does not retroactively expand the original pre-inference experiment.

The [extension lock](scale3_s6bx_design.json) binds the protocol, signed Study B revision, adapter, input digests and finite list of cells.

## Instrumentation revision

The initial adapter digest `d656befeb49865be21383d095903e5c34ecec373978b2ed5bad64418781e11d5` preceded an architecture check. That check rejected its process launcher. No cells ran under it. The replacement uses a fresh Python multiprocessing interpreter per treatment. User CPU, system CPU and peak resident memory come from process resource usage immediately following the last receipt. These exclude teardown. The in-solver verification clocks and experiment design are unchanged. The Study C instrumentation is activated only in Study C.
