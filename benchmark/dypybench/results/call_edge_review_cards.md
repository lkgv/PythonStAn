# Blinded DyPyBench call-edge review cards

These cards cover 100 static call candidates at polymorphic callsites. Their normalized caller–callee pairs are absent from the project's archived observations. A missing dynamic observation leaves the candidate's feasibility undetermined. Each reviewer can mark an edge **Feasible**, **False positive**, or **Unclear** after inspecting source. The two reviewer columns currently contain **Unreviewed** on every card. Prediction provenance is withheld in the table. Precision and reviewer agreement remain pending human annotations.

Source-size strata use physical Python LOC in the staged snapshots. Small projects have fewer than 10,000 LOC, medium projects have 10,000–24,999 LOC, and large projects have at least 25,000 LOC. The sample uses the median project in each stratum where it fills the quota. For the even-sized small stratum, funcy is one of the two central projects and has 43 eligible candidates. The other central project, pydub, has zero. All three projects are in the verified PASS cohort. Each project's candidate pool is sampled independently with seed 42 and a quota of 34, 33, or 33.

The callsite source is the exact staged file and recorded line, with the displayed line trimmed and escaped for Markdown. Card IDs combine deployment ID and draw order. Candidate eligibility uses the native static graph, which can include builtins and other external callees. The observed set uses the archived in-project edge denominator and the class-body caller attribution recorded in `trace_normalization.md`.

## Small · funcy · deployment 29

4,871 LOC. 34 drawn from 43 eligible candidates.

