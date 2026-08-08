import { describe, expect, it } from "vitest";
import { nebulaFrameInterval, nebulaNodeTransform, shouldPaintNebulaFrame } from "./nebulaRendering";

describe("nebula rendering budget", () => {
  it("runs at 30fps while idle and returns to 60fps during interaction", () => {
    expect(nebulaFrameInterval({ dragging: false, interactionHeat: 0 })).toBeCloseTo(1000 / 30);
    expect(nebulaFrameInterval({ dragging: true, interactionHeat: 0 })).toBeCloseTo(1000 / 60);
    expect(nebulaFrameInterval({ dragging: false, interactionHeat: 0.4 })).toBeCloseTo(1000 / 60);
    expect(shouldPaintNebulaFrame(17, { dragging: false, interactionHeat: 0 })).toBe(false);
    expect(shouldPaintNebulaFrame(34, { dragging: false, interactionHeat: 0 })).toBe(true);
  });

  it("moves a whole paper group with one low-precision transform", () => {
    expect(nebulaNodeTransform({ x: 123.456, y: 78.912 })).toBe("translate(123.5 78.9)");
  });
});
