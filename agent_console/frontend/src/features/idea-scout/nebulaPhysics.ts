export type NebulaParticle = {
  x: number;
  y: number;
  vx: number;
  vy: number;
  anchorX: number;
  anchorY: number;
  phase: number;
};

export type NebulaPhysicsLink = {
  source_id: number;
  target_id: number;
  citation: boolean;
};

export type NebulaClusterCenter = { x: number; y: number };

export function dragNebulaParticle({
  particles,
  links,
  id,
  x,
  y,
}: {
  particles: Record<number, NebulaParticle>;
  links: readonly NebulaPhysicsLink[];
  id: number;
  x: number;
  y: number;
}) {
  const source = particles[id];
  if (!source) return;

  const dx = x - source.x;
  const dy = y - source.y;
  Object.assign(source, { x, y, vx: 0, vy: 0, anchorX: x, anchorY: y });

  const neighborStrength = new Map<number, number>();
  for (const link of links) {
    const neighborId = link.source_id === id
      ? link.target_id
      : link.target_id === id
        ? link.source_id
        : null;
    if (neighborId == null) continue;
    neighborStrength.set(neighborId, Math.max(neighborStrength.get(neighborId) || 0, link.citation ? 0.045 : 0.028));
  }

  for (const [neighborId, strength] of neighborStrength) {
    const neighbor = particles[neighborId];
    if (!neighbor) continue;
    neighbor.x += dx * strength;
    neighbor.y += dy * strength;
    neighbor.vx += dx * strength * 0.22;
    neighbor.vy += dy * strength * 0.22;
  }
}

export function stepNebulaSimulation({
  particles,
  links,
  clusterCenters = {},
  delta,
  time,
  draggedId = null,
  interactionHeat = 0,
}: {
  particles: Record<number, NebulaParticle>;
  links: readonly NebulaPhysicsLink[];
  clusterCenters?: Record<number, NebulaClusterCenter>;
  delta: number;
  time: number;
  draggedId?: number | null;
  interactionHeat?: number;
}) {
  const rows = Object.entries(particles).map(([id, particle]) => ({ id: Number(id), particle }));
  const heat = Math.max(0, Math.min(1, interactionHeat));

  for (const link of links) {
    const source = particles[link.source_id];
    const target = particles[link.target_id];
    if (!source || !target) continue;
    const dx = target.x - source.x;
    const dy = target.y - source.y;
    const distance = Math.max(1, Math.hypot(dx, dy));
    const ideal = link.citation ? 92 : 62;
    const baseStrength = link.citation ? 0.00165 : 0.00082;
    const force = (distance - ideal) * baseStrength * (1 + heat * 1.8) * delta;
    const fx = dx / distance * force;
    const fy = dy / distance * force;
    if (link.source_id !== draggedId) {
      source.vx += fx;
      source.vy += fy;
    }
    if (link.target_id !== draggedId) {
      target.vx -= fx;
      target.vy -= fy;
    }
  }

  for (let left = 0; left < rows.length; left += 1) {
    for (let right = left + 1; right < rows.length; right += 1) {
      const aRow = rows[left];
      const bRow = rows[right];
      const a = aRow.particle;
      const b = bRow.particle;
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const distance = Math.max(1, Math.hypot(dx, dy));
      if (distance > 42) continue;
      const force = (42 - distance) * 0.0022 * delta;
      const fx = dx / distance * force;
      const fy = dy / distance * force;
      if (aRow.id !== draggedId) {
        a.vx -= fx;
        a.vy -= fy;
      }
      if (bRow.id !== draggedId) {
        b.vx += fx;
        b.vy += fy;
      }
    }
  }

  for (const { id, particle } of rows) {
    if (draggedId === id) continue;
    const cluster = clusterCenters[id];
    const driftX = Math.cos(time * 0.00042 + particle.phase) * 5.4;
    const driftY = Math.sin(time * 0.00034 + particle.phase * 1.31) * 4.2;
    const anchorStrength = 0.00155 * (1 - heat * 0.35);
    particle.vx += (particle.anchorX + driftX - particle.x) * anchorStrength * delta;
    particle.vy += (particle.anchorY + driftY - particle.y) * anchorStrength * delta;
    if (cluster) {
      particle.vx += -(particle.y - cluster.y) * 0.000018 * delta;
      particle.vy += (particle.x - cluster.x) * 0.000018 * delta;
    }
    particle.vx *= Math.pow(0.948, delta);
    particle.vy *= Math.pow(0.948, delta);
    particle.x = Math.max(24, Math.min(976, particle.x + particle.vx * delta));
    particle.y = Math.max(24, Math.min(596, particle.y + particle.vy * delta));
  }
}
