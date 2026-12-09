The input is the 875,281-vertex branching data 2 fixture. Its SHA-256, native
binary digest and the Oink and Lace revisions are in the [investigation record](../branching-data2-investigation.json).

The checker takes the PG as its first argument. With that file alone it checks
that every cycle visits priority 0 and computes Odd's attractor to the region
where Odd can avoid priority 2 forever. A second argument, the native fixed
(2,1) JSON report, compares that bound with the actual shave in every residual
game. The recorded output includes all 14 comparisons.
[Checker](k2-obstruction.py) · [Round counts](k2-obstruction.log)

The commands used for the native fixed probes and the two scalar Oink controls
are below, with paths relative to the repository root. Each Oink executable
was built from `f46e4b0` with its corresponding patch applied independently
and Lace at `56d1c65`. The control driver reads the executables and writes
the reports in `CABP_CONTROL_DIR` (default `.cache/cabp/branching-data2-controls`).

```sh
bash jupyter-examples/cabp/branching-data2-evidence/native-probes.sh iter-0 iter-1 iter-13 iter-14 pm-7 pm-13 pm-14
bash jupyter-examples/cabp/branching-data2-evidence/scratch-probes.sh k2-obstruction oink-k-cap oink-repeat-fixed
```

| Oink control | Verified endpoint | Evidence |
| --- | --- | --- |
| Allow k=3 and clamp each pass to its host height | (3,4) | [Patch](oink-k-cap.patch) · [Verification log](oink-k-cap.log) |
| Repeat the fixed pair after a productive round | (2,1) in 14 rounds | [Patch](oink-repeat-fixed.patch) · [Verification log](oink-repeat-fixed.log) |

Native PM+iter left all vertices unresolved at (2,0) and solved at (2,1).
Plain PM left 815,809 unresolved at (2,7). Both methods reached the deadline
at t=13 and 14. [Fixed (2,0)](iter-0.log) · [Fixed (2,1)](iter-1.log) ·
[Fixed (2,7)](pm-7.log) · [Driver timestamps and exit codes](timeouts.log)
