export const NEBULA_ACTIVE_FRAME_MS = 1000 / 60;
export const NEBULA_IDLE_FRAME_MS = 1000 / 30;

type NebulaFrameState = {
  dragging: boolean;
  interactionHeat: number;
};

export function nebulaFrameInterval({ dragging, interactionHeat }: NebulaFrameState) {
  return dragging || interactionHeat > 0.08 ? NEBULA_ACTIVE_FRAME_MS : NEBULA_IDLE_FRAME_MS;
}

export function shouldPaintNebulaFrame(elapsedMs: number, state: NebulaFrameState) {
  return elapsedMs + 0.75 >= nebulaFrameInterval(state);
}

export function nebulaNodeTransform({ x, y }: { x: number; y: number }) {
  return `translate(${x.toFixed(1)} ${y.toFixed(1)})`;
}
