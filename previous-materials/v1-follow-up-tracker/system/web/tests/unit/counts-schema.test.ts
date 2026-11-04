import { describe, expect, it } from "vitest";

import { Counts } from "@/lib/api/schemas";

describe("Counts schema", () => {
  it("parses the agent /counts response and rejects non-integers", () => {
    expect(Counts.parse({ as_of: "2025-06-30", followups: 3, inbox: 1 })).toEqual({ as_of: "2025-06-30", followups: 3, inbox: 1 });
    expect(() => Counts.parse({ as_of: "2025-06-30", followups: 1.5, inbox: 1 })).toThrow();
  });
});