| Card | Caller | Line | Candidate callee | Callsite source | Reviewer A | Reviewer B |
| --- | --- | ---: | --- | --- | --- | --- |
| 29-01 | funcy.decorators.update_wrapper | 293 | funcy.decorators.unwrap | funcy/decorators.py:293<br><code>wrapper.__original__ = getattr(wrapped, &#x27;__original__&#x27;, None) or unwrap(wrapped)</code> | Unreviewed | Unreviewed |
| 29-02 | funcy.colls | 31 | builtins.type | funcy/colls.py:31<br><code>type({}.items()): list,</code> | Unreviewed | Unreviewed |
| 29-03 | funcy.calc.memoize | 31 | funcy.calc._memory_decorator.decorator | funcy/calc.py:31<br><code>return memoize()(args[0])</code> | Unreviewed | Unreviewed |
| 29-04 | funcy.debug | 183 | funcy.debug.log_durations.__init__ | funcy/debug.py:183<br><code>print_durations = log_durations(print)</code> | Unreviewed | Unreviewed |
| 29-05 | funcy.colls.walk_values | 160 | builtins.iter | funcy/colls.py:160<br><code>return _factory(coll, mapper=f)(xmap(pair_f, iteritems(coll)))</code> | Unreviewed | Unreviewed |
| 29-06 | funcy.colls.walk | 140 | builtins.iter | funcy/colls.py:140<br><code>return _factory(coll)(xmap(f, iteritems(coll)))</code> | Unreviewed | Unreviewed |
| 29-07 | funcy.colls.empty | 54 | builtins.iter | funcy/colls.py:54<br><code>return _factory(coll)()</code> | Unreviewed | Unreviewed |
| 29-08 | funcy.colls | 31 | builtins.dict.items | funcy/colls.py:31<br><code>type({}.items()): list,</code> | Unreviewed | Unreviewed |
| 29-09 | funcy.decorators.has_single_arg | 102 | builtins.iter | funcy/decorators.py:102<br><code>arg = next(iter(sig.parameters.values()))</code> | Unreviewed | Unreviewed |
| 29-10 | funcy.colls | 30 | builtins.type | funcy/colls.py:30<br><code>type({}.values()): list,</code> | Unreviewed | Unreviewed |
| 29-11 | funcy.decorators.arggetter | 120 | builtins.getattr | funcy/decorators.py:120<br><code>original = getattr(func, &#x27;__original__&#x27;, None) or unwrap(func)</code> | Unreviewed | Unreviewed |
| 29-12 | funcy.colls | 29 | builtins.dict.keys | funcy/colls.py:29<br><code>type({}.keys()): list,</code> | Unreviewed | Unreviewed |
| 29-13 | funcy.calc.cache | 46 | funcy.calc.CacheMemory.__init__ | funcy/calc.py:46<br><code>return _memory_decorator(CacheMemory(timeout), key_func)</code> | Unreviewed | Unreviewed |
| 29-14 | funcy.decorators.decorator.<locals>.decorator_fab | 31 | funcy.decorators.make_decorator._decorator | funcy/decorators.py:31<br><code>return make_decorator(deco, (), dkwargs)(_func)</code> | Unreviewed | Unreviewed |
| 29-15 | funcy.decorators.has_single_arg | 102 | builtins.next | funcy/decorators.py:102<br><code>arg = next(iter(sig.parameters.values()))</code> | Unreviewed | Unreviewed |
| 29-16 | funcy.objects.namespace_meta.__new__ | 91 | funcy.colls.walk_values | funcy/objects.py:91<br><code>attrs = walk_values(iffy(callable, staticmethod), attrs)</code> | Unreviewed | Unreviewed |
| 29-17 | funcy.debug | 140 | funcy.debug.log_errors.__init__ | funcy/debug.py:140<br><code>print_errors = log_errors(print)</code> | Unreviewed | Unreviewed |
| 29-18 | funcy.debug.signature_repr | 225 | builtins.isinstance | funcy/debug.py:225<br><code>if isinstance(call._func, partial):</code> | Unreviewed | Unreviewed |
| 29-19 | funcy.decorators.contextmanager.<locals>.helper | 266 | funcy.decorators._GeneratorContextManager.__init__ | funcy/decorators.py:266<br><code>return _GeneratorContextManager(func, *args, **kwds)</code> | Unreviewed | Unreviewed |
| 29-20 | funcy.decorators.update_wrapper | 293 | builtins.getattr | funcy/decorators.py:293<br><code>wrapper.__original__ = getattr(wrapped, &#x27;__original__&#x27;, None) or unwrap(wrapped)</code> | Unreviewed | Unreviewed |
| 29-21 | funcy.decorators.arggetter | 120 | funcy.decorators.unwrap | funcy/decorators.py:120<br><code>original = getattr(func, &#x27;__original__&#x27;, None) or unwrap(func)</code> | Unreviewed | Unreviewed |
| 29-22 | funcy.debug.signature_repr | 225 | funcy.decorators.Call.__getattr__ | funcy/debug.py:225<br><code>if isinstance(call._func, partial):</code> | Unreviewed | Unreviewed |
| 29-23 | funcy.debug.signature_repr | 232 | funcy.decorators.Call.__getattr__ | funcy/debug.py:232<br><code>args_repr = (smart_repr(arg, repr_len) for arg in call._args)</code> | Unreviewed | Unreviewed |
| 29-24 | funcy.colls.select_values | 176 | builtins.bool | funcy/colls.py:176<br><code>return select(lambda pair: pred(pair[1]), coll)</code> | Unreviewed | Unreviewed |
| 29-25 | funcy.decorators.get_argnames | 113 | builtins.getattr | funcy/decorators.py:113<br><code>func = getattr(func, &#x27;__original__&#x27;, None) or unwrap(func)</code> | Unreviewed | Unreviewed |
| 29-26 | funcy.decorators.make_decorator.<locals>._decorator.<locals>.wrapper | 45 | funcy.debug.log_enters | funcy/decorators.py:45<br><code>return deco(call, *dargs, **dkwargs)</code> | Unreviewed | Unreviewed |
| 29-27 | funcy.decorators.make_decorator.<locals>._decorator.<locals>.wrapper | 44 | funcy.decorators.Call.__init__ | funcy/decorators.py:44<br><code>call = Call(func, args, kwargs)</code> | Unreviewed | Unreviewed |
| 29-28 | funcy.decorators.Call.__getattr__ | 72 | funcy.decorators.arggetter.get_arg | funcy/decorators.py:72<br><code>res = self.__dict__[name] = arggetter(self._func)(name, self._args, self._kwargs)</code> | Unreviewed | Unreviewed |
| 29-29 | funcy.colls.select_keys | 171 | builtins.bool | funcy/colls.py:171<br><code>return select(lambda pair: pred(pair[0]), coll)</code> | Unreviewed | Unreviewed |
| 29-30 | funcy.debug.signature_repr | 231 | builtins.getattr | funcy/debug.py:231<br><code>name = getattr(call._func, &#x27;__name__&#x27;, &#x27;&lt;unknown&gt;&#x27;)</code> | Unreviewed | Unreviewed |
| 29-31 | funcy.decorators.contextmanager.<locals>.helper | 266 | funcy.decorators._GeneratorContextManager | funcy/decorators.py:266<br><code>return _GeneratorContextManager(func, *args, **kwds)</code> | Unreviewed | Unreviewed |
| 29-32 | funcy.colls.select | 166 | builtins.iter | funcy/colls.py:166<br><code>return _factory(coll)(xfilter(pred, iteritems(coll)))</code> | Unreviewed | Unreviewed |
| 29-33 | funcy.debug.signature_repr | 231 | funcy.decorators.Call.__getattr__ | funcy/debug.py:231<br><code>name = getattr(call._func, &#x27;__name__&#x27;, &#x27;&lt;unknown&gt;&#x27;)</code> | Unreviewed | Unreviewed |
| 29-34 | funcy.decorators.get_argnames | 113 | funcy.decorators.unwrap | funcy/decorators.py:113<br><code>func = getattr(func, &#x27;__original__&#x27;, None) or unwrap(func)</code> | Unreviewed | Unreviewed |

## Medium · thefuck · deployment 20

16,348 LOC. 33 drawn from 1,574 eligible candidates.

| Card | Caller | Line | Candidate callee | Callsite source | Reviewer A | Reviewer B |
| --- | --- | ---: | --- | --- | --- | --- |
| 20-01 | tests.rules.test_terraform_init | 29 | thefuck.types.Command.__init__ | tests/rules/test_terraform_init.py:29<br><code>(Command(&#x27;terraform plan&#x27;, &#x27;&#x27;), &#x27;terraform init &amp;&amp; terraform plan&#x27;),</code> | Unreviewed | Unreviewed |
| 20-02 | tests.rules.test_choco_install | 58 | thefuck.types.Command.__init__ | tests/rules/test_choco_install.py:58<br><code>Command(&#x27;choco upgrade chocolatey -y&#x27;, &#x27;&#x27;),</code> | Unreviewed | Unreviewed |
| 20-03 | tests.rules.test_apt_list_upgradable | 64 | thefuck.types.Command | tests/rules/test_apt_list_upgradable.py:64<br><code>Command(&#x27;apt-cache search foo&#x27;, &#x27;&#x27;),</code> | Unreviewed | Unreviewed |
| 20-04 | tests.test_types.TestRule | 80 | tests.utils.Rule.__init__ | tests/test_types.py:80<br><code>([], Rule(&#x27;git&#x27;, enabled_by_default=True), False),</code> | Unreviewed | Unreviewed |
| 20-05 | tests.rules.test_git_push_pull | 44 | thefuck.types.Command | tests/rules/test_git_push_pull.py:44<br><code>Command(&#x27;git push nvbn&#x27;, git_err2),</code> | Unreviewed | Unreviewed |
| 20-06 | tests.rules.test_git_not_command.test_match | 47 | thefuck.types.Command.__init__ | tests/rules/test_git_not_command.py:47<br><code>assert not match(Command(&#x27;git branch&#x27;, git_command))</code> | Unreviewed | Unreviewed |
| 20-07 | tests.rules.test_git_hook_bypass | 24 | thefuck.types.Command.__init__ | tests/rules/test_git_hook_bypass.py:24<br><code>Command(&quot;git status&quot;, &quot;&quot;),</code> | Unreviewed | Unreviewed |
| 20-08 | tests.rules.test_django_south_merge.test_match | 38 | thefuck.types.Command.__init__ | tests/rules/test_django_south_merge.py:38<br><code>assert not match(Command(&#x27;./manage.py test&#x27;, output))</code> | Unreviewed | Unreviewed |
| 20-09 | tests.test_types.TestCorrectedCommand.test_representable | 29 | tests.utils.CorrectedCommand.__init__ | tests/test_types.py:29<br><code>assert u&#x27;{}&#x27;.format(CorrectedCommand(u&#x27;echo café&#x27;, None, 100)) == \</code> | Unreviewed | Unreviewed |
| 20-10 | tests.rules.test_choco_install | 49 | thefuck.types.Command | tests/rules/test_choco_install.py:49<br><code>Command(&#x27;choco /?&#x27;, &#x27;&#x27;),</code> | Unreviewed | Unreviewed |
| 20-11 | tests.rules.test_unknown_command | 29 | thefuck.types.Command.__init__ | tests/rules/test_unknown_command.py:29<br><code>(Command(&#x27;./bin/hdfs dfs ls -R /foo/bar&#x27;,</code> | Unreviewed | Unreviewed |
| 20-12 | tests.test_types.TestRule | 79 | tests.utils.Rule.__init__ | tests/test_types.py:79<br><code>([], Rule(&#x27;git&#x27;, enabled_by_default=False), False),</code> | Unreviewed | Unreviewed |
| 20-13 | tests.rules.test_port_already_in_use | 79 | thefuck.types.Command.__init__ | tests/rules/test_port_already_in_use.py:79<br><code>[Command(&#x27;./app&#x27;, output) for output in outputs]</code> | Unreviewed | Unreviewed |
| 20-14 | tests.rules.test_cd_mkdir | 17 | thefuck.types.Command.__init__ | tests/rules/test_cd_mkdir.py:17<br><code>Command(&#x27;cd foo&#x27;, &#x27;&#x27;), Command(&#x27;&#x27;, &#x27;&#x27;)])</code> | Unreviewed | Unreviewed |
| 20-15 | tests.rules.test_rm_dir | 10 | thefuck.types.Command | tests/rules/test_rm_dir.py:10<br><code>Command(&#x27;./bin/hdfs dfs -rm foo&#x27;, &#x27;rm: `foo`: Is a directory&#x27;),</code> | Unreviewed | Unreviewed |
| 20-16 | tests.rules.test_mercurial | 26 | thefuck.types.Command | tests/rules/test_mercurial.py:26<br><code>Command(&#x27;hg rerere&#x27;, (</code> | Unreviewed | Unreviewed |
| 20-17 | tests.rules.test_apt_list_upgradable | 71 | thefuck.types.Command | tests/rules/test_apt_list_upgradable.py:71<br><code>Command(&#x27;apt-get update&#x27;, &#x27;&#x27;),</code> | Unreviewed | Unreviewed |
| 20-18 | tests.rules.test_apt_list_upgradable | 69 | thefuck.types.Command | tests/rules/test_apt_list_upgradable.py:69<br><code>Command(&#x27;apt-get clean&#x27;, &#x27;&#x27;),</code> | Unreviewed | Unreviewed |
| 20-19 | tests.rules.test_choco_install | 35 | thefuck.types.Command | tests/rules/test_choco_install.py:35<br><code>Command(&#x27;cinst logstitcher&#x27;, package_not_found_error),</code> | Unreviewed | Unreviewed |
| 20-20 | tests.rules.test_git_hook_bypass | 10 | thefuck.types.Command.__init__ | tests/rules/test_git_hook_bypass.py:10<br><code>Command(&quot;git commit&quot;, &quot;&quot;),</code> | Unreviewed | Unreviewed |
| 20-21 | tests.rules.test_git_main_master.test_not_match | 35 | thefuck.types.Command.__init__ | tests/rules/test_git_main_master.py:35<br><code>assert not match(Command(script, output))</code> | Unreviewed | Unreviewed |
| 20-22 | tests.rules.test_pacman | 66 | thefuck.types.Command | tests/rules/test_pacman.py:66<br><code>(Command(&#x27;convert&#x27;, &#x27;&#x27;), [&#x27;{} -S extra/imagemagick &amp;&amp; convert&#x27;.format(pacman_cmd)]),</code> | Unreviewed | Unreviewed |
| 20-23 | tests.rules.test_scm_correction.test_match | 21 | thefuck.types.Command.__init__ | tests/rules/test_scm_correction.py:21<br><code>assert match(Command(script, output))</code> | Unreviewed | Unreviewed |
| 20-24 | tests.rules.test_apt_list_upgradable | 65 | thefuck.types.Command.__init__ | tests/rules/test_apt_list_upgradable.py:65<br><code>Command(&#x27;aptitude search foo&#x27;, &#x27;&#x27;),</code> | Unreviewed | Unreviewed |
| 20-25 | tests.rules.test_quotation_marks | 7 | thefuck.types.Command | tests/rules/test_quotation_marks.py:7<br><code>Command(&quot;git commit -m \&#x27;My Message\&quot;&quot;, &#x27;&#x27;),</code> | Unreviewed | Unreviewed |
| 20-26 | tests.rules.test_git_diff_no_index | 13 | thefuck.types.Command.__init__ | tests/rules/test_git_diff_no_index.py:13<br><code>Command(&#x27;git diff --no-index foo bar&#x27;, &#x27;&#x27;),</code> | Unreviewed | Unreviewed |
| 20-27 | tests.rules.test_yarn_command_replaced | 25 | thefuck.types.Command | tests/rules/test_yarn_command_replaced.py:25<br><code>(Command(&#x27;yarn install redux&#x27;, output(&#x27;redux&#x27;)),</code> | Unreviewed | Unreviewed |
| 20-28 | tests.rules.test_tsuru_login | 22 | thefuck.types.Command | tests/rules/test_tsuru_login.py:22<br><code>Command(&#x27;tsuru&#x27;, &#x27;&#x27;),</code> | Unreviewed | Unreviewed |
| 20-29 | tests.rules.test_yarn_alias | 12 | thefuck.types.Command | tests/rules/test_yarn_alias.py:12<br><code>Command(&#x27;yarn rm&#x27;, output_remove),</code> | Unreviewed | Unreviewed |
| 20-30 | tests.rules.test_mercurial | 14 | thefuck.types.Command.__init__ | tests/rules/test_mercurial.py:14<br><code>Command(&#x27;hg branchch&#x27;, (</code> | Unreviewed | Unreviewed |
| 20-31 | tests.rules.test_git_hook_bypass | 12 | thefuck.types.Command.__init__ | tests/rules/test_git_hook_bypass.py:12<br><code>Command(&quot;git push&quot;, &quot;&quot;),</code> | Unreviewed | Unreviewed |
| 20-32 | tests.rules.test_mkdir_p | 16 | thefuck.types.Command | tests/rules/test_mkdir_p.py:16<br><code>Command(&#x27;mkdir foo/bar/baz&#x27;, &#x27;&#x27;),</code> | Unreviewed | Unreviewed |
| 20-33 | tests.rules.test_rm_dir | 8 | thefuck.types.Command.__init__ | tests/rules/test_rm_dir.py:8<br><code>Command(&#x27;rm foo&#x27;, &#x27;rm: foo: Is a directory&#x27;),</code> | Unreviewed | Unreviewed |

## Large · seaborn · deployment 26

54,481 LOC. 33 drawn from 524 eligible candidates.

| Card | Caller | Line | Candidate callee | Callsite source | Reviewer A | Reviewer B |
| --- | --- | ---: | --- | --- | --- | --- |
| 26-01 | seaborn._marks.text.Text | 36 | seaborn._marks.base.Mappable.__init__ | seaborn/_marks/text.py:36<br><code>halign: MappableString = Mappable(&quot;center&quot;)</code> | Unreviewed | Unreviewed |
| 26-02 | seaborn._core.scales.ContinuousBase._setup | 436 | seaborn._core.scales.PseudoAxis.__init__ | seaborn/_core/scales.py:436<br><code>axis = PseudoAxis(mpl_scale)</code> | Unreviewed | Unreviewed |
| 26-03 | tests.test_statistics.TestEstimateAggregator.test_ci_errorbars | 553 | seaborn._statistics.EstimateAggregator.__init__ | tests/test_statistics.py:553<br><code>agg = EstimateAggregator(&quot;mean&quot;, &quot;ci&quot;, n_boot=100000, seed=0)</code> | Unreviewed | Unreviewed |
| 26-04 | tests.test_statistics.TestECDF.test_against_statsmodels | 465 | seaborn._statistics.ECDF | tests/test_statistics.py:465<br><code>ecdf = ECDF()</code> | Unreviewed | Unreviewed |
| 26-05 | tests._marks.test_base.TestMappable.test_repr | 34 | seaborn._marks.base.Mappable.__init__ | tests/_marks/test_base.py:34<br><code>assert str(Mappable(depend=&quot;color&quot;)) == &quot;&lt;depend:color&gt;&quot;</code> | Unreviewed | Unreviewed |
| 26-06 | seaborn.relational | 180 | seaborn._docstrings.DocstringComponents.from_function_params | seaborn/relational.py:180<br><code>stat=DocstringComponents.from_function_params(EstimateAggregator.__init__),</code> | Unreviewed | Unreviewed |
| 26-07 | seaborn._marks.dot.Dots | 183 | seaborn._marks.base.Mappable.__init__ | seaborn/_marks/dot.py:183<br><code>fillalpha: MappableFloat = Mappable(.2, grouping=False)</code> | Unreviewed | Unreviewed |
| 26-08 | seaborn._marks.dot.Dots | 176 | seaborn._marks.base.Mappable | seaborn/_marks/dot.py:176<br><code>marker: MappableString = Mappable(rc=&quot;scatter.marker&quot;, grouping=False)</code> | Unreviewed | Unreviewed |
| 26-09 | tests.test_statistics.TestHistogram.test_cumulative_probability | 346 | seaborn._statistics.Histogram.__call__ | tests/test_statistics.py:346<br><code>heights, _ = h(x)</code> | Unreviewed | Unreviewed |
| 26-10 | seaborn._docstrings | 196 | seaborn._docstrings.DocstringComponents | seaborn/_docstrings.py:196<br><code>returns=DocstringComponents(_core_returns),</code> | Unreviewed | Unreviewed |
| 26-11 | seaborn._docstrings | 195 | seaborn._docstrings.DocstringComponents | seaborn/_docstrings.py:195<br><code>params=DocstringComponents(_core_params),</code> | Unreviewed | Unreviewed |
| 26-12 | seaborn._marks.dot.Dots | 179 | seaborn._marks.base.Mappable | seaborn/_marks/dot.py:179<br><code>color: MappableColor = Mappable(&quot;C0&quot;, grouping=False)</code> | Unreviewed | Unreviewed |
| 26-13 | tests._marks.test_base.TestMappable.test_repr | 33 | builtins.str | tests/_marks/test_base.py:33<br><code>assert str(Mappable(rc=&quot;lines.linewidth&quot;)) == &quot;&lt;rc:lines.linewidth&gt;&quot;</code> | Unreviewed | Unreviewed |
| 26-14 | tests.test_docstrings.TestDocstringComponents.test_from_dict | 39 | seaborn._docstrings.DocstringComponents | tests/test_docstrings.py:39<br><code>obj = DocstringComponents(EXAMPLE_DICT)</code> | Unreviewed | Unreviewed |
| 26-15 | tests.test_utils | 444 | tests.test_utils._network.wrapper | tests/test_utils.py:444<br><code>@_network(url=&quot;https://github.com/mwaskom/seaborn-data&quot;)</code> | Unreviewed | Unreviewed |
| 26-16 | seaborn._core.scales.Nominal._setup | 292 | seaborn._core.scales.PseudoAxis.__init__ | seaborn/_core/scales.py:292<br><code>axis = PseudoAxis(mpl_scale)</code> | Unreviewed | Unreviewed |
| 26-17 | tests._marks.test_base.TestMappable.test_depends | 78 | seaborn._marks.base.Mappable | tests/_marks/test_base.py:78<br><code>m = self.mark(pointsize=Mappable(val), linewidth=Mappable(depend=&quot;pointsize&quot;))</code> | Unreviewed | Unreviewed |
| 26-18 | tests.test_statistics.TestHistogram.test_cumulative_probability | 345 | seaborn._statistics.Histogram | tests/test_statistics.py:345<br><code>h = Histogram(stat=&quot;probability&quot;, cumulative=True)</code> | Unreviewed | Unreviewed |
| 26-19 | tests._marks.test_base.TestMappable.test_repr | 33 | seaborn._marks.base.Mappable.__init__ | tests/_marks/test_base.py:33<br><code>assert str(Mappable(rc=&quot;lines.linewidth&quot;)) == &quot;&lt;rc:lines.linewidth&gt;&quot;</code> | Unreviewed | Unreviewed |
| 26-20 | tests.test_statistics.TestHistogram.test_string_bins | 169 | builtins.len | tests/test_statistics.py:169<br><code>assert bin_kws[&quot;bins&quot;] == int(np.sqrt(len(x)))</code> | Unreviewed | Unreviewed |
| 26-21 | tests.test_statistics.TestEstimateAggregator.test_ci_errorbars | 556 | seaborn._statistics.EstimateAggregator | tests/test_statistics.py:556<br><code>agg_ref = EstimateAggregator(&quot;mean&quot;, (&quot;se&quot;, 1.96))</code> | Unreviewed | Unreviewed |
| 26-22 | seaborn._core.rules.variable_type | 103 | seaborn._core.rules.VarType | seaborn/_core/rules.py:103<br><code>return VarType(&quot;numeric&quot;)</code> | Unreviewed | Unreviewed |
| 26-23 | tests._core.test_scales.TestContinuous.setup_ticks | 40 | seaborn._core.scales.PseudoAxis | tests/_core/test_scales.py:40<br><code>a = PseudoAxis(s._matplotlib_scale)</code> | Unreviewed | Unreviewed |
| 26-24 | tests.test_statistics.TestHistogram.test_bad_stat | 421 | seaborn._statistics.Histogram | tests/test_statistics.py:421<br><code>Histogram(stat=&quot;invalid&quot;)</code> | Unreviewed | Unreviewed |
| 26-25 | tests._core.test_scales.TestBoolean.test_object_defaults | 756 | seaborn._core.scales.Boolean | tests/_core/test_scales.py:756<br><code>s = Boolean()._setup(x, MockProperty())</code> | Unreviewed | Unreviewed |
| 26-26 | tests._marks.test_base.TestMappable.test_repr | 32 | builtins.str | tests/_marks/test_base.py:32<br><code>assert str(Mappable(&quot;CO&quot;)) == &quot;&lt;&#x27;CO&#x27;&gt;&quot;</code> | Unreviewed | Unreviewed |
| 26-27 | tests.test_statistics.TestEstimateAggregator.test_singleton_errorbars | 588 | seaborn._statistics.EstimateAggregator | tests/test_statistics.py:588<br><code>out = agg(pd.DataFrame(dict(y=[val])), &quot;y&quot;)</code> | Unreviewed | Unreviewed |
| 26-28 | seaborn._marks.dot.Dots | 178 | seaborn._marks.base.Mappable.__init__ | seaborn/_marks/dot.py:178<br><code>stroke: MappableFloat = Mappable(.75, grouping=False)  # TODO rcParam?</code> | Unreviewed | Unreviewed |
| 26-29 | tests.test_statistics.TestHistogram.test_bivariate_density_stat | 376 | seaborn._statistics.Histogram | tests/test_statistics.py:376<br><code>h = Histogram(stat=&quot;density&quot;)</code> | Unreviewed | Unreviewed |
| 26-30 | seaborn._marks.dot.Dots | 181 | seaborn._marks.base.Mappable | seaborn/_marks/dot.py:181<br><code>fill: MappableBool = Mappable(True, grouping=False)</code> | Unreviewed | Unreviewed |
| 26-31 | tests.test_statistics.TestHistogram.test_bivariate_binwidth | 247 | seaborn._statistics.Histogram | tests/test_statistics.py:247<br><code>h = Histogram(binwidth=(w1, w2))</code> | Unreviewed | Unreviewed |
| 26-32 | tests.test_statistics.TestHistogram.test_binwidth | 232 | seaborn._statistics.Histogram | tests/test_statistics.py:232<br><code>h = Histogram(binwidth=binwidth)</code> | Unreviewed | Unreviewed |
| 26-33 | tests.test_statistics.TestECDF.test_univariate_count_weights | 455 | seaborn._statistics.ECDF | tests/test_statistics.py:455<br><code>stat, vals = ecdf(x, weights=weights)</code> | Unreviewed | Unreviewed |

## Reproduce the selected candidates

Run from the repository root in the reconstruction environment. The cards above preserve the output draw order. The context column uses each caller scope's `file_path` and the emitted line number.

```python
from benchmark.dypybench.staged_truth import iter_staged_truth
from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.clients_and_eval.config import AblationPreset, build_preset_config
from pythonstan.clients_and_eval.dypybench_runner import export_manual_precision_sample_cards
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

root = "/mnt/data_big/DyPyBench-main/pythonstan_v2_inputs"
quota = {29: 34, 20: 33, 26: 33}
cfg = build_preset_config(AblationPreset.TARGET_0_GLOBAL_BASE)
projects = {p.project_id: p for p in iter_staged_truth(root, frozenset(quota))}
for project_id, limit in quota.items():
    project = projects[project_id]
    output = DemandDrivenOrchestrator().run_project(
        str(project.source_root),
        enable_global_base=cfg.enable_global_base,
        enable_local_refine=cfg.enable_local_refine,
        enable_smt=cfg.enable_smt,
        enable_backfill=cfg.enable_backfill,
        max_refinement_queries=12,
    )
    edges = CallGraphClient().extract_call_graph(output)
    print(export_manual_precision_sample_cards(edges, project.truth, limit, seed=42))
```
