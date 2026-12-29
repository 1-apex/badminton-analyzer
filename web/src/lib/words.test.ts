import { describe, expect, it } from "vitest";
import { backendName, plainMessage } from "./words";

describe("plain words", () => {
  it("names backends, also inside engine messages", () => {
    expect(backendName("openvino_gpu")).toBe("Intel graphics");
    expect(plainMessage("auto picked openvino_gpu (openvino_cpu 52 ms)")).toBe(
      "auto picked Intel graphics (Processor (OpenVINO) 52 ms)",
    );
  });
});
