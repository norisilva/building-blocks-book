# Verifier

Static verifier of the building blocks: 16 Architectural Fitness Functions (`R01` to `R16`) run over every directory under `blocks/`. It uses the standard library only and reads the blocks without importing or running them.

## Running

```
python -m bb verify
python -m bb verify --expect-blocks 5
python -m bb verify --json
python -m verifier --timeout 300
```

Exit code `0` means no violation, `1` means at least one violation and `2` means that no block was found or that the number of blocks differs from `--expect-blocks`. Use `--expect-blocks` in continuous integration: without it, a run over a tree that lost blocks still exits with `0`.

## Time limit

`python -m verifier` runs the verification in a child process and waits for it for at most 120 seconds. `--timeout SECONDS` changes the limit; the value is a positive number. When the limit is reached, the child process is killed, the command prints `verification timed out after <N> s: a schema pattern, example or source file is too expensive to verify` and exits with `1`. With `--json`, the output is an object with `ok` set to `false` and the same line in `error`, without the list of violations. The report does not say which block or file was being verified. The limit applies to the whole run, not to each block, and it applies only to the command line: a direct call to `verify_all` has no limit.

## What the rules guarantee

- `R02` validates each `block.json` against the copy of `block.schema.json` bundled with the verifier. A difference between that copy and `blocks/catalog/contracts/block.schema.json` is itself a violation, so editing the catalog schema cannot switch the rule off.
- `R05` requires an OpenAPI contract with at least one operation with responses, and a configuration schema of type `object` with non-empty `properties`.
- `R06` accepts imports of the standard library, of the block itself and of declared optional dependencies in outbound adapters. It refuses the plain loaders of the standard library (`importlib`, `pkgutil`, `runpy`, `zipimport`, `pydoc`) and a source encoding cookie other than `utf-8`, `ascii` or `latin-1`.
- `R11` keeps the dependency direction between layers. An inner layer imports from the package root only plain constants, and the root `__init__.py` does not import `adapters` or `application`. The domain does not call `open`, `print` or `input` and does not import I/O modules.
- `R13` validates the examples against the configuration schema. A `pattern` longer than 256 characters, with a backreference or with nested repetition is reported as `pattern too complex to verify` and is not run; no pattern is run on a text longer than 4096 characters.

Block-controlled input never ends the run with a traceback: a file that a rule cannot evaluate becomes a violation of that rule.

## What the verifier does not catch

The verifier guards against accidental and plain coupling. It is a static filter over names and import statements, not a proof of isolation, and it does not try to defeat deliberate obfuscation. These forms pass:

- aliasing: binding a forbidden module or function to another name and using it through that name, including a module reached as an attribute of another module;
- `getattr` tricks: building the name of a module, a builtin or an attribute at run time, with `getattr`, `globals()`, `vars()` or string concatenation;
- helpers of the standard library that import by name and are not in the list above;
- `subprocess` or file-path access to another block: starting the other block as a process, or reading its files by path, from a layer where I/O is allowed;
- in the domain, I/O through a module that is not in the list of `R11`. `pathlib` is not flagged there, because a domain model of the repository uses `Path` as a value;
- a `pattern` that is slow and passes the static refusal, such as overlapping alternatives inside a repetition or several adjacent repetitions. It is not reported as an `R13` violation: the command line stops at the time limit, and a direct call to `verify_all` does not return.

Code review covers the rest. Extending the lists for each new variant is an arms race that the verifier does not enter: a change that needs one of these forms to pass is a change that review should question.
