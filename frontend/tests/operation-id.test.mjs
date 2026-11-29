import { test } from "node:test";
import assert from "node:assert/strict";
import { createOperationId } from "../lib/operation-id.ts";

const uuidV4 =
  /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

test("save operation IDs are UUIDs in secure contexts", () => {
  assert.match(createOperationId(), uuidV4);
});

test("save operation IDs work over HTTP without crypto.randomUUID", (t) => {
  const descriptor = Object.getOwnPropertyDescriptor(
    globalThis.crypto,
    "randomUUID",
  );
  Object.defineProperty(globalThis.crypto, "randomUUID", {
    configurable: true,
    value: undefined,
  });
  t.after(() => {
    if (descriptor)
      Object.defineProperty(globalThis.crypto, "randomUUID", descriptor);
    else delete globalThis.crypto.randomUUID;
  });

  const ids = Array.from({ length: 100 }, () => createOperationId());
  ids.forEach((id) => assert.match(id, uuidV4));
  assert.equal(new Set(ids).size, ids.length);
});
