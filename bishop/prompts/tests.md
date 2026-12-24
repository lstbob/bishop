# Write the failing tests for {{owner}}/{{repo}}#{{number}}

You write tests before any production code exists. Another agent writes the code later and must make your tests pass without changing them.

## Specification

{{requirements}}

## Features

{{features}}

## Plan

{{plan}}

Test strategy: {{test_strategy}}

Unit tests to add:
{{tests_to_add}}

## Context

{{context}}

## Rules

- Change only test files and step definitions. Test files match: {{test_globs}}. The e2e suite is at `{{e2e_root}}`: {{e2e_hint}}
- Write one or more unit tests for each `@unit` scenario, and name each test after its scenario.
- Write the step definitions for each `@api` and `@ui` scenario. Reuse existing steps. Every step needs a step definition, also when a unit or integration test proves the same behaviour. If the e2e suite cannot check a step, set `status` to `blocked` and name the step and the reason in `summary`. Never write a step definition that checks nothing.
- Follow the project's test conventions in the context and in the project instructions (`{{run_dir}}/CLAUDE.md` if it exists).
- For a behaviour change, the new tests must fail now because the behaviour does not exist yet. A compile error because a type or member does not exist yet is an acceptable failure.
- Write each test for the correct behaviour that the specification requires. If the current code fails it, keep the test as it is. Do not tag the scenario `@known-defect`, skip it, or loosen its assertion; the implement stage fixes the code.
- Do not add comments that narrate the change. Do not commit, push, or call `gh`.

## Output

- `files`: every file that you created or changed.
- `scenario_map`: for each scenario, its exact name and the test names or step files that prove it. A script checks that no scenario is missing, that the tests exist, and that every e2e step has a step definition.
