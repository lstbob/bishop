import assert from "node:assert/strict";
import { test } from "node:test";
import { greet } from "./greet.js";

test("greets a guest by name", () => {
  assert.equal(greet("Ada"), "Hello, Ada!");
});
