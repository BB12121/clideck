import { describe, expect, it } from "vitest";
import { dragNebulaParticle, stepNebulaSimulation, type NebulaParticle } from "./nebulaPhysics";

function particle(x: number, y: number): NebulaParticle {
  return { x, y, anchorX: x, anchorY: y, vx: 0, vy: 0, phase: 0 };
}

describe("nebula physics", () => {
  it("does not build up hidden velocity on the node being dragged", () => {
    const particles = { 1: particle(100, 200), 2: particle(250, 200) };
    stepNebulaSimulation({
      particles,
      links: [{ source_id: 1, target_id: 2, citation: true }],
      delta: 1,
      time: 0,
      draggedId: 1,
      interactionHeat: 1,
    });

    expect(particles[1].vx).toBe(0);
    expect(particles[2].vx).not.toBe(0);
  });

  it("pulls a directly connected paper along after a 120px drag", () => {
    const particles = { 1: particle(100, 200), 2: particle(192, 200), 3: particle(500, 400) };
    const links = [{ source_id: 1, target_id: 2, citation: true }];
    const neighborStart = particles[2].x;
    const unrelatedStart = particles[3].x;
    dragNebulaParticle({ particles, links, id: 1, x: 220, y: 200 });

    let interactionHeat = 1;
    for (let frame = 0; frame < 18; frame += 1) {
      stepNebulaSimulation({
        particles,
        links,
        delta: 1,
        time: frame * 16.67,
        interactionHeat,
      });
      interactionHeat *= 0.965;
    }

    const neighborTravel = Math.abs(particles[2].x - neighborStart);
    const unrelatedTravel = Math.abs(particles[3].x - unrelatedStart);
    expect(neighborTravel).toBeGreaterThanOrEqual(12);
    expect(neighborTravel).toBeGreaterThan(unrelatedTravel * 3);
  });
});
