# Why it is fast

A uju model is written as plain Python, one small definition per variable, and it runs as compiled
native code. The speed does not come from writing the model in a special way. It comes from what uju
does with the source: it computes less, computes each value at the right level, and lays the work out the
way a processor likes it. This page goes through those decisions one by one.

None of them changes a number. Two runs of the same build on the same machine, split the same way, give
the same bits. Splitting the work by policy another way keeps every per-policy result the same; totals
across policies differ by rounding, because the order of addition changes
(see [Comparing two results](guide/running.md#comparing-two-results) for the size).

## 1. Only what the outputs need

uju reads the source and builds the dependency graph before anything runs. From the variables you ask
for, it walks the graph upstream and keeps only the definitions they need. A model with thousands of
definitions may need a few hundred of them for one report, and only those are compiled and computed.

If the model declares an output list (`ModelSpec(outputs=(...))`), one build covers all of them, and you
choose which to record at run time without compiling again.

## 2. No Python in the loop

Each selected definition becomes one C function. A Python model object pays for every attribute read: a
descriptor call, a cache lookup, a boxed number. In the engine a value is a fixed slot in a
pre-allocated block of memory, and reading `self.in_force(t - 1)` is reading one number at a known
offset. There are no dictionaries, no caches to check, and no objects created per value.

- Numbers are 8-byte `double` or `int64`. Text values are replaced by integer codes, because the engine
  only ever compares them for equality.
- The storage is allocated once per run and reused for every policy and scenario.
- The C compiler comes with uju as a Python package, so nothing else has to be installed to build the
  engine. It compiles with `-O2` for x86-64 with AVX2, and for Apple silicon on a Mac that has it.

## 3. Each value is computed once, at its own level

From the graph, uju knows which values can change with the policy and which with the scenario, and it
puts each definition in one of three tiers.

| Tier | Example | How often it runs |
| --- | --- | --- |
| Input reads | `self.policy_field("issue_age")`, `self.table_lookup("mortality", ...)` | once per policy, in a compiled preparation program |
| Policy constants | a monthly rate derived from a table value | once per policy |
| Lanes | anything that reads the scenario, directly or through another value | once per policy and scenario |

A mortality rate, a premium, a term, or a cash flow that does not depend on the interest scenario is
computed once and then read by every scenario. Only what really varies by scenario is repeated. You do
not mark any of this: the dependence spreads along the graph by itself.

## 4. Scenarios run side by side

Scenario-dependent definitions are computed for a batch of 8 scenarios at once, one vector lane per
scenario. A single instruction then advances 8 scenarios. When a condition differs between scenarios
(`if self.account_value(t) < 0:`), both branches run under a mask and each lane keeps its own result,
so the code stays branch-free and the values are the same as running each scenario alone.

The number of scenarios is fixed when the engine is built, so the size of every scenario array is a
constant the compiler can see. Running a different number of scenarios builds once for that number and
then uses the cache.

## 5. The time loop keeps little in memory

Time is the outer loop. Inside one time step, all time methods of a layer run in dependency order, so
the values of one month are produced together while they are still in the processor cache.

- **Retention windows.** A method that is read only a fixed number of steps back (`t - 1`, `t - 12`) or
  forward keeps only that many slots, as a small ring, instead of the whole time axis. Only values that
  are read across loops or at arbitrary times keep the full length.
- **No zero filling when it is not needed.** An array or Record starts at zero. If the compiler can prove
  that a definition writes all of it before reading it, the zero fill is left out.
- **Nothing after the end of a policy.** With `calc_end` in the model contract, the loop of each policy
  stops at its own end instead of at the longest term in the portfolio.

## 6. Tables are read without copying

All tables of the table folders are packed into a few flat arrays, with table names, column names and
text cells replaced by integer codes. Finding a table is an array index, not a file or dictionary lookup.

- The packed pool is stored in the cache, identified by a hash of the table files, and opened again in
  about a tenth of a second.
- It is opened as a read-only memory map. Worker processes on one machine share one physical copy
  through the operating system's page cache, so adding workers does not multiply the memory for tables.
- A scenario table is not copied for each policy. A policy keeps a reference of five integers (table,
  first row, row step, count, first month), and the engine reads the one cell it needs for the scenario
  and month.
- Editing one cell of a table and saving it changes the hash, so the next run packs the pool again.

## 7. All cores, then many machines

- **`uju run --jobs N`** starts long-lived workers. Each loads the model, the tables and the engine once,
  then takes small shards of the run one at a time. A slow worker simply gets fewer shards. When no
  shard is left to hand out, a shard that takes much longer than the others is also given to an idle
  worker, and the first result wins.
- **The automatic `-j`** is the smaller of the number of cores and what the available memory allows,
  computed from the size of the engine state of this build.
- **Splitting across machines** uses the same shards. Every result is a sum, so shards computed anywhere
  add up to the full run, and `uju merge` refuses gaps and overlaps. Per-policy results of shards split by
  policy are the same bit for bit; totals differ by rounding. [ujucluster](ujucluster.md)
  plans the shards, builds the engine once per job, and lets the nodes share that build.

## 8. Build once, reuse everywhere

A build is cached by a fingerprint of the model source, the uju version, the platform and the layout. A
second run finds it and starts at once.

- Changing the times at which variables are recorded does not compile.
- Running another range of policies or scenarios does not build.
- The compiled library is also cached by the digest of its C source, so the same program built into
  another folder, or for another work folder, is copied instead of compiled.

## The same numbers, fast

Optimizations that would change results are turned off on purpose.

- No fast-math, and no fusing of multiplication and addition into one instruction, which would give
  different last bits on different processors.
- The engine carries its own implementation of the real power, `exp` and `log` rather than calling the
  platform's math library, so the calculation over time gives the same bits from the same source on
  Windows, Linux and macOS, on Intel, AMD and Apple processors.
- A property that reads a table or a policy field is computed by the preparation program, which calls
  the math library of the operating system, as Python does. Its real powers and logarithms can differ in
  the last bit between operating systems, and between versions of one. Compare such
  runs with a tolerance: `uju compare A B --rtol 1e-9`.
- Splitting a run by policy gives byte-identical `by_policy` results. Sums across policies are running
  sums, so they differ by rounding when the order of addition changes, and the difference grows with the
  number of values added. The default rule of `uju compare` for them is 1e-12 relative, which a run with
  many scenarios exceeds: see [Comparing two results](guide/running.md#comparing-two-results).

## When a model is slower than expected

The build log prints, for each product, how many definitions became engine definitions and how many
host definitions. Look there first.

- **A time method reads an input directly.** A table lookup or a policy field inside a time method
  makes it a host definition. Read the input in a property and let the time method read the property.
- **Scenario dependence spreads too far.** One early read of `self.scenario_id` makes everything
  downstream scenario-dependent. Keep scenario reads as close to where they are needed as possible.
- **The outputs pull in too much.** `uju inspect var NAME` shows the closure a variable brings in.
- **Arrays are much larger than the values.** A `Shape(1200)` for something that holds 12 values
  multiplies memory and work.
- **The loop runs past the end of the policy.** Set `calc_end` in `ModelSpec`.
- **The machine is the problem.** `uju doctor` checks the cache root, the compiler, memory and disk.
