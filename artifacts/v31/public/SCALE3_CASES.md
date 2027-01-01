# Scale-3 · Review of 18 preselected decisions

The [request lock](scale3_request_lock.json) fixed six cases per project before inference. Within each category we took the first request hashes in sorted order. Each project contributed two seed offers, two composite receiver questions, one role batch and one other contract. No case was replaced. These small counts diagnose behavior and cannot estimate prevalence.

I checked each submitted system instruction, shared directory, individual question and raw reply against the request, answer and decoded decision hashes. The system and directory use the registration's canonical JSON hashes. The reply uses a hash of the literal text. The first audit attempt compared the two hash encodings incorrectly. I corrected the checker before extracting the sample and verified all 18 without changing the journal.

For each decision I inspected the associated calls and scope effects in both independent builds. The eight arms are P0, L, NoV, −V, −O, −A, Uniform and Scan at K = 200. **2 of 36** case/build comparisons change the set of exported pairs in scope, and **0** change scope pairs with exact support. A changed scope can contain several affected sites. The choice at the highlighted expression cannot take credit for a whole-scope effect.

## Reading the records

Each request prefix identifies a private transcript. The public decision file preserves checked hashes and structured choices without serializing the original prompts or raw replies. The comparator is −O for seeds, −A for roles and −V for contracts. A claim entering the plan does not establish that the solver checked it. Built-ins can receive exact support without earning a project hit.

The table for each project shows the control and L in that order. Visits and eligible descriptors cover the associated scopes. Site hits require an aligned expression and observed target. A dash marks an expression without a project witness or a task without a single call site. Changes in ordinary and joint pairs are additions and losses relative to the named comparator.

## Supervisor

| Case | Build | Control | Decision or route | Visits / eligible | Site hits | Pairs | Joint |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | full | -O | placed → empty | 0 → 0 / 26 | – | +0 / −4 | +0 / −0 |
| 1 | library | -O | placed → empty | 0 → 0 / 26 | – | +0 / −4 | +0 / −0 |
| 2 | full | -O | cap → cap | 0 → 0 / 0 | 0 → 0 | +0 / −0 | +0 / −0 |
| 2 | library | -O | cap → cap | 0 → 0 / 0 | 0 → 0 | +0 / −0 | +0 / −0 |
| 3 | full | -V | request | 0 → 0 / 25 | – | +0 / −0 | +0 / −0 |
| 3 | library | -V | request | 0 → 0 / 25 | – | +0 / −0 | +0 / −0 |
| 4 | full | -V | request | 0 → 0 / 0 | – | +0 / −0 | +0 / −0 |
| 4 | library | -V | request | 0 → 0 / 0 | – | +0 / −0 | +0 / −0 |
| 5 | full | -A | roles | 0 → 0 / 5 | – | +0 / −0 | +0 / −0 |
| 5 | library | -A | roles | 0 → 0 / 5 | – | +0 / −0 | +0 / −0 |
| 6 | full | -V | abstain | 0 → 0 / 0 | – | +0 / −0 | +0 / −0 |
| 6 | library | -V | abstain | 0 → 0 / 0 | – | +0 / −0 | +0 / −0 |

**1. UnixStreamSocketConfig.create_and_bind · 229** · `0010eb01544a`

The receiver comes from the standard socket constructor. The only menu entry is a repository dispatcher. L abstains. The −O arm exports the dispatcher speculatively. L drops that target and three other scope pairs in each build. Only the dispatcher sits at this expression. There is no project witness here.

**2. _MeldElementInterface.fillmeldhtmlform · 344** · `0049cd44d1d9`

The value follows a call to findmeld and a check for None. Both selectors pick the same findall method. It agrees with the observed target at this expression. The seed list is already full with 200 atoms in both builds, so neither pick reaches this statement. The local scheduling cap measures a different resource.

**3. deferring_http_channel.refill_buffer · 310** · `007688e049a6`

The supplied ancestor constructor allocates a FIFO. The single pop nomination matches that initialization. Both builds reject two visits at order@107. The target remains speculative in L and −V. No exact edge appears, and this occurrence has no witness. Other scope exports differ from P0 in library mode only.

**4. Subprocess.spawn · 176** · `0161d35a94fe`

The model names all three displayed make_dispatchers implementations. The receiver comes from the config parameter. A finite list of implementations cannot establish closure of that argument. The first recorded stop in both builds is order@107 on two visits. No site target survives.

**5. Controller and templating batch · 8 scopes** · `023b10a4f55a`

Two initializers receive builder roles, the shutdown path a router role and the serialization exception a sink role. The other four scopes keep their default. All five eligible descriptors remain outside the visited set for L and −A in both builds. Both export one scope pair with joint support.

**6. DefaultControllerPlugin.do_tail · result** · `0011cde422c8`

The method has bare returns and a path through a helper. Constructing a handler or listener inside that helper gives no evidence that the outer method returns either. The model abstains. Both builds retain three joint scope pairs with no change against −V.

## Lektor

| Case | Build | Control | Decision or route | Visits / eligible | Site hits | Pairs | Joint |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | full | -O | cap → cap | 0 → 0 / 3 | 0 → 0 | +0 / −0 | +0 / −0 |
| 1 | library | -O | cap → cap | 0 → 0 / 3 | 0 → 0 | +0 / −0 | +0 / −0 |
| 2 | full | -O | no_unique_open → empty | 0 → 0 / 6 | – | +0 / −0 | +0 / −0 |
| 2 | library | -O | cap → empty | 0 → 0 / 7 | – | +0 / −0 | +0 / −0 |
| 3 | full | -V | request | 0 → 0 / 8 | – | +0 / −0 | +0 / −0 |
| 3 | library | -V | request | 0 → 0 / 8 | – | +0 / −0 | +0 / −0 |
| 4 | full | -V | abstain | 2 → 2 / 22 | – | +0 / −0 | +0 / −0 |
| 4 | library | -V | abstain | 3 → 3 / 22 | – | +0 / −0 | +0 / −0 |
| 5 | full | -A | roles | 1 → 1 / 65 | – | +0 / −0 | +0 / −0 |
| 5 | library | -A | roles | 1 → 1 / 65 | – | +0 / −0 | +0 / −0 |
| 6 | full | -V | abstain | 0 → 0 / 6 | – | +0 / −0 | +0 / −0 |
| 6 | library | -V | abstain | 0 → 0 / 6 | – | +0 / −0 | +0 / −0 |

**1. siblings_resolver · 480** · `0009c3619703`

Both selectors nominate Page.get_siblings for the node parameter, agreeing with the observed expression. All 200 seed slots are occupied in both builds. Neither arm exports the pair. None of the three eligible descriptors in this scope is visited at K = 200.

**2. _NameDescriptor.__get__ · 39** · `00528e7854ea`

The receiver is the class name. The menu offers an endswith method on a project expression. L abstains. In −O the selected method has no unique open anchor on the full build and meets the seed cap on the library build. Neither graph records this project target.

**3. BuildProgram.declare_artifact · 102** · `01e6a4872cdf`

The field initializer creates a list. The model names builtins.list.append. The query enters the plan, with no directed visit recorded at this site. Even NoV already has native and exported exact support for the built-in. It earns no new project pair or two-hop proof.

**4. Databags.get_bag · 44** · `06e34f93bebf`

The constructor creates a dictionary. Several project methods share the get name. The model abstains and the baseline already supplies the built-in dict.get. Relative to −V there is no site or scope change in either build.

**5. Query and configuration batch · 8 scopes** · `0067ee36d060`

The configuration builder and two clone-mutating methods get builder roles. The fallback label getter is marked as a sink. L and −A each visit one of 65 eligible descriptors per build. Both export 11 scope pairs, seven with joint support. Their advantage over P0 on ordinary pairs persists without semantic scheduling.

**6. Pagination.for_page · config** · `0962523304cf`

An argument supplies the pagination configuration. Several assignments with the same spelling elsewhere describe unrelated objects. The model withholds a class set. Both builds retain two joint scope pairs and match −V.

## Celery

| Case | Build | Control | Decision or route | Visits / eligible | Site hits | Pairs | Joint |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | full | -O | cap → empty | 0 → 0 / 24 | – | +0 / −0 | +0 / −0 |
| 1 | library | -O | cap → empty | 0 → 0 / 24 | – | +0 / −0 | +0 / −0 |
| 2 | full | -O | cap → empty | 0 → 0 / 7 | – | +0 / −0 | +0 / −0 |
| 2 | library | -O | cap → empty | 0 → 0 / 7 | – | +0 / −0 | +0 / −0 |
| 3 | full | -V | request | 0 → 0 / 5 | 0 → 0 | +0 / −0 | +0 / −0 |
| 3 | library | -V | request | 0 → 0 / 5 | 0 → 0 | +0 / −0 | +0 / −0 |
| 4 | full | -V | request | 0 → 0 / 0 | – | +0 / −0 | +0 / −0 |
| 4 | library | -V | request | 0 → 0 / 0 | – | +0 / −0 | +0 / −0 |
| 5 | full | -A | roles | 0 → 0 / 26 | – | +0 / −0 | +0 / −0 |
| 5 | library | -A | roles | 0 → 0 / 26 | – | +0 / −0 | +0 / −0 |
| 6 | full | -V | abstain | 1 → 1 / 12 | – | +0 / −0 | +0 / −0 |
| 6 | library | -V | abstain | 1 → 1 / 12 | – | +0 / −0 | +0 / −0 |

**1. Rdb.get_avail_port · 96** · `000feee8aefc`

The socket constructor identifies an external receiver. L declines the task-binding method suggested by the static menu. Both −O builds are already at 200 seed atoms here. Neither exports a target at this site.

**2. reset_state · 37** · `0035e576d0f9`

The menu lists nine clear methods and shows no assignment for the receiver. The source binds the name to a weak set. L abstains. The static choice is State.clear and both −O builds have exhausted seed capacity. No scope pair changes.

**3. Polaroid.capture · 60** · `003f9588f185`

State.freeze_while agrees with the observed expression. The nomination reaches the query plan in both builds, but no directed property check is recorded at the statement. The initializer accepts the state as a parameter. Neither the nomination nor that assignment certifies the receiver. No site edge appears.

**4. AMQP.as_task_v1 · 260** · `00e5acfeaac9`

The nomination is Celery.now on an app field initialized from an argument. The envelope check stops at _writes@49 twice per build. It requires a single store in the expected initializer. The method remains speculative in both L and −V, with no witness for this occurrence.

**5. Event processing batch · 8 scopes** · `009cb5523c9b`

The forwarder receives a wrapper role, a callable mapping a router role and the sorted task list a sink role. Neither L nor −A visits any of the 26 eligible descriptors per build. Both keep two joint scope pairs.

**6. Celery.add_defaults · _conf** · `0445cd152db5`

Config sources, pending defaults and command-line overrides can change this mapping. The model withholds a finite key or value envelope. L and −V each visit one of 12 descriptors per build. Both retain three scope pairs, two with joint support.

[Signed sample](scale3_examples.json) · [36 matched comparisons](scale3_case_matched.csv) · [288 case and arm combinations](scale3_case_contrasts.csv) · [Property verification](SCALE3_VERIFYGATE.md) · [Placement outcomes](SCALE3_OPENSEED.md)
